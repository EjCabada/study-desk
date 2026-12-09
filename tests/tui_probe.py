#!/usr/bin/env python3
"""tests/tui_probe.py — deterministic in-process curses screen for TUI tests.

Records both text and attributes so tests can assert layout/color invariants
that a crash-only smoke test would miss (overlay overlap, surface holes,
Which-Key gutter consistency).
"""

from __future__ import annotations

import curses
from typing import Any, Dict, List, Optional, Tuple


def stub_curses(colors: int = 256) -> Dict[Any, Tuple[int, int]]:
    """Replace curses color calls with recorders; return the pair table dict."""
    pairs: Dict[Any, Tuple[int, int]] = {}
    curses.has_colors = lambda: True            # type: ignore[assignment]
    curses.start_color = lambda: None           # type: ignore[assignment]
    curses.use_default_colors = lambda: None    # type: ignore[assignment]
    curses.init_pair = lambda i, f, b: pairs.__setitem__(i, (f, b))  # type: ignore[assignment]
    curses.color_pair = lambda i: i << 8        # type: ignore[assignment]
    curses.mousemask = lambda _m: (0, 0)        # type: ignore[assignment]
    curses.mouseinterval = lambda _ms: 0        # type: ignore[assignment]
    curses.curs_set = lambda *_a: 0             # type: ignore[assignment]
    curses.doupdate = lambda: None              # type: ignore[assignment]
    curses.COLORS = colors                      # type: ignore[attr-defined]
    return pairs


class RecordingScreen:
    """Minimal stdscr double that records (char, attr) per cell."""

    def __init__(self, h: int = 34, w: int = 120) -> None:
        self.h = h
        self.w = w
        self.keys: List[Any] = []
        self.mouse_queue: List[Tuple[int, int, int, int, int]] = []
        self.last_timeout = -1
        self.cells: Dict[Tuple[int, int], Tuple[str, int]] = {}
        self.reads = 0
        self.max_reads = 500

    # -- curses API ---------------------------------------------------------
    def getmaxyx(self) -> Tuple[int, int]:
        return (self.h, self.w)

    def keypad(self, _flag: bool) -> None:
        pass

    def timeout(self, ms: int) -> None:
        self.last_timeout = ms

    def nodelay(self, flag: bool) -> None:
        self.last_timeout = 0 if flag else -1

    def erase(self) -> None:
        self.cells.clear()

    def refresh(self) -> None:
        pass

    def move(self, _y: int, _x: int) -> None:
        pass

    def clrtoeol(self) -> None:
        pass

    def addnstr(self, y: int, x: int, text: str, limit: int, attr: int = 0) -> None:
        if y < 0 or y >= self.h or x < 0 or x >= self.w or limit <= 0:
            raise curses.error("out of bounds")
        for i, ch in enumerate(text[:limit]):
            if x + i < self.w:
                self.cells[(y, x + i)] = (ch, attr)

    def get_wch(self) -> Any:
        self.reads += 1
        if self.reads > self.max_reads:
            raise RuntimeError("infinite get_wch loop in test")
        if self.last_timeout == 0:
            raise curses.error("nodelay empty")
        if not self.keys:
            raise curses.error("no input")
        return self.keys.pop(0)

    # -- assertions helpers -------------------------------------------------
    def clear_cells(self) -> None:
        self.cells.clear()

    def row(self, y: int) -> str:
        return "".join(self.cells.get((y, x), (" ", 0))[0] for x in range(self.w)).rstrip()

    def text(self) -> str:
        return "\n".join(self.row(y) for y in range(self.h))

    def attrs(self, y: int) -> List[int]:
        return [self.cells.get((y, x), (" ", 0))[1] for x in range(self.w)]

    def cp_at(self, y: int, x: int) -> int:
        attr = self.cells.get((y, x), (" ", 0))[1]
        return (attr >> 8) & 0xFFFF

    def has_text(self, needle: str) -> bool:
        return any(needle in self.row(y) for y in range(self.h))


class Scene:
    """Importable copy of the course/vault-ai test fixture builders."""

    @staticmethod
    def make_vault(root: str) -> Dict[str, str]:
        import os

        classes = os.path.join(root, "vault", "Classes")
        concepts = os.path.join(root, "vault", "Concepts")
        rel = os.path.join(classes, "REL321")
        rel_notes = os.path.join(rel, "Notes")
        os.makedirs(os.path.join(classes, "CSE310", "Assignments"), exist_ok=True)
        os.makedirs(os.path.join(rel_notes, "Unit 2"), exist_ok=True)
        os.makedirs(os.path.join(rel, "AI"), exist_ok=True)
        os.makedirs(os.path.join(rel, "Transcripts"), exist_ok=True)
        os.makedirs(os.path.join(rel, "AI", "summaries"), exist_ok=True)
        os.makedirs(concepts, exist_ok=True)
        ritual = os.path.join(rel_notes, "ritual.md")
        with open(ritual, "w", encoding="utf-8") as f:
            f.write("---\ntitle: Ritual\n---\n# Ritual Notes\nMyth and symbol.\n")
        nested = os.path.join(rel_notes, "Unit 2", "Nested Note.md")
        with open(nested, "w", encoding="utf-8") as f:
            f.write("# Nested Note\nSubfolder content.\n")
        with open(os.path.join(classes, "CSE310", "Assignments", "hw1.md"), "w", encoding="utf-8") as f:
            f.write("---\ncourse: CSE310\ndue: 2030-01-01\n---\n# HW1\n")

        syllabus = os.path.join(rel, "Syllabus.md")
        with open(syllabus, "w", encoding="utf-8") as f:
            f.write("---\ncourse: REL321\ntitle: REL321 Syllabus\n---\n# REL321 Syllabus\n\nGrading and readings.\n")
        transcript = os.path.join(rel, "Transcripts", "Lecture 1.txt")
        with open(transcript, "w", encoding="utf-8") as f:
            f.write("# Transcript: Lecture 1\n# Course: REL321\n" + "=" * 40 + "\nRitual and myth.\n")
        ai_chat = os.path.join(rel, "AI", "Chat 1.md")
        with open(ai_chat, "w", encoding="utf-8") as f:
            f.write("---\ncourse: REL321\n---\n# Chat 1\n\nA saved AI conversation.\n")

        # Hidden summaries must never show up in Notes/Transcripts lists.
        summary_syllabus = os.path.join(rel, "AI", "summaries", "Syllabus-summary.md")
        with open(summary_syllabus, "w", encoding="utf-8") as f:
            f.write("---\ntype: lecture-summary\n---\n# Syllabus Summary\n\n- Policy one\n- Policy two\n- Policy three\n- Policy four\n- Policy five\n")
        summary_lecture = os.path.join(rel, "AI", "summaries", "Lecture 1-summary.md")
        with open(summary_lecture, "w", encoding="utf-8") as f:
            f.write("---\ntype: lecture-summary\n---\n# Lecture Summary\n\n- Myth one\n- Myth two\n")

        return {
            "classes": classes,
            "concepts": concepts,
            "ritual": ritual,
            "nested": nested,
            "syllabus": syllabus,
            "transcript": transcript,
            "ai_chat": ai_chat,
            "summary_syllabus": summary_syllabus,
            "summary_lecture": summary_lecture,
        }
