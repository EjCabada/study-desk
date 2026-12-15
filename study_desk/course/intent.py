"""Read the SketchyBar study intention."""

from __future__ import annotations

import os
from typing import Optional

INTENT_ID_FILE = os.path.expanduser("~/.config/sketchybar/.study_intention_id")
INTENT_TEXT_FILE = os.path.expanduser("~/.config/sketchybar/.study_intention")


def read_active_intent_id() -> Optional[int]:
    try:
        if os.path.isfile(INTENT_ID_FILE):
            with open(INTENT_ID_FILE, "r", encoding="utf-8") as f:
                raw = f.read().strip()
            if raw.isdigit():
                return int(raw)
    except OSError:
        pass
    return None

def read_active_intent_title() -> str:
    try:
        if os.path.isfile(INTENT_TEXT_FILE):
            with open(INTENT_TEXT_FILE, "r", encoding="utf-8") as f:
                return f.readline().strip()
    except OSError:
        pass
    return ""
