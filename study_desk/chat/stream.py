"""Run chat turns in the background and apply their events on the UI thread."""

from __future__ import annotations

from dataclasses import dataclass
import os
import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from study_desk.ask import turns
from study_desk.ask.backends.context import compute_optimal_num_ctx
from study_desk.ask.files import FocusedFile
from study_desk.ask.index import VaultIndex
from study_desk.ask.prompts import build_rag_messages, format_course_progress_block, is_summary_intent
from study_desk.ask.runtime import create_session, is_hf_model_cached, resolve_thinking_flag
from study_desk.ask.web import web_lookup
from study_desk.vault.summaries import write_cached_summary


@dataclass(frozen=True)
class TurnRequest:
    session_id: int
    question: str
    runtime: Dict[str, Any]
    index: VaultIndex
    focused: Optional[FocusedFile]
    progress: Dict[str, Any]
    history: List[Dict[str, str]]
    embed_model: str
    embed_cache: str
    use_web: bool
    force_summary: bool
    thinking: bool


def run_turn(
    request: TurnRequest,
    get_session: Callable[[], Any],
    emit: Callable[[tuple], None],
    stop_check: Callable[[], bool],
) -> tuple:
    """Emit progress for one turn and return its terminal event."""
    model = request.runtime["model"]
    backend = request.runtime["backend"]
    q = request.question
    index = request.index
    course = index.resolved_course
    focused, pool = turns.resolve_turn_scope(q, index, request.focused)
    summary = request.force_summary or is_summary_intent(q)

    if stop_check():
        return "error", "Generation cancelled."
    cached = turns.cached_turn_summary(focused, summary, request.use_web)
    if cached and focused is not None:
        path, body, _ = cached
        sources = [{
            "citation": f"{focused.rel_path} (cached summary)",
            "rel_path": focused.rel_path,
            "file_path": path,
            "start_line": 1,
        }]
        return "done", request.session_id, body, sources, [], model, "Cached summary hit (0 GPU)"

    status = f"Loading {backend} ({model})…"
    if backend == "mlx" and not is_hf_model_cached(model):
        status = f"[mlx: downloading model...] {model}"
    emit(("status", status))
    session = get_session()
    if not session.has_model(model):
        raise RuntimeError(f"Model '{model}' not installed.")

    web = []
    if request.use_web and not stop_check():
        emit(("status", "Searching Wikipedia / DDG…"))
        web = web_lookup(q)
    if stop_check():
        return "error", "Generation cancelled."

    if focused is not None and turns.uses_map_reduce(focused, summary):
        filename = os.path.basename(focused.file_path)
        emit(("status", f"Map-Reduce on {filename}…"))

        def on_map(section, total):
            emit(("status", f"Map {section}/{total} ({filename})…"))

        messages = turns.map_reduce_messages(
            session, model, focused, q, course, web, on_map=on_map,
            stop_check=stop_check, compact=True,
        )
        if messages is None:
            return "error", "Generation cancelled."
        sources = [_file_source(focused, ", map-reduce")]
    else:
        hits = []
        if focused is not None:
            sources = [_file_source(focused)]
        else:
            emit(("status", "Retrieving vault context…"))
            hits = index.retrieve_hybrid(
                q, session=session, embed_model=request.embed_model, cache_path=request.embed_cache,
                top_k=6, max_chars=6500, chunks_override=pool,
            )
            sources = [
                {"citation": chunk.citation, "rel_path": chunk.rel_path,
                 "file_path": chunk.file_path, "start_line": chunk.start_line}
                for _, chunk in hits
            ]
        progress = ""
        if course and turns.PROGRESS_QUERY_RE.search(q):
            progress = format_course_progress_block(course, request.progress)
        messages = build_rag_messages(
            q, hits, request.history, course, focused_file=focused,
            web_results=web, progress_block=progress,
        )

    if stop_check():
        return "error", "Generation cancelled."
    emit(("sources", sources, web))
    emit(("status", f"Streaming {model}…"))
    answer = session.chat_stream(
        messages,
        model=model,
        temperature=0.1,
        print_tokens=False,
        num_ctx=compute_optimal_num_ctx(messages, min_ctx=2048, max_ctx=32768),
        enable_thinking=request.thinking,
        on_token=lambda token: emit(("token", token)),
        stop_check=stop_check,
    )
    if stop_check():
        answer = f"{answer or ''}\n\n*(cancelled)*".strip()
        return "done", request.session_id, answer, sources, web, model, "Stream cancelled."
    if focused is not None and summary and answer and not focused.file_path.lower().endswith("-summary.md"):
        try:
            write_cached_summary(focused.file_path, answer, course or "Vault", model)
        except Exception:
            pass
    return "done", request.session_id, answer, sources, web, model, "Ready"


def _file_source(focused: FocusedFile, suffix: str = "") -> Dict[str, Any]:
    return {
        "citation": f"{focused.rel_path} ({focused.word_count:,} words{suffix})",
        "rel_path": focused.rel_path,
        "file_path": focused.file_path,
        "start_line": 1,
    }


def _close_session(session, model):
    if session is not None:
        try:
            session.unload_model(model)
        except Exception:
            pass
        try:
            session.close()
        except Exception:
            pass


class ChatStream:
    def _init_stream(self) -> None:
        self.streaming = False
        self.stream_session_id: Optional[int] = None
        self.cancel_stream = threading.Event()
        self.stream_buf = ""
        self.stream_status = ""
        self.stream_q: queue.Queue = queue.Queue()
        self.spinner_idx = 0

        self._session_lock = threading.Lock()
        self._worker_active = False
        self._worker: Optional[threading.Thread] = None
        self._close_after_turn = False
        self._session = None
        self._session_key: Optional[Tuple[str, str]] = None

    def _session_for_turn(self, runtime: Dict[str, Any]) -> Any:
        key = runtime["backend"], runtime["model"]
        if self._session_key != key:
            _close_session(self._session, self._session_key[1] if self._session_key else "")
            self._session = self._session_key = None
            session = create_session(runtime)
            try:
                session.__enter__()
            except Exception:
                try:
                    session.close()
                except Exception:
                    pass
                raise
            self._session, self._session_key = session, key
            self.stream_q.put(("backend_ready",))
        return self._session

    def _take_session(self):
        session, key = self._session, self._session_key
        self._session = self._session_key = None
        return session, key[1] if key else ""

    def _close_ollama(self) -> None:
        with self._session_lock:
            if self._worker_active:
                self._close_after_turn = True
                return
            session, model = self._take_session()
        _close_session(session, model)

    def _run_worker(self, request: TurnRequest) -> None:
        try:
            terminal = run_turn(
                request, lambda: self._session_for_turn(request.runtime),
                self.stream_q.put, self.cancel_stream.is_set,
            )
        except Exception as exc:
            terminal = "error", str(exc)

        with self._session_lock:
            self._worker_active = False
            close_now = self._close_after_turn
            self._close_after_turn = False
            session, model = self._take_session() if close_now else (None, "")
        _close_session(session, model)
        self.stream_q.put(terminal)

    def _start_inference(self, prompt_text: str, use_web: Optional[bool] = None, force_summary: bool = False) -> None:
        if self.streaming:
            self.status_msg = "Wait for current response to finish…"
            return
        question = (prompt_text or "").strip()
        if not question:
            return

        session_id = self.active_session_id
        self.store.add_message(session_id, "user", question)
        history = [
            {"role": m["role"], "content": m["content"]}
            for m in self.store.get_messages(session_id)[:-1][-8:]
        ]
        request = TurnRequest(
            session_id, question,
            dict(self.runtime, backend=self.backend, model=self.model, keep_alive=self.keep_alive),
            self.index, self.focused_file, self.progress, history, self.embed_model, self.embed_cache,
            self.web_enabled if use_web is None else use_web, force_summary,
            resolve_thinking_flag(self.thinking_mode, is_quiz=False),
        )
        self.auto_follow = True
        self.cancel_stream.clear()
        self.streaming = True
        self.stream_session_id = session_id
        self.stream_buf = ""
        self.stream_status = "Preparing context…"
        self.stdscr.timeout(50)

        with self._session_lock:
            self._worker_active = True
        worker = threading.Thread(target=self._run_worker, args=(request,), daemon=True)
        try:
            worker.start()
        except RuntimeError as exc:
            with self._session_lock:
                self._worker_active = False
            self._finish_stream(f"Error: {exc}")
        else:
            self._worker = worker

    def _shutdown_stream(self) -> None:
        self.cancel_stream.set()
        self._close_ollama()
        if self._worker is not None:
            # Let a cooperative worker release its backend without waiting on network I/O at quit.
            self._worker.join(timeout=0.25)
        self.stdscr.timeout(-1)

    def _finish_stream(self, note: str) -> None:
        self._worker = None
        self.streaming = False
        self.stream_session_id = None
        self.stream_buf = ""
        self.stream_status = ""
        self.status_msg = note
        self.stdscr.timeout(-1)

    def _drain_stream_queue(self) -> None:
        while True:
            try:
                event = self.stream_q.get_nowait()
            except queue.Empty:
                return
            kind = event[0]
            if kind == "status":
                self.stream_status = event[1]
            elif kind == "backend_ready":
                self._backend_cache = (0.0, "")
            elif kind == "sources":
                if self.stream_session_id == self.active_session_id:
                    self.last_sources, self.last_web = event[1:]
            elif kind == "token":
                self.stream_buf += event[1]
            elif kind == "done":
                _, sid, answer, sources, web, model, note = event
                try:
                    saved = self.store.add_message(sid, "assistant", answer or "(empty response)",
                                                   sources=sources, web=web, model=model)
                    if saved != -1 and sid == self.active_session_id:
                        self.last_sources, self.last_web = sources, web
                except Exception as exc:
                    note = f"Error: {exc}"
                self._finish_stream(note)
            elif kind == "error":
                self._finish_stream(f"Error: {event[1]}")
