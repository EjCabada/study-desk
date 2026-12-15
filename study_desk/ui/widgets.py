"""Bottom sheets, list pickers, confirmations, and Which-Key."""

from __future__ import annotations

import curses
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .terminal import (
    HitRegistry, VimNav, draw_box, ellipsize, is_left_click, is_wheel_down,
    is_wheel_up, read_key, safe_addnstr,
)
from .theme import THEME_LABELS, THEME_NAMES, attr, init_theme, normalize_theme, special


def sheet_height(h: int, content_rows: int, min_h: int = 7, max_frac: float = 0.74) -> int:
    """Clamp a bottom sheet to the space above the two chrome bars."""
    limit = max(5, min(h - 3, int(h * max_frac)))
    return max(min(min_h, h - 3), min(limit, max(3, content_rows)))


def sheet_origin(h: int, box_h: int) -> int:
    return max(1, h - 2 - box_h)


def draw_sheet(
    stdscr: Any,
    y0: int,
    box_h: int,
    title: str = "",
    surface: str = "overlay",
    border_role: str = "accent",
) -> int:
    """Full-bleed bottom sheet: one continuous surface, no floating-box band."""
    h, w = stdscr.getmaxyx()
    box_h = max(3, min(box_h, h - y0 - 2))
    draw_box(stdscr, y0, 0, box_h, w, title, surface=surface, border_role=border_role)
    return box_h


def sheet_footer(stdscr: Any, y0: int, box_h: int, text: str, right: str = "") -> None:
    """Muted hint row just above the sheet's bottom border."""
    h, w = stdscr.getmaxyx()
    row = y0 + box_h - 2
    if row < 0 or row >= h - 2:
        return
    inner = max(0, w - 4)
    right_piece = f" {right} " if right else ""
    body = ellipsize(text, max(0, inner - len(right_piece)))
    safe_addnstr(stdscr, row, 2, body, len(body), attr("muted", "overlay"))
    if right_piece and len(right_piece) + 2 < w:
        safe_addnstr(stdscr, row, w - len(right_piece) - 1, right_piece, len(right_piece),
                     attr("accent", "overlay"))


def key_hints_from_actions(actions: Sequence[Tuple[str, str, str]], limit: int = 0) -> List[Tuple[str, str]]:
    """Build bottom-bar hints from an action table `[(key, label, id)]`."""
    pairs = [(k, lbl) for k, lbl, _aid in actions]
    return pairs[:limit] if limit else pairs


def picker_loop(
    stdscr: Any,
    title: str,
    options: Sequence[Tuple[str, Any]],
    hotkeys: Optional[Dict[Any, Any]] = None,
    draw_bg: Optional[Callable[[], None]] = None,
    footer: str = "↑/↓:Select   Enter:Confirm   Esc:Cancel",
) -> Any:
    """Bottom-sheet list picker (keyboard + mouse). Returns the selected value or None."""
    if not options:
        return None
    opts = list(options)
    sel = 0
    scroll = 0
    hits = HitRegistry()
    last_size: Optional[Tuple[int, int]] = None

    while True:
        # Repaint the pane backdrop only on the first frame (or a resize). Redrawing
        # it every keypress refreshed the full page between sheet frames, which is
        # what made the bottom sheet flicker while navigating.
        h, w = stdscr.getmaxyx()
        if draw_bg is not None and (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        max_disp = max(1, min(len(opts), min(h - 8, int(h * 0.55))))
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + max_disp:
            scroll = sel - max_disp + 1
        box_h = draw_sheet_geometry(h, max_disp)
        y0 = sheet_origin(h, box_h)

        draw_sheet(stdscr, y0, box_h, title, surface="overlay")
        hits.clear()
        for row_i in range(max_disp):
            idx = scroll + row_i
            if idx >= len(opts):
                break
            line = ellipsize(f"  {opts[idx][0]}", max(1, w - 4))
            a = special("sel_focus", bold=True) if idx == sel else attr("text", "overlay")
            safe_addnstr(stdscr, y0 + 1 + row_i, 1, line.ljust(w - 2), w - 2, a)
            hits.add(y0 + 1 + row_i, 1, 1, w - 2, "pick_row", idx)
        if len(opts) > max_disp:
            pos = f"{sel + 1}/{len(opts)}"
            sheet_footer(stdscr, y0, box_h, footer, right=pos)
        else:
            sheet_footer(stdscr, y0, box_h, footer)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return None
        if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                sel = max(0, sel - 1)
            elif is_wheel_down(bstate):
                sel = min(len(opts) - 1, sel + 1)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    return opts[hit[1]][1]
                if not (y0 <= my < y0 + box_h):
                    return None
            continue
        if ch in ("\x1b", "q"):
            return None
        if hotkeys and ch in hotkeys:
            return hotkeys[ch]
        if ch in ("\n", "\r", curses.KEY_ENTER):
            return opts[sel][1]
        nav = VimNav().feed(ch)
        if nav == "down":
            sel = min(len(opts) - 1, sel + 1)
        elif nav == "up":
            sel = max(0, sel - 1)
        elif nav == "top":
            sel = 0
        elif nav == "bottom":
            sel = len(opts) - 1


def draw_sheet_geometry(h: int, body_rows: int, min_h: int = 6) -> int:
    """Sheet height for a body of `body_rows` plus border + footer row."""
    return sheet_height(h, body_rows + 3, min_h=min(min_h, body_rows + 3))


def theme_picker_loop(
    stdscr: Any,
    draw_bg: Callable[[], None],
    on_save: Callable[[str], None],
    current: str,
    labels: Optional[Dict[str, str]] = None,
    footer: str = "↑/↓:Preview   Enter:Save   Esc:Revert",
) -> Optional[str]:
    """Live-preview theme picker rendered as a bottom sheet; Esc reverts."""
    labels = labels or THEME_LABELS
    orig = normalize_theme(current)
    names = list(THEME_NAMES)
    sel = names.index(orig) if orig in names else 0
    scroll = 0
    last_preview = None
    while True:
        h, w = stdscr.getmaxyx()
        preview = (h, w, sel)
        if preview != last_preview:
            init_theme(names[sel])
            draw_bg()
            last_preview = preview
        box_h = draw_sheet_geometry(h, min(len(names), max(1, h - 6)), min_h=6)
        y0 = sheet_origin(h, box_h)
        draw_sheet(stdscr, y0, box_h, "UI Theme Picker (Live Preview)", surface="overlay")
        visible = max(1, box_h - 3)
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + visible:
            scroll = sel - visible + 1
        hits = HitRegistry()
        for row_i in range(visible):
            idx = scroll + row_i
            if idx >= len(names):
                break
            tname = names[idx]
            mark = "● " if tname == orig else "  "
            line = ellipsize(f"  {mark}{labels.get(tname, tname)}", max(1, w - 4))
            a = special("sel_focus", bold=True) if idx == sel else attr("text", "overlay")
            safe_addnstr(stdscr, y0 + 1 + row_i, 1, line.ljust(w - 2), w - 2, a)
            hits.add(y0 + 1 + row_i, 1, 1, w - 2, "pick_theme", idx)
        sheet_footer(stdscr, y0, box_h, footer, right=f"{sel + 1}/{len(names)}")
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            init_theme(orig)
            return None
        if ch in ("__FOCUS_OUT__", "__FOCUS_IN__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                sel = max(0, sel - 1)
            elif is_wheel_down(bstate):
                sel = min(len(names) - 1, sel + 1)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    chosen = names[hit[1]]
                    init_theme(chosen)
                    on_save(chosen)
                    return chosen
            continue
        if ch in ("\x1b", "q"):
            init_theme(orig)
            return None
        if ch in ("\n", "\r", curses.KEY_ENTER):
            chosen = names[sel]
            init_theme(chosen)
            on_save(chosen)
            return chosen
        if ch == curses.KEY_DOWN:
            sel = (sel + 1) % len(names)
        elif ch == curses.KEY_UP:
            sel = (sel - 1) % len(names)
        elif ch == curses.KEY_HOME:
            sel = 0
        elif ch == curses.KEY_END:
            sel = len(names) - 1


def confirm_loop(
    stdscr: Any,
    title: str,
    message: str,
    draw_bg: Optional[Callable[[], None]] = None,
    danger: bool = True,
    confirm_key: str = "y",
    footer: str = "y:Yes   n/Esc:Cancel",
) -> bool:
    """Bottom-sheet yes/no guard. Defaults to *No*: only `y`/`Y` confirms."""
    last_size: Optional[Tuple[int, int]] = None
    while True:
        h, w = stdscr.getmaxyx()
        if draw_bg is not None and (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        box_h = draw_sheet_geometry(h, 2, min_h=7)
        y0 = sheet_origin(h, box_h)
        draw_sheet(stdscr, y0, box_h, title, surface="overlay",
                   border_role="danger" if danger else "accent")
        rail = special("danger" if danger else "accent", bold=True)
        safe_addnstr(stdscr, y0 + 1, 2, "▌", 1, rail)
        body_w = max(10, w - 5)
        safe_addnstr(stdscr, y0 + 1, 4, ellipsize(message, body_w), body_w, attr("text", "overlay"))
        safe_addnstr(stdscr, y0 + 2, 4, ellipsize(
            f"Press {confirm_key} to confirm — Enter keeps it.", body_w), body_w,
            attr("muted", "overlay"))
        sheet_footer(stdscr, y0, box_h, footer)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return False
        if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            continue
        if ch == curses.KEY_RESIZE:
            continue
        if ch in (confirm_key, confirm_key.upper()):
            return True
        return False


_WK_GROUP_ICONS: Dict[str, str] = {
    "Open": "◈",
    "AI & Study": "✦",
    "Notes & Course": "✎",
    "Due Soon": "★",
}


def _bucket_groups(
    groups: Sequence[Tuple[str, Sequence[Tuple[str, str, str]]]], cols: int
) -> List[List[Tuple[str, Sequence[Tuple[str, str, str]]]]]:
    """Distribute whole groups across columns, keeping each group intact."""
    buckets: List[List[Tuple[str, Sequence[Tuple[str, str, str]]]]] = [[] for _ in range(cols)]
    if len(groups) <= cols:
        for i, grp in enumerate(groups):
            buckets[i].append(grp)
        return buckets
    for grp in groups:
        idx = min(range(cols), key=lambda i: sum(1 + len(items) for _n, items in buckets[i]))
        buckets[idx].append(grp)
    return buckets


def _which_key_layout(
    h: int, w: int, groups: Sequence[Tuple[str, Sequence[Tuple[str, str, str]]]]
) -> Dict[str, Any]:
    cols = 3 if w >= 84 else (2 if w >= 60 else 1)
    inner_w = max(10, w - 4)
    gap = 2
    col_w = max(18, (inner_w - (cols - 1) * gap) // cols)
    buckets = _bucket_groups(groups, cols)
    heights = []
    for bucket in buckets:
        used = sum(1 + len(items) for _n, items in bucket) + max(0, len(bucket) - 1)
        heights.append(used)
    body_rows = max(heights) if heights else 1
    box_h = min(body_rows + 4, max(6, h - 4))
    y0 = max(1, h - 3 - box_h + 1)
    return {
        "cols": cols, "box_w": w, "box_h": box_h, "inner_w": inner_w,
        "col_w": col_w, "y0": y0, "x0": 0, "bottom": y0 + box_h - 1,
        "body_rows": body_rows, "body_cap": max(1, box_h - 4),
        "buckets": buckets, "gap": gap,
    }


def which_key_loop(
    stdscr: Any,
    groups: Sequence[Tuple[str, Sequence[Tuple[str, str, str]]]],
    title: str,
    draw_bg: Callable[[], None],
    dispatch: Callable[[str], None],
    start_index: int = 0,
    footer: str = "Key:Run now   ↑/↓:Move   ←/→:Column   Enter:Run   Esc/Space:Close",
) -> None:
    """Which-Key drawer as a full-bleed bottom sheet (one surface, one gutter)."""
    flat: List[Tuple[str, str, str]] = [item for _g, items in groups for item in items]
    if not flat:
        return
    gutter = max(1, max(len(k) for k, _l, _a in flat))
    idx = max(0, min(start_index, len(flat) - 1))
    row_off = 0
    last_size: Optional[Tuple[int, int]] = None

    while True:
        h, w = stdscr.getmaxyx()
        if (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        lay = _which_key_layout(h, w, groups)
        cols, box_h = lay["cols"], lay["box_h"]
        body_cap = lay["body_cap"]
        col_w, y0 = lay["col_w"], lay["y0"]

        # Entries per column: ("group", name) | ("blank",) | ("item", flat_idx, key, label, aid)
        columns: List[List[Tuple[Any, ...]]] = []
        flat_b: List[Tuple[str, str, str]] = []
        for bucket in lay["buckets"]:
            entries: List[Tuple[Any, ...]] = []
            for g_i, (g_name, items) in enumerate(bucket):
                if g_i:
                    entries.append(("blank",))
                entries.append(("group", g_name))
                for k, lbl, aid in items:
                    entries.append(("item", len(flat_b), k, lbl, aid))
                    flat_b.append((k, lbl, aid))
            columns.append(entries)
        col_first = [
            next((e[1] for e in entries if e[0] == "item"), 0) for entries in columns
        ]

        # Keep the highlighted cell inside the visible window.
        sel_col = sel_row = 0
        for c_i, entries in enumerate(columns):
            for r_i, entry in enumerate(entries):
                if entry[0] == "item" and entry[1] == idx:
                    sel_col, sel_row = c_i, r_i
        if sel_row < row_off:
            row_off = sel_row
        elif sel_row >= row_off + body_cap:
            row_off = sel_row - body_cap + 1
        max_rows = max(len(c) for c in columns) if columns else 0
        row_off = max(0, min(row_off, max(0, max_rows - body_cap)))

        sheet_title = title if title.lstrip().startswith(("◈", "✦", "★", "▸")) else f"◈ {title}"
        draw_sheet(stdscr, y0, box_h, sheet_title, surface="overlay")
        hits = HitRegistry()

        column_x = [2 + c_i * (col_w + lay["gap"]) for c_i in range(cols)]
        for c_i in range(1, cols):
            dx = column_x[c_i] - lay["gap"]
            for ry in range(y0 + 1, y0 + box_h - 3):
                safe_addnstr(stdscr, ry, dx, "│", 1, attr("muted", "overlay"))

        for c_i, entries in enumerate(columns):
            cx = column_x[c_i]
            for vis_i in range(body_cap):
                r_i = row_off + vis_i
                if r_i >= len(entries):
                    break
                entry = entries[r_i]
                ry = y0 + 1 + vis_i
                if entry[0] == "blank":
                    continue
                if entry[0] == "group":
                    g_name = entry[1]
                    g_icon = _WK_GROUP_ICONS.get(g_name, "▸")
                    g_head = f"{g_icon} {g_name} "
                    safe_addnstr(stdscr, ry, cx, ellipsize(g_head, col_w), col_w,
                                 attr("accent", "overlay", bold=True))
                    rem_rule = col_w - len(g_head) - 1
                    if rem_rule > 2:
                        safe_addnstr(stdscr, ry, cx + len(g_head), "─" * rem_rule, rem_rule,
                                     attr("muted", "overlay"))
                    continue
                _tag, fi, key, label, aid = entry
                kdisp = f"[{key}]".ljust(gutter + 2)
                arrow = " → "
                lbl_max = max(4, col_w - len(kdisp) - len(arrow))
                if fi == idx:
                    txt = ellipsize(f"{kdisp}{arrow}{label}", col_w)
                    safe_addnstr(stdscr, ry, cx, txt.ljust(col_w), col_w,
                                 special("sel_focus", bold=True))
                else:
                    safe_addnstr(stdscr, ry, cx, " " * col_w, col_w, attr("text", "overlay"))
                    safe_addnstr(stdscr, ry, cx, kdisp, len(kdisp),
                                 attr("accent", "overlay", bold=True))
                    safe_addnstr(stdscr, ry, cx + len(kdisp), arrow, len(arrow),
                                 attr("muted", "overlay"))
                    safe_addnstr(stdscr, ry, cx + len(kdisp) + len(arrow),
                                 ellipsize(label, lbl_max), lbl_max, attr("text", "overlay"))
                hits.add(ry, cx, 1, col_w, "wk_cell", aid)

        if box_h >= 5:
            sep_y = y0 + box_h - 3
            sep_rule = "├" + "─" * max(0, w - 2) + "┤"
            safe_addnstr(stdscr, sep_y, 0, ellipsize(sep_rule, w), w, attr("muted", "overlay"))

        pos = f"{idx + 1}/{len(flat_b)}" + ("  ↑/↓:scroll" if max_rows > body_cap else "")
        sheet_footer(stdscr, y0, box_h, footer, right=pos)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return
        if ch in ("__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if ch == "__FOCUS_IN__":
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                idx = (idx - 1) % len(flat_b)
            elif is_wheel_down(bstate):
                idx = (idx + 1) % len(flat_b)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    dispatch(str(hit[1]))
                    return
                if not (y0 <= my < y0 + box_h):
                    return
            continue
        if ch in ("\x1b", " ", "?", "q"):
            return
        if ch == curses.KEY_DOWN:
            idx = (idx + 1) % len(flat_b)
            continue
        if ch == curses.KEY_UP:
            idx = (idx - 1) % len(flat_b)
            continue
        if ch in ("\x04", curses.KEY_NPAGE):
            idx = min(len(flat_b) - 1, idx + 5)
            continue
        if ch in ("\x15", curses.KEY_PPAGE):
            idx = max(0, idx - 5)
            continue
        if ch == curses.KEY_HOME:
            idx = 0
            continue
        if ch == curses.KEY_END:
            idx = len(flat_b) - 1
            continue
        if ch in (curses.KEY_RIGHT, "\t"):
            idx = col_first[min(cols - 1, sel_col + 1)]
            row_off = 0
            continue
        if ch in (curses.KEY_LEFT, "SHIFT_TAB"):
            idx = col_first[max(0, sel_col - 1)]
            row_off = 0
            continue
        if ch in ("\n", "\r", curses.KEY_ENTER):
            dispatch(flat_b[idx][2])
            return
        for k, _lbl, aid in flat_b:
            if k != "Enter" and ch == k:
                dispatch(aid)
                return


def pick_theme(
    stdscr: Any,
    current: str,
    draw_bg: Callable[[], None],
    prefs: Dict[str, Any],
    save_prefs: Callable[[Dict[str, Any]], bool],
    *,
    picker: Callable[..., Optional[str]] = theme_picker_loop,
    restore_theme: Callable[[str], str] = init_theme,
    labels: Dict[str, str] = THEME_LABELS,
) -> Tuple[str, str]:
    """Run the shared theme action and return the theme and status for the app."""
    def save(name: str) -> None:
        prefs["theme"] = name
        save_prefs({"theme": name})

    chosen = picker(stdscr, draw_bg, save, current=current)
    if chosen is None:
        return restore_theme(current), "Theme reverted."
    return chosen, f"Theme saved: {labels.get(chosen, chosen)}"
