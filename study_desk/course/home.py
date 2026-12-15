"""Render the Home dashboard."""

from __future__ import annotations

from typing import Tuple

from . import ui
from .rows import home_rows


class HomeView:
    HOME_ART: Tuple[str, ...] = (
        "███████╗████████╗██╗   ██╗██████╗ ██╗   ██╗    ██████╗ ███████╗███████╗██╗  ██╗",
        "██╔════╝╚══██╔══╝██║   ██║██╔══██╗╚██╗ ██╔╝    ██╔══██╗██╔════╝██╔════╝██║ ██╔╝",
        "███████╗   ██║   ██║   ██║██║  ██║ ╚████╔╝     ██║  ██║█████╗  ███████╗█████╔╝ ",
        "╚════██║   ██║   ██║   ██║██║  ██║  ╚██╔╝      ██║  ██║██╔══╝  ╚════██║██╔═██╗ ",
        "███████║   ██║   ╚██████╔╝██████╔╝   ██║       ██████╔╝███████╗███████║██║  ██╗",
        "╚══════╝   ╚═╝    ╚═════╝ ╚═════╝    ╚═╝       ╚═════╝ ╚══════╝╚══════╝╚═╝  ╚═╝",
    )
    # Below this height (e.g. Ghostty Quick Terminal at 52%), skip the art and
    # tighten the header so all five actions + Top 3 courses stay visible.
    HOME_COMPACT_HEIGHT = 26


    def _home_rows(self):
        return home_rows(self.store.courses)

    def draw_home(self) -> None:
        self.stdscr.erase()
        self.hits.clear()
        self._pane_bounds.clear()
        h, w = self.stdscr.getmaxyx()
        if h < 10 or w < 48:
            self._safe_addnstr(0, 0, "Terminal too small for Study Desk (min 48x10)", w - 1)
            self.stdscr.refresh()
            return
        rows = self._home_rows()
        selectable = [i for i, r in enumerate(rows) if r["kind"] in ("action", "course")]
        self.home_idx = max(0, min(self.home_idx, max(0, len(selectable) - 1)))
        sel_row = selectable[self.home_idx] if selectable else 0

        self._safe_addnstr(0, 0, " " * max(0, w - 1), max(0, w - 1), ui.special("header"))
        self._safe_addnstr(0, 0, " STUDY DESK · Home", max(0, w - 1), ui.special("header", bold=True))
        be_lbl = self._get_backend_label()
        if be_lbl:
            self._safe_addnstr(0, max(0, w - len(be_lbl) - 2), be_lbl + " ", len(be_lbl) + 1,
                               ui.special("header_accent"))

        compact = h < self.HOME_COMPACT_HEIGHT
        if compact:
            # One header line instead of the six-line banner. y=1 keeps nine
            # rows (5 actions + 1 section header + Top 3) visible at h>=14.
            y = 1
            self._safe_addnstr(y, 2, "STUDY DESK", max(1, w - 4),
                               ui.attr("accent", "base", bold=True))
            tagline = "  · study, without the tab hunt"
            if w >= 18 + len(tagline):
                self._safe_addnstr(y, 14, tagline, max(1, w - 14),
                                   ui.attr("muted", "base"))
            body_top = 2
        else:
            y = 2
            art = self.HOME_ART
            art_w = max(len(line) for line in art)
            if w >= art_w + 4:
                for i, line in enumerate(art):
                    self._safe_addnstr(y + i, max(0, (w - art_w) // 2), line, len(line),
                                       ui.attr("accent", "base", bold=True))
                y += len(art) + 1
            else:
                self._safe_addnstr(y, 2, "◆ STUDY DESK ◆", max(1, w - 4),
                                   ui.attr("accent", "base", bold=True))
                y += 2
            sub_txt = "───  ✦ study, without the tab hunt ✦  ───"
            sub_x = max(2, (w - len(sub_txt)) // 2) if w >= len(sub_txt) + 4 else 2
            self._safe_addnstr(y, sub_x, ui.ellipsize(sub_txt, max(1, w - 4)), max(1, w - 4),
                               ui.attr("muted", "base"))
            body_top = y + 2
        list_h = max(1, h - 3 - body_top)
        # Keep the selected row visible in a short terminal.
        row_off = max(0, min(sel_row - list_h + 1, len(rows) - list_h))
        row_off = max(0, row_off)
        for row_i in range(list_h):
            idx = row_off + row_i
            if idx >= len(rows):
                break
            entry = rows[idx]
            ry = body_top + row_i
            if entry["kind"] == "header":
                hdr = f" ◈ {entry['label']}"
                self._safe_addnstr(ry, 2, hdr, max(1, w - 4),
                                   ui.attr("accent", "base", bold=True))
                rem_rule = max(0, w - len(hdr) - 5)
                if rem_rule > 3:
                    self._safe_addnstr(ry, 2 + len(hdr) + 1, "─" * rem_rule, rem_rule,
                                       ui.attr("muted", "base"))
                continue
            is_sel = idx == sel_row
            if entry["kind"] == "action":
                label = f" ▸ [{entry['key']}] {entry['label']}"
            else:
                label = f"   ★ {entry['label']}"
            if is_sel:
                self._safe_addnstr(ry, 1, ui.ellipsize(label, w - 2).ljust(w - 2), w - 2,
                                   ui.special("sel_focus", bold=True))
            else:
                role = "text" if entry["kind"] == "action" else "warn"
                self._safe_addnstr(ry, 1, ui.ellipsize(label, w - 2), w - 2,
                                   ui.attr(role, "base"))
            self.hits.add(ry, 1, 1, w - 2, "home_row", idx)

        if compact:
            hints = [
                ("↑/↓", "Select"), ("Enter", "Open"), ("s", "Settings"),
                ("t", "Theme"), ("q", "Quit"),
            ]
        else:
            hints = [
                ("↑/↓", "Select"), ("Enter", "Open"), ("s", "Settings"),
                ("t", "Theme"), ("a", "Vault AI"), ("u", "Upload"),
                ("?", "Keys"), ("q", "Quit"),
            ]
        ui.draw_bottom_bars(self.stdscr, hints, "Study Desk Home", right_status="home")
        self.stdscr.refresh()
