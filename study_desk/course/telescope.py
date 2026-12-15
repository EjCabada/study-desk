"""Run the Telescope bottom sheet and debounce query edits."""

from __future__ import annotations

import curses
from typing import Any, Dict, List, Optional, Tuple

from . import ui
from .rows import fuzzy_match
from .search import preview_text


def _edits_query(ch: Any) -> bool:
    return ch in ("\b", "\x7f", curses.KEY_BACKSPACE, "\x15") or (
        isinstance(ch, str) and ch.isprintable()
    )


def open_telescope(
    screen, *, mode, scopes, scope_idx, collect_files, grep_files, draw_backdrop, open_result,
) -> None:
    """Telescope-style bottom sheet shared by `/` (files) and `f` (live grep)."""
    cur_mode = mode if mode in ("files", "grep") else "files"
    scope_labels = {"vault": "Whole Vault", "course": "This Course", "file": "Current File"}

    query = ""
    sel = 0
    scroll = 0
    preview_off = 0
    files_cache: Dict[str, List[Dict[str, Any]]] = {}
    last_key: Optional[Tuple[str, str, str]] = None
    results: List[Dict[str, Any]] = []
    note = ""
    typing = False
    nav = ui.VimNav()

    def _search(cur_scope: str) -> None:
        nonlocal results, sel, note
        if cur_mode == "files":
            if cur_scope not in files_cache:
                files_cache[cur_scope] = collect_files(cur_scope)
            pool = files_cache[cur_scope]
            results = [e for e in pool if fuzzy_match(query, e["search_hay"])] if query else pool
            note = ""
        else:
            results = grep_files(query, cur_scope)
            note = "" if query.strip() else "type to search"
        sel = max(0, min(sel, max(0, len(results) - 1)))

    screen.timeout(-1)
    curses.curs_set(1)
    last_size: Optional[Tuple[int, int]] = None
    try:
        while True:
            cur_scope = scopes[scope_idx % len(scopes)]
            want = (cur_mode, cur_scope, query.strip())
            if not typing and want != last_key:
                _search(cur_scope)
                last_key = want

            h, w = screen.getmaxyx()
            # Paint the pane backdrop exactly once (again only after a resize):
            # a full erase+repaint between sheet frames is what made Telescope
            # disappear for a frame on every typed character.
            if (h, w) != last_size:
                draw_backdrop()
                last_size = (h, w)
            box_h = ui.draw_sheet_geometry(h, max(12, int(h * 0.58)), min_h=10)
            y0 = ui.sheet_origin(h, box_h)
            list_rows = max(3, box_h - 6)
            list_w = max(24, min(max(24, w - 26), int((w - 3) * 0.46)))
            div_x = 1 + list_w
            prev_w = max(10, w - div_x - 2)
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + list_rows:
                scroll = sel - list_rows + 1

            mode_lbl = "◈ Find Files" if cur_mode == "files" else "✦ Live Grep"
            ui.draw_sheet(
                screen, y0, box_h,
                f"Telescope · {mode_lbl}", surface="overlay",
            )

            prefix = " > "
            field = prefix + query
            ui.safe_addnstr(screen, y0 + 1, 1, " " * max(0, w - 2), max(0, w - 2),
                            ui.attr("text", "overlay"))
            ui.safe_addnstr(screen, y0 + 1, 1, ui.ellipsize(field, max(4, w - 4)),
                            max(4, w - 4), ui.attr("accent", "overlay", bold=True))
            if not query:
                ui.safe_addnstr(screen, y0 + 1, 1 + len(prefix),
                                "type to search…", max(4, list_w - len(prefix)),
                                ui.attr("muted", "overlay"))
            chip = f" [{scope_labels[cur_scope]}] "
            chip_x = max(1 + len(field) + 2, w - len(chip) - 1)
            if chip_x + len(chip) < w:
                ui.safe_addnstr(screen, y0 + 1, chip_x, chip, len(chip),
                                ui.attr("badge", "overlay", bold=True))

            # Split rule: list | preview.
            rule = "├" + "─" * list_w + "┬" + "─" * prev_w + "┤"
            ui.safe_addnstr(screen, y0 + 2, 0, rule[:w], w, ui.attr("muted", "overlay"))

            tel_hits = ui.HitRegistry()
            for ri in range(list_rows):
                ry = y0 + 3 + ri
                ui.safe_addnstr(screen, ry, div_x, "│", 1, ui.attr("muted", "overlay"))
                idx = scroll + ri
                if idx < len(results):
                    ent = results[idx]
                    is_sel = idx == sel
                    base = f" {ent.get('basename') or ent.get('label')}"
                    detail = f"  {ent.get('detail') or ''}"
                    if is_sel:
                        row = ui.ellipsize(base + detail, list_w).ljust(list_w)
                        ui.safe_addnstr(screen, ry, 1, row, list_w,
                                        ui.special("sel_focus", bold=True))
                    else:
                        head = ui.ellipsize(base, list_w)
                        ui.safe_addnstr(screen, ry, 1, head, len(head),
                                        ui.attr("text", "overlay"))
                        rem = list_w - len(head)
                        if rem > 0 and detail.strip():
                            ui.safe_addnstr(screen, ry, 1 + len(head),
                                            ui.ellipsize(detail, rem), rem,
                                            ui.attr("muted", "overlay"))
                    tel_hits.add(ry, 1, 1, list_w, "pick_tel", idx)
                elif ri == 0:
                    if not results:
                        if cur_mode == "grep" and not query.strip():
                            msg = " type to search the current scope"
                        elif query.strip() and cur_scope != "vault":
                            msg = f" no matches here · Tab: widen to {scope_labels['vault']}"
                        else:
                            msg = " no matches"
                    else:
                        msg = ""
                    if msg:
                        ui.safe_addnstr(screen, ry, 1, msg[:list_w], list_w,
                                        ui.attr("muted", "overlay"))

            cur_entry = results[sel] if results else None
            if cur_entry:
                text = preview_text(cur_entry, cur_mode)
                ui.render_markdown_lines(
                    screen, text, y=y0 + 3, x=div_x + 2, h=list_rows,
                    w=max(8, prev_w - 1), scroll=preview_off, surface="overlay",
                )
            else:
                ui.safe_addnstr(screen, y0 + 3, div_x + 2, " Preview", prev_w - 2,
                                ui.attr("muted", "overlay"))

            count_lbl = f"{len(results)}{' · ' + note if note else ''}"
            if box_h >= 6:
                foot_rule = "├" + "─" * list_w + "┴" + "─" * prev_w + "┤"
                ui.safe_addnstr(screen, y0 + box_h - 3, 0, foot_rule[:w], w,
                                ui.attr("muted", "overlay"))
            footer = ("Enter:Open   ^O:Here   ^V:Float   "
                      "Tab:Scope   ^G:Files/Grep   Esc:Close")
            ui.sheet_footer(screen, y0, box_h, footer, right=count_lbl)
            try:
                screen.move(y0 + 1, min(w - 2, 1 + len(prefix) + len(query)))
            except curses.error:
                pass
            screen.refresh()

            if typing and want != last_key:
                screen.timeout(120)
                try:
                    ch = ui.read_key(screen, restore_timeout=lambda: screen.timeout(120))
                except curses.error:
                    ch = None
                finally:
                    screen.timeout(-1)
                if ch is None:
                    _search(cur_scope)
                    last_key = want
                    typing = False
                    continue
                if not _edits_query(ch) and ch != "\x1b":
                    _search(cur_scope)
                    last_key = want
            else:
                try:
                    ch = ui.read_key(screen)
                except curses.error:
                    return
            typing = False
            if ch in ("__FOCUS_OUT__", "__FOCUS_IN__", "__ESC_SEQ__"):
                continue
            if isinstance(ch, tuple) and ch[0] == "MOUSE":
                mx, my, bstate = ch[1]
                if ui.is_wheel_up(bstate):
                    if mx > div_x:
                        preview_off = max(0, preview_off - 3)
                    else:
                        sel = max(0, sel - 1)
                        preview_off = 0
                elif ui.is_wheel_down(bstate):
                    if mx > div_x:
                        preview_off += 3
                    elif results:
                        sel = min(len(results) - 1, sel + 1)
                        preview_off = 0
                elif ui.is_left_click(bstate):
                    hit = tel_hits.hit(my, mx)
                    if hit and hit[1] < len(results):
                        picked = results[hit[1]]
                        open_result(picked, None)
                        return
                    if not (y0 <= my < y0 + box_h):
                        return
                continue
            if ch == "\x1b":
                return
            if ch == "\t":
                scope_idx = (scope_idx + 1) % len(scopes)
                sel = 0
                scroll = 0
                preview_off = 0
                continue
            if ch == "\x07":  # Ctrl-G
                cur_mode = "grep" if cur_mode == "files" else "files"
                sel = 0
                scroll = 0
                preview_off = 0
                continue
            if ch in ("\n", "\r", curses.KEY_ENTER, "\x0f", "\x16"):
                # Text-field rule: printable letters always type. Open actions
                # live on Enter / Ctrl-O (here) / Ctrl-V (float) so a stray "o"
                # or "v" in the query can never launch the selected file.
                if results:
                    picked = results[sel]
                    open_result(picked, {"\x0f": "inline", "\x16": "float"}.get(ch))
                return
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                typing = bool(query)
                query = query[:-1]
                sel = 0
                scroll = 0
                preview_off = 0
                continue
            if ch == "\x15":
                typing = bool(query)
                query = ""
                sel = 0
                scroll = 0
                preview_off = 0
                continue
            nav_action = nav.feed(ch)
            if nav_action:
                if results:
                    if nav_action == "top":
                        sel = 0
                    elif nav_action == "bottom":
                        sel = len(results) - 1
                    elif nav_action in ("half_up", "half_down", "page_up", "page_down"):
                        preview_off = max(0, preview_off + (
                            -list_rows if nav_action == "page_up" else
                            list_rows if nav_action == "page_down" else
                            -6 if nav_action == "half_up" else 6))
                    else:
                        sel = max(0, min(len(results) - 1, sel + ui.nav_delta(nav_action)))
                    preview_off = 0 if nav_action in ("top", "bottom", "up", "down") else preview_off
                continue
            if isinstance(ch, str) and ch.isprintable():
                typing = True
                query += ch
                sel = 0
                scroll = 0
                preview_off = 0
    finally:
        screen.timeout(-1)
        curses.curs_set(0)
