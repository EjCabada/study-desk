"""Load, migrate, and merge Study Desk preferences and their config.env mirrors."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
import tempfile
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from .env import cfg_setting, env_setting
from .paths import DEFAULT_CONFIG_PATH, DEFAULT_DB_PATH, DEFAULT_VAULT_DIR, compact_home, expand_home, ui_pref_paths

DEFAULT_THEME = "terminal"
DEFAULT_OPEN_MODE = "tile"
OPEN_MODES: Tuple[str, ...] = ("tile", "float", "inline", "obsidian")
TOGGLE_VALUES: Tuple[str, ...] = ("auto", "on", "off")
OS_HOOK_KEYS: Tuple[str, ...] = ("sketchybar", "reminders", "windowing")
DEFAULT_CLASS_PREVIEW_LIMIT = 5
CLASS_PREVIEW_CHOICES: Tuple[int, ...] = (3, 5, 8, 10)
DEFAULT_CLASS_PAGE_SIZE = 10
CLASS_PAGE_CHOICES: Tuple[int, ...] = (5, 10, 15, 20)
DEFAULT_DUE_PREVIEW_LIMIT = 15
DUE_PREVIEW_CHOICES: Tuple[int, ...] = (5, 10, 15, 20, 30)

PATH_PREFS: Tuple[str, ...] = ("vault_dir", "todos_db")
# Env keys written back to config.env when the Settings sheet changes a value.
CONFIG_ENV_KEYS: Dict[str, str] = {
    "vault_dir": "STUDY_DESK_VAULT_DIR",
    "todos_db": "TODO_DB_PATH",
    "ai_model": "VAULT_ASK_MODEL",
    "open_mode": "STUDY_DESK_OPEN_MODE",
}

# Per-app pane visibility (both TUIs share one prefs file, keys are distinct).
PANE_PREFS: Tuple[str, ...] = ("show_preview", "show_sidebar", "show_left", "show_right")

THEME_NAMES: Tuple[str, ...] = (
    "terminal",
    "catppuccin-mocha",
    "tokyo-night",
    "tokyo-night-expressive",
    "gruvbox-dark",
    "gruvbox-hard",
    "nord",
    "rose-pine",
    "dark-borland",
    "hacker-green",
    "monochrome-dark",
    "monochrome-light",
    "omarchy-royal",
    "omarchy-cyber",
)


def normalize_theme(
    name: Optional[str], *, names: Tuple[str, ...] = THEME_NAMES, default: str = DEFAULT_THEME
) -> str:
    raw = (name or "").strip().lower().replace("_", "-")
    return raw if raw in names else default


def _read_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _norm_toggle(value: Any) -> str:
    v = str(value or "auto").strip().lower()
    return v if v in TOGGLE_VALUES else "auto"


def _norm_limit(value: Any, default: int, lo: int = 1, hi: int = 100) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def normalize_prefs(
    raw: Dict[str, Any],
    fallback_theme: str = "",
    *,
    theme_normalizer: Callable[[str], str] = normalize_theme,
    vault_default: str = DEFAULT_VAULT_DIR,
    db_default: str = DEFAULT_DB_PATH,
) -> Dict[str, Any]:
    theme = raw.get("theme") or fallback_theme or DEFAULT_THEME
    thinking = str(raw.get("thinking") or "auto").strip().lower()
    mode = str(raw.get("open_mode") or DEFAULT_OPEN_MODE).strip().lower()
    return {
        "theme": theme_normalizer(str(theme)),
        "show_preview": bool(raw.get("show_preview", False)),
        "show_sidebar": bool(raw.get("show_sidebar", True)),
        "show_left": bool(raw.get("show_left", True)),
        "show_right": bool(raw.get("show_right", True)),
        "thinking": thinking if thinking in ("auto", "on", "off") else "auto",
        "open_mode": mode if mode in OPEN_MODES else DEFAULT_OPEN_MODE,
        # Machine-agnostic settings (persisted here, mirrored into config.env).
        "vault_dir": expand_home(str(raw.get("vault_dir") or vault_default)),
        "todos_db": expand_home(str(raw.get("todos_db") or db_default)),
        "ai_model": str(raw.get("ai_model") or "").strip(),
        "sketchybar": _norm_toggle(raw.get("sketchybar")),
        "reminders": _norm_toggle(raw.get("reminders")),
        "windowing": _norm_toggle(raw.get("windowing")),
        "class_preview_limit": _norm_limit(raw.get("class_preview_limit"), DEFAULT_CLASS_PREVIEW_LIMIT),
        "class_page_size": _norm_limit(raw.get("class_page_size"), DEFAULT_CLASS_PAGE_SIZE),
        "due_preview_limit": _norm_limit(raw.get("due_preview_limit"), DEFAULT_DUE_PREVIEW_LIMIT),
    }


def load_ui_prefs(
    config_env: Optional[Dict[str, str]] = None,
    path: Optional[str] = None,
    *,
    default_path: Optional[str] = None,
    legacy_paths: Optional[Tuple[str, ...]] = None,
    normalize: Callable[..., Dict[str, Any]] = normalize_prefs,
) -> Dict[str, Any]:
    """Load persisted prefs (XDG state, migrating the legacy ~/.config file once)."""
    cfg = config_env or {}
    cfg_theme = cfg.get("STUDY_TUI_THEME", "")
    env_theme = (os.environ.get("STUDY_TUI_THEME") or cfg_theme or "").strip()
    env_vault = (
        env_setting("STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR")
        or cfg_setting(cfg, "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR")
    )
    env_db = os.environ.get("TODO_DB_PATH") or cfg.get("TODO_DB_PATH") or ""
    env_model = os.environ.get("VAULT_ASK_MODEL") or cfg.get("VAULT_ASK_MODEL") or ""
    if default_path is None or legacy_paths is None:
        _, current_path, legacy_state, legacy_config = ui_pref_paths()
        if default_path is None:
            default_path = current_path
        if legacy_paths is None:
            legacy_paths = (legacy_state, legacy_config)
    exp = os.path.expanduser(path or default_path)
    prefs = normalize(
        {
            "theme": env_theme or DEFAULT_THEME,
            "vault_dir": env_vault,
            "todos_db": env_db,
            "ai_model": env_model,
        },
        fallback_theme=env_theme,
    )
    prefs["thinking"] = (
        os.environ.get("VAULT_ASK_THINKING") or cfg.get("VAULT_ASK_THINKING") or "auto"
    ).strip().lower()
    if prefs["thinking"] not in ("auto", "on", "off"):
        prefs["thinking"] = "auto"
    prefs["open_mode"] = (
        env_setting("STUDY_DESK_OPEN_MODE", "COURSE_OPEN_MODE")
        or cfg_setting(cfg, "STUDY_DESK_OPEN_MODE", "COURSE_OPEN_MODE")
        or prefs["open_mode"] or DEFAULT_OPEN_MODE
    ).lower()
    if prefs["open_mode"] not in OPEN_MODES:
        prefs["open_mode"] = DEFAULT_OPEN_MODE

    raw: Dict[str, Any] = {}
    if os.path.isfile(exp):
        raw = _read_json(exp)
    elif path is None:
        # One-time migration from the legacy state dir, then the legacy config dir.
        for legacy in legacy_paths:
            if legacy == exp or not os.path.isfile(legacy):
                continue
            raw = _read_json(legacy)
            if raw:
                try:
                    with _settings_lock(exp):
                        if os.path.isfile(exp):
                            raw = _read_json(exp)
                        else:
                            _write_prefs(exp, raw, normalize(raw, fallback_theme=env_theme))
                except OSError:
                    pass
                break

    if raw:
        current = normalize(raw, fallback_theme=env_theme)
        # Explicit env wins over the saved value.
        if not env_theme:
            prefs["theme"] = current["theme"]
        for key in PANE_PREFS:
            prefs[key] = current[key]
        if not (os.environ.get("VAULT_ASK_THINKING") or cfg.get("VAULT_ASK_THINKING")):
            prefs["thinking"] = current["thinking"]
        if not (
            env_setting("STUDY_DESK_OPEN_MODE", "COURSE_OPEN_MODE")
            or cfg_setting(cfg, "STUDY_DESK_OPEN_MODE", "COURSE_OPEN_MODE")
        ):
            prefs["open_mode"] = current["open_mode"]
        if "vault_dir" in raw and not env_vault:
            prefs["vault_dir"] = current["vault_dir"]
        if "todos_db" in raw and not env_db:
            prefs["todos_db"] = current["todos_db"]
        if "ai_model" in raw and current["ai_model"] and not env_model:
            prefs["ai_model"] = current["ai_model"]
        for key in OS_HOOK_KEYS:
            if key in raw:
                prefs[key] = current[key]
        for key in ("class_preview_limit", "class_page_size", "due_preview_limit"):
            if key in raw:
                prefs[key] = current[key]
    return prefs


def save_ui_prefs(
    prefs: Dict[str, Any],
    path: Optional[str] = None,
    *,
    normalize: Callable[..., Dict[str, Any]] = normalize_prefs,
) -> bool:
    """Merge changed preferences into the latest on-disk values."""
    exp = os.path.expanduser(path or ui_pref_paths()[1])
    try:
        with _settings_lock(exp):
            merged = _read_json(exp)
            merged.update(prefs)
            _write_prefs(exp, merged, normalize(merged))
        return True
    except OSError:
        return False


def _write_prefs(path: str, raw: Dict[str, Any], clean: Dict[str, Any]) -> None:
    for key in PATH_PREFS:
        clean[key] = compact_home(clean[key])
    _replace_text(path, json.dumps({**raw, **clean}, indent=2) + "\n")


@contextmanager
def _settings_lock(path: str) -> Iterator[None]:
    # Lock a stable file while the settings file itself is atomically replaced.
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd = os.open(path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _replace_text(path: str, content: str) -> None:
    # mkstemp creates the file at 0600 before any contents are written.
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sync_config_env(
    prefs: Dict[str, Any], path: Optional[str] = None, *, keys: Optional[Dict[str, str]] = None
) -> bool:
    """Merge the Settings values into config.env without disturbing other keys."""
    exp = os.path.expanduser(path or DEFAULT_CONFIG_PATH)
    updates: Dict[str, str] = {}
    for pref_key, env_key in (CONFIG_ENV_KEYS if keys is None else keys).items():
        value = prefs.get(pref_key)
        if pref_key == "ai_model" and not value:
            continue
        if pref_key in PATH_PREFS:
            value = compact_home(str(value or ""))
        if value is not None:
            updates[env_key] = str(value)
    try:
        with _settings_lock(exp):
            existing: List[str] = []
            if os.path.isfile(exp):
                with open(exp, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
                    existing = f.readlines()
            written = set()
            out: List[str] = []
            for line in existing:
                key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""
                if key in updates:
                    ending = line[len(line.rstrip("\r\n")):]
                    out.append(f"{key}={updates[key]}{ending}")
                    written.add(key)
                else:
                    out.append(line)
            missing = [key for key in updates if key not in written]
            if missing:
                if out and not out[-1].endswith(("\r", "\n")):
                    out.append("\n")
                if existing and existing[-1].strip():
                    out.append("\n")
                out.append("# Study Desk settings (managed by the Settings menu)\n")
                for key in missing:
                    out.append(f"{key}={updates[key]}\n")
            _replace_text(exp, "".join(out))
        return True
    except OSError:
        return False
