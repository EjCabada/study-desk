"""Answer turns and cached or map-reduce summaries."""

from __future__ import annotations

import re
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from study_desk.ask.backends.context import compute_optimal_num_ctx
from study_desk.ask.display import C_CYAN, C_DIM, C_RESET, print_sources
from study_desk.ask.files import (
    _split_long_block,
    Chunk,
    detect_referenced_files,
    FocusedFile,
    load_focused_file,
)
from study_desk.ask.index import VaultIndex
from study_desk.ask.prompts import (
    build_map_messages,
    build_rag_messages,
    build_reduce_messages,
    format_course_progress_block,
    is_summary_intent,
)
from study_desk.ask.web import print_web_sources, web_lookup
from study_desk.storage.todos import load_course_progress
from study_desk.vault.summaries import read_cached_summary, write_cached_summary


MAP_REDUCE_WORD_THRESHOLD = 2000
MAP_SECTION_WORDS = 700
MAP_OVERLAP_WORDS = 100
PROGRESS_QUERY_RE = re.compile(
    r"\b(due|deadline|deadlines|upcoming|completed|finished|progress|behind|next|todo|todos|study\s+plan)\b",
    re.IGNORECASE,
)


def summarize_file_cached(
    file_path: str,
    index: VaultIndex,
    session: Optional[Any],
    model: str,
    force: bool = False,
    print_tokens: bool = True,
    enable_thinking: bool = False,
) -> Tuple[str, str, bool]:
    """Return (summary_path, body_text, was_cached), generating via local LLM only when stale/missing."""
    if not force:
        cached = read_cached_summary(file_path)
        if cached and cached[2]:
            sp, body, _ = cached
            if print_tokens:
                print(f"{C_DIM}[Cached summary hit: {sp} — instant, 0 GPU]{C_RESET}", file=sys.stderr)
                print(body)
            return sp, body, True

    if session is None:
        raise RuntimeError("AI session required to generate summary.")
    if not session.ensure_model(model):
        raise RuntimeError(f"Model '{model}' not installed.")

    ff = load_focused_file(file_path, index)
    sum_q = (
        "Summarize the main points of this document with clear headings:\n"
        "1. Key Themes & Big Picture\n"
        "2. Core Concepts, Figures & Terms\n"
        "3. Key Examples, Categories & Critiques\n"
        "4. 3 Likely Exam Questions"
    )
    if ff.word_count > MAP_REDUCE_WORD_THRESHOLD:
        ans = run_map_reduce(
            session=session,
            model=model,
            focused=ff,
            question=sum_q,
            course_scope=index.resolved_course,
            print_reduce_tokens=print_tokens,
            enable_thinking=enable_thinking,
        )
    else:
        msgs = build_rag_messages(
            sum_q,
            [],
            [],
            index.resolved_course,
            focused_file=ff,
            web_results=None,
        )
        if print_tokens:
            print("")
        ans = session.chat_stream(
            msgs,
            model=model,
            temperature=0.1,
            print_tokens=print_tokens,
            num_ctx=compute_optimal_num_ctx(msgs, min_ctx=4096),
            enable_thinking=enable_thinking,
        )
    if not ans:
        raise RuntimeError(f"Empty summary returned for {file_path}")
    sp = write_cached_summary(file_path, ans, index.resolved_course or "Vault", model)
    return sp, ans, False


def split_text_for_map_reduce(
    text: str,
    section_words: int = MAP_SECTION_WORDS,
    overlap_words: int = MAP_OVERLAP_WORDS,
) -> List[str]:
    """Split a long document sequentially into ~700-word sections with ~100-word overlap."""
    lines = (text or "").splitlines()
    segments = _split_long_block(
        lines,
        1,
        target_words=section_words,
        overlap_words=overlap_words,
    )
    return [seg_text for seg_text, _sl, _el in segments if seg_text.strip()]


def map_reduce_messages(
    session: Any,
    model: str,
    focused: FocusedFile,
    question: str,
    course_scope: Optional[str],
    web_results: Optional[Sequence[Dict[str, str]]] = None,
    *,
    on_map: Optional[Callable[[int, int], None]] = None,
    stop_check: Optional[Callable[[], bool]] = None,
    compact: bool = False,
) -> Optional[List[Dict[str, str]]]:
    """Run the map stage and prepare the reduce prompt; return None on cancellation."""
    sections = split_text_for_map_reduce(focused.text)
    if not sections:
        sections = [focused.text]

    total = len(sections)
    map_extracts: List[str] = []
    file_hdr = f"[File: {focused.rel_path} | Course: {course_scope or 'Vault'}]"

    for idx, sec in enumerate(sections, 1):
        if stop_check is not None and stop_check():
            return None
        if on_map is None:
            print(f"{C_DIM}[Map {idx}/{total}] Extracting key points from {focused.rel_path}...{C_RESET}", file=sys.stderr)
        else:
            on_map(idx, total)
        map_msgs = build_map_messages(file_hdr, idx, total, sec, compact=compact)
        extract = session.chat_stream(
            map_msgs,
            model=model,
            temperature=0.1,
            print_tokens=False,
            num_ctx=4096,
            num_predict=360,
            enable_thinking=False,
            **({"stop_check": stop_check} if stop_check is not None else {}),
        )
        if extract:
            map_extracts.append(f"### Section {idx}/{total}\n{extract}")

    if stop_check is not None and stop_check():
        return None
    combined_notes = "\n\n".join(map_extracts) if map_extracts else focused.text
    return build_reduce_messages(file_hdr, focused, combined_notes, question, web_results, compact=compact)


def run_map_reduce(
    session: Any,
    model: str,
    focused: FocusedFile,
    question: str,
    course_scope: Optional[str],
    web_results: Optional[Sequence[Dict[str, str]]] = None,
    print_reduce_tokens: bool = True,
    enable_thinking: bool = False,
) -> str:
    """Two-pass chronological map-reduce summarization for long transcripts/notes."""
    reduce_msgs = map_reduce_messages(session, model, focused, question, course_scope, web_results)
    assert reduce_msgs is not None
    if print_reduce_tokens:
        print("")
    return session.chat_stream(
        reduce_msgs,
        model=model,
        temperature=0.1,
        print_tokens=print_reduce_tokens,
        num_ctx=compute_optimal_num_ctx(reduce_msgs, min_ctx=4096, max_ctx=32768),
        enable_thinking=enable_thinking,
    )


def _compute_focus_num_ctx(ff: Optional[FocusedFile]) -> Optional[int]:
    if ff is None:
        return None
    return min(32768, max(16384, int(ff.word_count * 1.5) + 2048))


def resolve_turn_scope(
    q: str,
    index: VaultIndex,
    focused: Optional[FocusedFile],
    scoped_chunks: Optional[Sequence[Chunk]] = None,
    explicit_focus: bool = False,
) -> Tuple[Optional[FocusedFile], Optional[Sequence[Chunk]]]:
    turn_focused = focused
    turn_pool = scoped_chunks

    # Check per-turn filename auto-scoping in interactive mode when no file is pinned
    if not explicit_focus and focused is None:
        matched = detect_referenced_files(q, index)
        if len(matched) == 1:
            try:
                turn_focused = load_focused_file(matched[0].file_path, index)
            except (OSError, ValueError):
                turn_focused = None
        elif len(matched) > 1:
            mpaths = {m.file_path for m in matched}
            turn_pool = [ch for ch in index.chunks if ch.file_path in mpaths]
    return turn_focused, turn_pool


def uses_map_reduce(focused: Optional[FocusedFile], summary_mode: bool) -> bool:
    return (
        focused is not None
        and focused.word_count > MAP_REDUCE_WORD_THRESHOLD
        and (summary_mode or focused.word_count > 6000)
    )


def cached_turn_summary(focused: Optional[FocusedFile], summary_mode: bool, use_web: bool):
    if (
        focused is not None
        and not focused.file_path.lower().endswith("-summary.md")
        and summary_mode
        and not use_web
    ):
        cached = read_cached_summary(focused.file_path)
        if cached and cached[2]:
            return cached
    return None


def answer_turn(
    q: str,
    index: VaultIndex,
    session: Any,
    model: str,
    history: List[Dict[str, str]],
    last_hits: List[Tuple[float, Chunk]],
    *,
    focused: Optional[FocusedFile] = None,
    explicit_focus: bool = False,
    scoped_chunks: Optional[Sequence[Chunk]] = None,
    use_web: bool = False,
    force_summary: bool = False,
    force_refresh: bool = False,
    chat_thinking: bool = False,
    show_sources: bool = False,
    no_embeddings: bool = False,
    embed_model: str,
    embed_cache_path: str,
    db_path: str,
    top_k: int,
    max_chars: int,
) -> List[Tuple[float, Chunk]]:
    """Answer a question, update history, and return the most recent retrieved sources."""
    turn_focused, turn_pool = resolve_turn_scope(q, index, focused, scoped_chunks, explicit_focus)
    if turn_focused is not None and focused is None:
        print(f"{C_DIM}[Auto-scoped to: {turn_focused.rel_path}]{C_RESET}", file=sys.stderr)

    wres: List[Dict[str, str]] = []
    if use_web:
        wres = web_lookup(q)

    summary_mode = force_summary or is_summary_intent(q)
    cached = None if force_refresh else cached_turn_summary(turn_focused, summary_mode, use_web)
    if cached:
        sp, body, _ = cached
        print(f"{C_DIM}[Cached summary hit: {sp} — instant, 0 GPU]{C_RESET}", file=sys.stderr)
        print(f"\n{body}")
        print(f"\n{C_CYAN}Source:{C_RESET} {turn_focused.rel_path} (cached summary)")
        history.append({"role": "user", "content": q})
        history.append({"role": "assistant", "content": body})
        return last_hits

    if not session.ensure_model(model):
        raise RuntimeError(f"Ollama model '{model}' not installed.")

    if turn_focused is not None and uses_map_reduce(turn_focused, summary_mode):
        last_hits = []
        ans = run_map_reduce(
            session=session,
            model=model,
            focused=turn_focused,
            question=q,
            course_scope=index.resolved_course,
            web_results=wres,
            enable_thinking=chat_thinking,
        )
        print(f"\n{C_CYAN}Source:{C_RESET} {turn_focused.rel_path} ({turn_focused.word_count:,} words, map-reduce)")
        if use_web:
            print_web_sources(wres, show_snippets=False)
        if ans:
            history.append({"role": "user", "content": q})
            history.append({"role": "assistant", "content": ans})
        return last_hits

    progress_blk = ""
    if index.resolved_course and PROGRESS_QUERY_RE.search(q):
        prog = load_course_progress(index.resolved_course, db_path=db_path)
        progress_blk = format_course_progress_block(index.resolved_course, prog)

    if turn_focused is not None:
        last_hits = []
        if show_sources:
            print(f"\n{C_CYAN}Focused File:{C_RESET} {turn_focused.rel_path} ({turn_focused.word_count:,} words)")
    else:
        if no_embeddings:
            last_hits = index.retrieve(
                q,
                top_k=top_k,
                max_chars=max_chars,
                chunks_override=turn_pool,
            )
        else:
            last_hits = index.retrieve_hybrid(
                q,
                session=session,
                embed_model=embed_model,
                cache_path=embed_cache_path,
                top_k=top_k,
                max_chars=max_chars,
                chunks_override=turn_pool,
            )
        if show_sources:
            print_sources(last_hits, show_scores=True)

    msgs = build_rag_messages(
        q,
        last_hits,
        history,
        index.resolved_course,
        focused_file=turn_focused,
        web_results=wres,
        progress_block=progress_blk,
    )
    print("")
    ans = session.chat_stream(
        msgs,
        model=model,
        temperature=0.1,
        print_tokens=True,
        num_ctx=_compute_focus_num_ctx(turn_focused),
        enable_thinking=chat_thinking,
    )
    if not show_sources:
        if turn_focused is not None:
            print(f"\n{C_CYAN}Source:{C_RESET} {turn_focused.rel_path} ({turn_focused.word_count:,} words)")
        elif last_hits:
            print_sources(last_hits, show_scores=False)
    if use_web:
        print_web_sources(wres, show_snippets=False)
    if ans:
        history.append({"role": "user", "content": q})
        history.append({"role": "assistant", "content": ans})

    return last_hits
