"""Convert Markdown to styled rows and render previews."""

from __future__ import annotations

import re
import textwrap
from typing import Any, Dict, List, Sequence, Tuple

from .terminal import ellipsize, safe_addnstr
from .theme import attr


CANVAS_HOST_PAT = r"(?:[^\s)\]<>\"']*instructure\.com|canvas\.[a-z0-9.-]+)"
CANVAS_MD_LINK_RE = re.compile(
    rf"\[([^\]]*)\]\((https?://{CANVAS_HOST_PAT}[^\s)]*)\)",
    re.IGNORECASE,
)
CANVAS_RAW_URL_RE = re.compile(
    rf"https?://{CANVAS_HOST_PAT}[^\s)\]<>\"']*",
    re.IGNORECASE,
)
GENERIC_URL_RE = re.compile(r"https?://[^\s)\]<>\"']+", re.IGNORECASE)
MD_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[Open in Canvas\]|\[W?\d+\])")
CITE_RE = re.compile(r"^\[(W?\d+)\]$")


def clean_canvas_urls(text: str) -> Tuple[str, List[str]]:
    """Replace noisy Canvas URLs with an `[Open in Canvas]` badge and return them."""
    urls: List[str] = []

    def _add(u: str) -> str:
        clean_u = u.rstrip(".,;:!?")
        if clean_u and clean_u not in urls:
            urls.append(clean_u)
        return "[Open in Canvas]"

    step1 = CANVAS_MD_LINK_RE.sub(lambda m: _add(m.group(2)), text or "")
    step2 = CANVAS_RAW_URL_RE.sub(lambda m: _add(m.group(0)), step1)
    if not urls:
        for m in GENERIC_URL_RE.finditer(step2):
            u = m.group(0).rstrip(".,;:!?")
            if u and u not in urls:
                urls.append(u)
    return step2, urls


def parse_markdown_spans(line: str, base_style: str = "normal") -> List[Tuple[str, str]]:
    """Split a single Markdown line into [(text, style_role), ...]."""
    out: List[Tuple[str, str]] = []
    pos = 0
    for m in MD_INLINE_RE.finditer(line):
        if m.start() > pos:
            out.append((line[pos:m.start()], base_style))
        tok = m.group(0)
        if tok == "[Open in Canvas]":
            out.append((tok, "badge"))
        elif CITE_RE.match(tok):
            out.append((tok, "cite"))
        elif tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            out.append((tok[2:-2], "bold"))
        elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
            out.append((tok[1:-1], "code"))
        else:
            out.append((tok, base_style))
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], base_style))
    return out or [("", base_style)]


def markdown_rows(text: str, width: int) -> List[Tuple[str, List[Tuple[str, str]]]]:
    """Convert Markdown into wrapped `(plain_text, [(chunk, style)])` display rows."""
    w = max(16, width)
    rows: List[Tuple[str, List[Tuple[str, str]]]] = []
    in_code = False

    for raw in (text or "").splitlines():
        line = raw.rstrip("\r")
        s = line.strip()

        if s.startswith("```"):
            in_code = not in_code
            label = s[3:].strip()
            rule = f"╭─ {label} ─" if (in_code and label) else ("╭──" if in_code else "╰──")
            rows.append(("rule", [(rule[:w], "muted")]))
            continue

        if in_code:
            wrapped = textwrap.wrap(
                line, width=max(8, w - 2), replace_whitespace=False, drop_whitespace=False
            ) or [""]
            for chunk in wrapped:
                rows.append(("code", [("│ ", "muted"), (chunk, "code")]))
            continue

        if not s:
            rows.append(("blank", [("", "normal")]))
            continue

        if re.match(r"^(---+|\*\*\*+|===+)\s*$", s):
            rows.append(("rule", [("─" * min(w, 48), "muted")]))
            continue

        if s.startswith("# "):
            for chunk in textwrap.wrap(s[2:].strip(), width=w) or [""]:
                rows.append(("h1", [(chunk, "h1")]))
            continue
        if s.startswith("## "):
            for chunk in textwrap.wrap(s[3:].strip(), width=w) or [""]:
                rows.append(("h2", [(chunk, "h2")]))
            continue
        if s.startswith("### ") or s.startswith("#### "):
            for chunk in textwrap.wrap(s.lstrip("# ").strip(), width=w) or [""]:
                rows.append(("h3", [(chunk, "h3")]))
            continue

        if s.startswith(">"):
            qtxt = s.lstrip(">").strip()
            for chunk in textwrap.wrap(qtxt, width=max(8, w - 2)) or [""]:
                rows.append(("quote", [("▎ ", "muted")] + parse_markdown_spans(chunk)))
            continue

        bm = re.match(r"^(\s*)([-*•]|\d+\.)\s+(.+)$", line)
        if bm:
            indent_len = min(len(bm.group(1)), 4)
            marker = bm.group(2)
            body = bm.group(3)
            bullet = "•" if marker in ("-", "*", "•") else marker
            lead = " " * indent_len + bullet + " "
            sub = " " * len(lead)
            wrapped = textwrap.wrap(body, width=max(8, w - len(lead))) or [""]
            for idx, chunk in enumerate(wrapped):
                pfx = lead if idx == 0 else sub
                rows.append(("bullet", [(pfx, "bullet")] + parse_markdown_spans(chunk)))
            continue

        for chunk in textwrap.wrap(line, width=w) or [""]:
            rows.append(("text", parse_markdown_spans(chunk)))

    return [("".join(part for part, _style in spans), spans) for _kind, spans in rows]


_STYLE_ROLE: Dict[str, Tuple[str, int]] = {
    # style -> (role, bold)
    "normal": ("text", 0),
    "bold": ("text", 1),
    "h1": ("accent", 1),
    "h2": ("success", 1),
    "h3": ("warn", 1),
    "code": ("accent", 0),
    "code_block": ("accent", 0),
    "cite": ("badge", 1),
    "dim": ("muted", 0),
    "badge": ("badge", 1),
    "bullet": ("accent", 0),
    "quote": ("muted", 0),
    "rule": ("muted", 0),
    "muted": ("muted", 0),
    "meta": ("muted", 0),
}


def style_attr(style: str, surface: str = "base") -> int:
    role, bold = _STYLE_ROLE.get(style, ("text", 0))
    return attr(role, surface, bold=bool(bold))


def render_spans(
    stdscr: Any,
    y: int,
    x: int,
    max_w: int,
    spans: Sequence[Tuple[str, str]],
    surface: str = "base",
    base_style: str = "normal",
) -> None:
    """Render one row of (text, style) spans, clipped to `max_w`."""
    cx = x
    rem = max_w
    for txt, style in spans:
        if rem <= 0:
            break
        chunk = txt[:rem]
        if not chunk:
            continue
        st = style if style in _STYLE_ROLE else base_style
        safe_addnstr(stdscr, y, cx, chunk, rem, style_attr(st, surface))
        cx += len(chunk)
        rem -= len(chunk)


def render_markdown_lines(
    stdscr: Any,
    text: str,
    y: int,
    x: int,
    h: int,
    w: int,
    scroll: int = 0,
    base_pair: int = 0,
    surface: str = "base",
) -> Dict[str, Any]:
    """Render wrapped Markdown into `(y, x, h, w)`; returns total lines + badge rects."""
    if h <= 0 or w <= 0:
        return {"total_lines": 0, "canvas_badge_rects": []}

    rows = markdown_rows(text, max(10, w))
    total = len(rows)
    start = max(0, min(scroll, max(0, total - h)))
    visible = rows[start:start + h]
    badge_rects: List[Tuple[int, int, int, int]] = []

    for row_off, (_kind, spans) in enumerate(visible):
        ry = y + row_off
        cx = x
        rem = w
        for chunk, style in spans:
            if rem <= 0:
                break
            draw_txt = chunk[:rem]
            if not draw_txt:
                continue
            if style == "badge" and draw_txt.startswith("[Open in Canvas]"):
                badge_rects.append((ry, cx, 1, len(draw_txt)))
            role = _STYLE_ROLE.get(style, ("text", 0))[0] if style in _STYLE_ROLE else "text"
            bold = _STYLE_ROLE.get(style, ("text", 0))[1]
            safe_addnstr(stdscr, ry, cx, draw_txt, rem, attr(role, surface, bool(bold)))
            cx += len(draw_txt)
            rem -= len(draw_txt)

    return {"total_lines": total, "canvas_badge_rects": badge_rects}


def render_summary_banner(
    stdscr: Any,
    y: int,
    x: int,
    w: int,
    max_h: int,
    summary_text: str,
    expanded: bool = False,
    collapsed_lines: int = 4,
) -> int:
    """Draw the green AI-summary callout card above the preview; returns rows used.

    This is a virtual overlay: the source document is never modified.
    Uses `callout` surface background and light borders for crisp contrast.
    """
    if w < 8 or max_h < 3:
        return 0
    lines = [ln.strip() for ln in (summary_text or "").splitlines() if ln.strip()]
    if not lines:
        return 0
    visible = lines if expanded else lines[:max(1, collapsed_lines)]
    room = max(1, max_h - 2)
    truncated = len(visible) > room
    if truncated:
        visible = visible[:room]
    box_h = min(max_h, len(visible) + 2)
    if box_h < 3:
        return 0
    fill = attr("text", "callout")
    border = attr("success", "callout", bold=True)
    for ry in range(y, y + box_h):
        safe_addnstr(stdscr, ry, x, " " * w, w, fill)
    title_txt = " ✦ AI Summary "
    top = "╭─" + title_txt + "─" * max(0, w - 3 - len(title_txt)) + "╮"
    safe_addnstr(stdscr, y, x, ellipsize(top, w), w, border)
    inner_w = max(1, w - 4)
    for i, line in enumerate(visible):
        ry = y + 1 + i
        safe_addnstr(stdscr, ry, x, "│ ", 2, border)
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            safe_addnstr(stdscr, ry, x + 2, ellipsize(heading, inner_w), inner_w,
                         attr("success", "callout", bold=True))
        elif line.startswith(("- ", "* ", "• ")):
            safe_addnstr(stdscr, ry, x + 2, "• ", 2, attr("accent", "callout", bold=True))
            if inner_w > 2:
                safe_addnstr(stdscr, ry, x + 4, ellipsize(line[2:].strip(), inner_w - 2),
                             inner_w - 2, attr("text", "callout"))
        else:
            safe_addnstr(stdscr, ry, x + 2, ellipsize(line, inner_w), inner_w,
                         attr("text", "callout"))
        safe_addnstr(stdscr, ry, x + w - 1, "│", 1, border)
    hint = ("╰─ e:collapse · Y:open in Obsidian " if expanded
            else "╰─ e:expand · Y:open in Obsidian ")
    if len(hint) + 3 >= w:
        hint = "╰─ e:collapse · Y:open " if expanded else "╰─ e:expand · Y:open "
    bottom = hint + "─" * max(0, w - len(hint) - 1) + "╯"
    safe_addnstr(stdscr, y + box_h - 1, x, ellipsize(bottom, w), w, border)
    if max_h > box_h:
        safe_addnstr(stdscr, y + box_h, x, " " * w, w, attr("text", "base"))
        return box_h + 1
    return box_h
