"""Discover command siblings and prepare the environment for GUI children."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
from typing import Dict, Iterable, Optional, Tuple

DEFAULT_EDITOR = "/opt/homebrew/bin/nvim"
SKETCHYBAR_BIN = "/opt/homebrew/bin/sketchybar"


def local_tool(name: str) -> str:
    return os.path.join(os.path.expanduser("~/.local/bin"), name)


def packaged_bin_dir() -> str:
    package_dir = Path(__file__).resolve().parents[1]
    vendored = package_dir / "_vendor" / "bin"
    return str(vendored if vendored.is_dir() else package_dir.parent / "bin")


def sibling_candidates(tool_dir: str, name: str) -> Tuple[str, str]:
    return os.path.join(tool_dir, name), local_tool(name)


def find_exec(candidates: Iterable[str]) -> Optional[str]:
    for candidate in candidates:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def gui_env() -> Dict[str, str]:
    env = os.environ.copy()
    extra = f"{os.path.expanduser('~/.local/bin')}:/opt/homebrew/bin"
    current = env.get("PATH", "/usr/bin:/bin")
    if f":{extra}:" not in f":{current}:":
        env["PATH"] = f"{extra}:{current}"
    return env


def load_study_ui(tool_dir: str):
    if "study_ui" in sys.modules:
        return sys.modules["study_ui"]

    candidates = []
    override = os.environ.get("STUDY_DESK_UI_PATH", "").strip()
    if override:
        candidates.append(Path(os.path.expanduser(override)))
    candidates.append(Path(tool_dir).parent / "share" / "study-tui" / "study_ui.py")

    for candidate in candidates:
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location("study_ui", str(candidate))
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules["study_ui"] = module
                try:
                    spec.loader.exec_module(module)
                except BaseException:
                    sys.modules.pop("study_ui", None)
                    raise
                return module
    raise RuntimeError(
        "Unable to locate study_ui.py; expected <study-desk>/share/study-tui/study_ui.py "
        "(or study_desk/_vendor/share/study-tui/study_ui.py in an installed wheel)"
    )
