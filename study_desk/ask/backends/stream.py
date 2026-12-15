"""Shared streaming filters for backend reasoning tags."""

from __future__ import annotations

import re
from typing import List


def strip_think_blocks(text: str) -> str:
    """Remove <think>...</think> reasoning sections cleanly."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<think>.*$", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


class _ThinkStreamFilter:
    """Incremental streaming filter that strips <think>...</think> blocks when disabled."""

    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self, allow_thinking: bool = False) -> None:
        self.allow_thinking = bool(allow_thinking)
        self._buf = ""
        self._inside = False

    def feed(self, tok: str) -> str:
        if not tok:
            return ""
        if self.allow_thinking:
            return tok
        self._buf += tok
        out: List[str] = []
        while self._buf:
            low = self._buf.lower()
            if self._inside:
                idx = low.find(self._CLOSE)
                if idx != -1:
                    self._buf = self._buf[idx + len(self._CLOSE) :]
                    self._inside = False
                    # Trim single leading newline after </think>
                    if self._buf.startswith("\n\n"):
                        self._buf = self._buf[2:]
                    elif self._buf.startswith("\n"):
                        self._buf = self._buf[1:]
                    continue
                keep = len(self._CLOSE) - 1
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break
            else:
                idx = low.find(self._OPEN)
                if idx != -1:
                    if idx > 0:
                        out.append(self._buf[:idx])
                    self._buf = self._buf[idx + len(self._OPEN) :]
                    self._inside = True
                    continue
                # Hold trailing suffix that could be a partial "<think>" prefix
                hold = 0
                max_chk = min(len(low), len(self._OPEN) - 1)
                for k in range(max_chk, 0, -1):
                    if self._OPEN.startswith(low[-k:]):
                        hold = k
                        break
                emit_len = len(self._buf) - hold
                if emit_len > 0:
                    out.append(self._buf[:emit_len])
                    self._buf = self._buf[emit_len:]
                break
        return "".join(out)

    def flush(self) -> str:
        if self.allow_thinking:
            return ""
        rem = "" if self._inside else self._buf
        self._buf = ""
        return rem
