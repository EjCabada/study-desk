"""Vault AI application state and curses event loop."""

from __future__ import annotations

import curses
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from study_desk.ask.files import load_focused_file, resolve_file_arg
from study_desk.ask.index import VaultIndex
from study_desk.ask.runtime import backend_status, load_env_config, resolve_runtime_settings
from study_desk.config.paths import DEFAULT_CONFIG_PATH
from study_desk.storage.chats import ChatStore
from study_desk.storage.todos import load_course_progress
from study_desk.vault.summaries import read_cached_summary

from . import views
from ._ui import ui
from .actions import KEY_ACTIONS, ChatActions
from .composer import ChatComposer
from .stream import ChatStream


HINT_ACTIONS: Tuple[Tuple[str, str], ...] = (
    ("Enter", "Send/Open"), ("i", "Ask"), ("f", "File"), ("O", "Obsidian"),
    ("e", "SaveAI"), ("A", "Append"), ("b", "History"), ("v", "Context"),
    ("Space", "Keys"), ("q", "Quit"),
)



class VaultAITUI(ChatActions, ChatComposer, ChatStream):
    def __init__(
        self,
        stdscr: Any,
        vault_dir: str,
        concepts_dir: str,
        db_path: str,
        chats_db: str,
        embed_cache: str,
        model: str,
        embed_model: str,
        keep_alive: str,
        initial_course: Optional[str] = None,
        initial_file: Optional[str] = None,
        initial_web: bool = False,
        initial_prompt: str = "",
        force_new: bool = False,
        config_path: str = DEFAULT_CONFIG_PATH,
        backend: Optional[str] = None,
        thinking: Optional[str] = None,
    ) -> None:
        self.stdscr = stdscr
        self.vault_dir = os.path.expanduser(vault_dir)
        self.concepts_dir = os.path.expanduser(concepts_dir)
        self.db_path = os.path.expanduser(db_path)
        self.embed_cache = os.path.expanduser(embed_cache)
        self.config_path = os.path.expanduser(config_path)
        self.config_env = load_env_config(self.config_path)
        self.ui_prefs = ui.load_ui_prefs(config_env=self.config_env)
        self.theme_name = ui.normalize_theme(self.ui_prefs.get("theme"))
        self.open_mode = str(self.ui_prefs.get("open_mode") or ui.DEFAULT_OPEN_MODE)
        if self.open_mode not in ui.OPEN_MODES:
            self.open_mode = ui.DEFAULT_OPEN_MODE

        self.runtime = resolve_runtime_settings(
            cfg=self.config_env,
            args_backend=backend,
            args_model=model,
            args_thinking=thinking or self.ui_prefs.get("thinking"),
        )
        self.backend = self.runtime["backend"]
        self.model = model or self.runtime["model"]
        self.embed_model = embed_model
        self.keep_alive = keep_alive
        self.thinking_mode = (thinking or self.ui_prefs.get("thinking") or self.runtime["thinking"] or "auto").strip().lower()

        self.store = ChatStore(chats_db)
        self.pane = 1  # 0=Chats, 1=Conversation, 2=Inspector
        self.show_left = self.ui_prefs["show_left"]
        self.show_right = self.ui_prefs["show_right"]
        self.chat_idx = 0
        self.chat_scroll = 0
        self.msg_scroll = 0
        self.insp_scroll = 0
        self.auto_follow = True

        self.web_enabled = initial_web
        self.chat_filter = ""
        self.filtering = False
        # Dedicated composer at the bottom of the conversation pane.
        self.composing = False
        self.composer_text = ""
        self.composer_cursor = 0
        self.prompt_history: List[str] = []
        self.hist_idx = 0
        self.vim = ui.VimNav(half=5)
        self.status_msg = "Ready"
        self.hits = ui.HitRegistry()
        self._pane_bounds: Dict[int, Tuple[int, int, int, int]] = {}
        self._backend_cache: Tuple[float, str] = (0.0, "")

        self.index = VaultIndex(
            vault_dir=self.vault_dir,
            concepts_dir=self.concepts_dir,
            course=initial_course,
            include_concepts=False,
        )
        try:
            self.index.build()
        except ValueError:
            self.index = VaultIndex(vault_dir=self.vault_dir, concepts_dir=self.concepts_dir)
            self.index.build()

        self.focused_file: Optional[Any] = None
        if initial_file:
            rfp = resolve_file_arg(initial_file, self.index)
            if rfp:
                try:
                    self.focused_file = load_focused_file(rfp, self.index)
                except Exception:
                    self.focused_file = None

        self.progress = (
            load_course_progress(self.index.resolved_course, self.db_path)
            if self.index.resolved_course
            else {"completed_tasks": [], "upcoming_tasks": [], "completed_slugs": []}
        )

        # Load or create initial chat session (reuse matching scope session unless --new / --prompt)
        sessions = self.store.list_sessions()
        want_course = self.index.resolved_course or ""
        want_file = self.focused_file.file_path if self.focused_file else ""
        reused_sess: Optional[Dict[str, Any]] = None
        if not force_new and not initial_prompt and sessions:
            if initial_course or initial_file:
                for s in sessions:
                    if (s.get("course") or "").lower() == want_course.lower() and (s.get("focus_file") or "") == want_file:
                        reused_sess = s
                        break
            else:
                reused_sess = sessions[0]

        if reused_sess is not None:
            self.active_session_id = int(reused_sess["id"])
            if not (initial_course or initial_file):
                self._sync_context_from_session(reused_sess)
            for idx_s, s in enumerate(sessions):
                if int(s["id"]) == self.active_session_id:
                    self.chat_idx = idx_s
                    break
        else:
            title = "New Chat"
            if self.focused_file is not None:
                title = f"{os.path.basename(self.focused_file.file_path)}"
            elif self.index.resolved_course:
                title = f"{self.index.resolved_course} Study"
            self.active_session_id = self.store.create_session(
                title=title,
                course=want_course,
                focus_file=want_file,
                model=self.model,
            )

        self.last_sources: List[Dict[str, Any]] = []
        self.last_web: List[Dict[str, str]] = []
        self._load_last_sources_from_active()

        self._init_stream()
        self.pending_initial_prompt = initial_prompt.strip()

        self._init_curses()

    def _init_curses(self) -> None:
        self.theme_name = ui.init_curses(self.stdscr, self.theme_name)

    def _get_backend_label(self) -> str:
        now = time.monotonic()
        # Cache the probe for a minute: a 4 s cadence kept hammering the backend
        # from draw() and made the TUI feel sluggish on cold start.
        if self._backend_cache[1] and (now - self._backend_cache[0]) < 60.0:
            return self._backend_cache[1]
        if ui.no_probe_enabled():
            return self._backend_cache[1]
        try:
            st = backend_status(cfg=self.config_env, model=self.model, backend=self.backend)
            lbl = str(st.get("label") or "")
        except Exception:
            lbl = f"[{self.backend}]"
        self._backend_cache = (now, lbl)
        return lbl

    def draw(self) -> None:
        screen = self.stdscr
        screen.erase()
        self.hits.clear()
        h, w = screen.getmaxyx()
        if h < 10 or w < 56:
            self._pane_bounds.clear()
            ui.safe_addnstr(screen, 0, 0, "Terminal too small for Vault AI (min 56x10)", w - 1)
            screen.refresh()
            return

        bounds = views.pane_bounds(h, w, self.show_left, self.show_right)
        self._pane_bounds = bounds
        if self.pane not in bounds:
            self.pane = 1
        course = self.index.resolved_course
        scope = course or "All Vault"
        focus_path = self.focused_file.file_path if self.focused_file else ""
        views.draw_header(screen, w, scope, focus_path, self.web_enabled,
                          self.thinking_mode, self.model, self._get_backend_label())
        session = self.store.get_session(self.active_session_id)
        views.draw_pane_headers(screen, bounds, self.hits, self.pane,
                                session["title"] if session else "Chat", self.chat_filter)
        if 0 in bounds:
            sessions = self.store.list_sessions(self.chat_filter)
            height = bounds[0][2]
            if sessions:
                self.chat_idx = max(0, min(self.chat_idx, len(sessions) - 1))
                self.chat_scroll = max(self.chat_idx - height + 1, min(self.chat_scroll, self.chat_idx))
            views.draw_history(screen, bounds[0], self.hits, sessions, self.chat_scroll,
                               self.chat_idx, self.active_session_id, self.pane == 0)

        top, x, height, width = bounds[1]
        transcript_height = height - views.COMPOSER_HEIGHT
        live_turn = self.streaming and self.stream_session_id == self.active_session_id
        stream = (self.stream_buf, self.stream_status, self.spinner_idx) if live_turn else None
        messages = self.store.get_messages(self.active_session_id)
        rows = views.build_chat_canvas(width, messages, scope, self.model, stream)
        self.msg_scroll = views.scroll_offset(self.msg_scroll, len(rows), transcript_height, self.auto_follow)
        views.draw_transcript(screen, (top, x, transcript_height, width), rows, self.msg_scroll)
        cursor = views.draw_composer(
            screen, (top + transcript_height, x, views.COMPOSER_HEIGHT, width),
            self.composer_text, self.composer_cursor, self.composing,
        )

        if 2 in bounds:
            _, _, height, width = bounds[2]
            rows = views.build_inspector_lines(
                width, course, len(self.index.files), len(self.index.chunks), self.focused_file,
                read_cached_summary(focus_path) if focus_path else None,
                self.last_sources, self.last_web, self.progress, self._vault_root(),
            )
            self.insp_scroll = views.scroll_offset(self.insp_scroll, len(rows), height)
            views.draw_inspector(screen, bounds[2], self.hits, rows, self.insp_scroll)

        label = self.stream_status if self.streaming else self.status_msg
        mode = ui.OPEN_MODE_LABELS.get(self.open_mode, "Tiled")
        status = f" {label}  ·  theme:{self.theme_name}  ·  Enter opens {mode}"
        views.draw_footer(screen, HINT_ACTIONS, bounds, status,
                          self.chat_filter if self.filtering else None,
                          cursor if self.composing else None)
        screen.refresh()

    def _restore_timeout(self) -> None:
        self.stdscr.timeout(50 if self.streaming else -1)

    def _read_key(self) -> Any:
        """Read one key/mouse event through the shared escape-safe reader."""
        return ui.read_key(self.stdscr, restore_timeout=self._restore_timeout)

    def _open_settings(self) -> None:
        def _save(state: Dict[str, Any]) -> None:
            self.ui_prefs.update(state)
            self.theme_name = ui.init_theme(str(state.get("theme") or self.theme_name))
            mode = str(state.get("open_mode") or self.open_mode)
            self.open_mode = mode if mode in ui.OPEN_MODES else self.open_mode
            new_model = str(state.get("ai_model") or "").strip()
            if new_model and new_model != self.model:
                self.model = new_model
                self._close_ollama()
                self._backend_cache = (0.0, "")
                self.store.update_session_context(self.active_session_id, model=self.model)
            ui.save_settings(state, self.config_path)
            self.status_msg = "Settings saved."

        ui.settings_loop(
            self.stdscr,
            self.ui_prefs,
            draw_bg=self.draw,
            on_save=_save,
            title="Settings · Vault AI",
        )

    def _handle_mouse(self, mx: int, my: int, bstate: int) -> None:
        hit = views.mouse_target(self._pane_bounds, self.hits, self.pane, my, mx, bstate)
        if not hit:
            return
        action, payload = hit
        if action == "scroll":
            pane, delta = payload
            if pane == 0:
                sessions = self.store.list_sessions(self.chat_filter)
                self.chat_idx = max(0, min(max(0, len(sessions) - 1), self.chat_idx + delta))
            elif pane == 2:
                self.insp_scroll = max(0, self.insp_scroll + delta * 2)
            else:
                self.auto_follow = False
                self.msg_scroll = max(0, self.msg_scroll + delta * 3)
            return
        if action == "focus_pane":
            p = int(payload)
            if p == 0:
                self.show_left = True
            elif p == 2:
                self.show_right = True
            self.pane = p
        elif action == "select_chat":
            self._load_chat_by_index(int(payload))
            self.pane = 1
        elif action == "open_insp_source":
            fp, ln = payload
            self._open_source_target(fp, ln, self.open_mode)

    def run(self) -> None:
        try:
            if self.pending_initial_prompt:
                prompt, self.pending_initial_prompt = self.pending_initial_prompt, ""
                self._start_inference(prompt)

            while True:
                h, w = self.stdscr.getmaxyx()
                if self.streaming:
                    self._drain_stream_queue()
                    self.spinner_idx += 1
                self.draw()

                try:
                    ch = self._read_key()
                except KeyboardInterrupt:
                    if self.streaming:
                        self.cancel_stream.set()
                        self.stream_status = "Cancelling…"
                        continue
                    return
                except curses.error:
                    continue

                if ch in ("__FOCUS__", "__ESC_SEQ__"):
                    continue
                if isinstance(ch, tuple) and ch[0] == "MOUSE":
                    mx, my, bstate = ch[1]
                    self._handle_mouse(mx, my, bstate)
                    continue
                if ch == "\x1b":
                    if self.composing:
                        self.composing = False
                        self.status_msg = "Composer closed."
                        continue
                    if self.filtering:
                        self.filtering = False
                        self.chat_filter = ""
                        continue
                    if self.streaming:
                        self.cancel_stream.set()
                        self.stream_status = "Cancelling…"
                        continue
                    if self.chat_filter:
                        self.chat_filter = ""
                        continue
                    continue

                if self.filtering:
                    if ch in ("\n", "\r", curses.KEY_ENTER):
                        self.filtering = False
                    elif ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                        self.chat_filter = self.chat_filter[:-1]
                    elif isinstance(ch, str) and ch.isprintable():
                        self.chat_filter += ch
                    continue

                if self.composing:
                    self._edit_composer(ch)
                    continue

                if ch == "q":
                    return
                if ch in (" ", "?"):
                    self._open_which_key()
                    continue
                if ch == "/" and self.pane == 0:
                    self.filtering = True
                    continue
                if ch == "1":
                    self.show_left = True
                    self.pane = 0
                    continue
                if ch == "2":
                    self.pane = 1
                    continue
                if ch == "3":
                    self.show_right = True
                    self.pane = 2
                    continue

                # Pane switching
                visible_panes = list(views.pane_bounds(h, w, self.show_left, self.show_right))
                if ch in ("\t", curses.KEY_RIGHT):
                    cur_i = visible_panes.index(self.pane) if self.pane in visible_panes else 0
                    self.pane = visible_panes[(cur_i + 1) % len(visible_panes)]
                    continue
                if ch in ("SHIFT_TAB", curses.KEY_LEFT):
                    cur_i = visible_panes.index(self.pane) if self.pane in visible_panes else 0
                    self.pane = visible_panes[(cur_i - 1) % len(visible_panes)]
                    continue

                # Arrow/vim navigation: ↑/↓, j/k, g/G, h/l, Home/End, Ctrl-D/U/F/B
                nav = self.vim.feed_vim(ch)
                if nav in ("left", "right"):
                    cur_i = visible_panes.index(self.pane) if self.pane in visible_panes else 0
                    self.pane = visible_panes[(cur_i + (1 if nav == "right" else -1)) % len(visible_panes)]
                    continue
                if nav:
                    if self.pane == 0:
                        sessions = self.store.list_sessions(self.chat_filter)
                        if nav == "top":
                            self.chat_idx = 0
                        elif nav == "bottom":
                            self.chat_idx = max(0, len(sessions) - 1)
                        else:
                            self.chat_idx = max(0, min(
                                max(0, len(sessions) - 1),
                                self.chat_idx + ui.nav_delta(nav, half=5, page=max(5, h - 4))))
                    elif self.pane == 2:
                        if nav == "top":
                            self.insp_scroll = 0
                        elif nav == "bottom":
                            self.insp_scroll = 9999
                        else:
                            self.insp_scroll = max(0, self.insp_scroll + ui.nav_delta(
                                nav, half=5, page=max(5, h - 4)))
                    else:
                        if nav == "top":
                            self.auto_follow = False
                            self.msg_scroll = 0
                        elif nav == "bottom":
                            self.auto_follow = True
                        else:
                            self.auto_follow = False
                            self.msg_scroll = max(0, self.msg_scroll + ui.nav_delta(
                                nav, half=5, page=max(5, h - 6)))
                    continue

                if ch in ("\n", "\r", curses.KEY_ENTER):
                    self._open_default_target()
                    continue

                if isinstance(ch, str) and ch in KEY_ACTIONS:
                    self._dispatch_action(KEY_ACTIONS[ch])
        finally:
            self._shutdown_stream()
