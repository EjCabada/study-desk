"""Desktop hook detection and todo notifications."""

from __future__ import annotations

import os
import subprocess
from typing import Callable, Dict, Iterable, Optional

from study_desk.config import detection

from .documents import find_open_doc_script
from .tools import SKETCHYBAR_BIN, find_exec, gui_env, local_tool

SKETCHYBAR_CANDIDATES = (local_tool("sketchybar"), SKETCHYBAR_BIN, "/usr/local/bin/sketchybar")
TODO_CANDIDATES = (local_tool("todo"),)


def detect_os_hooks(find_bridge: Callable[[], str] = find_open_doc_script) -> Dict[str, bool]:
    return detection.detect_os_hooks(find_bridge)


def trigger_todo_updated(bar: Optional[str], timeout: Optional[int] = None) -> None:
    if not bar:
        return
    argv = [bar, "--trigger", "todo_updated"]
    try:
        if timeout is None:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
    except Exception:
        pass


def sync_todo_reminders(todo: Optional[str], timeout: Optional[int] = None) -> None:
    if not todo:
        return
    argv = [todo, "sync"]
    try:
        if timeout is None:
            subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=gui_env())
        else:
            subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
    except Exception:
        pass


def notify_bar_and_reminders(
    sync_reminders: bool = True,
    *,
    bar: str = SKETCHYBAR_BIN,
    todo_candidates: Iterable[str] = TODO_CANDIDATES,
) -> None:
    if os.path.exists(bar):
        trigger_todo_updated(bar, timeout=5)
    if sync_reminders:
        sync_todo_reminders(find_exec(todo_candidates), timeout=15)
