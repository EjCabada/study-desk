"""Course selection, palette actions, and the editor guard."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, List, Optional, Tuple

from study_desk.integrations import documents
from study_desk.integrations.tools import (
    DEFAULT_EDITOR,
)
from study_desk.ui.terminal import suspend_curses

from . import ui

ACTION_GROUPS: Tuple[Tuple[str, Tuple[Tuple[str, str, str], ...]], ...] = (
    (
        "Open",
        (
            ("Enter", "Open (default mode)", "open_default"),
            ("o", "Open Here (terminal)", "open_inline"),
            ("v", "Open Floating Window", "open_float"),
            ("O", "Open in Obsidian", "open_obsidian"),
            ("C", "Open Canvas URL", "open_canvas"),
            ("!", "Force Edit Once", "force_edit"),
            ("p", "Toggle Preview Pane", "toggle_preview"),
            ("b", "Toggle Course List", "toggle_sidebar"),
            ("z", "Zen (Courses + Preview)", "zen"),
            ("T", "Switch UI Theme", "theme_picker"),
            (",", "Settings", "settings"),
            ("H", "Home Screen", "home"),
            ("e", "Expand / Collapse AI Summary", "toggle_summary"),
            ("Y", "Open AI Summary in Obsidian", "open_summary"),
        ),
    ),
    (
        "AI & Study",
        (
            ("a", "Vault AI (Tiled)", "vault_ai"),
            ("U", "Summarize Selected File (cached)", "summarize_file"),
            ("M", "Summarize All Missing", "summarize_missing"),
            ("Q", "Quiz Recent Material", "vault_quiz"),
            ("E", "Exam Quiz (Completed)", "vault_quiz_completed"),
            ("w", "AI + Web Lookup", "vault_ai_web"),
        ),
    ),
    (
        "Notes & Course",
        (
            ("/", "Find Files (Telescope)", "telescope_files"),
            ("f", "Live Grep (Telescope)", "telescope_grep"),
            ("\\", "Filter Current Course", "search"),
            ("u", "Upload / Import File", "upload_import"),
            ("n", "New Note (task-linked in Notes/)", "new_note"),
            ("F", "New Subfolder + Note", "new_folder"),
            ("R", "Rename Selected Note", "rename_note"),
            ("L", "Link Note <-> Task", "link"),
            ("m", "Move Item to Course", "move_item"),
            ("x", "Toggle Task Done", "toggle_done"),
            ("i", "Set Study Intention", "intent"),
            ("s", "Sync Canvas", "sync"),
            ("S", "Import Syllabus", "import_syllabus"),
            ("N", "New Course Folder", "new_course"),
            ("A", "Archive Course", "archive"),
            ("d", "Download / Transcribe", "lecture_dl"),
        ),
    ),
    (
        "Due Soon",
        (
            ("W", "Cycle Window (7d/14d/30d)", "due_window"),
            ("V", "Toggle View (By Type/Timeline)", "due_view"),
            ("P", "Toggle AI Study Planner", "toggle_planner"),
        ),
    ),
)

KEY_ACTIONS = {key: action for _, items in ACTION_GROUPS for key, _, action in items if len(key) == 1}

OPEN_MODES = {
    "open_tiled": "tile",
    "open_float": "float",
    "open_obsidian": "obsidian",
    "open_inline": "inline",
}

class CourseActions:
    def _dispatch_home_row(self) -> None:
        rows = self._home_rows()
        selectable = [i for i, r in enumerate(rows) if r["kind"] in ("action", "course")]
        if not selectable:
            return
        entry = rows[selectable[self.home_idx]]
        if entry["kind"] == "course":
            co = entry["course"]
            for i, existing in enumerate(self.store.courses):
                if existing["name"] == co["name"]:
                    self.course_idx = i + 1
                    break
            self._reset_course_state()
            self.show_home = False
            self.pane = 1
            self.status_msg = f"Opened {co['name']}."
            return
        action = entry["id"]
        if action == "hub":
            self.show_home = False
            self.pane = 0
            self.status_msg = "Ready"
        elif action == "settings":
            self._open_settings()
        elif action == "theme":
            self._open_theme_picker()
        elif action == "vault_ai":
            self._run_vault_ai(web=False)
        elif action == "upload":
            self._run_upload_import()

    def _home_move(self, delta: int) -> None:
        rows = self._home_rows()
        count = sum(1 for r in rows if r["kind"] in ("action", "course"))
        self.home_idx = max(0, min(max(0, count - 1), self.home_idx + delta))

    def _set_due_window(self, days: int) -> None:
        if days not in (7, 14, 30):
            return
        self.course_idx = 0
        self.due_days = days
        self.due_limits = {}
        self.item_idx = 0
        self.item_scroll = 0
        if self.show_planner:
            self._ensure_study_plan(force=False)
        self.status_msg = f"Due Soon window: next {days} days."

    def _cycle_due_window(self) -> None:
        windows = (7, 14, 30)
        nxt = windows[(windows.index(self.due_days) + 1) % len(windows)] if self.due_days in windows else 14
        self._set_due_window(nxt)

    def _set_due_view(self, mode: str) -> None:
        if mode not in ("separated", "timeline"):
            return
        self.course_idx = 0
        self.due_view = mode
        self.due_limits = {}
        self.item_idx = 0
        self.item_scroll = 0
        self.status_msg = "Due Soon view: Timeline." if mode == "timeline" else "Due Soon view: Separated by Type."

    def _toggle_due_view(self) -> None:
        self._set_due_view("timeline" if self.due_view == "separated" else "separated")

    def _toggle_planner(self) -> None:
        self.course_idx = 0
        self.show_planner = not self.show_planner
        if self.show_planner:
            self.show_preview = True
            self.zen = False
            if self.pane == 0:
                self.pane = 1
            self._ensure_study_plan(force=False)
            self.status_msg = "AI Study Planner shown (r:refresh · P:hide)."
        else:
            self.status_msg = "AI Study Planner hidden."

    def _jump_to_file_target(self, fpath: str, course_hint_idx: Optional[int] = None) -> None:
        """Select (and reveal) a file in the Study Desk UI if it belongs to a course."""
        if not fpath:
            return
        abs_t = os.path.abspath(fpath)
        for c_i, co in enumerate(self.store.courses):
            if course_hint_idx is not None and c_i != course_hint_idx:
                continue
            for sec, key in (("exams", "exams"), ("assignments", "assignments"),
                             ("docs", "docs"), ("notes", "notes"),
                             ("transcripts", "transcripts"), ("ai_chats", "ai_chats")):
                for it in co.get(key, []):
                    if it.get("path") and os.path.abspath(it["path"]) == abs_t:
                        target_sec = (
                            "other" if (sec == "assignments" and it.get("category") == "other")
                            else sec
                        )
                        self.course_idx = c_i + 1
                        self._reset_course_state()
                        self.search_query = ""
                        sub = (it.get("subfolder") or "").strip()
                        if sub:
                            parts = sub.split("/")
                            for i in range(1, len(parts) + 1):
                                self.folder_state["/".join(parts[:i])] = True
                        self.expanded[target_sec] = True
                        rows = self._middle_rows()
                        for idx, r in enumerate(rows):
                            if r.get("path") and os.path.abspath(r["path"]) == abs_t:
                                self.item_idx = idx
                                break
                        self.pane = 1
                        return

    def _toggle_preview(self, force_state: Optional[bool] = None) -> None:
        new_val = (not self.show_preview) if force_state is None else bool(force_state)
        self.show_preview = new_val
        self.zen = False
        if not self.show_preview and self.pane == 2:
            self.pane = 1
        elif self.show_preview and self.pane == 0:
            # From the course list the preview only renders beside the item list,
            # so revealing it also steps focus into pane 2.
            self.pane = 1
        self._persist_panes()
        self.status_msg = "Preview pane shown." if self.show_preview else "Preview pane hidden."

    def _is_editable_path(self, filepath: str) -> bool:
        """Only Notes/ and AI/ course files are user-editable (docs stay read-only)."""
        if not filepath:
            return False
        vault = os.path.realpath(self.store.vault_dir)
        real = os.path.realpath(filepath)
        try:
            rel = os.path.relpath(real, vault)
        except ValueError:
            return True
        if rel == ".." or rel.startswith(".." + os.sep):
            return True  # files outside Classes/ are not governed by this rule
        parts = rel.split(os.sep)
        return len(parts) >= 2 and parts[1] in ("Notes", "AI")

    def _readonly_guard(self, filepath: str, force_edit: bool = False) -> bool:
        """True when opening in an editor must be blocked unless overridden."""
        if force_edit:
            return False
        if not self._is_editable_path(filepath):
            return True
        return not os.access(filepath, os.W_OK)

    def _show_readonly(self, filepath: str) -> None:
        if ui.headless_enabled():
            self.status_msg = f"[read-only] {os.path.basename(filepath)} · press ! to edit anyway"
            return
        ok, msg = ui.open_in_obsidian(filepath, vault_root=self._vault_root())
        if ok:
            self.status_msg = f"Read-only · opened in Obsidian. Press ! to edit anyway."
        else:
            self.status_msg = f"Read-only file — press ! to edit anyway. ({msg})"

    def _open_summary(self) -> None:
        item = self._selected_middle_item()
        sp, _body = self._item_summary(item)
        if not sp:
            self.status_msg = "No AI summary linked to this item."
            return
        if ui.headless_enabled():
            self.status_msg = f"[headless] summary: {os.path.basename(sp)}"
            return
        ok, msg = ui.open_in_obsidian(sp, vault_root=self._vault_root())
        self.status_msg = ("Summary · " + msg) if ok else f"Open summary failed: {msg}"

    def _toggle_summary(self) -> None:
        sp, _body = self._item_summary(self._selected_middle_item())
        if not sp:
            self.status_msg = "No AI summary linked to this item."
            return
        self.summary_expanded = not self.summary_expanded
        self.preview_scroll = 0
        self.status_msg = ("AI summary expanded." if self.summary_expanded
                           else "AI summary collapsed.")

    def _open_canvas_url(self) -> None:
        if not self._current_preview_urls:
            self.status_msg = "No Canvas/external URL found in selected item."
            return
        url = self._current_preview_urls[0]
        try:
            subprocess.Popen(
                ["open", url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.status_msg = f"Opened in browser: {url}"
        except Exception as exc:
            self.status_msg = f"Failed to open URL: {exc}"

    def _open_in_editor(self, filepath: str, line_no: int = 1, force_edit: bool = False) -> None:
        if self._readonly_guard(filepath, force_edit):
            self._show_readonly(filepath)
            return
        if ui.headless_enabled():
            self.status_msg = f"[headless] Inline: {os.path.basename(filepath)}:{line_no}"
            return
        cmd = documents.editor_argv(filepath, line_no, DEFAULT_EDITOR)
        with suspend_curses(self.stdscr):
            try:
                documents.run_inline_command(cmd)
            except OSError as exc:
                self.status_msg = f"Editor error: {exc}"
            else:
                self.status_msg = f"Closed editor: {os.path.basename(filepath)}"
        self.store.reload()

    def _link_note_assignment(self) -> None:
        c = self._active_course()
        if not c:
            self.status_msg = "Select a course first."
            return
        item = self._selected_middle_item()
        if not item or item.get("kind") not in ("course_note", "assignment", "exam"):
            self.status_msg = "Select a note or assignment/exam to link."
            return

        if item["kind"] == "course_note":
            if item.get("path", "").lower().endswith(".txt"):
                self.status_msg = "Bidirectional wikilinks apply to Markdown (.md) notes."
                return
            targets = c.get("exams", []) + c.get("assignments", [])
            if not targets:
                self.status_msg = f"No assignments or exams in {c['name']} to link."
                return
            try:
                with open(item["path"], "r", encoding="utf-8", errors="replace") as f:
                    note_raw = f.read()
            except OSError:
                note_raw = ""
            options: List[Tuple[str, Any]] = []
            for t in targets:
                slug = Path(t["path"]).stem
                linked = f"[[Assignments/{slug}]]" in note_raw
                mark = "✓ " if linked else "  "
                kind_lbl = "Exam" if t["kind"] == "exam" else "Assign"
                options.append((f"{mark}[{kind_lbl}] {t['title']}", t))
            picked = self._pick_from_list(f"Link '{item['title']}' -> Assignment", options)
            if not picked:
                self.status_msg = "Link cancelled."
                return
            self.store.link_note_and_assignment(item["path"], picked["path"])
            self.store.reload()
            self.status_msg = f"Linked {item['title']} <-> {picked['title']}"
            return

        # Selected is assignment/exam -> pick or create a note
        notes = [n for n in c.get("notes", []) if n.get("path", "").lower().endswith(".md")]
        try:
            with open(item["path"], "r", encoding="utf-8", errors="replace") as f:
                assign_raw = f.read()
        except OSError:
            assign_raw = ""
        options = []
        for n in notes:
            stem = Path(n["path"]).stem
            linked = f"[[Notes/{stem}]]" in assign_raw
            mark = "✓ " if linked else "  "
            options.append((f"{mark}{n['title']}", n))
        options.append(("  [+ Create & Link New Dated Note...]", "__NEW_NOTE__"))
        picked = self._pick_from_list(f"Link '{item['title']}' -> Note", options)
        if not picked:
            self.status_msg = "Link cancelled."
            return
        if picked == "__NEW_NOTE__":
            n_title = self.prompt_input(f"New Note in {c['name']}/Notes/: ")
            if not n_title:
                self.status_msg = "Cancelled."
                return
            n_path = self.store.create_dated_note(c["name"], n_title)
            if not n_path:
                self.status_msg = "Failed to create note."
                return
            self.store.link_note_and_assignment(n_path, item["path"])
            self.store.reload()
            self.status_msg = f"Created & linked {os.path.basename(n_path)} <-> {item['title']}"
            return
        self.store.link_note_and_assignment(picked["path"], item["path"])
        self.store.reload()
        self.status_msg = f"Linked {picked['title']} <-> {item['title']}"

    def _move_item_to_course(self) -> None:
        c = self._active_course()
        if not c:
            self.status_msg = "Select a course first."
            return
        item = self._selected_middle_item()
        if not item or item.get("kind") not in ("assignment", "exam", "course_note"):
            # If triggered from [Move Item to Course (m)] row in General, let user pick item first
            candidates = c.get("exams", []) + c.get("assignments", []) + c.get("notes", [])
            if not candidates:
                self.status_msg = "Select an assignment, exam, or note to move."
                return
            picked_item = self._pick_from_list(
                f"Select Item in {c['name']} to Move",
                [(f"[{x['kind']}] {x['title']}", x) for x in candidates],
            )
            if not picked_item:
                self.status_msg = "Move cancelled."
                return
            item = picked_item

        other_courses = [co["name"] for co in self.store.courses if co["name"] != c["name"]]
        options: List[Tuple[str, Any]] = [(name, name) for name in other_courses]
        options.append(("[+ New Course...]", "__NEW_COURSE__"))
        target = self._pick_from_list(f"Move '{item['title']}' -> Course", options)
        if not target:
            self.status_msg = "Move cancelled."
            return
        if target == "__NEW_COURSE__":
            target = self.prompt_input("Target Course Code (e.g. REL321): ")
            if not target:
                self.status_msg = "Move cancelled."
                return
        dst = self.store.move_item_to_course(item, target)
        if not dst:
            self.status_msg = "Unable to move item (same course or invalid target)."
            return
        self.store.reload()
        self.status_msg = f"Moved '{item['title']}' -> {os.path.basename(os.path.dirname(os.path.dirname(dst)))}"

    def _create_new_course(self) -> None:
        name = self.prompt_input("New Course Code (e.g. CSE310): ")
        if not name:
            self.status_msg = "Cancelled."
            return
        created = self.store.create_course(name)
        self.store.reload()
        for idx, c in enumerate(self.store.courses):
            if c["name"] == created:
                self.course_idx = idx + 1
                self._reset_course_state()
                break
        self.status_msg = f"Created course {created}"

    def _create_dated_note(self) -> None:
        """New note in `<Course>/Notes/`.

        From an assignment/exam the note is prefilled with the task title, linked
        both ways (`## Linked Notes` / `## Linked Assignments`), selected, and
        opened — so "start a note about this task" is `n`, Enter.
        """
        item = self._selected_middle_item()
        c = self._course_for_item(item)
        if not c:
            self._create_new_course()
            return
        link_to = item if item and item.get("kind") in ("assignment", "exam") and item.get("path") else None
        prefill = ""
        if link_to:
            prefill = link_to.get("title") or ""
        elif item and item.get("kind") == "folder":
            prefill = f"{item.get('subfolder') or ''}/"
        elif item and item.get("subfolder"):
            prefill = f"{item['subfolder']}/"
        if link_to:
            label = f"Note for {link_to['title']} -> {c['name']}/Notes/: "
        else:
            label = f"New note in {c['name']}/Notes/ (Subfolder/Title): "
        name = self.prompt_input(label, initial=prefill)
        if not name:
            self.status_msg = "Cancelled."
            return
        fpath = self.store.create_dated_note(c["name"], name)
        if not fpath:
            self.status_msg = "Could not create note."
            return
        if link_to:
            self.store.link_note_and_assignment(fpath, link_to["path"])
        self.store.reload()
        if link_to:
            self.expanded["notes"] = True
            self._select_path(fpath)
            self.status_msg = f"Created {os.path.basename(fpath)} · linked to {link_to['title']}"
        else:
            self.status_msg = f"Created {os.path.basename(fpath)}"
        self._open_path(fpath, 1, self.open_mode)

    def _select_path(self, path: str) -> bool:
        """Move the item cursor onto `path` (best effort; needs a visible row)."""
        if not path:
            return False
        self.expanded["notes"] = True
        for i, row in enumerate(self._middle_rows()):
            if row.get("path") == path:
                self.pane = 1
                self.item_idx = i
                self.preview_scroll = 0
                return True
        return False

    def _create_subfolder_note(self) -> None:
        c = self._course_for_item(self._selected_middle_item())
        if not c:
            self._create_new_course()
            return
        item = self._selected_middle_item()
        prefill = ""
        if item and item.get("kind") == "folder":
            prefill = (item.get("subfolder") or "") + "/"
        folder = self.prompt_input(
            f"New subfolder under {c['name']}/Notes/ (or A/B): ", initial=prefill
        )
        if not folder:
            self.status_msg = "Cancelled."
            return
        title = self.prompt_input(f"First note in {folder.strip('/')}/: ")
        if not title:
            self.status_msg = "Cancelled."
            return
        fpath = self.store.create_dated_note(c["name"], f"{folder.strip('/')}/{title}")
        self.store.reload()
        if fpath:
            sub = os.path.relpath(os.path.dirname(fpath), os.path.join(c["path"], "Notes"))
            if sub and sub != ".":
                self.folder_state[sub.replace(os.sep, "/")] = True
            self.status_msg = f"Created {os.path.basename(fpath)}"
            self._open_path(fpath, 1, self.open_mode)

    def _rename_selected_note(self) -> None:
        item = self._selected_middle_item()
        if not item or not item.get("path") or item.get("kind") not in ("course_note", "ai_chat"):
            self.status_msg = "Select a note or AI chat first (R to rename)."
            return
        old = item["path"]
        initial = item.get("display_name") or item.get("title") or ""
        marker = f"{os.sep}Notes{os.sep}"
        if marker in old:
            notes_root = old.split(marker, 1)[0] + marker[:-1]
            rel = os.path.relpath(old, notes_root)
            initial = os.path.splitext(rel.replace(os.sep, "/"))[0]
        new_title = self.prompt_input("Rename to (Subfolder/Title): ", initial=initial)
        if not new_title:
            self.status_msg = "Cancelled."
            return
        new_path, err = self.store.rename_note(old, new_title)
        if not new_path:
            self.status_msg = err or "Rename failed."
            return
        self.store.reload()
        self.status_msg = f"Renamed to {os.path.basename(new_path)}"

    def _dispatch_palette_action(self, action_id: str) -> None:
        if action_id == "new_note":
            self._create_dated_note()
        elif action_id == "new_folder":
            self._create_subfolder_note()
        elif action_id == "rename_note":
            self._rename_selected_note()
        elif action_id == "open_default":
            self._activate_selection()
        elif action_id in OPEN_MODES or action_id == "force_edit":
            item = self._selected_middle_item()
            if item and item.get("path"):
                self._open_path(
                    item["path"], mode=OPEN_MODES.get(action_id), force_edit=action_id == "force_edit",
                )
            else:
                self.status_msg = "Select a note, assignment, or doc first."
        elif action_id == "link":
            self._link_note_assignment()
        elif action_id == "import_syllabus":
            self._import_syllabus_prompt()
        elif action_id == "lecture_dl":
            self._run_lecturedl()
        elif action_id == "upload_import":
            self._run_upload_import()
        elif action_id == "settings":
            self._open_settings()
        elif action_id == "home":
            self.show_home = True
            self.pane = 0
            self.status_msg = "Home"
        elif action_id == "toggle_summary":
            self._toggle_summary()
        elif action_id == "open_summary":
            self._open_summary()
        elif action_id == "vault_ai":
            self._run_vault_ai(web=False)
        elif action_id == "vault_ai_web":
            self._run_vault_ai(web=True)
        elif action_id == "summarize_file":
            self._summarize_selected_file()
        elif action_id == "summarize_missing":
            self._summarize_missing_transcripts()
        elif action_id == "vault_ask":
            self._run_vault_ask(quiz=False)
        elif action_id == "vault_quiz":
            self._run_vault_ask(quiz=True, completed_only=False)
        elif action_id == "vault_quiz_completed":
            self._run_vault_ask(quiz=True, completed_only=True)
        elif action_id == "sync":
            self._run_canvas_sync()
        elif action_id == "archive":
            self._archive_course_prompt()
        elif action_id == "move_item":
            self._move_item_to_course()
        elif action_id == "search":
            self.searching = True
            self.pane = 1
            self.item_idx = 0
            self.item_scroll = 0
        elif action_id in ("global_switch", "telescope_files"):
            self._open_telescope("files")
        elif action_id == "telescope_grep":
            self._open_telescope("grep")
        elif action_id == "toggle_preview":
            self._toggle_preview()
        elif action_id == "toggle_sidebar":
            self._toggle_sidebar()
        elif action_id == "zen":
            self._toggle_zen()
        elif action_id == "theme_picker":
            self._open_theme_picker()
        elif action_id == "open_canvas":
            self._open_canvas_url()
        elif action_id == "new_course":
            self._create_new_course()
        elif action_id == "intent":
            self._set_study_intention()
        elif action_id == "toggle_done":
            self._toggle_done()
        elif action_id == "due_window":
            self._cycle_due_window()
        elif action_id == "due_view":
            self._toggle_due_view()
        elif action_id == "toggle_planner":
            self._toggle_planner()

    def _activate_selection(self) -> None:
        if self.show_home:
            self._dispatch_home_row()
        elif self.pane == 0:
            rows = self._left_rows()
            if 0 <= self.course_idx < len(rows):
                if rows[self.course_idx]["kind"] == "action_new_course":
                    self._create_new_course()
                else:
                    self.pane = 1
        else:
            self._activate_middle_item()

    def _activate_middle_item(self) -> None:
        item = self._selected_middle_item()
        if not item:
            return
        kind = item.get("kind")
        if kind == "folder":
            sub = item.get("subfolder") or ""
            self.folder_state[sub] = not bool(item.get("open", True))
            return
        if kind in ("section_toggle", "toggle_section"):
            sec = item["section"]
            if self._is_due_soon_active():
                self.due_expanded[sec] = not bool(item.get("open", self.due_expanded.get(sec, True)))
            else:
                self.expanded[sec] = not bool(item.get("open", self.expanded.get(sec, True)))
            self.item_scroll = max(0, min(self.item_scroll, len(self._middle_rows()) - 1))
            return
        if kind == "load_more":
            sec = item["section"]
            cur_shown = int(item.get("shown") or 0)
            step = max(1, int(item.get("next_step") or self.class_page_size))
            next_limit = step if cur_shown < step else cur_shown + step
            if self._is_due_soon_active():
                self.due_limits[sec] = next_limit
            else:
                self.section_limits[sec] = next_limit
            return
        if kind == "action_import_syllabus":
            self._import_syllabus_prompt()
            return
        if kind == "action_move_item":
            self._move_item_to_course()
            return
        if item.get("path"):
            self._open_path(item["path"], 1, self.open_mode)

    def _open_path(
        self,
        filepath: str,
        line_no: int = 1,
        mode: Optional[str] = None,
        force_edit: bool = False,
    ) -> None:
        """Open a document through the shared, non-blocking opener.

        Non-Note/non-AI course files are read-only by default and are opened in
        Obsidian; `!` explicitly overrides the lock for one open.
        """
        if not os.path.isfile(filepath):
            self.status_msg = f"File not found: {os.path.basename(filepath)}"
            return
        chosen = mode or self.open_mode
        if force_edit and chosen == "obsidian":
            chosen = "inline"
        if chosen in ("tile", "float") and not getattr(self, "windowing_enabled", True):
            # No Ghostty/AeroSpace hook: typed notes fall back to $EDITOR, and
            # read-only docs open in the Obsidian app.
            chosen = "inline" if force_edit or self._is_editable_path(filepath) else "obsidian"
        if chosen != "obsidian" and self._readonly_guard(filepath, force_edit):
            self._show_readonly(filepath)
            return
        action, msg = ui.open_document(
            filepath, chosen, line=line_no, vault_root=self._vault_root()
        )
        if action == "inline":
            self._open_in_editor(filepath, line_no, force_edit=force_edit)
            return
        self.status_msg = msg
