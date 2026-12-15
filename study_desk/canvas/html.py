"""Convert Canvas description and syllabus HTML to Markdown."""

from __future__ import annotations

import html
from html.parser import HTMLParser
import re
from typing import List, Optional, Tuple


class _HTMLToMarkdownParser(HTMLParser):
    """Lightweight stdlib HTML -> Markdown converter for Canvas X-ALT-DESC & syllabi."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.skip_depth = 0
        self.in_pre = False
        self.in_code = False
        self.list_stack: List[Tuple[str, int]] = []
        self.link_stack: List[Tuple[str, List[str]]] = []
        self.table_row_cells: List[str] = []
        self.in_table_cell = False
        self.cell_buf: List[str] = []

    def _emit(self, text: str) -> None:
        if self.in_table_cell:
            self.cell_buf.append(text)
        elif self.link_stack:
            self.link_stack[-1][1].append(text)
        else:
            self.out.append(text)

    def _ensure_blank_line(self) -> None:
        joined = "".join(self.out)
        if not joined:
            return
        if joined.endswith("\n\n"):
            return
        if joined.endswith("\n"):
            self.out.append("\n")
        else:
            self.out.append("\n\n")

    def _ensure_newline(self) -> None:
        joined = "".join(self.out)
        if joined and not joined.endswith("\n"):
            self.out.append("\n")

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "head"):
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._ensure_blank_line()
            level = int(t[1])
            self._emit("#" * level + " ")
        elif t in ("p", "div", "section", "article"):
            self._ensure_blank_line()
        elif t == "br":
            self._emit("\n")
        elif t == "hr":
            self._ensure_blank_line()
            self._emit("---\n\n")
        elif t == "blockquote":
            self._ensure_blank_line()
            self._emit("> ")
        elif t == "ul":
            self._ensure_newline()
            self.list_stack.append(("ul", 0))
        elif t == "ol":
            self._ensure_newline()
            self.list_stack.append(("ol", 0))
        elif t == "li":
            self._ensure_newline()
            indent = "  " * max(0, len(self.list_stack) - 1)
            if self.list_stack and self.list_stack[-1][0] == "ol":
                kind, cnt = self.list_stack[-1]
                cnt += 1
                self.list_stack[-1] = (kind, cnt)
                self._emit(f"{indent}{cnt}. ")
            else:
                self._emit(f"{indent}- ")
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t == "pre":
            self._ensure_blank_line()
            self.in_pre = True
            self._emit("```\n")
        elif t == "code":
            if not self.in_pre:
                self.in_code = True
                self._emit("`")
        elif t == "a":
            href = attr_map.get("href", "").strip()
            self.link_stack.append((href, []))
        elif t == "tr":
            self.table_row_cells = []
        elif t in ("td", "th"):
            self.in_table_cell = True
            self.cell_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "head"):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return

        if t in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "section", "article", "blockquote"):
            self._ensure_blank_line()
        elif t in ("ul", "ol"):
            if self.list_stack:
                self.list_stack.pop()
            self._ensure_blank_line()
        elif t == "li":
            self._ensure_newline()
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t == "pre":
            self.in_pre = False
            self._ensure_newline()
            self._emit("```\n\n")
        elif t == "code":
            if not self.in_pre and self.in_code:
                self.in_code = False
                self._emit("`")
        elif t == "a":
            if self.link_stack:
                href, text_parts = self.link_stack.pop()
                label = re.sub(r"\s+", " ", "".join(text_parts)).strip()
                if href and label and label != href:
                    self._emit(f"[{label}]({href})")
                elif href:
                    self._emit(href)
                else:
                    self._emit(label)
        elif t in ("td", "th"):
            self.in_table_cell = False
            cell_txt = re.sub(r"\s+", " ", "".join(self.cell_buf)).strip()
            self.table_row_cells.append(cell_txt)
            self.cell_buf = []
        elif t == "tr":
            if any(self.table_row_cells):
                self._ensure_newline()
                self._emit("| " + " | ".join(self.table_row_cells) + " |\n")
            self.table_row_cells = []

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_pre:
            self._emit(data)
            return
        # Collapse inline HTML whitespace while preserving meaningful spacing
        text = data.replace("\r", "")
        text = re.sub(r"[ \t\n]+", " ", text)
        if not text.strip():
            # Avoid leading spaces at start of lines
            current = "".join(self.cell_buf if self.in_table_cell else self.out)
            if not current or current.endswith(("\n", " ", "> ", "- ", "* ", "`")):
                return
            self._emit(" ")
            return
        self._emit(text)

    def get_markdown(self) -> str:
        raw = "".join(self.out)
        # Clean trailing whitespace per line and collapse 3+ newlines
        lines = [ln.rstrip() for ln in raw.splitlines()]
        cleaned = "\n".join(lines)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        return cleaned


def html_to_markdown(raw_html: str) -> str:
    if not raw_html or not raw_html.strip():
        return ""
    parser = _HTMLToMarkdownParser()
    parser.feed(raw_html)
    parser.close()
    md = parser.get_markdown()
    return html.unescape(md).strip()
