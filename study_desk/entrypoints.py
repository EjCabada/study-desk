"""Console-script entry points for `uv tool install .` / `pipx install .`.

The real CLIs live in ``bin/`` (repository checkout layout) and are loaded at
call time, so the exact same source files back both the repo checkout and the
installed wheel (where ``bin/`` and ``share/`` are vendored under
``study_desk/_vendor``).
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent

_TOOLS = ("course", "vault-ai", "vault-ask", "canvas-sync", "lecturedl")


def _tool_path(tool: str) -> Path:
    candidates = (
        _HERE.parent / "bin" / tool,          # repo checkout: study-desk/bin/<tool>
        _HERE / "_vendor" / "bin" / tool,     # installed wheel: study_desk/_vendor/bin/<tool>
    )
    for path in candidates:
        if path.is_file():
            return path
    raise SystemExit(
        f"study-desk: cannot find '{tool}'. Reinstall with `uv tool install .` "
        f"or clone the repository."
    )


def _load(tool: str):
    module_name = f"study_desk_cli_{tool.replace('-', '_')}"
    cached = sys.modules.get(module_name)
    if cached is not None:
        return cached
    path = _tool_path(tool)
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def course() -> int:
    return int(_load("course").main() or 0)


def vault_ai() -> int:
    return int(_load("vault-ai").main() or 0)


def vault_ask() -> int:
    return int(_load("vault-ask").main() or 0)


def canvas_sync() -> int:
    return int(_load("canvas-sync").main() or 0)


def lecturedl() -> int:
    # lecturedl is the bash ffmpeg/whisper pipeline, not an importable module.
    # Replace this process so SIGINT/TTY behaviour matches running it directly.
    path = _tool_path("lecturedl")
    os.execv("/bin/bash", ["/bin/bash", str(path), *sys.argv[1:]])
    return 127  # unreachable; keeps type checkers happy
