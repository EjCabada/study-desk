"""Study Desk application state and curses event loop."""

from __future__ import annotations

import curses
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from study_desk.config.env import load_env_config
from study_desk.config.paths import DEFAULT_CONFIG_PATH as CONFIG_ENV_PATH
from study_desk.integrations.tools import (
    find_exec as _find_exec,
)
from study_desk.ui.terminal import set_focus_reporting
from study_desk.vault import layout

from . import ui
from .actions import ACTION_GROUPS, KEY_ACTIONS, CourseActions
from .commands import VAULT_ASK_CANDIDATES, CourseCommands
from .home import HomeView
from .imports import CourseImports
from .planner import StudyPlanner, build_heuristic_plan
from .rows import build_due_soon_rows, build_middle_rows, build_sidebar_rows
from .search import collect_files, grep_files, telescope_scopes
from .store import CourseStore
from .telescope import open_telescope
from .views import HubView


class CourseTUI(CourseActions, CourseCommands, CourseImports, HomeView, HubView):
    def __init__(self, stdscr: Any, vault_dir: str, db_path: str) -> None:
        self.stdscr = stdscr
        self.store = CourseStore(vault_dir=vault_dir, db_path=db_path)
        self.store.reload()

        self.config_env = self._load_config_env()
        self.ui_prefs = ui.load_ui_prefs(config_env=self.config_env)
        self._apply_os_hooks()
        # Cold start is a navigator, never a reader: focus the course list, land on
        # ★ Due Soon, keep the preview closed. `p`/`z`/`2`/`3` open it on demand,
        # and `b` hides the list for the current session only (never for boot).
        self.show_preview = False
        self.show_sidebar = True
        self.zen = False
        self.theme_name = ui.normalize_theme(self.ui_prefs.get("theme"))
        self.open_mode = str(self.ui_prefs.get("open_mode") or ui.DEFAULT_OPEN_MODE)
        if self.open_mode not in ui.OPEN_MODES:
            self.open_mode = ui.DEFAULT_OPEN_MODE

        self.pane = 0  # 0=Sidebar (courses), 1=Items, 2=Preview
        self.course_idx = 0  # 0=★ Due Soon, 1..N=Courses
        self.item_idx = 0
        self.preview_scroll = 0
        self.course_scroll = 0
        self.item_scroll = 0
        self.vim = ui.VimNav(half=5)

        self.expanded: Dict[str, bool] = {
            "docs": True, "assignments": True, "exams": True, "other": True,
            "notes": True, "transcripts": True, "ai_chats": True,
        }
        self.folder_state: Dict[str, bool] = {}
        self.section_limits: Dict[str, int] = {}
        self.class_preview_limit = int(self.ui_prefs.get("class_preview_limit") or ui.DEFAULT_CLASS_PREVIEW_LIMIT)
        self.class_page_size = int(self.ui_prefs.get("class_page_size") or ui.DEFAULT_CLASS_PAGE_SIZE)
        self.due_preview_limit = int(self.ui_prefs.get("due_preview_limit") or ui.DEFAULT_DUE_PREVIEW_LIMIT)
        self.due_days: int = 14
        self.due_view: str = "separated"
        self.due_expanded: Dict[str, bool] = {
            "due_overdue": True, "due_assignments": True,
            "due_exams": True, "due_other": True,
        }
        self.due_limits: Dict[str, int] = {}
        self.show_planner: bool = False
        self._planner = StudyPlanner()
        self._planner_scroll = 0
        self.search_query = ""
        self.searching = False
        self._reset_course_state()

        self.status_msg = "Ready"
        self.hits = ui.HitRegistry()
        self._current_preview_urls: List[str] = []
        self._pane_bounds: Dict[int, Tuple[int, int, int, int]] = {}
        self._backend_cache: Tuple[float, str] = (0.0, "")
        self.summary_expanded = False
        self._summary_cache: Dict[Tuple[str, float], Tuple[str, str]] = {}
        self._preview_item_key: Any = None
        # `main()` enables the cold-start Home screen; direct CourseTUI users
        # (tests, embedders) start on the navigator unless they opt in.
        self.show_home = False
        self.home_idx = 0
        self._init_curses()
        self._maybe_prewarm()

    @staticmethod
    def _load_config_env() -> Dict[str, str]:
        return load_env_config(
            CONFIG_ENV_PATH, allow_export=False, strip_edge_quotes=True, ignore_read_errors=True,
        )

    def _apply_os_hooks(self) -> None:
        """Resolve auto/on/off OS hooks once (Settings updates them live)."""
        detected = ui.detect_os_hooks()
        self.sketchybar_enabled = ui.resolve_os_hook(
            self.ui_prefs.get("sketchybar", "auto"), detected.get("sketchybar"))
        self.reminders_enabled = ui.resolve_os_hook(
            self.ui_prefs.get("reminders", "auto"), detected.get("reminders"))
        self.windowing_enabled = ui.resolve_os_hook(
            self.ui_prefs.get("windowing", "auto"), detected.get("windowing"))
        self.store.sketchybar_enabled = self.sketchybar_enabled

    def _init_curses(self) -> None:
        self.theme_name = ui.init_curses(self.stdscr, self.theme_name)

    def _reset_course_state(self) -> None:
        self.item_idx = 0
        self.item_scroll = 0
        self.preview_scroll = 0
        self.expanded = {
            "docs": True, "assignments": True, "exams": True, "other": True,
            "notes": True, "transcripts": True, "ai_chats": True,
        }
        self.folder_state = {}
        self.section_limits = {}
        self.due_limits = {}
        # Land on the first real file, not on a section header; users can still
        # arrow up onto the header to collapse the section.
        try:
            for i, row in enumerate(self._middle_rows()):
                if row.get("kind") not in (
                    "section_toggle", "header", "spacer", "section_empty",
                    "action_import_syllabus", "action_move_item", "folder",
                    "load_more",
                ):
                    self.item_idx = i
                    break
        except Exception:
            self.item_idx = 0

    # ------------------------------------------------------------- pane layout

    def _persist_panes(self) -> None:
        panes = {"show_sidebar": self.show_sidebar, "show_preview": self.show_preview}
        self.ui_prefs.update(panes)
        ui.save_ui_prefs(panes)

    def _focus_pane(self, target: int) -> None:
        self.zen = False
        if target == 0:
            if not self.show_sidebar:
                self.show_sidebar = True
                self._persist_panes()
            self.pane = 0
        elif target == 2:
            if not self.show_preview:
                self._toggle_preview(True)
            self.pane = 2
        else:
            self.pane = 1

    def _cycle_pane(self, delta: int) -> None:
        """h/l and Tab: right drills into detail (revealing the preview), left returns."""
        if self.zen:
            self.pane = 0 if self.pane != 0 else 2
            return
        if delta > 0:
            if self.pane == 0:
                self.pane = 1
            elif self.pane == 1:
                self._focus_pane(2)
            else:
                self.pane = 0 if self.show_sidebar else 1
        else:
            if self.pane == 2:
                self.pane = 1
            elif self.pane == 1:
                self.pane = 0 if self.show_sidebar else 1
            else:
                self.pane = 2 if self.show_preview else 0

    def _toggle_sidebar(self) -> None:
        self.show_sidebar = not self.show_sidebar
        self.zen = False
        if not self.show_sidebar and self.pane == 0:
            self.pane = 1
        self._persist_panes()
        self.status_msg = "Course list hidden (b to show)." if not self.show_sidebar else "Course list shown."

    def _toggle_zen(self) -> None:
        """Zen = class list + preview, no file list (the small-screen reading pair)."""
        self.zen = not self.zen
        if self.zen:
            self.show_sidebar = True
            self.show_preview = True
            self.pane = 2
            self.status_msg = "Zen: courses + preview (z to exit)."
        else:
            self.pane = 1
            self.status_msg = "Zen off."
        self._persist_panes()

    def _left_rows(self) -> List[Dict[str, Any]]:
        return build_sidebar_rows(self.store.courses, self.due_days)

    def _is_due_soon_active(self) -> bool:
        return self.course_idx == 0

    def _active_course(self) -> Optional[Dict[str, Any]]:
        courses = self.store.courses
        if 1 <= self.course_idx <= len(courses):
            return courses[self.course_idx - 1]
        if self.course_idx in (0, len(courses) + 1):
            return None
        return courses[0] if courses else None

    def _course_for_item(self, item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        c = self._active_course()
        if c is not None:
            return c
        if item and item.get("course"):
            cname = item["course"]
            for co in self.store.courses:
                if co["name"] == cname:
                    return co
        return None

    def _middle_rows(self) -> List[Dict[str, Any]]:
        if self._is_due_soon_active():
            return build_due_soon_rows(
                self.store.courses,
                self.search_query,
                days_ahead=self.due_days,
                view_mode=self.due_view,
                expanded=self.due_expanded,
                section_limits=self.due_limits,
                preview_limit=self.due_preview_limit,
                page_size=self.class_page_size,
            )
        return build_middle_rows(
            self._active_course(),
            self.expanded,
            self.search_query,
            self.folder_state,
            section_limits=self.section_limits,
            preview_limit=self.class_preview_limit,
            page_size=self.class_page_size,
        )

    @staticmethod
    def _is_selectable(entry: Dict[str, Any]) -> bool:
        return entry.get("kind") not in ("header", "section_empty", "spacer", "empty_hint")

    def _selected_middle_item(self) -> Optional[Dict[str, Any]]:
        rows = self._middle_rows()
        if not rows:
            return None
        if self.item_idx < 0:
            self.item_idx = 0
        if self.item_idx >= len(rows):
            self.item_idx = len(rows) - 1
        if not self._is_selectable(rows[self.item_idx]):
            for i in range(self.item_idx + 1, len(rows)):
                if self._is_selectable(rows[i]):
                    self.item_idx = i
                    return rows[i]
            for i in range(self.item_idx - 1, -1, -1):
                if self._is_selectable(rows[i]):
                    self.item_idx = i
                    return rows[i]
            return None
        return rows[self.item_idx]

    def _move_middle_to_edge(self, last: bool) -> None:
        rows = self._middle_rows()
        selectable = [i for i, r in enumerate(rows) if self._is_selectable(r)]
        if selectable:
            self.item_idx = selectable[-1] if last else selectable[0]
            self.preview_scroll = 0

    def _move_middle(self, delta: int) -> None:
        rows = self._middle_rows()
        if not rows:
            return
        selectable = [i for i, r in enumerate(rows) if self._is_selectable(r)]
        if not selectable:
            return
        if self.item_idx not in selectable:
            self.item_idx = selectable[0]
            self.preview_scroll = 0
            return
        pos = selectable.index(self.item_idx)
        new_pos = max(0, min(len(selectable) - 1, pos + delta))
        if selectable[new_pos] != self.item_idx:
            self.item_idx = selectable[new_pos]
            self.preview_scroll = 0

    def _read_key(self) -> Any:
        """Read one key/mouse event through the shared escape-safe reader."""
        return ui.read_key(self.stdscr)

    def prompt_input(self, label: str, initial: str = "") -> Optional[str]:
        return ui.prompt_input(self.stdscr, label, initial=initial)

    # ------------------------------------------------- Due Soon & AI Planner

    _build_heuristic_plan = staticmethod(build_heuristic_plan)

    def _ensure_study_plan(self, force: bool = False) -> None:
        executable = None
        if self.show_planner and not (ui.headless_enabled() or ui.no_probe_enabled()):
            executable = _find_exec(VAULT_ASK_CANDIDATES)
        if self._planner.ensure(self.store, self.due_days, executable, force=force):
            self._planner_scroll = 0

    def _open_which_key(self) -> None:
        c = self._active_course()
        scope = c["name"] if c else "Vault"
        ui.which_key_loop(
            self.stdscr,
            ACTION_GROUPS,
            f"Which-Key · {scope}",
            draw_bg=self.draw,
            dispatch=self._dispatch_palette_action,
            footer="Key:Run now   ↑/↓:Move   Enter:Run selected   Esc/Space:Close",
        )

    def _pick_from_list(
        self,
        title: str,
        options: List[Tuple[str, Any]],
        hotkeys: Optional[Dict[str, Any]] = None,
    ) -> Any:
        return ui.picker_loop(self.stdscr, title, options, hotkeys=hotkeys, draw_bg=self.draw)

    def _open_theme_picker(self) -> None:
        self.theme_name, self.status_msg = ui.pick_theme(
            self.stdscr, self.theme_name, self.draw, self.ui_prefs,
        )

    def _apply_settings(self, state: Dict[str, Any]) -> None:
        self.ui_prefs.update(state)
        self.theme_name = ui.init_theme(str(state.get("theme") or self.theme_name))
        mode = str(state.get("open_mode") or self.open_mode)
        self.open_mode = mode if mode in ui.OPEN_MODES else self.open_mode
        new_vault = os.path.expanduser(str(state.get("vault_dir") or self.store.vault_dir))
        new_db = os.path.expanduser(str(state.get("todos_db") or self.store.db_path))
        if new_vault != self.store.vault_dir or new_db != self.store.db_path:
            self.store = CourseStore(vault_dir=new_vault, db_path=new_db)
            self.store.reload()
            self.course_idx = 0
            self._reset_course_state()
        self.class_preview_limit = int(self.ui_prefs.get("class_preview_limit") or ui.DEFAULT_CLASS_PREVIEW_LIMIT)
        self.class_page_size = int(self.ui_prefs.get("class_page_size") or ui.DEFAULT_CLASS_PAGE_SIZE)
        self.due_preview_limit = int(self.ui_prefs.get("due_preview_limit") or ui.DEFAULT_DUE_PREVIEW_LIMIT)
        self._apply_os_hooks()
        ui.save_settings(state, CONFIG_ENV_PATH)
        self.status_msg = "Settings saved."

    def _open_settings(self) -> None:
        ui.settings_loop(
            self.stdscr,
            self.ui_prefs,
            draw_bg=self.draw,
            on_save=self._apply_settings,
            title=f"Settings · {os.path.basename(self.store.vault_dir)}",
        )

    # ------------------------------------------------------------------ Telescope
    def _vault_root(self) -> str:
        vault = self.store.vault_dir.rstrip(os.sep)
        return layout.vault_root_for(vault)

    def _open_telescope(self, mode: str = "files") -> None:
        scopes, scope_idx = self._telescope_scopes()
        open_telescope(
            self.stdscr, mode=mode, scopes=scopes, scope_idx=scope_idx,
            collect_files=self._collect_telescope_files, grep_files=self._run_telescope_grep,
            draw_backdrop=self.draw, open_result=self._open_telescope_result,
        )

    def _open_telescope_result(self, picked: Dict[str, Any], mode: Optional[str]) -> None:
        self._jump_to_file_target(picked["path"], picked.get("course_idx"))
        self._open_path(picked["path"], int(picked.get("line_no") or 1), mode)

    def _telescope_scopes(self) -> Tuple[List[str], int]:
        return telescope_scopes(self.pane, self._active_course() is not None, self._selected_middle_item())

    def _collect_telescope_files(self, scope: str) -> List[Dict[str, Any]]:
        return collect_files(
            scope, self.store.courses, self._vault_root(), self._active_course(),
            self.course_idx, self._selected_middle_item(),
        )

    def _run_telescope_grep(self, query: str, scope: str, limit: int = 120) -> List[Dict[str, Any]]:
        target, single = self._telescope_scope_root(scope)
        return grep_files(query, target, single, limit)

    def _telescope_scope_root(self, scope: str) -> Tuple[str, bool]:
        c = self._active_course()
        sel_item = self._selected_middle_item()
        if scope == "file" and sel_item and sel_item.get("path") and os.path.isfile(sel_item["path"]):
            return sel_item["path"], True
        if scope == "course" and c is not None and os.path.isdir(c["path"]):
            return c["path"], False
        root = self._vault_root()
        return (root if os.path.isdir(root) else self.store.vault_dir), False

    def _hovered_pane(self, my: int, mx: int) -> int:
        return ui.hovered_pane(self._pane_bounds, my, mx, self.pane)

    def _handle_mouse(self, mx: int, my: int, bstate: int) -> None:
        if ui.is_wheel_up(bstate) or ui.is_wheel_down(bstate):
            delta = -1 if ui.is_wheel_up(bstate) else 1
            target_pane = self._hovered_pane(my, mx)
            if target_pane == 0:
                l_rows = self._left_rows()
                new_idx = max(0, min(len(l_rows) - 1, self.course_idx + delta))
                if new_idx != self.course_idx:
                    self.course_idx = new_idx
                    self._reset_course_state()
            elif target_pane == 1:
                self._move_middle(delta)
            elif target_pane == 2 and self.show_preview:
                if self._is_due_soon_active() and self.show_planner:
                    self._planner_scroll = max(0, self._planner_scroll + delta * 3)
                else:
                    self.preview_scroll = max(0, self.preview_scroll + delta * 3)
            return

        if not ui.is_left_click(bstate):
            return
        hit = self.hits.hit(my, mx)
        if not hit:
            return
        action, payload = hit
        if action == "focus_pane":
            p = int(payload)
            if p == 2:
                self.show_preview = True
            self.pane = p
        elif action == "toggle_preview":
            self._toggle_preview()
        elif action == "due_window":
            self._set_due_window(int(payload))
        elif action == "due_view":
            self._set_due_view(str(payload))
        elif action == "toggle_planner":
            self._toggle_planner()
        elif action == "open_canvas":
            self._open_canvas_url()
        elif action == "open_summary":
            self._open_summary()
        elif action == "home_row":
            rows = self._home_rows()
            selectable = [i for i, r in enumerate(rows) if r["kind"] in ("action", "course")]
            try:
                idx = int(payload)
            except (TypeError, ValueError):
                return
            if idx in selectable:
                self.home_idx = selectable.index(idx)
                self._dispatch_home_row()
        elif action == "select_sidebar":
            idx = int(payload)
            l_rows = self._left_rows()
            if 0 <= idx < len(l_rows):
                self.pane = 0
                if idx != self.course_idx:
                    self.course_idx = idx
                    self._reset_course_state()
                entry = l_rows[idx]
                if entry["kind"] == "action_new_course":
                    self._create_new_course()
                elif ui.is_double_click(bstate):
                    self.pane = 1
        elif action == "select_middle":
            idx = int(payload)
            m_rows = self._middle_rows()
            if 0 <= idx < len(m_rows):
                self.pane = 1
                self.item_idx = idx
                self.preview_scroll = 0
                kind = m_rows[idx].get("kind")
                if kind in ("action_import_syllabus", "action_move_item", "load_more") or ui.is_double_click(bstate):
                    self._activate_middle_item()

    def run(self) -> None:
        self.stdscr.timeout(-1)
        set_focus_reporting(True)

        consecutive_err = 0
        try:
            while True:
                h, w = self.stdscr.getmaxyx()
                self.draw()
                t0 = time.monotonic()
                try:
                    ch = self._read_key()
                    consecutive_err = 0
                except curses.error:
                    if (time.monotonic() - t0) < 0.05:
                        consecutive_err += 1
                        if consecutive_err >= 5:
                            return
                    continue

                if ch in ("__FOCUS_OUT__", "__ESC_SEQ__", curses.KEY_RESIZE):
                    continue
                if ch == "__FOCUS_IN__":
                    if self.store.has_external_changes():
                        self.store.reload()
                    continue
                if isinstance(ch, tuple) and ch[0] == "MOUSE":
                    mx, my, bstate = ch[1]
                    self._handle_mouse(mx, my, bstate)
                    continue
                if self.show_home:
                    if ch in ("q",):
                        return
                    if ch in ("?", " "):
                        self._open_which_key()
                        continue
                    if ch in ("s", ","):
                        self._open_settings()
                        continue
                    if ch == "t":
                        self._open_theme_picker()
                        continue
                    if ch == "a":
                        self._run_vault_ai(web=False)
                        continue
                    if ch == "u":
                        self._run_upload_import()
                        continue
                    if ch == "r":
                        self.store.reload()
                        self.status_msg = "Reloaded courses."
                        continue
                    nav_home = self.vim.feed_vim(ch)
                    if nav_home in ("up", "down", "top", "bottom"):
                        if nav_home == "top":
                            self.home_idx = 0
                        elif nav_home == "bottom":
                            self.home_idx = 999
                            self._home_move(0)
                        else:
                            self._home_move(-1 if nav_home == "up" else 1)
                        continue
                    if ch in ("\n", "\r", curses.KEY_ENTER):
                        self._activate_selection()
                        continue
                    if ch == "H":
                        self.show_home = False
                        self.pane = 0
                        continue
                    continue
                if ch == "\x1b":
                    if self.searching:
                        self.searching = False
                        self.search_query = ""
                        self.item_idx = 0
                        self.item_scroll = 0
                        self.status_msg = "Filter cleared."
                        continue
                    if self.search_query:
                        self.search_query = ""
                        self.item_idx = 0
                        self.item_scroll = 0
                        self.status_msg = "Filter cleared."
                        continue
                    continue

                if self.searching:
                    if ch in ("\n", "\r", curses.KEY_ENTER):
                        self.searching = False
                        self.pane = 1
                        self.status_msg = f"Filter: {self.search_query} (Esc to clear)" if self.search_query else "Ready"
                    elif ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                        self.search_query = self.search_query[:-1]
                        self.item_idx = 0
                        self.item_scroll = 0
                    elif isinstance(ch, str) and ch.isprintable():
                        self.search_query += ch
                        self.item_idx = 0
                        self.item_scroll = 0
                    continue

                if ch == "q":
                    return
                if ch in ("?", " "):
                    self._open_which_key()
                    continue
                if ch == "r" and self._is_due_soon_active() and self.show_planner:
                    self._ensure_study_plan(force=True)
                    self.status_msg = "Refreshing AI Study Plan…"
                    continue

                # Direct pane focus (1/2/3) plus pane visibility toggles
                if ch in ("1", "2", "3"):
                    self._focus_pane(int(ch) - 1)
                    continue
                # Pane switching: Tab / arrows (right reveals the preview)
                if ch in ("\t", curses.KEY_RIGHT):
                    self._cycle_pane(1)
                    continue
                if ch in ("SHIFT_TAB", curses.KEY_LEFT):
                    self._cycle_pane(-1)
                    continue

                # Arrow/vim navigation: ↑/↓, j/k, g/G, h/l, Home/End, Ctrl-D/U/F/B
                nav = self.vim.feed_vim(ch)
                if nav in ("left", "right"):
                    self._cycle_pane(1 if nav == "right" else -1)
                    continue
                if nav:
                    if self.pane == 0:
                        l_rows = self._left_rows()
                        if nav == "top":
                            self.course_idx = 0
                            self._reset_course_state()
                        elif nav == "bottom":
                            self.course_idx = max(0, len(l_rows) - 1)
                        else:
                            delta = ui.nav_delta(nav, half=5, page=max(5, h - 4))
                            new_idx = max(0, min(len(l_rows) - 1, self.course_idx + delta))
                            if new_idx != self.course_idx:
                                self.course_idx = new_idx
                                self._reset_course_state()
                    elif self.pane == 1:
                        if nav == "top":
                            self._move_middle_to_edge(last=False)
                        elif nav == "bottom":
                            self._move_middle_to_edge(last=True)
                        else:
                            self._move_middle(ui.nav_delta(nav, half=5, page=max(5, h - 4)))
                    else:
                        planner_active = self._is_due_soon_active() and self.show_planner
                        cur_scroll = self._planner_scroll if planner_active else self.preview_scroll
                        if nav == "top":
                            cur_scroll = 0
                        elif nav == "bottom":
                            cur_scroll = 999999
                        elif nav in ("half_up", "half_down"):
                            cur_scroll = max(0, cur_scroll + (-8 if nav == "half_up" else 8))
                        elif nav in ("page_up", "page_down"):
                            step = max(4, h - 5)
                            cur_scroll = max(0, cur_scroll + (-step if nav == "page_up" else step))
                        else:
                            cur_scroll = max(0, cur_scroll + (-1 if nav == "up" else 1))
                        if planner_active:
                            self._planner_scroll = cur_scroll
                        else:
                            self.preview_scroll = cur_scroll
                    continue

                # Preview scroll from any pane (kept from the old keymap)
                if ch == "J":
                    if self._is_due_soon_active() and self.show_planner:
                        self._planner_scroll += 3
                    else:
                        self.preview_scroll += 3
                    continue
                if ch == "K":
                    if self._is_due_soon_active() and self.show_planner:
                        self._planner_scroll = max(0, self._planner_scroll - 3)
                    else:
                        self.preview_scroll = max(0, self.preview_scroll - 3)
                    continue

                if ch in ("\n", "\r", curses.KEY_ENTER):
                    self._activate_selection()
                elif isinstance(ch, str) and ch in KEY_ACTIONS:
                    self._dispatch_palette_action(KEY_ACTIONS[ch])
        finally:
            set_focus_reporting(False)
