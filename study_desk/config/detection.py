"""Detect paths, local models, and desktop integrations for Settings."""

from __future__ import annotations

import glob
import json
import os
import shutil
from typing import Callable, Dict, List, Optional, Tuple
import urllib.request

from study_desk.integrations.tools import SKETCHYBAR_BIN, local_tool
from .env import env_setting
from .paths import DEFAULT_DB_PATH, DEFAULT_VAULT_DIR, TODOS_DB, VAULT_DIR, expand_home
from .prefs import _norm_toggle

def detect_vault_dir(default: str = DEFAULT_VAULT_DIR) -> str:
    """Find the most plausible Classes directory without touching any setting."""
    candidates = [
        env_setting("STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR"),
        VAULT_DIR,
        os.path.expanduser("~/Documents/vault/Classes"),
        os.path.expanduser("~/Obsidian/Classes"),
        os.path.expanduser("~/Documents/Obsidian/Classes"),
    ]
    icloud = os.path.expanduser("~/Library/Mobile Documents/iCloud~md~obsidian/Documents")
    if os.path.isdir(icloud):
        for doc in sorted(glob.glob(os.path.join(icloud, "*", "Classes"))):
            candidates.append(doc)
    for cand in candidates:
        exp = expand_home(cand)
        if exp and os.path.isdir(exp):
            return exp
    return default


def detect_todos_db(default: str = DEFAULT_DB_PATH) -> str:
    candidates = [
        os.environ.get("TODO_DB_PATH", ""),
        TODOS_DB,
        os.path.expanduser("~/Library/Application Support/todo-tui/todos.db"),
    ]
    for cand in candidates:
        exp = expand_home(cand)
        if exp and os.path.isfile(exp):
            return exp
    return default


def _hf_cache_roots() -> List[str]:
    roots: List[str] = []
    hf_home = os.environ.get("HF_HOME", "")
    if hf_home:
        roots.append(os.path.join(expand_home(hf_home), "hub"))
    for env_key in ("HUGGINGFACE_HUB_CACHE", "TRANSFORMERS_CACHE"):
        if os.environ.get(env_key):
            roots.append(expand_home(os.environ[env_key]))
    roots.append(os.path.expanduser("~/.cache/huggingface/hub"))
    return list(dict.fromkeys(r for r in roots if r))


def detect_hf_models(cache_roots: Callable[[], List[str]] = _hf_cache_roots) -> List[Tuple[str, str]]:
    """Return [(label, value)] for locally cached HuggingFace/MLX models."""
    found: List[Tuple[str, str]] = []
    seen = set()
    for root in cache_roots():
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            if not name.startswith("models--"):
                continue
            model_id = name[len("models--"):].replace("--", "/", 1)
            model_id = model_id.replace("--", "/")
            if model_id and model_id not in seen:
                seen.add(model_id)
                found.append((model_id, model_id))
    if not found:
        # A few common MLX tags are useful suggestions even before the cache fills.
        for model_id in ("mlx-community/Qwen3.5-4B-4bit", "mlx-community/Qwen3-8B-4bit"):
            if model_id not in seen:
                seen.add(model_id)
                found.append((f"{model_id} (pull if missing)", model_id))
    return found


def detect_ollama_models(timeout: float = 0.3) -> List[Tuple[str, str]]:
    """Query an already-running Ollama daemon; never spawn one from a settings probe."""
    found: List[Tuple[str, str]] = []
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        for row in data.get("models", []) if isinstance(data, dict) else []:
            name = str((row or {}).get("name") or "").strip()
            if name:
                found.append((name, name))
    except Exception:
        return []
    return found


def detect_ai_models(
    include_ollama: bool = True,
    *,
    hf_models: Callable[[], List[Tuple[str, str]]] = detect_hf_models,
    ollama_models: Callable[[], List[Tuple[str, str]]] = detect_ollama_models,
) -> List[Dict[str, str]]:
    """Combine cached MLX/HF models and Ollama tags for the interactive model picker."""
    rows: List[Dict[str, str]] = []
    seen = set()
    for label, value in hf_models():
        if value not in seen:
            seen.add(value)
            rows.append({"label": label, "value": value, "source": "huggingface"})
    if include_ollama:
        for label, value in ollama_models():
            if value not in seen:
                seen.add(value)
                rows.append({"label": label, "value": value, "source": "ollama"})
    return rows


def detect_os_hooks(find_open_doc_script: Callable[[], str]) -> Dict[str, bool]:
    sketchybar = bool(shutil.which("sketchybar")) or os.path.isfile(SKETCHYBAR_BIN)
    reminders = os.path.isfile(local_tool("reminders-bridge"))
    windowing = bool(find_open_doc_script()) and (
        os.path.isdir("/Applications/Ghostty.app")
        or bool(shutil.which("ghostty"))
    )
    return {"sketchybar": sketchybar, "reminders": reminders, "windowing": windowing}


def resolve_os_hook(
    value: str, detected: Optional[bool] = None, *, detect: Callable[[], Dict[str, bool]]
) -> bool:
    setting = _norm_toggle(value)
    if setting == "on":
        return True
    if setting == "off":
        return False
    if detected is None:
        detected = detect().get("sketchybar", False)
    return bool(detected)
