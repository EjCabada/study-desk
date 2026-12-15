"""Launch document and command windows through the desktop bridge."""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Callable, Dict, List, Optional, Sequence, Tuple
import urllib.parse

from study_desk.config.env import env_flag
from study_desk.config.prefs import DEFAULT_OPEN_MODE, OPEN_MODES

from .tools import DEFAULT_EDITOR, find_exec, gui_env, local_tool


OPEN_MODE_LABELS: Dict[str, str] = {
    "tile": "Tiled Window",
    "float": "Floating Window",
    "inline": "This Terminal",
    "obsidian": "Obsidian",
}


def headless_enabled() -> bool:
    return env_flag("STUDY_DESK_HEADLESS", "COURSE_HUB_HEADLESS")


def build_obsidian_uri(filepath: str, vault_root: Optional[str] = None) -> str:
    """Build `obsidian://open?vault=<name>&file=<relpath>` for a file inside the vault."""
    root_real = os.path.realpath(os.path.expanduser(vault_root or "~/vault"))
    file_real = os.path.realpath(os.path.expanduser(filepath))
    vault_name = os.path.basename(root_real) or "ejc_vault"
    try:
        rel = os.path.relpath(file_real, root_real)
    except ValueError:
        rel = ""
    if rel and not rel.startswith(".."):
        return f"obsidian://open?vault={urllib.parse.quote(vault_name)}&file={urllib.parse.quote(rel)}"
    return f"obsidian://open?path={urllib.parse.quote(file_real)}"


def open_in_obsidian(filepath: str, vault_root: Optional[str] = None) -> Tuple[bool, str]:
    """Open a Markdown/vault file directly in the Obsidian desktop app."""
    if not filepath or not os.path.isfile(filepath):
        return False, "File does not exist."
    uri = build_obsidian_uri(filepath, vault_root=vault_root)
    try:
        subprocess.Popen(
            ["open", uri],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True, f"Opened in Obsidian: {os.path.basename(filepath)}"
    except Exception as exc:
        return False, f"Obsidian open failed: {exc}"


OPEN_DOC_CANDIDATES: Tuple[str, ...] = (
    # Optional windowing bridge owned by ~/dotfiles (not part of study-desk).
    os.path.expanduser(os.environ.get("STUDY_DESK_OPEN_DOC", "")),
    os.path.expanduser("~/dotfiles/scripts/open-doc.sh"),
    local_tool("open-doc"),
)


def find_open_doc_script(candidates: Sequence[str] = OPEN_DOC_CANDIDATES) -> str:
    return find_exec(candidates) or ""


def open_document(
    filepath: str,
    mode: str = DEFAULT_OPEN_MODE,
    line: int = 0,
    title: str = "",
    vault_root: Optional[str] = None,
    *,
    headless: Callable[[], bool] = headless_enabled,
    find_bridge: Callable[[], str] = find_open_doc_script,
    open_obsidian: Callable[..., Tuple[bool, str]] = open_in_obsidian,
    labels: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    """Launch a document without blocking the TUI.

    Returns (action, message) with action in:
      "spawned"  — handed to scripts/open-doc.sh (never waited on)
      "obsidian" — opened via Obsidian URI
      "inline"   — caller must run its own inline editor flow
      "headless" — STUDY_DESK_HEADLESS=1 test mode
      "error"    — nothing was opened
    """
    if not filepath:
        return "error", "No file selected."
    if not os.path.isfile(filepath):
        return "error", f"File not found: {os.path.basename(filepath)}"
    if filepath.endswith(".icloud"):
        return "error", "iCloud placeholder — open it in Finder to download first."
    mode = mode if mode in OPEN_MODES else DEFAULT_OPEN_MODE

    if headless():
        return "headless", f"[headless] {mode}: {os.path.basename(filepath)}"
    if mode == "inline":
        return "inline", ""
    if mode == "obsidian":
        ok, msg = open_obsidian(filepath, vault_root=vault_root)
        return ("obsidian", msg) if ok else ("error", msg)

    script = find_bridge()
    if not script:
        ok, msg = open_obsidian(filepath, vault_root=vault_root)
        return ("obsidian", msg) if ok else ("error", "open-doc.sh not found; cannot open a window.")

    cmd = [script, "--mode", mode]
    if line > 1:
        cmd += ["--line", str(line)]
    if title:
        cmd += ["--title", title]
    cmd.append(filepath)
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=gui_env(),
        )
        label = (OPEN_MODE_LABELS if labels is None else labels).get(mode, mode)
        return "spawned", f"{label}: {os.path.basename(filepath)}"
    except Exception as exc:
        return "error", f"Open failed: {exc}"


_LEGACY_APPLESCRIPT = """
on run argv
  set workDir to item 1 of argv
  set cmdStr to item 2 of argv
  set winTitle to item 3 of argv
  tell application "Ghostty"
    set cfg to new surface configuration
    set initial working directory of cfg to workDir
    set command of cfg to cmdStr
    set wait after command of cfg to false
    set win to new window with configuration cfg
    try
      set name override of selected tab of win to winTitle
    end try
    try
      activate window win
    end try
  end tell
end run
"""


def _legacy_spawn(cmd_str: str, work_dir: str, title: str) -> bool:
    """Non-blocking Ghostty fallback used when scripts/open-doc.sh is absent."""
    try:
        proc = subprocess.Popen(
            ["/usr/bin/osascript", "-", work_dir, cmd_str, title],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            text=True,
        )
        assert proc.stdin is not None
        proc.stdin.write(_LEGACY_APPLESCRIPT)
        proc.stdin.close()
        return True
    except Exception:
        return False


def open_command(
    cmd: Sequence[str],
    work_dir: str,
    title: str = "",
    mode: str = "tile",
    pause: bool = False,
    *,
    headless: Callable[[], bool] = headless_enabled,
    find_bridge: Callable[[], str] = find_open_doc_script,
    legacy_spawn: Callable[[str, str, str], bool] = _legacy_spawn,
) -> Tuple[str, str]:
    """Launch an arbitrary command in a new Ghostty window without blocking."""
    if headless():
        return "headless", f"[headless] {title or 'command'}"
    title = title or (os.path.basename(cmd[0]) if cmd else "command")
    script = find_bridge()
    if script:
        args = [script, "--mode", mode if mode in ("tile", "float") else "tile",
                "--title", title, "--workdir", work_dir, "--exec"]
        args.extend(cmd)
        if pause:
            args.append("--pause")
        try:
            subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True, env=gui_env(),
            )
            return "spawned", f"Launched {title} in a new window"
        except Exception as exc:
            return "error", str(exc)
    inner = " ".join(shlex.quote(a) for a in cmd)
    tail = '; printf "\\nPress Enter to close..."; read -r _' if pause else ""
    cmd_str = (
        "/bin/zsh -c " + shlex.quote(
            'export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH" '
            'LANG="en_US.UTF-8" LC_ALL="en_US.UTF-8"; ' + inner + tail + "; exit 0"
        )
    )
    ok = legacy_spawn(cmd_str, work_dir or os.path.expanduser("~"), title)
    return ("spawned", f"Launched {title} in a new window") if ok else ("error", "Ghostty launch failed")


def editor_argv(filepath: str, line: int = 1, default: str = DEFAULT_EDITOR) -> List[str]:
    editor = os.environ.get("EDITOR") or default
    if not os.path.exists(editor) and os.path.exists(default):
        editor = default
    cmd = [editor]
    if os.path.basename(editor) in ("nvim", "vim") and line > 1:
        cmd.append(f"+{line}")
    return cmd + [filepath]


def run_inline_command(cmd: Sequence[str], cwd: Optional[str] = None, pause: str = "") -> int:
    result = subprocess.run(cmd, cwd=cwd, env=gui_env())
    if pause:
        try:
            input(pause)
        except (EOFError, KeyboardInterrupt):
            pass
    return result.returncode
