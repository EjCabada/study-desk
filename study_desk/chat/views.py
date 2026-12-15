"""Render chat panes and describe their mouse targets."""

from __future__ import annotations

import curses
import datetime
import os
import textwrap
from typing import Any, List, Tuple

from study_desk.vault.summaries import read_cached_summary

from ._ui import ui


def render_markdown_lines(
    text: str,
    width: int,
) -> List[Tuple[str, List[Tuple[str, str]]]]:
    """Shared Markdown renderer (identical styling to Study Desk)."""
    return ui.markdown_rows(text, width)



def build_chat_canvas(width, messages, scope, model, stream=None):
    inner_w = max(18, width - 3)
    lines: List[Tuple[str, List[Tuple[str, str]]]] = []

    if not messages and stream is None:
        lines.append(("empty", [(f"  Welcome to Vault AI ({scope})", "h2")]))
        lines.append(("empty", [("  ─────────────────────────────────────────", "rule")]))
        lines.append(("empty", [("  • Press ", "normal"), ("i", "cite"), (" to ask a question about your notes & transcripts", "normal")]))
        lines.append(("empty", [("  • Press ", "normal"), ("f", "cite"), (" to focus a full transcript, then ", "normal"), ("S", "cite"), (" to summarize", "normal")]))
        lines.append(("empty", [("  • Press ", "normal"), ("w", "cite"), (" to toggle Wikipedia/DDG lookup  • ", "normal"), ("Q", "cite"), (" for Active-Recall Quiz", "normal")]))
        lines.append(("empty", [("  • Press ", "normal"), ("Space", "cite"), (" or ", "normal"), ("?", "cite"), (" for the Which-Key command drawer", "normal")]))
        return lines

    for m in messages:
        is_user = m["role"] == "user"
        ts = datetime.datetime.fromtimestamp(int(m["created_at"])).strftime("%H:%M")
        if is_user:
            hdr_spans = [("┃ ", "h2"), ("▶ You  ", "h2"), (ts, "dim")]
        else:
            mdl = m.get("model") or model
            hdr_spans = [("┃ ", "bullet"), (f"◆ AI · {mdl}  ", "h1"), (ts, "dim")]
        lines.append(("msg_hdr", hdr_spans))

        rendered = render_markdown_lines(m["content"], inner_w)
        for _plain, spans in rendered:
            lines.append(("msg_body", [("┃ ", "h2" if is_user else "dim")] + spans))

        srcs = m.get("sources") or []
        if srcs:
            chip_spans: List[Tuple[str, str]] = [("┃ ", "dim"), ("Sources: ", "dim")]
            for idx, s in enumerate(srcs[:4], 1):
                short_f = os.path.basename(s.get("rel_path", "")) or s.get("citation", "")
                chip_spans.append((f"[{idx}] {short_f}  ", "cite"))
            lines.append(("msg_src", chip_spans))

        webs = m.get("web") or []
        if webs:
            w_spans: List[Tuple[str, str]] = [("┃ ", "dim"), ("Web: ", "dim")]
            for idx, w in enumerate(webs[:3], 1):
                w_spans.append((f"[W{idx}] {w.get('title', '')[:28]}  ", "quote"))
            lines.append(("msg_web", w_spans))

        lines.append(("spacer", [("", "normal")]))

    if stream is not None:
        stream_buf, stream_status, spinner_idx = stream
        spin_ch = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[spinner_idx % 10]
        lines.append(("msg_hdr", [("┃ ", "bullet"), (f"◆ AI · {model}  ", "h1"), (f"{spin_ch} {stream_status}", "code")]))
        if stream_buf:
            for _plain, spans in render_markdown_lines(stream_buf, inner_w):
                lines.append(("msg_body", [("┃ ", "dim")] + spans))
        else:
            lines.append(("msg_body", [("┃ ", "dim"), ("Thinking…", "dim")]))

    return lines


def build_inspector_lines(width, course, file_count, chunk_count, focused_file,
                          cached, sources, web, progress, vault_root):
    w = max(16, width - 1)
    out: List[Tuple[str, int, Any]] = []

    scope = course or "All Vault"
    out.append((f" Scope: {scope}", curses.color_pair(ui.CP_ACCENT) | curses.A_BOLD, None))
    out.append((f" Indexed: {file_count} files / {chunk_count} chunks", curses.color_pair(ui.CP_MUTED), None))

    if focused_file is not None:
        out.append(("", 0, None))
        out.append((" Focused File", curses.color_pair(ui.CP_SUCCESS) | curses.A_BOLD, None))
        for seg in textwrap.wrap(focused_file.rel_path, width=w - 1):
            out.append((f"  {seg}", curses.color_pair(ui.CP_ACCENT), (focused_file.file_path, 1)))
        out.append((f"  {focused_file.word_count:,} words · {len(focused_file.chunks)} chunks", curses.color_pair(ui.CP_MUTED), None))
        if cached and cached[2]:
            out.append(("  ✓ Cached summary ready", curses.color_pair(ui.CP_SUCCESS), (cached[0], 1)))
        else:
            out.append(("  ○ No cached summary (S)", curses.color_pair(ui.CP_WARN), None))

    out.append(("", 0, None))
    out.append((f" Sources ({len(sources)})", curses.color_pair(ui.CP_WARN) | curses.A_BOLD, None))
    if sources:
        for idx, s in enumerate(sources, 1):
            cit = s.get("citation") or s.get("rel_path") or ""
            target = source_target(s, vault_root)
            for seg in textwrap.wrap(f"[{idx}] {cit}", width=w - 2):
                out.append((f"  {seg}", curses.color_pair(ui.CP_ACCENT), target))
    else:
        out.append(("  (none yet)", curses.color_pair(ui.CP_MUTED), None))

    if web:
        out.append(("", 0, None))
        out.append((f" Web ({len(web)})", curses.color_pair(ui.CP_WARN) | curses.A_BOLD, None))
        for idx, wb in enumerate(web, 1):
            for seg in textwrap.wrap(f"[W{idx}] {wb.get('title', '')}", width=w - 2):
                out.append((f"  {seg}", curses.color_pair(ui.CP_ACCENT), None))

    if course:
        comp = progress.get("completed_tasks") or []
        up = progress.get("upcoming_tasks") or []
        out.append(("", 0, None))
        out.append((f" Progress ({course})", curses.color_pair(ui.CP_WARN) | curses.A_BOLD, None))
        out.append((f"  Done: {len(comp)}  |  Open: {len(up)}", curses.A_NORMAL, None))
        for t in up[:4]:
            lbl = f"  [ ] {t['title']}" + (f" ({t['due']})" if t.get("due") else "")
            out.append((lbl[:w], curses.color_pair(ui.CP_MUTED), None))

    return out



def source_target(source, vault_root):
    path = source.get("file_path")
    if not path and source.get("rel_path"):
        candidate = os.path.join(vault_root, source["rel_path"])
        if os.path.isfile(candidate):
            path = candidate
    return (path, int(source.get("start_line") or 1)) if path else None


def source_candidates(focused_file, sources, vault_root):
    opts: List[Tuple[str, Tuple[str, int]]] = []
    seen_targets = set()

    if focused_file is not None and os.path.isfile(focused_file.file_path):
        opts.append((f"[Focused] {focused_file.rel_path}", (focused_file.file_path, 1)))
        seen_targets.add((focused_file.file_path, 1))
        cached = read_cached_summary(focused_file.file_path)
        if cached and os.path.isfile(cached[0]):
            opts.append((f"[Summary] {os.path.basename(cached[0])}", (cached[0], 1)))
            seen_targets.add((cached[0], 1))

    for idx, s in enumerate(sources, 1):
        target = source_target(s, vault_root)
        if target and target not in seen_targets and os.path.isfile(target[0]):
            seen_targets.add(target)
            opts.append((f"[{idx}] {s.get('citation') or os.path.basename(target[0])}", target))
    return opts


def pane_bounds(height: int, width: int, show_left: bool, show_right: bool):
    """Map each visible pane to its body rectangle (top, left, height, width)."""
    left = max(20, min(28, width // 5)) if show_left else 0
    right_visible = show_right and (width >= 92 or (not show_left and width >= 68))
    right = max(22, min(34, width // 4)) if right_visible else 0
    middle = max(24, width - left - right - bool(left) - bool(right))
    middle_x = left + bool(left)
    body_height = max(1, height - 4)
    bounds = {}
    if left:
        bounds[0] = (2, 0, body_height, left)
    bounds[1] = (2, middle_x, body_height, middle)
    if right:
        bounds[2] = (2, middle_x + middle + 1, body_height, right)
    return bounds


def scroll_offset(offset: int, rows: int, height: int, follow: bool = False) -> int:
    limit = max(0, rows - height)
    return limit if follow else max(0, min(offset, limit))


def mouse_target(bounds, hits, pane, y, x, bstate):
    if ui.is_wheel_up(bstate) or ui.is_wheel_down(bstate):
        hovered = ui.hovered_pane(bounds, y, x, pane)
        return "scroll", (hovered, -1 if ui.is_wheel_up(bstate) else 1)
    return hits.hit(y, x) if ui.is_left_click(bstate) else None


def draw_header(screen, width, scope, focus_path, web, thinking, model, backend_label):
    focus = f" │ Focus: {os.path.basename(focus_path)}" if focus_path else ""
    web_badge = " │ Web:ON" if web else ""
    title = f" VAULT AI · {scope}{focus} · {model} │ think:{thinking}{web_badge}"
    ui.safe_addnstr(screen, 0, 0, " " * (width - 1), width - 1, ui.special("header"))
    ui.safe_addnstr(screen, 0, 0, title, width - 1, ui.special("header", bold=True))
    if backend_label and len(backend_label) + 3 < width:
        badge = f" {backend_label}"
        ui.safe_addnstr(screen, 0, width - len(badge) - 1, badge,
                        len(badge), ui.special("header_accent"))


def draw_pane_headers(screen, bounds, hits, pane, title, chat_filter):
    saved = " Saved Chats" + (f" /{chat_filter}" if chat_filter else "")
    titles = (saved, f" {title}", " Context & Sources")
    for number, (top, x, height, width) in bounds.items():
        surface = "panel" if number == 0 else "base"
        for y in range(top - 1, top + height):
            if number == 0:
                ui.safe_addnstr(screen, y, x, " " * width, width, ui.attr("text", surface))
            if x:
                ui.safe_addnstr(screen, y, x - 1, "│", 1, ui.attr("muted", "base"))
        attr = ui.special("tab_active", bold=True) if pane == number else ui.attr("muted", surface)
        ui.safe_addnstr(screen, top - 1, x, titles[number].ljust(width), width, attr)
        hits.add(top - 1, x, 1, width, "focus_pane", number)


def draw_history(screen, bounds, hits, sessions, offset, selected, active_id, focused):
    top, x, height, width = bounds
    sidebar_attr = ui.attr("text", "panel")
    if not sessions:
        ui.safe_addnstr(screen, top, x + 1, "(no saved chats)", width - 1, sidebar_attr)
    for idx, session in enumerate(sessions[offset:offset + height], offset):
        pin = "★ " if session["pinned"] else ""
        course = f"[{session['course']}] " if session.get("course") else ""
        count = f" ({session['msg_count']})"
        avail = max(4, width - len(pin) - len(course) - len(count) - 2)
        title = session["title"]
        if len(title) > avail:
            title = title[:avail - 1] + "…"
        row = f" {pin}{course}{title}{count}"
        if idx == selected and focused:
            attr = ui.special("sel_focus", bold=True)
        elif int(session["id"]) == active_id:
            attr = ui.special("sel_idle", bold=True)
        elif idx == selected:
            attr = ui.special("sel_idle")
        else:
            attr = sidebar_attr
        y = top + idx - offset
        ui.safe_addnstr(screen, y, x, row.ljust(width), width, attr)
        hits.add(y, x, 1, width, "select_chat", idx)


COMPOSER_HEIGHT = 3


def draw_transcript(screen, bounds, rows, offset):
    top, x, height, width = bounds
    for y, (_, spans) in enumerate(rows[offset:offset + height], top):
        ui.render_spans(screen, y, x + 1, width - 1, spans)


def draw_composer(screen, bounds, text, cursor, composing):
    y, x, height, width = bounds
    title = "Ask · Enter:Send · Esc:Close" if composing else "Ask"
    ui.draw_box(screen, y, x, height, width, title, surface="overlay",
                border_role="accent" if composing else "muted")
    inner = max(4, width - 2)
    if composing:
        avail = max(1, inner - 3)
        cur = max(0, min(cursor, len(text)))
        start = max(0, cur - avail + 1)
        visible = text[start:start + avail]
        ui.safe_addnstr(screen, y + 1, x + 1, ui.ellipsize(f"› {visible}", inner), inner,
                        ui.attr("text", "overlay", bold=True))
        return y + 1, min(x + width - 2, x + 3 + cur - start)
    body = ui.ellipsize(f"› {text}", inner) if text.strip() else " › press i to ask, or Enter"
    ui.safe_addnstr(screen, y + 1, x + 1, body, inner, ui.attr("muted", "overlay"))
    return y + 1, x + 1


def draw_inspector(screen, bounds, hits, rows, offset):
    top, x, height, width = bounds
    for y, (text, attr, source) in enumerate(rows[offset:offset + height], top):
        ui.safe_addnstr(screen, y, x + 1, text, width - 1, attr)
        if source is not None:
            hits.add(y, x + 1, 1, width - 1, "open_insp_source", source)


def draw_footer(screen, hints, panes, status, chat_filter, composer_cursor):
    if chat_filter is not None:
        status = f" Filter chats: /{chat_filter}"
        h, w = screen.getmaxyx()
        cursor = h - 1, min(w - 2, len(status))
    elif composer_cursor is not None:
        status = " Ask  ·  Enter:Send   Esc:Close   ↑/↓:History"
        cursor = composer_cursor
    else:
        cursor = None
    ui.draw_bottom_bars(
        screen, hints, status, active_input=chat_filter is not None,
        right_status=f"panes {'·'.join(str(p + 1) for p in panes)}",
    )
    if cursor is not None:
        curses.curs_set(1)
        try:
            screen.move(*cursor)
        except curses.error:
            pass
