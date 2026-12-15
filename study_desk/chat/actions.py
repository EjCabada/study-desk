"""Chat commands, session context changes and document actions."""

from __future__ import annotations

import datetime
import os
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

from study_desk.ask.files import load_focused_file, resolve_file_arg
from study_desk.ask.index import VaultIndex
from study_desk.integrations import documents
from study_desk.integrations.tools import DEFAULT_EDITOR, packaged_bin_dir, sibling_candidates
from study_desk.storage.todos import load_course_progress
from study_desk.ui.terminal import suspend_curses
from study_desk.vault.layout import vault_root_for
from study_desk.vault.notes import wiki_link_for

from . import views
from ._ui import ui


VAULT_ASK_CANDIDATES = sibling_candidates(packaged_bin_dir(), "vault-ask")


WHICH_KEY_GROUPS: Tuple[Tuple[str, int, Tuple[Tuple[str, str, str], ...]], ...] = (
    (
        "Chat & Prompt",
        5,
        (
            ("i/a", "Ask / Compose", "compose"),
            ("Enter", "Open / Send (context)", "open_default"),
            ("y", "Copy Last Reply", "copy_last"),
            ("e", "Save Chat to AI/", "export"),
            ("A", "Append Reply to Doc", "append_reply"),
            ("c", "Switch Course", "switch_course"),
            ("m", "Switch Model", "switch_model"),
            ("X", "Clear Chat Msgs", "clear_chat"),
        ),
    ),
    (
        "Vault & AI",
        2,
        (
            ("o", "Open Source Here", "open_inline"),
            ("V", "Open Source Floating", "open_float"),
            ("O", "Open Doc in Obsidian", "open_obsidian"),
            ("f", "Focus File / Clear", "pick_file"),
            ("S", "Summarize File", "summarize"),
            ("w", "Toggle Web Lookup", "toggle_web"),
            ("t", "Toggle Think Mode", "toggle_think"),
            ("Q", "Quiz Recent Material", "run_quiz"),
            ("E", "Exam Quiz (Completed)", "run_quiz_completed"),
            ("u", "Unload Model RAM", "unload"),
        ),
    ),
    (
        "Workspace",
        6,
        (
            ("n", "New Chat", "new_chat"),
            ("p", "Pin / Unpin Chat", "pin_chat"),
            ("r", "Rename Chat", "rename_chat"),
            ("d", "Delete Chat", "delete_chat"),
            ("b", "Toggle Sidebar", "toggle_left"),
            ("v", "Toggle Inspector", "toggle_right"),
            ("T", "Switch UI Theme", "theme_picker"),
            (",", "Settings & AI Model", "settings"),
        ),
    ),
)


KEY_ACTIONS = {
    key: action
    for _group, _color, items in WHICH_KEY_GROUPS
    for binding, _label, action in items
    for key in binding.split("/")
}


class ChatActions:
    def _sync_context_from_session(self, sess: Dict[str, Any]) -> None:
        c = (sess.get("course") or "").strip() or None
        if c != self.index.resolved_course:
            new_idx = VaultIndex(vault_dir=self.vault_dir, concepts_dir=self.concepts_dir, course=c)
            try:
                new_idx.build()
                self.index = new_idx
            except ValueError:
                pass
        ff_path = (sess.get("focus_file") or "").strip()
        if ff_path and os.path.isfile(ff_path):
            try:
                self.focused_file = load_focused_file(ff_path, self.index)
            except Exception:
                self.focused_file = None
        else:
            self.focused_file = None
        if sess.get("model"):
            self.model = sess["model"]
        self.progress = (
            load_course_progress(self.index.resolved_course, self.db_path)
            if self.index.resolved_course
            else {"completed_tasks": [], "upcoming_tasks": [], "completed_slugs": []}
        )

    def _load_last_sources_from_active(self) -> None:
        msgs = self.store.get_messages(self.active_session_id)
        for m in reversed(msgs):
            if m["role"] == "assistant":
                self.last_sources = m.get("sources") or []
                self.last_web = m.get("web") or []
                return
        self.last_sources = []
        self.last_web = []

    def prompt_input(self, label: str, initial: str = "") -> Optional[str]:
        return ui.prompt_input(self.stdscr, label, initial=initial)

    def _pick_from_list(
        self,
        title: str,
        options: Sequence[Tuple[str, Any]],
        hotkeys: Optional[Dict[str, Any]] = None,
    ) -> Any:
        return ui.picker_loop(self.stdscr, title, options, hotkeys=hotkeys, draw_bg=self.draw)

    def _open_which_key(self) -> None:
        groups = tuple((name, items) for name, _color, items in WHICH_KEY_GROUPS)
        ui.which_key_loop(
            self.stdscr,
            groups,
            "Which-Key · Vault AI",
            draw_bg=self.draw,
            dispatch=self._dispatch_action,
            footer="Key:Run now   ↑/↓:Move   Enter:Run selected   Esc/Space:Close",
        )

    def _open_theme_picker(self) -> None:
        self.theme_name, self.status_msg = ui.pick_theme(
            self.stdscr, self.theme_name, self.draw, self.ui_prefs,
        )

    def _toggle_thinking_mode(self) -> None:
        self.thinking_mode = "off" if self.thinking_mode == "on" else "on"
        self.ui_prefs["thinking"] = self.thinking_mode
        ui.save_ui_prefs({"thinking": self.thinking_mode})
        self.status_msg = f"Thinking mode: {self.thinking_mode}"

    def _handle_submitted_text(self, text: str) -> None:
        low = text.lower()
        if low == "/help":
            self._open_which_key()
            return
        if low == "/clear":
            self.store.clear_messages(self.active_session_id)
            self.last_sources = []
            self.last_web = []
            self.status_msg = "Cleared messages in current chat."
            return
        if low == "/unload":
            self._close_ollama()
            self.status_msg = "Unloaded AI model & freed RAM."
            return
        if low == "/think" or low.startswith("/think "):
            arg = text[6:].strip().lower()
            if arg in ("on", "off", "auto"):
                self.thinking_mode = arg
                self.ui_prefs["thinking"] = arg
                ui.save_ui_prefs({"thinking": arg})
                self.status_msg = f"Thinking mode: {arg}"
            else:
                self._toggle_thinking_mode()
            return
        if low == "/export" or low.startswith("/export "):
            arg = text[7:].strip()
            self._export_active_chat(title_override=arg)
            return
        if low == "/append":
            self._append_last_reply_to_doc()
            return
        if low == "/sum" or low.startswith("/sum "):
            arg = text[4:].strip()
            if arg:
                rfp = resolve_file_arg(arg, self.index)
                if rfp:
                    self.focused_file = load_focused_file(rfp, self.index)
                    self.store.update_session_context(self.active_session_id, focus_file=rfp)
            self._summarize_action()
            return
        if low == "/file" or low.startswith("/file "):
            arg = text[5:].strip()
            if not arg:
                self._pick_focus_file()
            elif arg.lower() in ("off", "clear", "none"):
                self.focused_file = None
                self.store.update_session_context(self.active_session_id, focus_file="")
                self.status_msg = "Exited full-file focus."
            else:
                rfp = resolve_file_arg(arg, self.index)
                if rfp:
                    self.focused_file = load_focused_file(rfp, self.index)
                    self.store.update_session_context(self.active_session_id, focus_file=rfp)
                    self.status_msg = f"Focused: {self.focused_file.rel_path}"
                else:
                    self.status_msg = f"File not found: {arg}"
            return
        if low.startswith("/web "):
            self._start_inference(text[5:].strip(), use_web=True)
            return
        if low.startswith("/course"):
            arg = text[7:].strip()
            self._switch_course(None if (not arg or arg.lower() == "all") else arg)
            return
        if low.startswith("/model "):
            self.model = text[7:].strip()
            self.store.update_session_context(self.active_session_id, model=self.model)
            self.status_msg = f"Model set: {self.model}"
            return
        self._start_inference(text)

    def _switch_course(self, target: Optional[str] = None) -> None:
        if target is None and target != "":
            courses = VaultIndex.list_courses(self.vault_dir)
            opts: List[Tuple[str, Any]] = [("All Vault (Classes + Concepts + Notes)", "__ALL__")]
            opts.extend((c, c) for c in courses)
            picked = self._pick_from_list("Switch Vault Scope", opts)
            if not picked:
                return
            target = None if picked == "__ALL__" else picked

        new_idx = VaultIndex(vault_dir=self.vault_dir, concepts_dir=self.concepts_dir, course=target)
        try:
            new_idx.build()
        except ValueError as exc:
            self.status_msg = str(exc)
            return
        self.index = new_idx
        self.focused_file = None
        self.progress = (
            load_course_progress(self.index.resolved_course, self.db_path)
            if self.index.resolved_course
            else {"completed_tasks": [], "upcoming_tasks": [], "completed_slugs": []}
        )
        self.store.update_session_context(
            self.active_session_id,
            course=self.index.resolved_course or "",
            focus_file="",
        )
        self.status_msg = f"Scope: {self.index.resolved_course or 'All Vault'} ({len(self.index.files)} files)"

    def _pick_focus_file(self) -> None:
        ordered = sorted(self.index.files, key=lambda f: (-f.mtime, f.rel_path))
        opts: List[Tuple[str, Any]] = [("[Clear Full-File Focus (Use Hybrid RAG)]", "__CLEAR__")]
        for f in ordered[:40]:
            opts.append((f"[{f.category}] {f.rel_path}", f.file_path))
        picked = self._pick_from_list("Focus Full Note / Transcript", opts)
        if not picked:
            return
        if picked == "__CLEAR__":
            self.focused_file = None
            self.store.update_session_context(self.active_session_id, focus_file="")
            self.status_msg = "Cleared file focus (Hybrid RAG active)."
            return
        try:
            self.focused_file = load_focused_file(picked, self.index)
            self.store.update_session_context(self.active_session_id, focus_file=self.focused_file.file_path)
            self.status_msg = f"Focused: {self.focused_file.rel_path}"
        except Exception as exc:
            self.status_msg = f"Focus failed: {exc}"

    def _pick_model(self) -> None:
        """Searchable picker over cached HF/MLX models and Ollama tags."""
        rows = ui.detect_ai_models()
        if not rows:
            rows = [
                {"label": m, "value": m, "source": "fallback"}
                for m in (
                    "mlx-community/Qwen3.5-4B-4bit",
                    "mlx-community/Qwen3-8B-4bit",
                    "qwen2.5:7b",
                    "qwen2.5:14b",
                    "qwen2.5:32b",
                )
            ]
        picked = ui.model_picker_loop(
            self.stdscr, rows, draw_bg=self.draw, current=self.model,
            title=f"Select {self.backend.upper()} Model",
        )
        if picked:
            self.model = picked
            self._close_ollama()
            self._backend_cache = (0.0, "")
            self.store.update_session_context(self.active_session_id, model=self.model)
            self.status_msg = f"Model: {self.model}"

    def _summarize_action(self) -> None:
        if self.focused_file is None:
            ordered = sorted(self.index.files, key=lambda f: (-f.mtime, f.rel_path))
            pref = [f for f in ordered if f.category in ("transcript", "note", "concept")]
            pick_f = (pref or ordered)[0] if ordered else None
            if not pick_f:
                self.status_msg = "No file found to summarize."
                return
            self.focused_file = load_focused_file(pick_f.file_path, self.index)
            self.store.update_session_context(self.active_session_id, focus_file=self.focused_file.file_path)
        self._start_inference(
            f"Summarize the main points of {os.path.basename(self.focused_file.file_path)}",
            use_web=False,
            force_summary=True,
        )

    def _copy_last_reply(self) -> None:
        msgs = self.store.get_messages(self.active_session_id)
        for m in reversed(msgs):
            if m["role"] == "assistant":
                try:
                    subprocess.run(["/usr/bin/pbcopy"], input=m["content"], text=True, check=True)
                    self.status_msg = "Copied last AI response to clipboard."
                except Exception as exc:
                    self.status_msg = f"Clipboard copy failed: {exc}"
                return
        self.status_msg = "No AI response to copy."

    def _vault_root(self) -> str:
        return vault_root_for(self.vault_dir)

    def _wiki_link_for(self, filepath: str) -> str:
        """Build an Obsidian wikilink target relative to course folder or vault root."""
        sess = self.store.get_session(self.active_session_id)
        course = (sess.get("course") if sess else "") or (self.index.resolved_course or "")
        course_dir = os.path.join(os.path.expanduser(self.vault_dir), course) if course else self._vault_root()
        return wiki_link_for(filepath, course_dir, self._vault_root())

    def _append_under_section(self, target_fp: str, heading: str, block: str) -> bool:
        """Insert under `heading` inside the section body (shared, idempotent)."""
        return ui.append_under_section(target_fp, heading, block, unique_key=block.strip()[:120])

    def _export_active_chat(self, title_override: str = "") -> None:
        try:
            link_target = ""
            doc_wiki = ""
            only_turn = False
            if self.focused_file is not None and os.path.isfile(self.focused_file.file_path):
                doc_name = os.path.basename(self.focused_file.file_path)
                choice = self._pick_from_list(
                    "Save AI Chat to Course AI/ Folder",
                    [
                        (f"[l] Save to AI/ & Link <-> {doc_name}", "link"),
                        ("[s] Save to AI/ Only", "save"),
                        ("[t] Save This Turn Only to AI/", "turn"),
                    ],
                    hotkeys={"l": "link", "s": "save", "t": "turn"},
                )
            else:
                choice = self._pick_from_list(
                    "Save AI Chat to Course AI/ Folder",
                    [
                        ("[s] Save Full Chat to AI/", "save"),
                        ("[t] Save This Turn Only to AI/", "turn"),
                    ],
                    hotkeys={"s": "save", "t": "turn"},
                )
            if not choice:
                return
            if choice == "link":
                link_target = self.focused_file.file_path
                doc_wiki = self._wiki_link_for(link_target)
            elif choice == "turn":
                only_turn = True

            out_path = self.store.export_session_markdown(
                self.active_session_id,
                self.vault_dir,
                self.concepts_dir,
                title_override=title_override,
                source_doc_link=doc_wiki,
                only_last_turn=only_turn,
            )
            if link_target:
                ai_wiki = self._wiki_link_for(out_path)
                self._append_under_section(link_target, "## Linked AI Chats", f"- {ai_wiki}")
                self.status_msg = f"Saved AI/{os.path.basename(out_path)} <-> {os.path.basename(link_target)}"
            else:
                self.status_msg = f"Saved to AI/{os.path.basename(out_path)}"
        except Exception as exc:
            self.status_msg = f"Export failed: {exc}"

    def _append_last_reply_to_doc(self) -> None:
        msgs = self.store.get_messages(self.active_session_id)
        last_reply = ""
        for m in reversed(msgs):
            if m["role"] == "assistant" and m["content"].strip():
                last_reply = m["content"].strip()
                break
        if not last_reply:
            self.status_msg = "No AI reply to append yet."
            return

        target_fp = ""
        if self.focused_file is not None and os.path.isfile(self.focused_file.file_path):
            mode = self._pick_from_list(
                "Append Last AI Reply to Document",
                [
                    (f"[f] Focused: {self.focused_file.rel_path}", "focused"),
                    ("[c] Pick another Markdown doc...", "pick"),
                ],
                hotkeys={"f": "focused", "c": "pick"},
            )
            if not mode:
                return
            if mode == "focused":
                target_fp = self.focused_file.file_path

        if not target_fp:
            md_files = sorted(
                {f.file_path: f.rel_path for f in self.index.files if f.file_path.endswith(".md")}.items(),
                key=lambda kv: kv[1].lower(),
            )
            if not md_files:
                self.status_msg = "No Markdown documents in current scope."
                return
            picked = self._pick_from_list(
                "Pick Target Document for AI Reply",
                [(rel, fp) for fp, rel in md_files],
            )
            if not picked:
                return
            target_fp = picked

        sess = self.store.get_session(self.active_session_id)
        sess_title = (sess.get("title") if sess else "AI Reply") or "AI Reply"
        today_str = datetime.date.today().isoformat()
        heading = f"## AI Notes ({today_str})"
        block = f"### {sess_title}\n\n{last_reply}"
        try:
            wrote = self._append_under_section(target_fp, heading, block)
            self.status_msg = (
                f"Appended AI reply to {os.path.basename(target_fp)}" if wrote
                else f"Already present in {os.path.basename(target_fp)}"
            )
        except Exception as exc:
            self.status_msg = f"Append failed: {exc}"

    def _source_candidates(self) -> List[Tuple[str, Tuple[str, int]]]:
        return views.source_candidates(self.focused_file, self.last_sources, self._vault_root())

    def _open_in_obsidian(self) -> None:
        opts = self._source_candidates()
        if not opts:
            self.status_msg = "No focused file or cited sources to open in Obsidian."
            return
        if len(opts) == 1:
            target_fp = opts[0][1][0]
        else:
            picked = self._pick_from_list("Open Document in Obsidian", opts)
            if not picked:
                return
            target_fp = picked[0]
        vault_root = self._vault_root()
        if ui.headless_enabled():
            self.status_msg = f"[headless] {ui.build_obsidian_uri(target_fp, vault_root)}"
            return
        ok, msg = ui.open_in_obsidian(target_fp, vault_root)
        self.status_msg = msg if ok else f"Obsidian failed: {msg}"

    def _open_source_in_editor(self) -> None:
        opts = self._source_candidates()
        if not opts:
            self.status_msg = "No focused file or cited sources to open yet."
            return

        if len(opts) == 1:
            target_fp, line_no = opts[0][1]
        else:
            picked = self._pick_from_list("Open Source in Editor", opts)
            if not picked:
                return
            target_fp, line_no = picked
        self._open_file_at_line(target_fp, line_no)

    def _open_file_at_line(self, target_fp: str, line_no: int = 1) -> None:
        if not target_fp or not os.path.isfile(target_fp):
            self.status_msg = "Source file not found."
            return
        cmd = documents.editor_argv(target_fp, line_no, DEFAULT_EDITOR)
        with suspend_curses(self.stdscr):
            try:
                documents.run_inline_command(cmd)
                self.status_msg = f"Closed editor: {os.path.basename(target_fp)}"
            except Exception as exc:
                self.status_msg = f"Editor error: {exc}"

    def _run_quiz_inline(self, completed_only: bool = False) -> None:
        va_bin = next((c for c in VAULT_ASK_CANDIDATES if os.path.isfile(c) and os.access(c, os.X_OK)), "")
        if not va_bin:
            self.status_msg = "vault-ask binary not found."
            return
        cmd = [va_bin, "--quiz", "--vault-dir", self.vault_dir, "--concepts-dir", self.concepts_dir, "--db-path", self.db_path, "--model", self.model]
        if completed_only:
            cmd.append("--completed")
        if self.index.resolved_course:
            cmd.extend(["--course", self.index.resolved_course])
        if self.focused_file is not None and not completed_only:
            cmd.extend(["--file", self.focused_file.file_path])

        self._close_ollama()
        with suspend_curses(self.stdscr):
            documents.run_inline_command(cmd, pause="\nPress Enter to return to Vault AI...")
        self.status_msg = "Returned from quiz."

    def _new_chat(self) -> None:
        sid = self.store.create_session(
            title="New Chat",
            course=self.index.resolved_course or "",
            focus_file=self.focused_file.file_path if self.focused_file else "",
            model=self.model,
        )
        self.active_session_id = sid
        self.chat_idx = 0
        self.msg_scroll = 0
        self.auto_follow = True
        self.last_sources = []
        self.last_web = []
        self.status_msg = "Started new chat."

    def _open_source_target(self, file_path: str, line: int, mode: str) -> None:
        action, message = ui.open_document(file_path, mode, line=line, vault_root=self._vault_root())
        if action == "inline":
            self._open_file_at_line(file_path, line)
        else:
            self.status_msg = message

    def _open_target(self, mode: str) -> None:
        """Open the focused file (or a picked cited source) in the requested mode."""
        fp, line = "", 1
        if self.focused_file is not None and os.path.isfile(self.focused_file.file_path):
            fp = self.focused_file.file_path
        if not fp:
            opts = self._source_candidates()
            if not opts:
                self.status_msg = "No focused file or cited source to open."
                return
            if len(opts) == 1:
                fp, line = opts[0][1]
            else:
                picked = self._pick_from_list("Open Document", opts)
                if not picked:
                    return
                fp, line = picked
        if mode in ("tile", "float"):
            detected = ui.detect_os_hooks().get("windowing", False)
            if not ui.resolve_os_hook(self.ui_prefs.get("windowing", "auto"), detected):
                mode = "inline"  # no window hook: standard $EDITOR in place
        self._open_source_target(fp, line, mode)

    def _open_default_target(self) -> None:
        if self.pane == 0:
            sessions = self.store.list_sessions(self.chat_filter)
            if 0 <= self.chat_idx < len(sessions):
                s = sessions[self.chat_idx]
                self.active_session_id = int(s["id"])
                self._sync_context_from_session(s)
                self._load_last_sources_from_active()
                self.auto_follow = True
                self.pane = 1
                self.status_msg = f"Loaded chat: {s['title']}"
            return
        if self.pane == 2:
            self._open_target(self.open_mode)
            return
        if self.composer_text.strip():
            self._submit_composer()
        else:
            self._focus_composer()

    def _dispatch_action(self, aid: str) -> None:
        if aid == "open_default":
            self._open_default_target()
        elif aid == "open_inline":
            self._open_target("inline")
        elif aid == "open_float":
            self._open_target("float")
        elif aid == "open_obsidian":
            self._open_in_obsidian()
        elif aid == "compose":
            self._compose_and_send()
        elif aid == "copy_last":
            self._copy_last_reply()
        elif aid == "export":
            self._export_active_chat()
        elif aid == "append_reply":
            self._append_last_reply_to_doc()
        elif aid == "switch_course":
            self._switch_course(None)
        elif aid == "switch_model":
            self._pick_model()
        elif aid == "clear_chat":
            sess = self.store.get_session(self.active_session_id)
            title = str((sess or {}).get("title") or "this chat")
            if not ui.confirm_loop(
                self.stdscr, "Clear chat messages?",
                f"Every message in “{title}” will be removed (the chat itself stays).",
                draw_bg=self.draw, danger=True,
            ):
                self.status_msg = "Clear cancelled."
                return
            self.store.clear_messages(self.active_session_id)
            self.last_sources = []
            self.last_web = []
            self.status_msg = "Cleared chat messages."
        elif aid == "pick_file":
            self._pick_focus_file()
        elif aid == "summarize":
            self._summarize_action()
        elif aid == "open_source":
            self._open_source_in_editor()
        elif aid == "toggle_web":
            self.web_enabled = not self.web_enabled
            self.status_msg = f"Web lookup {'enabled' if self.web_enabled else 'disabled'}."
        elif aid == "toggle_think":
            self._toggle_thinking_mode()
        elif aid == "theme_picker":
            self._open_theme_picker()
        elif aid == "settings":
            self._open_settings()
        elif aid == "run_quiz":
            self._run_quiz_inline(completed_only=False)
        elif aid == "run_quiz_completed":
            self._run_quiz_inline(completed_only=True)
        elif aid == "unload":
            self._close_ollama()
            self._backend_cache = (0.0, "")
            self.status_msg = "Unloaded AI model & freed RAM."
        elif aid == "new_chat":
            self._new_chat()
        elif aid == "pin_chat":
            pinned = self.store.toggle_pin(self.active_session_id)
            self.status_msg = "Pinned chat." if pinned else "Unpinned chat."
        elif aid == "rename_chat":
            sess = self.store.get_session(self.active_session_id)
            new_t = self.prompt_input("Rename chat: ", sess["title"] if sess else "")
            if new_t:
                self.store.rename_session(self.active_session_id, new_t)
                self.status_msg = f"Renamed to '{new_t}'."
        elif aid == "delete_chat":
            sessions = self.store.list_sessions(self.chat_filter)
            if sessions:
                target_s = sessions[self.chat_idx] if self.pane == 0 else self.store.get_session(self.active_session_id)
                if target_s:
                    title = str(target_s.get("title") or "this chat")
                    n_msg = int(target_s.get("msg_count") or 0)
                    if not ui.confirm_loop(
                        self.stdscr,
                        "Delete chat?",
                        f"“{title}” ({n_msg} message{'s' if n_msg != 1 else ''}) is removed permanently.",
                        draw_bg=self.draw,
                        danger=True,
                    ):
                        self.status_msg = "Delete cancelled."
                        return
                    self.store.delete_session(int(target_s["id"]))
                    rem = self.store.list_sessions()
                    if rem:
                        self.active_session_id = int(rem[0]["id"])
                        self._sync_context_from_session(rem[0])
                        self._load_last_sources_from_active()
                    else:
                        self._new_chat()
                    self.status_msg = "Deleted chat."
        elif aid == "toggle_left":
            self.show_left = not self.show_left
            if not self.show_left and self.pane == 0:
                self.pane = 1
            self.ui_prefs["show_left"] = self.show_left
            ui.save_ui_prefs({"show_left": self.show_left})
            self.status_msg = "Chat history shown (b)." if self.show_left else "Chat history hidden (b)."
        elif aid == "toggle_right":
            self.show_right = not self.show_right
            if not self.show_right and self.pane == 2:
                self.pane = 1
            self.ui_prefs["show_right"] = self.show_right
            ui.save_ui_prefs({"show_right": self.show_right})
            self.status_msg = "Context shown (v)." if self.show_right else "Context hidden (v)."

    def _load_chat_by_index(self, idx: int) -> None:
        sessions = self.store.list_sessions(self.chat_filter)
        if 0 <= idx < len(sessions):
            s = sessions[idx]
            self.chat_idx = idx
            self.active_session_id = int(s["id"])
            self._sync_context_from_session(s)
            self._load_last_sources_from_active()
            self.auto_follow = True
            self.status_msg = f"Loaded chat: {s['title']}"
