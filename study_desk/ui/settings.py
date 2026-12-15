"""Settings display, detection actions, and field editors."""

from __future__ import annotations

import curses
import os
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from study_desk.config.detection import detect_ai_models, detect_todos_db, detect_vault_dir
from study_desk.config.paths import compact_home, expand_home
from study_desk.config.prefs import (
    CLASS_PAGE_CHOICES, CLASS_PREVIEW_CHOICES, DEFAULT_CLASS_PAGE_SIZE,
    DEFAULT_CLASS_PREVIEW_LIMIT, DEFAULT_DUE_PREVIEW_LIMIT, DEFAULT_OPEN_MODE,
    DUE_PREVIEW_CHOICES, OPEN_MODES, OS_HOOK_KEYS, PATH_PREFS, TOGGLE_VALUES,
    _norm_limit, _norm_toggle,
)
from study_desk.integrations.desktop import detect_os_hooks
from study_desk.integrations.documents import OPEN_MODE_LABELS

from .terminal import (
    HitRegistry, VimNav, ellipsize, is_left_click, is_wheel_down,
    is_wheel_up, prompt_input, read_key, safe_addnstr,
)
from .theme import attr, special
from .widgets import draw_sheet, draw_sheet_geometry, picker_loop, sheet_footer, sheet_origin


OS_HOOK_LABELS: Dict[str, str] = {
    "sketchybar": "SketchyBar Trigger",
    "reminders": "Apple Reminders Bridge",
    "windowing": "Ghostty / AeroSpace Windowing",
}
SETTINGS_FIELDS: Tuple[Tuple[str, str, str], ...] = (
    ("vault_dir", "Vault Directory (Classes/)", "path"),
    ("todos_db", "Todos Database", "path"),
    ("ai_model", "AI Model", "model"),
    ("open_mode", "Default Open Mode", "choice"),
    ("sketchybar", OS_HOOK_LABELS["sketchybar"], "toggle"),
    ("reminders", OS_HOOK_LABELS["reminders"], "toggle"),
    ("windowing", OS_HOOK_LABELS["windowing"], "toggle"),
    ("class_preview_limit", "Class Section Preview", "int_choice"),
    ("class_page_size", "Load-More Step Size", "int_choice"),
    ("due_preview_limit", "Due Soon Initial Limit", "int_choice"),
)


def setting_display(
    prefs: Dict[str, Any], key: str, *,
    detect_hooks: Callable[[], Dict[str, bool]] = detect_os_hooks,
) -> str:
    value = prefs.get(key)
    if key in PATH_PREFS:
        return compact_home(str(value or ""))
    if key == "ai_model":
        return str(value or "(auto / backend default)")
    if key == "open_mode":
        mode = str(value or DEFAULT_OPEN_MODE)
        return f"{mode} · {OPEN_MODE_LABELS.get(mode, mode)}"
    if key in OS_HOOK_KEYS:
        setting = _norm_toggle(value)
        detected = detect_hooks().get(key, False)
        state = "detected" if detected else "not found"
        return f"{setting} · {state}"
    if key in ("class_preview_limit", "class_page_size", "due_preview_limit"):
        defaults = {
            "class_preview_limit": DEFAULT_CLASS_PREVIEW_LIMIT,
            "class_page_size": DEFAULT_CLASS_PAGE_SIZE,
            "due_preview_limit": DEFAULT_DUE_PREVIEW_LIMIT,
        }
        return f"{_norm_limit(value, defaults[key])} items"
    return str(value or "")


def apply_auto_detect(
    prefs: Dict[str, Any], key: str, *,
    detect_vault: Callable[[], str] = detect_vault_dir,
    detect_db: Callable[[], str] = detect_todos_db,
    detect_models: Callable[[], List[Dict[str, str]]] = detect_ai_models,
    detect_hooks: Callable[[], Dict[str, bool]] = detect_os_hooks,
) -> str:
    """Auto-detect exactly one field; never touches any other chosen path."""
    if key == "vault_dir":
        prefs["vault_dir"] = detect_vault()
        return f"Vault -> {compact_home(prefs['vault_dir'])}"
    if key == "todos_db":
        prefs["todos_db"] = detect_db()
        return f"Todos DB -> {compact_home(prefs['todos_db'])}"
    if key == "ai_model":
        models = detect_models()
        if models:
            prefs["ai_model"] = models[0]["value"]
            return f"AI model -> {models[0]['value']}"
        return "No cached HF/MLX or Ollama models found."
    if key == "open_mode":
        prefs["open_mode"] = DEFAULT_OPEN_MODE
        return f"Open mode -> {DEFAULT_OPEN_MODE}"
    if key in OS_HOOK_KEYS:
        prefs[key] = "auto"
        detected = detect_hooks().get(key, False)
        return f"{OS_HOOK_LABELS.get(key, key)} -> auto ({'detected' if detected else 'not found'})"
    if key == "class_preview_limit":
        prefs[key] = DEFAULT_CLASS_PREVIEW_LIMIT
        return f"Class Section Preview -> {DEFAULT_CLASS_PREVIEW_LIMIT} items"
    if key == "class_page_size":
        prefs[key] = DEFAULT_CLASS_PAGE_SIZE
        return f"Load-More Step Size -> {DEFAULT_CLASS_PAGE_SIZE} items"
    if key == "due_preview_limit":
        prefs[key] = DEFAULT_DUE_PREVIEW_LIMIT
        return f"Due Soon Initial Limit -> {DEFAULT_DUE_PREVIEW_LIMIT} items"
    return ""


def _dir_entries(path: str, mode: str) -> List[Tuple[str, str, str]]:
    """Return [(kind, name, full_path)] with `..`/use-folder rows first."""
    rows: List[Tuple[str, str, str]] = []
    parent = os.path.dirname(os.path.abspath(path))
    if mode == "dir":
        rows.append(("use", "[ ✓ Use this folder ]", path))
    if parent and parent != path:
        rows.append(("up", "[ .. ]", parent))
    dirs: List[str] = []
    files: List[str] = []
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            if name.startswith("."):
                continue
            full = os.path.join(path, name)
            if os.path.isdir(full):
                dirs.append(name)
            elif mode == "file" and os.path.isfile(full):
                files.append(name)
    except OSError:
        pass
    for name in dirs:
        rows.append(("dir", name + "/", os.path.join(path, name)))
    for name in files:
        rows.append(("file", name, os.path.join(path, name)))
    return rows


def _path_preview(path: str, kind: str, max_lines: int = 18) -> List[str]:
    if kind == "file" or (kind == "file" and os.path.isfile(path)):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = []
                for i, ln in enumerate(f):
                    if i >= max_lines:
                        lines.append("…")
                        break
                    lines.append(ln.rstrip("\n"))
            return lines or ["(empty file)"]
        except OSError:
            return ["(unreadable file)"]
    rows = []
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            if name.startswith("."):
                continue
            full = os.path.join(path, name)
            rows.append(("▸ " if os.path.isdir(full) else "  ") + name + ("/" if os.path.isdir(full) else ""))
            if len(rows) >= max_lines:
                rows.append("…")
                break
    except OSError:
        return ["(unreadable directory)"]
    return rows or ["(empty directory)"]


def path_picker_loop(
    stdscr: Any,
    start: str = "~",
    draw_bg: Optional[Callable[[], None]] = None,
    mode: str = "dir",
    title: str = "Select Folder",
) -> Optional[str]:
    """Inline file/folder browser with a live-ish contents preview.

    Enter on a directory navigates into it; Ctrl-S (dir mode) selects the
    current folder; typing filters the visible entries. Esc cancels.
    """
    start_path = expand_home(start) or os.path.expanduser("~")
    cwd = start_path if os.path.isdir(start_path) else os.path.dirname(start_path)
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")
    query = ""
    sel = 0
    scroll = 0
    last_size: Optional[Tuple[int, int]] = None
    curses.curs_set(1)
    try:
        while True:
            raw_entries = _dir_entries(cwd, mode)
            entries = [e for e in raw_entries if not query or query.lower() in e[1].lower()]
            if not entries:
                entries = []
            sel = max(0, min(sel, max(0, len(entries) - 1)))
            h, w = stdscr.getmaxyx()
            if draw_bg is not None and (h, w) != last_size:
                draw_bg()
                last_size = (h, w)
            box_h = draw_sheet_geometry(h, max(12, int(h * 0.6)), min_h=10)
            y0 = sheet_origin(h, box_h)
            list_rows = max(3, box_h - 5)
            list_w = max(24, min(max(24, w // 3), w - 26))
            div_x = 1 + list_w
            prev_w = max(10, w - div_x - 2)
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + list_rows:
                scroll = sel - list_rows + 1

            draw_sheet(stdscr, y0, box_h, f"{title} · {compact_home(cwd)}", surface="overlay")
            prompt = f" > {query}▏"
            safe_addnstr(stdscr, y0 + 1, 1, ellipsize(prompt, list_w), list_w,
                         attr("accent", "overlay", bold=True))
            hint = " Ctrl-S:use this folder " if mode == "dir" else " Enter:select file "
            if len(prompt) + len(hint) + 4 < w:
                safe_addnstr(stdscr, y0 + 1, 1 + len(prompt), hint, len(hint),
                             attr("muted", "overlay"))
            rule = "├" + "─" * list_w + "┬" + "─" * prev_w + "┤"
            safe_addnstr(stdscr, y0 + 2, 0, rule[:w], w, attr("muted", "overlay"))
            for ri in range(list_rows):
                ry = y0 + 3 + ri
                safe_addnstr(stdscr, ry, div_x, "│", 1, attr("muted", "overlay"))
                idx = scroll + ri
                if idx >= len(entries):
                    continue
                kind, name, full = entries[idx]
                is_sel = idx == sel
                row = ellipsize(f" {name}", list_w).ljust(list_w)
                if is_sel:
                    safe_addnstr(stdscr, ry, 1, row, list_w, special("sel_focus", bold=True))
                else:
                    role = "accent" if kind in ("dir", "up", "use") else "text"
                    safe_addnstr(stdscr, ry, 1, row, list_w, attr(role, "overlay"))
            prev_lines: List[str] = []
            if entries:
                kind, _name, full = entries[sel]
                if kind == "use":
                    prev_lines = _path_preview(cwd, "dir")
                else:
                    prev_lines = _path_preview(full, kind)
            else:
                prev_lines = ["(no matching entries)"]
            for ri, line in enumerate(prev_lines[:list_rows]):
                style = attr("text", "overlay")
                safe_addnstr(stdscr, y0 + 3 + ri, div_x + 2, ellipsize(line, prev_w - 2),
                             max(1, prev_w - 2), style)
            foot = ("Enter:Open   ^S:Use folder   ^H:Up   Esc:Cancel" if mode == "dir"
                    else "Enter:Select file   ^H:Up   Esc:Cancel")
            count = f"{len(entries)}"
            sheet_footer(stdscr, y0, box_h, foot, right=count)
            try:
                stdscr.move(y0 + 1, min(w - 2, 3 + len(query)))
            except curses.error:
                pass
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
                    sel = min(max(0, len(entries) - 1), sel + 1)
                elif is_left_click(bstate):
                    if y0 + 3 <= my < y0 + 3 + list_rows:
                        idx = scroll + (my - (y0 + 3))
                        if 0 <= idx < len(entries):
                            sel = idx
                            kind, _name, full = entries[idx]
                            if kind == "use":
                                return cwd
                            if kind == "up":
                                cwd = full
                                query = ""
                                sel = scroll = 0
                            elif kind == "dir":
                                cwd = full
                                query = ""
                                sel = scroll = 0
                            elif kind == "file" and mode == "file":
                                return full
                continue
            if ch == "\x1b":
                return None
            if ch == "\x13":  # Ctrl-S
                return cwd
            if ch == "\x08":  # Ctrl-H
                parent = os.path.dirname(os.path.abspath(cwd))
                if parent and parent != cwd:
                    cwd = parent
                    query = ""
                    sel = scroll = 0
                continue
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                if query:
                    query = query[:-1]
                    sel = scroll = 0
                else:
                    parent = os.path.dirname(os.path.abspath(cwd))
                    if parent and parent != cwd:
                        cwd = parent
                        sel = scroll = 0
                continue
            if ch == "\x15":
                query = ""
                sel = scroll = 0
                continue
            if ch in ("\n", "\r", curses.KEY_ENTER):
                if not entries:
                    continue
                kind, _name, full = entries[sel]
                if kind == "use":
                    return cwd
                if kind == "up":
                    cwd = full
                    query = ""
                    sel = scroll = 0
                    continue
                if kind == "dir":
                    cwd = full
                    query = ""
                    sel = scroll = 0
                    continue
                if kind == "file" and mode == "file":
                    return full
                continue
            if ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(entries) - 1), sel + 1)
            elif ch == curses.KEY_PPAGE:
                sel = max(0, sel - list_rows)
            elif ch == curses.KEY_NPAGE:
                sel = min(max(0, len(entries) - 1), sel + list_rows)
            elif ch == curses.KEY_HOME:
                sel = 0
            elif ch == curses.KEY_END:
                sel = max(0, len(entries) - 1)
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                sel = scroll = 0
    finally:
        curses.curs_set(0)


def model_picker_loop(
    stdscr: Any,
    models: Sequence[Dict[str, str]],
    draw_bg: Optional[Callable[[], None]] = None,
    current: str = "",
    title: str = "Select AI Model",
    *,
    detect_models: Callable[[], List[Dict[str, str]]] = detect_ai_models,
) -> Optional[str]:
    """Searchable local-model picker (HF/MLX cache + Ollama tags)."""
    rows = list(models)
    query = ""
    sel = 0
    scroll = 0
    last_size: Optional[Tuple[int, int]] = None
    curses.curs_set(1)
    try:
        while True:
            filtered = [m for m in rows if not query or query.lower() in (
                m.get("label", "") + " " + m.get("value", "") + " " + m.get("source", "")
            ).lower()]
            sel = max(0, min(sel, max(0, len(filtered) - 1)))
            h, w = stdscr.getmaxyx()
            if draw_bg is not None and (h, w) != last_size:
                draw_bg()
                last_size = (h, w)
            box_h = draw_sheet_geometry(h, max(10, min(len(filtered) + 2, int(h * 0.6))), min_h=9)
            y0 = sheet_origin(h, box_h)
            body = max(2, box_h - 5)
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + body:
                scroll = sel - body + 1
            draw_sheet(stdscr, y0, box_h, title, surface="overlay")
            prompt = f" > {query}▏"
            safe_addnstr(stdscr, y0 + 1, 1, ellipsize(prompt, max(10, w - 4)), max(10, w - 4),
                         attr("accent", "overlay", bold=True))
            rule = "├" + "─" * max(1, w - 2) + "┤"
            safe_addnstr(stdscr, y0 + 2, 0, rule[:w], w, attr("muted", "overlay"))
            if not filtered:
                safe_addnstr(stdscr, y0 + 3, 2, " no cached models — type a model id and press Enter",
                             max(1, w - 4), attr("muted", "overlay"))
            for ri in range(body):
                idx = scroll + ri
                if idx >= len(filtered):
                    break
                model = filtered[idx]
                label = model.get("label") or model.get("value") or ""
                source = model.get("source", "")
                mark = "● " if model.get("value") == current else "  "
                row = f" {mark}{label}"
                is_sel = idx == sel
                if is_sel:
                    txt = ellipsize(row + ("  " + source if source else ""), w - 2)
                    safe_addnstr(stdscr, y0 + 3 + ri, 1, txt.ljust(w - 2), w - 2,
                                 special("sel_focus", bold=True))
                else:
                    safe_addnstr(stdscr, y0 + 3 + ri, 1, ellipsize(row, max(4, w - 16)),
                                 max(4, w - 16), attr("text", "overlay"))
                    if source:
                        safe_addnstr(stdscr, y0 + 3 + ri, max(2, w - 13),
                                     ellipsize(source, 11), 11, attr("muted", "overlay"))
            sheet_footer(stdscr, y0, box_h, "Enter:Select   ↑/↓:Move   Esc:Cancel",
                         right=f"{len(filtered)}")
            try:
                stdscr.move(y0 + 1, min(w - 2, 3 + len(query)))
            except curses.error:
                pass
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
                    sel = min(max(0, len(filtered) - 1), sel + 1)
                elif is_left_click(bstate) and y0 + 3 <= my < y0 + 3 + body:
                    idx = scroll + (my - (y0 + 3))
                    if 0 <= idx < len(filtered):
                        return filtered[idx].get("value") or filtered[idx].get("label")
                continue
            if ch == "\x1b":
                return None
            if ch in ("\n", "\r", curses.KEY_ENTER):
                if filtered:
                    return filtered[sel].get("value") or filtered[sel].get("label")
                if query.strip():
                    return query.strip()
                continue
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                query = query[:-1]
                sel = scroll = 0
                continue
            if ch == "\x15":
                query = ""
                sel = scroll = 0
                continue
            if ch == "\x12":  # Ctrl-R refresh
                rows = detect_models()
                sel = scroll = 0
                continue
            if ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(filtered) - 1), sel + 1)
            elif ch == curses.KEY_PPAGE:
                sel = max(0, sel - body)
            elif ch == curses.KEY_NPAGE:
                sel = min(max(0, len(filtered) - 1), sel + body)
            elif ch == curses.KEY_HOME:
                sel = 0
            elif ch == curses.KEY_END:
                sel = max(0, len(filtered) - 1)
            elif ch == "\t" and filtered:
                return filtered[sel].get("value") or filtered[sel].get("label")
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                sel = scroll = 0
    finally:
        curses.curs_set(0)


_INT_CHOICE_MAP: Dict[str, Tuple[int, Tuple[int, ...]]] = {
    "class_preview_limit": (DEFAULT_CLASS_PREVIEW_LIMIT, CLASS_PREVIEW_CHOICES),
    "class_page_size": (DEFAULT_CLASS_PAGE_SIZE, CLASS_PAGE_CHOICES),
    "due_preview_limit": (DEFAULT_DUE_PREVIEW_LIMIT, DUE_PREVIEW_CHOICES),
}


def settings_loop(
    stdscr: Any,
    prefs: Dict[str, Any],
    draw_bg: Optional[Callable[[], None]] = None,
    on_save: Optional[Callable[[Dict[str, Any]], None]] = None,
    title: str = "Settings",
    *,
    fields: Sequence[Tuple[str, str, str]] = SETTINGS_FIELDS,
    display: Callable[[Dict[str, Any], str], str] = setting_display,
    auto_detect: Callable[[Dict[str, Any], str], str] = apply_auto_detect,
    detect_models: Callable[[], List[Dict[str, str]]] = detect_ai_models,
    pick_path: Callable[..., Optional[str]] = path_picker_loop,
    pick_model: Callable[..., Optional[str]] = model_picker_loop,
    pick_option: Callable[..., Any] = picker_loop,
    prompt: Callable[..., Optional[str]] = prompt_input,
) -> Dict[str, Any]:
    """Full-bleed Settings sheet with per-field auto-detect and live persistence."""
    state = dict(prefs)
    sel = 0
    scroll = 0
    status = "Changes save immediately · a auto-detects only the current field"
    last_size: Optional[Tuple[int, int]] = None
    while True:
        h, w = stdscr.getmaxyx()
        if draw_bg is not None and (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        box_h = draw_sheet_geometry(h, len(fields) + 3, min_h=10)
        y0 = sheet_origin(h, box_h)
        body_cap = max(1, box_h - 4)
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + body_cap:
            scroll = sel - body_cap + 1
        scroll = max(0, min(scroll, max(0, len(fields) - body_cap)))

        draw_sheet(stdscr, y0, box_h, title, surface="overlay")
        hits = HitRegistry()
        safe_addnstr(stdscr, y0 + 1, 2,
                     ellipsize("Per-field Auto-detect · Esc closes · changes persist to ui.json", w - 4),
                     max(1, w - 4), attr("muted", "overlay"))
        for vis_i in range(body_cap):
            i = scroll + vis_i
            if i >= len(fields):
                break
            key, label, kind = fields[i]
            ry = y0 + 2 + vis_i
            if ry >= y0 + box_h - 2:
                break
            is_sel = i == sel
            value = display(state, key)
            avail = max(4, w - 4)
            badge = f" {value} "
            badge_w = min(len(badge), max(4, avail // 2))
            label_w = max(1, avail - badge_w - 2)
            if is_sel:
                row = ellipsize(f" {label}  {value}", avail).ljust(avail)
                safe_addnstr(stdscr, ry, 1, row, avail, special("sel_focus", bold=True))
            else:
                safe_addnstr(stdscr, ry, 1, ellipsize(f" {label}", label_w), label_w,
                             attr("text", "overlay"))
                safe_addnstr(stdscr, ry, max(2, w - badge_w - 1), ellipsize(badge, badge_w),
                             badge_w, attr("muted", "overlay"))
            hits.add(ry, 1, 1, avail, "setting_row", i)
        right_txt = f"{sel + 1}/{len(fields)} · {status}" if len(fields) > body_cap else status
        sheet_footer(stdscr, y0, box_h,
                     "Enter:Edit   a:Auto-detect this   Space:Toggle   e:Type path   Esc:Close",
                     right=right_txt)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return state
        if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                sel = max(0, sel - 1)
            elif is_wheel_down(bstate):
                sel = min(len(fields) - 1, sel + 1)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    sel = int(hit[1])
            continue
        if ch in ("\x1b", "q"):
            return state
        nav = VimNav().feed_vim(ch)
        if nav == "up":
            sel = max(0, sel - 1)
            continue
        if nav == "down":
            sel = min(len(fields) - 1, sel + 1)
            continue
        if nav == "top":
            sel = 0
            continue
        if nav == "bottom":
            sel = len(fields) - 1
            continue

        key, label, kind = fields[sel]
        changed = False
        if ch == "a":
            msg = auto_detect(state, key)
            if msg:
                status = msg
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
        if ch == "e" and kind == "path":
            typed = prompt(stdscr, f" {label}: ", initial=state.get(key, ""))
            last_size = None
            if typed:
                state[key] = expand_home(typed)
                status = f"{label} -> {compact_home(state[key])}"
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
        if ch == " ":
            if kind == "toggle":
                cur = _norm_toggle(state.get(key))
                state[key] = TOGGLE_VALUES[(TOGGLE_VALUES.index(cur) + 1) % len(TOGGLE_VALUES)]
                status = f"{label} -> {state[key]}"
                changed = True
            elif kind == "choice":
                modes = list(OPEN_MODES)
                cur = str(state.get(key) or DEFAULT_OPEN_MODE)
                state[key] = modes[(modes.index(cur) + 1) % len(modes)] if cur in modes else modes[0]
                status = f"{label} -> {state[key]}"
                changed = True
            elif kind == "int_choice":
                default_v, choices = _INT_CHOICE_MAP[key]
                cur_v = _norm_limit(state.get(key), default_v)
                state[key] = choices[(choices.index(cur_v) + 1) % len(choices)] if cur_v in choices else choices[0]
                status = f"{label} -> {state[key]} items"
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
        if ch in ("\n", "\r", curses.KEY_ENTER):
            if kind == "path":
                cur = expand_home(state.get(key, ""))
                start = cur if os.path.isdir(cur) else os.path.dirname(cur)
                mode = "file" if key == "todos_db" else "dir"
                picked = pick_path(stdscr, start, draw_bg, mode=mode,
                                          title=f"Select {label}")
                last_size = None
                if picked:
                    state[key] = expand_home(picked)
                    status = f"{label} -> {compact_home(state[key])}"
                    changed = True
            elif kind == "model":
                picked = pick_model(stdscr, detect_models(),
                                           draw_bg=draw_bg, current=state.get(key, ""),
                                           title="Select AI Model")
                last_size = None
                if picked:
                    state[key] = picked
                    status = f"AI model -> {picked}"
                    changed = True
            elif kind == "choice":
                options = [(OPEN_MODE_LABELS.get(m, m), m) for m in OPEN_MODES]
                picked = pick_option(stdscr, "Default Open Mode", options,
                                     draw_bg=draw_bg,
                                     footer="↑/↓:Select   Enter:Confirm   Esc:Cancel")
                last_size = None
                if picked:
                    state[key] = picked
                    status = f"{label} -> {picked}"
                    changed = True
            elif kind == "int_choice":
                _default_v, choices = _INT_CHOICE_MAP[key]
                options = [(f"{n} items", n) for n in choices]
                picked = pick_option(stdscr, label, options,
                                     draw_bg=draw_bg,
                                     footer="↑/↓:Select   Enter:Confirm   Esc:Cancel")
                last_size = None
                if picked is not None:
                    state[key] = int(picked)
                    status = f"{label} -> {picked} items"
                    changed = True
            elif kind == "toggle":
                cur = _norm_toggle(state.get(key))
                state[key] = TOGGLE_VALUES[(TOGGLE_VALUES.index(cur) + 1) % len(TOGGLE_VALUES)]
                status = f"{label} -> {state[key]}"
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
