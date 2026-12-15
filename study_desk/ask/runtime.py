"""Backend configuration, status probes, and session factory."""

from __future__ import annotations

import json
import os
import shutil
import signal
import tempfile
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

from study_desk.config.env import load_env_config as _read_env_config
from study_desk.config.paths import DEFAULT_MLX_VENV_BIN, LEGACY_MLX_VENV_BIN
from study_desk.integrations.tools import gui_env


DEFAULT_MLX_MODEL = "mlx-community/Qwen3.5-4B-4bit"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_MODEL = DEFAULT_MLX_MODEL
DEFAULT_EMBED_MODEL = "nomic-embed-text"
DEFAULT_KEEP_ALIVE = "2m"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_MLX_PORT = 11435
DEFAULT_MLX_CACHE_BYTES = 536870912
DEFAULT_IDLE_TIMEOUT = 180
WARM_STATE_PATH = os.path.join(tempfile.gettempdir(), f"vault-ask-warm.{os.getuid()}.json")
MLX_LOG_PATH = os.path.join(tempfile.gettempdir(), f"vault-ask-mlx.{os.getuid()}.log")


def _gui_env(keep_alive: str = DEFAULT_KEEP_ALIVE) -> Dict[str, str]:
    env = gui_env()
    env.setdefault("OLLAMA_KEEP_ALIVE", keep_alive)
    return env


def normalize_ollama_host(raw_host: Optional[str]) -> str:
    """Normalize OLLAMA_HOST (e.g., '127.0.0.1' -> 'http://127.0.0.1:11434')."""
    s = (raw_host or "").strip()
    if not s:
        return DEFAULT_OLLAMA_HOST
    if "://" not in s:
        s = f"http://{s}"
    parsed = urllib.parse.urlsplit(s)
    scheme = parsed.scheme or "http"
    hostname = parsed.hostname or "127.0.0.1"
    if hostname in ("0.0.0.0", "::", "*"):
        hostname = "127.0.0.1"
    try:
        port = parsed.port or 11434
    except ValueError:
        port = 11434
    return f"{scheme}://{hostname}:{port}"


def load_env_config(config_path: str) -> Dict[str, str]:
    return _read_env_config(config_path, ignore_read_errors=True)


def resolve_mlx_server_bin() -> Optional[str]:
    """Locate mlx_lm.server, preferring the isolated study-desk venv over PATH."""
    override = os.environ.get("VAULT_ASK_MLX_SERVER_BIN", "").strip()
    if override:
        exp = os.path.expanduser(override)
        if os.path.isfile(exp) and os.access(exp, os.X_OK):
            return exp
    for venv_candidate in (DEFAULT_MLX_VENV_BIN, LEGACY_MLX_VENV_BIN):
        venv_bin = os.path.expanduser(venv_candidate)
        if os.path.isfile(venv_bin) and os.access(venv_bin, os.X_OK):
            return venv_bin
    env = _gui_env()
    found = shutil.which("mlx_lm.server", path=env.get("PATH", ""))
    if found:
        return found
    local_bin = os.path.expanduser("~/.local/bin/mlx_lm.server")
    if os.path.isfile(local_bin) and os.access(local_bin, os.X_OK):
        return local_bin
    return None


def is_hf_model_cached(model_id: str) -> bool:
    """Return True if model_id is a populated local dir or cached in Hugging Face hub."""
    if not model_id:
        return False
    local_dir = os.path.expanduser(model_id)
    if os.path.isdir(local_dir):
        try:
            return any(os.scandir(local_dir))
        except OSError:
            return False
    if "/" not in model_id:
        return False
    hf_home = os.path.expanduser(os.environ.get("HF_HOME") or "~/.cache/huggingface")
    repo_dir = os.path.join(hf_home, "hub", "models--" + model_id.replace("/", "--"), "snapshots")
    if not os.path.isdir(repo_dir):
        return False
    try:
        for entry in os.scandir(repo_dir):
            if entry.is_dir() and any(os.scandir(entry.path)):
                return True
    except OSError:
        return False
    return False


def _probe_http_json(url: str, timeout: float = 0.2) -> Optional[Dict[str, Any]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw) if raw.strip() else {}
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return None


def read_warm_state(state_path: str = WARM_STATE_PATH) -> Dict[str, Any]:
    if not state_path or not os.path.isfile(state_path):
        return {}
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def write_warm_state(data: Dict[str, Any], state_path: str = WARM_STATE_PATH) -> None:
    try:
        parent = os.path.dirname(state_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{state_path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, state_path)
    except OSError:
        pass


def clear_warm_state(state_path: str = WARM_STATE_PATH) -> None:
    try:
        if os.path.exists(state_path):
            os.remove(state_path)
    except OSError:
        pass


def touch_warm_state(
    backend: Optional[str] = None,
    model: Optional[str] = None,
    port: Optional[int] = None,
    pid: Optional[int] = None,
    downloading: Optional[bool] = None,
    state_path: str = WARM_STATE_PATH,
) -> None:
    cur = read_warm_state(state_path)
    if backend is not None:
        cur["backend"] = backend
    if model is not None:
        cur["model"] = model
    if port is not None:
        cur["port"] = int(port)
    if pid is not None:
        cur["pid"] = int(pid)
    if downloading is not None:
        cur["downloading"] = bool(downloading)
    cur["last_used"] = time.time()
    write_warm_state(cur, state_path)


def _pid_alive(pid: Optional[int]) -> bool:
    if not pid or int(pid) <= 0:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _stop_pid(pid: Optional[int]) -> None:
    if not pid or int(pid) <= 0:
        return
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.1)
    try:
        os.kill(int(pid), signal.SIGKILL)
    except OSError:
        pass


def resolve_runtime_settings(
    cfg: Optional[Dict[str, str]] = None,
    args_backend: Optional[str] = None,
    args_model: Optional[str] = None,
    args_thinking: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve active backend (mlx|ollama), model, ports, cache budget, and thinking mode."""
    cfg = cfg or {}
    raw_backend = (
        args_backend
        or os.environ.get("VAULT_ASK_BACKEND")
        or cfg.get("VAULT_ASK_BACKEND")
        or "auto"
    ).strip().lower()
    if raw_backend not in ("auto", "mlx", "ollama"):
        raw_backend = "auto"

    mlx_bin = resolve_mlx_server_bin()
    if raw_backend == "auto":
        active_backend = "mlx" if mlx_bin else "ollama"
    else:
        active_backend = raw_backend

    explicit_model = (
        args_model
        or os.environ.get("VAULT_ASK_MODEL")
        or cfg.get("VAULT_ASK_MODEL")
        or ""
    ).strip()
    ollama_fallback_model = (
        os.environ.get("VAULT_ASK_OLLAMA_MODEL")
        or cfg.get("VAULT_ASK_OLLAMA_MODEL")
        or DEFAULT_OLLAMA_MODEL
    ).strip()

    if explicit_model:
        model = explicit_model
    elif active_backend == "mlx":
        model = DEFAULT_MLX_MODEL
    else:
        model = ollama_fallback_model

    raw_port = os.environ.get("VAULT_ASK_MLX_PORT") or cfg.get("VAULT_ASK_MLX_PORT") or str(DEFAULT_MLX_PORT)
    try:
        mlx_port = max(1024, min(65535, int(raw_port)))
    except ValueError:
        mlx_port = DEFAULT_MLX_PORT

    raw_cache = (
        os.environ.get("VAULT_ASK_MLX_CACHE_BYTES")
        or cfg.get("VAULT_ASK_MLX_CACHE_BYTES")
        or str(DEFAULT_MLX_CACHE_BYTES)
    )
    try:
        mlx_cache_bytes = max(0, int(raw_cache))
    except ValueError:
        mlx_cache_bytes = DEFAULT_MLX_CACHE_BYTES

    raw_think = (
        args_thinking
        or os.environ.get("VAULT_ASK_THINKING")
        or cfg.get("VAULT_ASK_THINKING")
        or "auto"
    ).strip().lower()
    if raw_think in ("1", "true", "yes", "on"):
        thinking_mode = "on"
    elif raw_think in ("0", "false", "no", "off"):
        thinking_mode = "off"
    else:
        thinking_mode = "auto"

    return {
        "requested_backend": raw_backend,
        "backend": active_backend,
        "model": model,
        "ollama_model": ollama_fallback_model,
        "mlx_server_bin": mlx_bin,
        "mlx_port": mlx_port,
        "mlx_cache_bytes": mlx_cache_bytes,
        "thinking": thinking_mode,
        "keep_alive": (
            os.environ.get("VAULT_ASK_KEEP_ALIVE")
            or cfg.get("VAULT_ASK_KEEP_ALIVE")
            or DEFAULT_KEEP_ALIVE
        ),
        "embed_model": (
            os.environ.get("VAULT_ASK_EMBED_MODEL")
            or cfg.get("VAULT_ASK_EMBED_MODEL")
            or DEFAULT_EMBED_MODEL
        ),
    }


def resolve_thinking_flag(setting: str, is_quiz: bool = False) -> bool:
    s = (setting or "auto").strip().lower()
    if s in ("on", "true", "1", "yes"):
        return True
    if s in ("off", "false", "0", "no"):
        return False
    return bool(is_quiz)


def backend_status(
    cfg: Optional[Dict[str, str]] = None,
    model: Optional[str] = None,
    backend: Optional[str] = None,
) -> Dict[str, Any]:
    """Fast non-blocking status snapshot for TUI headers (never spawns servers)."""
    rt = resolve_runtime_settings(cfg=cfg, args_backend=backend, args_model=model)
    b = rt["backend"]
    m = rt["model"]
    state = read_warm_state()

    if b == "mlx":
        url = f"http://127.0.0.1:{rt['mlx_port']}/v1/models"
        live = _probe_http_json(url, timeout=0.15) is not None
        cached = is_hf_model_cached(m)
        downloading = (not live and not cached) or bool(state.get("downloading") and state.get("backend") == "mlx")
        if live:
            label = "[mlx: warm]"
        elif downloading:
            label = "[mlx: downloading model...]"
        else:
            label = "[mlx: cold]"
        return {"backend": "mlx", "model": m, "warm": live, "downloading": downloading, "cached": cached, "label": label}

    ollama_url = normalize_ollama_host(os.environ.get("OLLAMA_HOST")) + "/api/tags"
    live = _probe_http_json(ollama_url, timeout=0.15) is not None
    label = "[ollama: warm]" if live else "[ollama: cold]"
    return {"backend": "ollama", "model": m, "warm": live, "downloading": False, "cached": True, "label": label}


def create_session(
    rt: Dict[str, Any],
) -> Any:
    """Create MLXSession or OllamaSession based on resolved runtime settings."""
    from .backends.mlx import MLXSession
    from .backends.ollama import OllamaSession

    backend = rt.get("backend", "auto")
    if backend == "mlx":
        mlx_bin = rt.get("mlx_server_bin") or resolve_mlx_server_bin()
        if mlx_bin:
            return MLXSession(
                model=rt.get("model") or DEFAULT_MLX_MODEL,
                port=int(rt.get("mlx_port") or DEFAULT_MLX_PORT),
                cache_bytes=int(rt.get("mlx_cache_bytes") or DEFAULT_MLX_CACHE_BYTES),
                keep_alive=rt.get("keep_alive") or DEFAULT_KEEP_ALIVE,
                server_bin=mlx_bin,
            )
        if rt.get("requested_backend") == "mlx":
            raise RuntimeError(
                "VAULT_ASK_BACKEND=mlx requested, but mlx_lm.server was not found. "
                "Run `./install.sh --only study-tools`."
            )
    return OllamaSession(keep_alive=rt.get("keep_alive") or DEFAULT_KEEP_ALIVE)
