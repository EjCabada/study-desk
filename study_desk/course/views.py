"""Render the Hub and calculate pane geometry."""

from __future__ import annotations

import curses
import datetime
import os
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import ui
from .intent import read_active_intent_id, read_active_intent_title
from .notes import parse_frontmatter_and_body
from .rows import format_due_badge


def visible_panes(width: int, focus: int, show_sidebar: bool, show_preview: bool, zen: bool) -> List[int]:
    """Panes to render: 3 when wide, focus+neighbour when narrow, zen = [0, 2].

    Focus on the course list always drops pane 3 (any width).
    """
    panes: List[int] = []
    if show_sidebar:
        panes.append(0)
    panes.append(1)
    if show_preview:
        panes.append(2)
    if zen and 0 in panes and 2 in panes:
        return [0, 2]
    # Pane 3 is the reading pane for the item list. Focus on the course list
    # means "choosing a class", so the preview steps aside at every width and
    # comes back the moment focus moves right (p/z/2/3/l).
    if focus == 0:
        return [p for p in panes if p != 2]
    if width >= 108 or len(panes) <= 1:
        return panes
    if focus == 2:
        return [p for p in panes if p != 0]
    if 2 in panes:
        return [p for p in panes if p != 0]
    return [p for p in panes if p != 2]


def pane_layout(w: int, panes: Sequence[int]) -> Dict[int, Tuple[int, int]]:
    """Resolve {pane: (x, width)} for the current visibility rules."""
    widths: Dict[int, int] = {}
    if 0 in panes:
        widths[0] = max(16, min(28, w // 4))
    if 2 in panes:
        widths[2] = max(22, min(46, w // 3))
    separators = max(0, len(panes) - 1)
    widths[1] = max(16, w - sum(widths.values()) - separators)
    out: Dict[int, Tuple[int, int]] = {}
    x = 0
    for p in panes:
        out[p] = (x, widths[p])
        x += widths[p] + 1
    return out


def build_preview_markdown(item: Optional[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """Build clean Markdown preview text and extracted Canvas URLs for an item."""
    if not item or not item.get("path") or item.get("kind") in (
        "toggle_section", "action_import_syllabus", "action_move_item",
        "empty_hint", "header", "section_empty", "folder", "spacer",
    ):
        md = (
            "Select an exam, assignment, or note to preview.\n\n"
            "> `Space`/`?` opens Which-Key. `/` finds files, `f` greps, `p` toggles this pane.\n\n"
            "- `Enter`: open (default mode)\n"
            "- `o`: open here  ·  `v`: floating window\n"
            "- `O`: open in Obsidian  ·  `C`: Canvas URL\n"
            "- `T`: switch theme"
        )
        return md, []

    fpath = item.get("path", "")
    if not fpath or not os.path.isfile(fpath):
        return f"File not found:\n`{fpath}`", []

    try:
        with open(fpath, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError as exc:
        return f"Unable to read file: {exc}", []

    meta, body = parse_frontmatter_and_body(raw)
    lines: List[str] = []
    urls: List[str] = []

    if meta:
        c = meta.get("course", item.get("course", ""))
        due = meta.get("due", "")
        url = meta.get("url", "").strip()
        kind = meta.get("kind", "")
        status_lbl = ""
        if item.get("kind") in ("assignment", "exam"):
            status_lbl = "Done" if item.get("completed") else "Open"
        parts = [
            p for p in (
                f"**{c}**" if c else "",
                f"`{kind}`" if kind else "",
                f"Due: **{due}**" if due else "",
                f"Status: `{status_lbl}`" if status_lbl else "",
            )
            if p
        ]
        if parts:
            lines.append(" · ".join(parts))
        if url:
            urls.append(url)
            lines.append("[Open in Canvas] *(press `O` or click)*")
        lines.append("---")

    cleaned_body, body_urls = ui.clean_canvas_urls(body)
    for u in body_urls:
        if u not in urls:
            urls.append(u)
    lines.append(cleaned_body)
    return "\n".join(lines), urls


class HubView:
    def _visible_panes(self, w: Optional[int] = None) -> List[int]:
        width = w if w is not None else self.stdscr.getmaxyx()[1]
        return visible_panes(width, self.pane, self.show_sidebar, self.show_preview, self.zen)

    def _layout(self, w: int) -> Dict[int, Tuple[int, int]]:
        panes = self._visible_panes(w)
        if panes and self.pane not in panes:
            self.pane = panes[-1]
        return pane_layout(w, panes)

    def _safe_addnstr(self, y: int, x: int, text: str, max_len: int, attr_value: int = 0) -> None:
        ui.safe_addnstr(self.stdscr, y, x, text, max_len, attr_value)

    def _mode_label(self) -> str:
        return {"tile": "Tiled", "float": "Float", "inline": "Here", "obsidian": "Obsidian"}.get(
            self.open_mode, "Tiled"
        )

    def _hint_items(self) -> List[Tuple[str, str]]:
        hints: List[Tuple[str, str]] = [
            ("Enter", self._mode_label()),
            ("o", "Here"),
            ("/", "Find"),
            ("f", "Grep"),
            ("u", "Upload"),
            (",", "Settings"),
            ("p", "Hide" if self.show_preview else "Preview"),
            ("Space", "Keys"),
            ("q", "Quit"),
        ]
        if self._is_due_soon_active():
            hints.insert(-2, ("W", f"{self.due_days}d"))
            hints.insert(-2, ("V", "Timeline" if self.due_view == "separated" else "By Type"))
            hints.insert(-2, ("P", "Planner"))
        elif self.show_preview and self._item_summary(self._selected_middle_item())[0]:
            hints.insert(-2, ("e", "Summary"))
        return hints

    def _breadcrumb(self) -> str:
        c = self._active_course()
        base = f"★ Due Soon · {self.due_days}d" if self._is_due_soon_active() else (c["name"] if c else "No Courses")
        item = self._selected_middle_item()
        skip = ("empty_hint", "header", "section_empty", "spacer",
                "action_import_syllabus", "action_move_item",
                "toggle_section", "section_toggle", "load_more")
        if item and item.get("kind") not in skip:
            name = item.get("display_name") or item.get("title") or item.get("label") or ""
            if item.get("kind") == "folder":
                name = (item.get("subfolder") or name)
            if name:
                return f"{base} › {name}"
        return base

    def _status_text(self) -> str:
        if self.searching or self.search_query:
            return f"Filter: /{self.search_query}    Esc:clear"
        if self.status_msg and self.status_msg != "Ready":
            return self.status_msg
        rows = self._middle_rows()
        total = len([r for r in rows if self._is_selectable(r)
                     and r.get("kind") not in ("section_toggle", "load_more")])
        hidden = []
        if not self.show_sidebar:
            hidden.append("lists hidden (b)")
        if not self.show_preview:
            hidden.append("preview hidden (p)")
        suffix = f"    · {' · '.join(hidden)}" if hidden else ""
        items = f"{total} item{'s' if total != 1 else ''}"
        return f"{self._breadcrumb()}    {items}{suffix}"

    def _item_summary(self, item: Optional[Dict[str, Any]]) -> Tuple[str, str]:
        """Return (summary_path, summary_body) for the selected item, if any."""
        if not item or not item.get("path"):
            return "", ""
        course = self._course_for_item(item)
        cname = (course or {}).get("name") or item.get("course", "")
        sp = str(item.get("summary_path") or "")
        if not sp or not os.path.isfile(sp):
            sp = self.store.find_summary_path(cname, item["path"])
        if not sp or not os.path.isfile(sp):
            return "", ""
        try:
            mtime = os.path.getmtime(sp)
        except OSError:
            mtime = 0.0
        cache_key = (sp, mtime)
        if cache_key in self._summary_cache:
            return self._summary_cache[cache_key]
        body = self.store.read_summary(cname, item["path"])
        if len(self._summary_cache) > 64:
            self._summary_cache.clear()
        self._summary_cache[cache_key] = (sp, body)
        return sp, body

    def draw(self) -> None:
        if self.show_home:
            self.draw_home()
            return
        self.stdscr.erase()
        self.hits.clear()
        self._pane_bounds.clear()
        h, w = self.stdscr.getmaxyx()
        if h < 8 or w < 48:
            self._safe_addnstr(0, 0, "Terminal too small for Study Desk (min 48x8)", w - 1)
            self.stdscr.refresh()
            return

        course = self._active_course()
        intent_title = read_active_intent_title()

        # Header (row 0)
        due_active = self._is_due_soon_active()
        scope = f"★ Due Soon ({self.due_days}d)" if due_active else (course["name"] if course else "No Courses")
        if course is None or due_active:
            open_n = sum(c["open_count"] for c in self.store.courses)
        else:
            open_n = course["open_count"]
        left_hdr = f" STUDY DESK · {scope} · {open_n} open"
        if intent_title:
            left_hdr += f" · ★ {intent_title[:18]}"
        self._safe_addnstr(0, 0, " " * max(0, w - 1), max(0, w - 1), ui.special("header"))
        self._safe_addnstr(0, 0, left_hdr, max(0, w - 1), ui.special("header", bold=True))
        be_lbl = self._get_backend_label()
        if be_lbl:
            self._safe_addnstr(0, max(0, w - len(be_lbl) - 2), be_lbl + " ", len(be_lbl) + 1,
                               ui.special("header_accent"))

        # Layout: header / pane titles / body / hint / status
        body_top = 1
        bottom = h - 2
        list_top = body_top + 1
        list_h = max(1, bottom - list_top)
        bounds = self._layout(w)
        panes = list(bounds)
        if self.pane not in bounds:
            self.pane = panes[-1] if panes else 1

        if 0 in bounds:
            for y in range(body_top, bottom):
                self._safe_addnstr(y, 0, " " * bounds[0][1], bounds[0][1], ui.attr("text", "panel"))

        def _title(pane_id: int, surface: str, text: str) -> None:
            px, pw = bounds[pane_id]
            focused = self.pane == pane_id
            a = ui.special("tab_active", bold=True) if focused else ui.attr("muted", surface)
            self._safe_addnstr(1, px, ui.ellipsize(text, pw).ljust(max(0, pw)), max(0, pw), a)
            self.hits.add(1, px, 1, pw, "focus_pane", pane_id)

        if 0 in bounds:
            _title(0, "panel", " ◈ Courses")
        if 1 in bounds:
            _title(1, "base", f" ▸ {self._breadcrumb()}")
        if 2 in bounds:
            _title(2, "base", " ✦ AI Study Planner" if (due_active and self.show_planner) else " ◈ Preview")

        if 2 in bounds:
            toggle = " [P] Hide " if (due_active and self.show_planner) else " [p] Hide "
            toggle_act = "toggle_planner" if (due_active and self.show_planner) else "toggle_preview"
            px, pw = bounds[2]
            if pw > len(toggle) + 3:
                bx = px + pw - len(toggle)
                self._safe_addnstr(1, bx, toggle, len(toggle), ui.attr("muted", "base"))
                self.hits.add(1, bx, 1, len(toggle), toggle_act, None)
        elif 1 in bounds:
            toggle = " [p] Preview ▸ "
            px, pw = bounds[1]
            if pw > len(toggle) + 4:
                bx = px + pw - len(toggle)
                self._safe_addnstr(1, bx, toggle, len(toggle), ui.attr("muted", "base"))
                self.hits.add(1, bx, 1, len(toggle), "toggle_preview", None)

        for p in panes[1:]:
            sx = bounds[p][0] - 1
            for y in range(body_top, bottom):
                self._safe_addnstr(y, sx, "│", 1, ui.attr("muted", "base"))

        for p in panes:
            px, pw = bounds[p]
            self._pane_bounds[p] = (list_top, px, list_h, pw)
        left_w = bounds[0][1] if 0 in bounds else 0
        x0, mid_w = bounds[1] if 1 in bounds else (0, 0)
        right_w = bounds[2][1] if 2 in bounds else 0

        if 0 in bounds:
            self._draw_sidebar(list_top, list_h, left_w)
        if 1 in bounds:
            self._draw_items(list_top, list_h, x0, mid_w, due_active)
        self._current_preview_urls = []
        if 2 in bounds:
            self._draw_preview(list_top, list_h, bounds[2][0], right_w, due_active)

        # Bottom bars
        ui.draw_bottom_bars(self.stdscr, self._hint_items(), self._status_text(),
                            active_input=self.searching,
                            right_status=f"panes {'·'.join(str(p + 1) for p in panes)}")
        if self.searching:
            line = f" Filter: /{self.search_query}"
            try:
                self.stdscr.move(h - 1, min(w - 2, len(line)))
            except curses.error:
                pass

        self.stdscr.refresh()

    def _draw_sidebar(self, list_top: int, list_h: int, left_w: int) -> None:
        l_rows = self._left_rows()
        self.course_idx = max(0, min(self.course_idx, len(l_rows) - 1))
        if self.course_idx < self.course_scroll:
            self.course_scroll = self.course_idx
        elif self.course_idx >= self.course_scroll + list_h:
            self.course_scroll = self.course_idx - list_h + 1
        for row_i in range(list_h):
            idx = self.course_scroll + row_i
            if idx >= len(l_rows):
                break
            entry = l_rows[idx]
            ry = list_top + row_i
            is_sel = idx == self.course_idx
            kind = entry["kind"]
            cnt = ""
            if kind == "course":
                txt = f" {entry['course']['name']}"
                if entry["course"]["open_count"]:
                    cnt = f" {entry['course']['open_count']}"
            elif kind == "due_soon":
                txt = " ★ Due Soon"
                if entry.get("count"):
                    cnt = f" ({entry['count']})"
            else:
                txt = f" {entry['label']}"
            marker = "▌" if is_sel else " "
            if is_sel:
                a = ui.special("sel_focus", bold=True) if self.pane == 0 else ui.special("sel_idle", bold=True)
                self._safe_addnstr(ry, 0, f"{marker}{txt}{cnt}".ljust(left_w), left_w, a)
            else:
                if kind == "due_soon":
                    a = ui.attr("warn", "panel", bold=True)
                elif kind == "course":
                    a = ui.attr("text", "panel")
                else:
                    a = ui.attr("muted", "panel")
                self._safe_addnstr(ry, 0, marker + txt, min(left_w, len(marker + txt)), a)
                if cnt:
                    cx = len(marker + txt)
                    if cx + len(cnt) < left_w:
                        self._safe_addnstr(ry, cx, cnt, len(cnt), ui.attr("muted", "panel"))
            self.hits.add(ry, 0, 1, left_w, "select_sidebar", idx)

    def _draw_items(self, list_top: int, list_h: int, x0: int, mid_w: int, due_active: bool) -> None:
        # Due Soon interactive control bar at top of middle pane
        items_top = list_top
        items_h = list_h
        if due_active and list_h > 2:
            bar_y = list_top
            items_top = list_top + 1
            items_h = max(1, list_h - 1)
            cx = x0 + 1
            rem_w = max(0, mid_w - 2)
            chips: List[Tuple[str, bool, str, Any, str]] = [
                (f"[{d}d]", self.due_days == d, "due_window", d, "accent")
                for d in (7, 14, 30)
            ]
            chips.append((" │ ", False, "", None, "muted"))
            chips.append(("[By Type]", self.due_view == "separated", "due_view", "separated", "accent"))
            chips.append(("[Timeline]", self.due_view == "timeline", "due_view", "timeline", "accent"))
            chips.append((" │ ", False, "", None, "muted"))
            chips.append(("[P] ✦ Planner", self.show_planner, "toggle_planner", None, "success"))
            for text_c, active, hit_act, payload, role in chips:
                if rem_w <= 0:
                    break
                seg = text_c[:rem_w]
                if active:
                    c_attr = ui.special("tab_active", bold=True)
                elif hit_act:
                    c_attr = ui.attr(role, "base", bold=(role == "success"))
                else:
                    c_attr = ui.attr("muted", "base")
                self._safe_addnstr(bar_y, cx, seg, len(seg), c_attr)
                if hit_act:
                    self.hits.add(bar_y, cx, 1, len(seg), hit_act, payload)
                cx += len(seg)
                rem_w -= len(seg)
                if hit_act and rem_w > 0:
                    cx += 1
                    rem_w -= 1

        # Middle pane
        m_rows = self._middle_rows()
        if m_rows:
            self.item_idx = max(0, min(self.item_idx, len(m_rows) - 1))
            if self.item_idx < self.item_scroll:
                self.item_scroll = self.item_idx
            elif self.item_idx >= self.item_scroll + items_h:
                self.item_scroll = self.item_idx - items_h + 1
        now_ts = time.time()
        sec_icons = {
            "docs": "◈", "assignments": "⚑", "exams": "◆", "other": "•",
            "notes": "✎", "transcripts": "≡", "ai_chats": "✦",
            "due_overdue": "▲", "due_assignments": "⚑", "due_exams": "◆",
            "due_other": "•",
        }
        for row_i in range(items_h):
            idx = self.item_scroll + row_i
            if idx >= len(m_rows):
                break
            entry = m_rows[idx]
            y = items_top + row_i
            kind = entry["kind"]
            is_sel = idx == self.item_idx
            if kind == "spacer":
                continue
            if kind == "section_toggle":
                marker = "▾" if entry.get("open") else "▸"
                s_icon = sec_icons.get(entry.get("section", ""), "")
                icon_part = f"{s_icon} " if s_icon else ""
                cnt = f" · {entry.get('count', 0)}"
                lbl = f" {marker} {icon_part}{entry.get('label', '')}{cnt}"
                if is_sel:
                    a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                    self._safe_addnstr(y, x0, lbl.ljust(mid_w), mid_w, a)
                else:
                    sec_name = entry.get("section")
                    sec_role = "danger" if sec_name == "due_overdue" else (
                        "warn" if sec_name in ("due_exams", "exams") else "accent"
                    )
                    head_txt = ui.ellipsize(lbl, mid_w)
                    self._safe_addnstr(y, x0, head_txt, len(head_txt), ui.attr(sec_role, "base", bold=True))
                    rem_r = mid_w - len(head_txt) - 2
                    if rem_r > 2:
                        self._safe_addnstr(y, x0 + len(head_txt) + 1, "─" * rem_r, rem_r,
                                           ui.attr("muted", "base"))
                self.hits.add(y, x0, 1, mid_w, "select_middle", idx)
                continue
            if kind == "load_more":
                lbl = f"   ▸ {entry.get('label', 'Show more')}"
                if is_sel:
                    a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                    self._safe_addnstr(y, x0, ui.ellipsize(lbl, mid_w).ljust(mid_w), mid_w, a)
                else:
                    self._safe_addnstr(y, x0, ui.ellipsize(lbl, mid_w), mid_w,
                                       ui.attr("accent", "base", bold=True))
                self.hits.add(y, x0, 1, mid_w, "select_middle", idx)
                continue
            if kind == "header":
                lbl = f" {entry['label']}"
                self._safe_addnstr(y, x0, ui.ellipsize(lbl, mid_w), mid_w,
                                   ui.attr("accent", "base", bold=True))
                rem_r = mid_w - len(lbl) - 2
                if rem_r > 2:
                    self._safe_addnstr(y, x0 + len(lbl) + 1, "─" * rem_r, rem_r,
                                       ui.attr("muted", "base"))
                continue
            if kind == "section_empty":
                lbl = f"   {entry['label']} · none"
                self._safe_addnstr(y, x0, lbl, min(mid_w, len(lbl)), ui.attr("muted", "base"))
                continue
            if kind in ("empty_hint", "toggle_section"):
                lbl = f"  {entry.get('label') or entry.get('title') or ''}"
                if is_sel:
                    a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                    self._safe_addnstr(y, x0, lbl.ljust(mid_w), mid_w, a)
                else:
                    self._safe_addnstr(y, x0, ui.ellipsize(lbl, mid_w), mid_w,
                                       ui.attr("muted", "base"))
                self.hits.add(y, x0, 1, mid_w, "select_middle", idx)
                continue
            if kind in ("action_import_syllabus", "action_move_item"):
                lbl = f"   {entry.get('label') or entry.get('title') or ''}"
                if is_sel:
                    a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                else:
                    a = ui.attr("muted", "base")
                self._safe_addnstr(y, x0, lbl.ljust(mid_w), mid_w, a)
                self.hits.add(y, x0, 1, mid_w, "select_middle", idx)
                continue
            if kind == "folder":
                depth = int(entry.get("depth") or 0)
                pad = " " * (1 + depth * 2)
                marker_f = "▾" if entry.get("open") else "▸"
                name = entry.get("label", "")
                lbl = f"{pad}{marker_f} {name}"
                cnt = f" · {entry['count']}" if entry.get("count") else ""
                if is_sel:
                    a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                    self._safe_addnstr(y, x0, (lbl + cnt).ljust(mid_w), mid_w, a)
                else:
                    self._safe_addnstr(y, x0, lbl, min(mid_w, len(lbl)), ui.attr("accent", "base", bold=True))
                    if cnt and len(lbl) + len(cnt) < mid_w:
                        self._safe_addnstr(y, x0 + len(lbl), cnt, len(cnt), ui.attr("muted", "base"))
                self.hits.add(y, x0, 1, mid_w, "select_middle", idx)
                continue

            if kind in ("assignment", "exam"):
                badge, sev = format_due_badge(entry.get("due_epoch"), entry.get("has_time", 0),
                                              entry["completed"], now_ts)
                badge_str = f" {badge}" if badge else ""
                if entry.get("timeline_row"):
                    ep = float(entry.get("due_epoch") or now_ts)
                    date_tag = datetime.date.fromtimestamp(ep).strftime("%b %d")
                    t_icon = "◆" if kind == "exam" else "•"
                    ctag = f"[{entry['course']}] " if entry.get("course") else ""
                    prefix = f" ├ {date_tag} {t_icon} "
                    avail = max(6, mid_w - len(badge_str) - len(prefix) - len(ctag) - 1)
                    title = entry["title"]
                    if len(title) > avail:
                        title = title[: avail - 1] + "…"
                    line_txt = f"{prefix}{ctag}{title}"
                else:
                    mark = "[x]" if entry["completed"] else "[ ]"
                    star = "★ " if (read_active_intent_id() and entry.get("task_id") == read_active_intent_id()) else ""
                    qmark = "◆ " if (kind == "exam" and not entry["completed"]) else ""
                    ctag = f"[{entry['course']}] " if entry.get("show_course_tag") and entry.get("course") else ""
                    avail = max(6, mid_w - len(badge_str) - len(mark) - len(star) - len(qmark) - len(ctag) - 2)
                    title = entry["title"]
                    if len(title) > avail:
                        title = title[: avail - 1] + "…"
                    line_txt = f" {mark} {star}{qmark}{ctag}{title}"
                pad_mid = mid_w - len(badge_str)
                if is_sel:
                    a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                    self._safe_addnstr(y, x0, (line_txt.ljust(max(0, pad_mid)) + badge_str)[:mid_w], mid_w, a)
                else:
                    base_a = ui.attr("muted", "base") if entry["completed"] else (
                        ui.attr("warn", "base", bold=True) if (
                            (not entry.get("timeline_row") and read_active_intent_id() and entry.get("task_id") == read_active_intent_id())
                            or kind == "exam"
                        ) else ui.attr("text", "base"))
                    self._safe_addnstr(y, x0, line_txt.ljust(max(0, pad_mid)), max(0, pad_mid), base_a)
                    if badge_str:
                        b_attr = {
                            0: ui.attr("muted", "base"),
                            1: ui.attr("success", "base"),
                            2: ui.attr("warn", "base", bold=True),
                            3: ui.attr("danger", "base", bold=True),
                        }[sev]
                        self._safe_addnstr(y, x0 + max(0, pad_mid), badge_str, len(badge_str), b_attr)
                self.hits.add(y, x0, 1, mid_w, "select_middle", idx)
                continue

            disp = entry.get("display_name") or entry.get("filename") or entry.get("title", "")
            sub = (entry.get("subfolder") or "").strip()
            depth = int(entry.get("folder_depth", -1))
            pad = "   " if depth < 0 else "   " + "  " * (depth + 1)
            sub_pfx = f"{sub} / " if (sub and self.search_query) else ""
            if kind == "ai_chat":
                icon, icon_role = "✦", "badge"
            elif entry.get("is_transcript"):
                icon, icon_role = "≡", "accent"
            elif kind == "course_note":
                icon, icon_role = "✎", "success"
            else:
                icon, icon_role = "◈", "warn"
            prefix = f"{pad}{icon} "
            full_txt = f"{prefix}{sub_pfx}{disp}"
            if is_sel:
                a = ui.special("sel_focus", bold=True) if self.pane == 1 else ui.special("sel_idle", bold=True)
                self._safe_addnstr(y, x0, full_txt.ljust(mid_w), mid_w, a)
            else:
                self._safe_addnstr(y, x0, prefix, len(prefix), ui.attr(icon_role, "base", bold=True))
                cx = x0 + len(prefix)
                rem = max(0, mid_w - len(prefix))
                if sub_pfx and rem > 0:
                    seg = sub_pfx[:rem]
                    self._safe_addnstr(y, cx, seg, len(seg), ui.attr("muted", "base"))
                    cx += len(seg)
                    rem -= len(seg)
                if rem > 0:
                    self._safe_addnstr(y, cx, disp[:rem].ljust(rem), rem, ui.attr("text", "base"))
            self.hits.add(y, x0, 1, mid_w, "select_middle", idx)

        if not m_rows:
            empty_txt = " (no matching items)" if self.search_query else " (empty course)"
            self._safe_addnstr(items_top, x0 + 1, empty_txt, mid_w - 1, ui.attr("muted", "base"))

    def _draw_preview(self, list_top: int, list_h: int, x: int, right_w: int, due_active: bool) -> None:
        if due_active and self.show_planner:
            self._ensure_study_plan(force=False)
            px = x + 1
            pw = max(12, right_w - 2)
            ui.draw_box(
                self.stdscr, list_top, px, list_h, pw,
                title=f"✦ Study Plan · {self.due_days}d",
                surface="callout", border_role="success",
            )
            p_state, p_text = self._planner.snapshot()
            badge_lbl = {
                "ai": "AI plan",
                "loading": "generating AI plan…",
                "heuristic": "instant plan",
            }.get(p_state, "plan")
            if list_h >= 4:
                inner_h = max(1, list_h - 3)
                info = ui.render_markdown_lines(
                    self.stdscr, p_text,
                    y=list_top + 1, x=px + 2, h=inner_h, w=max(8, pw - 4),
                    scroll=self._planner_scroll, surface="callout",
                )
                max_ps = max(0, info["total_lines"] - inner_h)
                self._planner_scroll = max(0, min(self._planner_scroll, max_ps))
                foot_txt = f" {badge_lbl} · r:refresh · P:hide "
                ui.safe_addnstr(
                    self.stdscr, list_top + list_h - 2, px + 2,
                    ui.ellipsize(foot_txt, max(4, pw - 4)), max(4, pw - 4),
                    ui.attr("muted", "callout"),
                )
        else:
            item = self._selected_middle_item()
            preview_key = (item.get("path") if item else None, self.item_idx)
            if preview_key != self._preview_item_key:
                self._preview_item_key = preview_key
                self.summary_expanded = False
            sum_path, summary_body = self._item_summary(item)
            banner_h = 0
            if sum_path and summary_body:
                max_banner = max(3, list_h - 3) if list_h > 6 else list_h
                banner_h = ui.render_summary_banner(
                    self.stdscr, list_top, x + 1, max(8, right_w - 2),
                    max_banner, summary_body, expanded=self.summary_expanded,
                )
                if banner_h:
                    self.hits.add(list_top, x + 1, banner_h,
                                  max(8, right_w - 2), "open_summary", None)
            md_txt, urls = build_preview_markdown(item)
            self._current_preview_urls = urls
            md_h = max(1, list_h - banner_h)
            info = ui.render_markdown_lines(
                self.stdscr, md_txt,
                y=list_top + banner_h, x=x + 1, h=md_h, w=max(8, right_w - 2),
                scroll=self.preview_scroll, surface="base",
            )
            max_scroll = max(0, info["total_lines"] - md_h)
            self.preview_scroll = max(0, min(self.preview_scroll, max_scroll))
            for by, bx, bh, bw in info.get("canvas_badge_rects", []):
                self.hits.add(by, bx, bh, bw, "open_canvas", None)
