"""Console-script entry points for `uv tool install .` / `pipx install .`.

Python commands load at call time. Wheels vendor
``bin/`` and ``share/`` under ``study_desk/_vendor``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent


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


def course() -> int:
    from study_desk.course.cli import main

    return main()


def vault_ai() -> int:
    from study_desk.chat.cli import main

    return main()


def vault_ask() -> int:
    from study_desk.ask.cli import main

    return main()


def canvas_sync() -> int:
    from study_desk.canvas.cli import main

    return main()


def lecturedl() -> int:
    # lecturedl is the bash ffmpeg/whisper pipeline, not an importable module.
    # Replace this process so SIGINT/TTY behaviour matches running it directly.
    path = _tool_path("lecturedl")
    os.execv("/bin/bash", ["/bin/bash", str(path), *sys.argv[1:]])
    return 127  # unreachable; keeps type checkers happy
