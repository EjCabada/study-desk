"""Default filesystem locations shared by the commands and the UI kit."""

from __future__ import annotations

import os
from typing import Tuple

DEFAULT_CONFIG_PATH = os.path.expanduser("~/.config/canvas-sync/config.env")
VAULT_DIR = "~/vault/Classes"
DEFAULT_VAULT_DIR = os.path.expanduser(VAULT_DIR)
DEFAULT_CONCEPTS_DIR = os.path.expanduser("~/vault/Concepts")
TODOS_DB = "~/.local/share/todo-tui/todos.db"
DEFAULT_DB_PATH = os.path.expanduser(TODOS_DB)
DEFAULT_CHATS_DB = os.path.expanduser("~/.local/share/vault-ai/chats.db")
DEFAULT_EMBED_CACHE = os.path.expanduser("~/.cache/vault-ask/embeddings.db")
DEFAULT_MLX_VENV_BIN = os.path.expanduser("~/.local/share/study-desk/venv/bin/mlx_lm.server")
LEGACY_MLX_VENV_BIN = os.path.expanduser("~/.local/share/study-tui-venv/bin/mlx_lm.server")


def ui_pref_paths() -> Tuple[str, str, str, str]:
    state_home = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return (
        state_home,
        os.path.join(state_home, "study-desk", "ui.json"),
        os.path.join(state_home, "course-hub", "ui.json"),
        os.path.expanduser("~/.config/course-hub/ui.json"),
    )


def expand_home(path: str) -> str:
    return os.path.expanduser(str(path or "").strip())


def compact_home(path: str) -> str:
    """Store the home directory as `~` so settings stay machine-agnostic."""
    exp = expand_home(path)
    home = os.path.expanduser("~")
    if exp == home:
        return "~"
    if home and exp.startswith(home + os.sep):
        return "~" + exp[len(home):]
    return exp
