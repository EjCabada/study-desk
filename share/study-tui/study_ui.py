#!/usr/bin/env python3
# @subsystem: courses
# @triggers: imported by bin/.local/bin/course and bin/.local/bin/vault-ai
# @reads: ~/.local/state/study-desk/ui.json (legacy ~/.local/state/course-hub/ui.json, ~/.config/course-hub/ui.json), ~/vault
# @writes: ~/.local/state/study-desk/ui.json, ~/.config/canvas-sync/config.env (Settings sync), ~/vault (link/append helpers only)
# @calls: scripts/open-doc.sh (tile/float), open (Obsidian URI), $EDITOR (inline)
"""
study_ui — Shared Theme, Component, Markdown & Prefs Engine for Study TUIs
==========================================================================
Pure Python 3 stdlib helper shared by `course` and `vault-ai`.

Design contract
---------------
* Every theme declares one foreground per *role* and one background per
  *surface* (`base`, `panel`, `overlay`, `chrome`).  Color pairs are generated
  for the full role x surface matrix, so text drawn on a panel or an overlay
  always carries that surface's background — no "transparent holes".
* Both apps render Which-Key, the theme picker, pickers, bottom bars and
  Markdown through the functions in this module, so the two TUIs cannot drift
  apart again.
* `ESCDELAY` is pinned to 25 ms before curses initialises, so `Esc` never
  appears to hang.
"""

from __future__ import annotations

import curses
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
import urllib.parse
import urllib.request

# ESCDELAY must be set *before* curses.initscr() (curses reads it at startup).
os.environ.setdefault("ESCDELAY", "25")

# ==============================================================================
# PATHS & PREFERENCES
# ==============================================================================
STATE_HOME = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
DEFAULT_UI_PREFS_PATH = os.path.join(STATE_HOME, "study-desk", "ui.json")
# One-time migration sources (read on first load, then left in place for the user to delete).
LEGACY_STATE_UI_PREFS_PATH = os.path.join(STATE_HOME, "course-hub", "ui.json")
LEGACY_UI_PREFS_PATH = os.path.expanduser("~/.config/course-hub/ui.json")

DEFAULT_THEME = "terminal"
DEFAULT_OPEN_MODE = "tile"
OPEN_MODES: Tuple[str, ...] = ("tile", "float", "inline", "obsidian")
OPEN_MODE_LABELS: Dict[str, str] = {
    "tile": "Tiled Window",
    "float": "Floating Window",
    "inline": "This Terminal",
    "obsidian": "Obsidian",
}

DEFAULT_VAULT_DIR = os.path.expanduser("~/vault/Classes")
DEFAULT_TODOS_DB = os.path.expanduser("~/.local/share/todo-tui/todos.db")
DEFAULT_CONFIG_ENV = os.path.expanduser("~/.config/canvas-sync/config.env")
TOGGLE_VALUES: Tuple[str, ...] = ("auto", "on", "off")
OS_HOOK_KEYS: Tuple[str, ...] = ("sketchybar", "reminders", "windowing")
OS_HOOK_LABELS: Dict[str, str] = {
    "sketchybar": "SketchyBar Trigger",
    "reminders": "Apple Reminders Bridge",
    "windowing": "Ghostty / AeroSpace Windowing",
}
DEFAULT_CLASS_PREVIEW_LIMIT = 5
CLASS_PREVIEW_CHOICES: Tuple[int, ...] = (3, 5, 8, 10)
DEFAULT_CLASS_PAGE_SIZE = 10
CLASS_PAGE_CHOICES: Tuple[int, ...] = (5, 10, 15, 20)
DEFAULT_DUE_PREVIEW_LIMIT = 15
DUE_PREVIEW_CHOICES: Tuple[int, ...] = (5, 10, 15, 20, 30)

PATH_PREFS: Tuple[str, ...] = ("vault_dir", "todos_db")
SETTINGS_FIELDS: Tuple[Tuple[str, str, str], ...] = (
    ("vault_dir", "Vault Directory (Classes/)", "path"),
    ("todos_db", "Todos Database", "path"),
    ("ai_model", "AI Model", "model"),
    ("open_mode", "Default Open Mode", "choice"),
    ("sketchybar", OS_HOOK_LABELS["sketchybar"], "toggle"),
    ("reminders", OS_HOOK_LABELS["reminders"], "toggle"),
    ("windowing", OS_HOOK_LABELS["windowing"], "toggle"),
    ("class_preview_limit", "Class Section Preview", "int_choice"),
    ("class_page_size", "Load-More Step Size", "int_choice"),
    ("due_preview_limit", "Due Soon Initial Limit", "int_choice"),
)
# Env keys written back to config.env when the Settings sheet changes a value.
CONFIG_ENV_KEYS: Dict[str, str] = {
    "vault_dir": "STUDY_DESK_VAULT_DIR",
    "todos_db": "TODO_DB_PATH",
    "ai_model": "VAULT_ASK_MODEL",
    "open_mode": "STUDY_DESK_OPEN_MODE",
}

# Uniform naming: new STUDY_DESK_* variables win, legacy COURSE_* / COURSE_HUB_*
# names remain as backward-compatible fallbacks so existing config.env files and
# shell environments keep working.


def env_setting(*names: str) -> str:
    """First non-empty value from the process environment, in priority order."""
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return ""


def cfg_setting(cfg: Optional[Dict[str, str]], *names: str) -> str:
    """First non-empty value from a config.env dict, in priority order."""
    for name in names:
        value = (cfg or {}).get(name)
        if value:
            return value
    return ""


def env_flag(*names: str) -> bool:
    """True when any named environment variable is exactly '1'."""
    for name in names:
        if os.environ.get(name) == "1":
            return True
    return False


def headless_enabled() -> bool:
    return env_flag("STUDY_DESK_HEADLESS", "COURSE_HUB_HEADLESS")


def no_probe_enabled() -> bool:
    return env_flag("STUDY_DESK_NO_PROBE", "COURSE_HUB_NO_PROBE")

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

THEME_LABELS: Dict[str, str] = {
    "terminal": "Ghostty / Terminal Native",
    "catppuccin-mocha": "Catppuccin Mocha",
    "tokyo-night": "Tokyo Night",
    "tokyo-night-expressive": "Expressive Tokyo Night",
    "gruvbox-dark": "Gruvbox Dark",
    "gruvbox-hard": "Gruvbox High Contrast",
    "nord": "Nord",
    "rose-pine": "Rose Pine",
    "dark-borland": "Dark Borland",
    "hacker-green": "Hacker Green",
    "monochrome-dark": "Monochrome Dark",
    "monochrome-light": "Monochrome Light",
    "omarchy-royal": "Omarchy Purple & Gold",
    "omarchy-cyber": "Omarchy Emerald & Cyan",
}

# ==============================================================================
# SEMANTIC STYLE SYSTEM (roles x surfaces)
# ==============================================================================
ROLES: Tuple[str, ...] = ("text", "muted", "accent", "success", "warn", "danger", "badge")
SURFACES: Tuple[str, ...] = ("base", "panel", "overlay", "chrome", "callout")
SPECIALS: Tuple[str, ...] = (
    "header",
    "header_accent",
    "tab_active",
    "sel_focus",
    "sel_idle",
    "footer",
    "footer_key",
    "status",
    "status_accent",
    "scrollbar",
)

# Bottom-bar styles.  On the `terminal` theme every background is the terminal
# default, so the status strip is rendered with A_REVERSE (a Vim-style
# statusline) to guarantee contrast on any terminal palette.
_BAR_REVERSED = ("status", "status_accent")


_ROLE_SURFACE_KEYS: Tuple[Tuple[str, str], ...] = tuple(
    (surface, role) for surface in SURFACES for role in ROLES
)
_PAIR_KEYS: Tuple[Any, ...] = tuple(_ROLE_SURFACE_KEYS) + tuple(SPECIALS)
PAIR_IDS: Dict[Any, int] = {key: idx + 1 for idx, key in enumerate(_PAIR_KEYS)}
THEME_PAIR_COUNT = len(PAIR_IDS)

# Palette spec: one fg per role, one bg per surface, plus a few fixed pairs.
THEME_SPECS: Dict[str, Dict[str, Any]] = {
    "terminal": {
        "fg": {
            "text": -1, "bright": -1, "muted": 244, "accent": curses.COLOR_CYAN,
            "success": curses.COLOR_GREEN, "warn": curses.COLOR_YELLOW,
            "danger": curses.COLOR_RED, "badge": curses.COLOR_MAGENTA,
            "dark": curses.COLOR_BLACK,
        },
        "bg": {"base": -1, "panel": 235, "overlay": 238, "chrome": 234, "chrome_hi": 236,
               "callout": 22, "sel_idle": 237},
    },
    "catppuccin-mocha": {
        "fg": {
            "text": 254, "bright": 255, "muted": 245, "accent": 117,
            "success": 114, "warn": 222, "danger": 210, "badge": 183, "dark": 232,
        },
        "bg": {"base": -1, "panel": 236, "overlay": 239, "chrome": 233, "chrome_hi": 237,
               "callout": 23, "sel_idle": 241},
    },
    "tokyo-night": {
        "fg": {
            "text": 252, "bright": 255, "muted": 244, "accent": 75,
            "success": 115, "warn": 221, "danger": 204, "badge": 141, "dark": 232,
        },
        "bg": {"base": -1, "panel": 236, "overlay": 239, "chrome": 233, "chrome_hi": 237,
               "callout": 23, "sel_idle": 241},
    },
    "gruvbox-dark": {
        "fg": {
            "text": 223, "bright": 229, "muted": 245, "accent": 109,
            "success": 142, "warn": 214, "danger": 167, "badge": 175, "dark": 235,
        },
        "bg": {"base": -1, "panel": 237, "overlay": 240, "chrome": 234, "chrome_hi": 238,
               "callout": 22, "sel_idle": 241},
    },
    "nord": {
        "fg": {
            "text": 253, "bright": 255, "muted": 245, "accent": 110,
            "success": 108, "warn": 222, "danger": 174, "badge": 139, "dark": 234,
        },
        "bg": {"base": -1, "panel": 237, "overlay": 240, "chrome": 234, "chrome_hi": 238,
               "callout": 23, "sel_idle": 241},
    },
    "rose-pine": {
        "fg": {
            "text": 253, "bright": 255, "muted": 245, "accent": 152,
            "success": 109, "warn": 222, "danger": 211, "badge": 183, "dark": 234,
        },
        "bg": {"base": -1, "panel": 236, "overlay": 239, "chrome": 233, "chrome_hi": 237,
               "callout": 23, "sel_idle": 240},
    },
    "dark-borland": {
        "fg": {
            "text": 255, "bright": 255, "muted": 146, "accent": 226,
            "success": 82, "warn": 226, "danger": 196, "badge": 51, "dark": 17,
        },
        "bg": {"base": -1, "panel": 17, "overlay": 18, "chrome": 17, "chrome_hi": 19,
               "callout": 18, "sel_idle": 20},
    },
    "hacker-green": {
        "fg": {
            "text": 157, "bright": 194, "muted": 65, "accent": 46,
            "success": 82, "warn": 190, "danger": 203, "badge": 48, "dark": 232,
        },
        "bg": {"base": -1, "panel": 233, "overlay": 22, "chrome": 232, "chrome_hi": 234,
               "callout": 22, "sel_idle": 28},
    },
    "monochrome-dark": {
        "fg": {
            "text": 254, "bright": 255, "muted": 245, "accent": 255,
            "success": 252, "warn": 248, "danger": 253, "badge": 250, "dark": 232,
        },
        "bg": {"base": -1, "panel": 234, "overlay": 236, "chrome": 233, "chrome_hi": 235,
               "callout": 237, "sel_idle": 238},
    },
    "monochrome-light": {
        "fg": {
            "text": 233, "bright": 232, "muted": 242, "accent": 232,
            "success": 235, "warn": 237, "danger": 232, "badge": 239, "dark": 255,
        },
        "bg": {"base": -1, "panel": 254, "overlay": 252, "chrome": 253, "chrome_hi": 251,
               "callout": 252, "sel_idle": 250},
    },
    "gruvbox-hard": {
        "fg": {
            "text": 223, "bright": 229, "muted": 245, "accent": 208,
            "success": 108, "warn": 214, "danger": 167, "badge": 175, "dark": 234,
        },
        "bg": {"base": -1, "panel": 236, "overlay": 239, "chrome": 234, "chrome_hi": 237,
               "callout": 22, "sel_idle": 240},
    },
    "tokyo-night-expressive": {
        "fg": {
            "text": 253, "bright": 255, "muted": 103, "accent": 141,
            "success": 79, "warn": 221, "danger": 198, "badge": 81, "dark": 232,
        },
        "bg": {"base": -1, "panel": 235, "overlay": 238, "chrome": 233, "chrome_hi": 236,
               "callout": 53, "sel_idle": 54},
    },
    "omarchy-royal": {
        "fg": {
            "text": 254, "bright": 255, "muted": 140, "accent": 135,
            "success": 84, "warn": 220, "danger": 203, "badge": 220, "dark": 232,
        },
        "bg": {"base": -1, "panel": 235, "overlay": 53, "chrome": 233, "chrome_hi": 54,
               "callout": 54, "sel_idle": 55},
    },
    "omarchy-cyber": {
        "fg": {
            "text": 254, "bright": 255, "muted": 73, "accent": 42,
            "success": 85, "warn": 220, "danger": 204, "badge": 44, "dark": 232,
        },
        "bg": {"base": -1, "panel": 23, "overlay": 24, "chrome": 233, "chrome_hi": 23,
               "callout": 23, "sel_idle": 30},
    },
}

_FALLBACK_8: Dict[str, Any] = {
    "fg": {
        "text": curses.COLOR_WHITE, "bright": curses.COLOR_WHITE, "muted": curses.COLOR_WHITE,
        "accent": curses.COLOR_CYAN, "success": curses.COLOR_GREEN,
        "warn": curses.COLOR_YELLOW, "danger": curses.COLOR_RED,
        "badge": curses.COLOR_MAGENTA, "dark": curses.COLOR_BLACK,
    },
    "bg": {"base": -1, "panel": -1, "overlay": -1, "chrome": -1, "chrome_hi": -1,
           "callout": -1, "sel_idle": curses.COLOR_BLUE},
}

# Legacy CP_* aliases (call sites may keep using them; they resolve to the
# base/panel/overlay pair that matches the surface they are drawn on).
CP_HEADER = PAIR_IDS["header"]
CP_HEADER_ACCENT = PAIR_IDS["header_accent"]
CP_ACTIVE_TAB = PAIR_IDS["tab_active"]
CP_SIDEBAR = PAIR_IDS[("panel", "text")]
CP_SIDEBAR_SEL = PAIR_IDS["sel_focus"]
CP_MAIN_SEL = PAIR_IDS["sel_focus"]
CP_INACTIVE_SEL = PAIR_IDS["sel_idle"]
CP_ACCENT = PAIR_IDS[("base", "accent")]
CP_SUCCESS = PAIR_IDS[("base", "success")]
CP_WARN = PAIR_IDS[("base", "warn")]
CP_DANGER = PAIR_IDS[("base", "danger")]
CP_MUTED = PAIR_IDS[("base", "muted")]
CP_BADGE = PAIR_IDS[("base", "badge")]
CP_DRAWER = PAIR_IDS[("overlay", "text")]
CP_FOOTER = PAIR_IDS["footer"]
CP_FOOTER_KEY = PAIR_IDS["footer_key"]
CP_STATUS = PAIR_IDS["status"]
CP_STATUS_ACCENT = PAIR_IDS["status_accent"]
CP_SCROLL = PAIR_IDS["scrollbar"]

# Per-app pane visibility (both TUIs share one prefs file, keys are distinct).
PANE_PREFS: Tuple[str, ...] = ("show_preview", "show_sidebar", "show_left", "show_right")

_ACTIVE_THEME = DEFAULT_THEME


def pair_spec(theme: str, use_256: bool = True) -> Dict[Any, Tuple[int, int]]:
    """Return the complete pair table (pair-key -> (fg, bg)) for a theme."""
    spec = THEME_SPECS.get(theme, THEME_SPECS[DEFAULT_THEME]) if use_256 else _FALLBACK_8
    fg = spec["fg"]
    bg = spec["bg"]
    out: Dict[Any, Tuple[int, int]] = {}
    for surface, role in _ROLE_SURFACE_KEYS:
        out[(surface, role)] = (fg[role], bg[surface])
    out["header"] = (fg["bright"], bg["chrome"])
    out["header_accent"] = (fg["accent"], bg["chrome"])
    out["tab_active"] = (fg["dark"], fg["accent"])
    out["sel_focus"] = (fg["dark"], fg["accent"])
    out["sel_idle"] = (fg["bright"], bg["sel_idle"])
    out["footer"] = (fg["text"], bg["chrome"])
    out["footer_key"] = (fg["accent"], bg["chrome"])
    out["status"] = (fg["bright"], bg["chrome_hi"])
    out["status_accent"] = (fg["accent"], bg["chrome_hi"])
    out["scrollbar"] = (fg["muted"], bg["base"])
    return out


def normalize_theme(name: Optional[str]) -> str:
    raw = (name or "").strip().lower().replace("_", "-")
    return raw if raw in THEME_NAMES else DEFAULT_THEME


def init_theme(theme_name: Optional[str] = None) -> str:
    """Initialise every semantic color pair (256-color, with an 8-color fallback)."""
    global _ACTIVE_THEME
    chosen = normalize_theme(theme_name)
    _ACTIVE_THEME = chosen
    try:
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
            except curses.error:
                pass
            use_256 = getattr(curses, "COLORS", 8) >= 256
            table = pair_spec(chosen, use_256=use_256)
            for key, (fg, bg) in table.items():
                pid = PAIR_IDS[key]
                try:
                    curses.init_pair(pid, fg, bg)
                except curses.error:
                    try:
                        curses.init_pair(pid, fg, -1)
                    except curses.error:
                        pass
    except curses.error:
        pass
    return chosen


def sanitize_curses_term() -> str:
    """Switch macOS system ncurses 6.0 off terminfo entries that advertise `rep`.

    Apple's system ncurses 6.0 (2015) has a `repeat_char` bug that casts
    repeated non-ASCII code points to 8-bit char when `$TERM` (such as
    `xterm-ghostty`) defines `rep`, corrupting box borders and block art.
    `xterm-256color` supports 256 colors, mouse, and UTF-8 without `rep`.
    """
    term = os.environ.get("TERM", "")
    nc_ver = getattr(curses, "ncurses_version", None)
    if (
        sys.platform == "darwin"
        and nc_ver is not None
        and tuple(nc_ver[:2]) < (6, 2)
        and term
        and term not in ("xterm-256color", "dumb", "vt100")
    ):
        os.environ["TERM"] = "xterm-256color"
        return "xterm-256color"
    return term


def set_escdelay(ms: int = 25) -> None:
    """Best-effort immediate-Esc setup (curses may ignore this after initscr)."""
    os.environ.setdefault("ESCDELAY", str(ms))
    try:
        if hasattr(curses, "set_escdelay"):
            curses.set_escdelay(ms)
    except Exception:
        pass


def attr(role: str = "text", surface: str = "base", bold: bool = False) -> int:
    """Resolve a semantic (role, surface) style to a curses attribute."""
    key: Any = (surface, role)
    pid = PAIR_IDS.get(key) or PAIR_IDS[("base", "text")]
    value = curses.color_pair(pid)
    if bold:
        value |= curses.A_BOLD
    return value


def special(name: str, bold: bool = False) -> int:
    """Resolve one of the fixed SPECIALS styles (header, tab_active, ...)."""
    pid = PAIR_IDS.get(name) or PAIR_IDS[("base", "text")]
    value = curses.color_pair(pid)
    if name in _BAR_REVERSED and _ACTIVE_THEME == DEFAULT_THEME:
        value |= curses.A_REVERSE
    if bold:
        value |= curses.A_BOLD
    return value


# ==============================================================================
# PREFS (XDG state, merge-on-write, legacy migration)
# ==============================================================================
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


def expand_home(path: str) -> str:
    return os.path.expanduser(str(path or "").strip())


def compact_home(path: str) -> str:
    """Store the home directory as `~` so ui.json stays machine-agnostic."""
    exp = os.path.expanduser(str(path or "").strip())
    home = os.path.expanduser("~")
    if exp == home:
        return "~"
    if home and exp.startswith(home + os.sep):
        return "~" + exp[len(home):]
    return exp


def _norm_limit(value: Any, default: int, lo: int = 1, hi: int = 100) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _normalize_prefs(raw: Dict[str, Any], fallback_theme: str = "") -> Dict[str, Any]:
    theme = raw.get("theme") or fallback_theme or DEFAULT_THEME
    thinking = str(raw.get("thinking") or "auto").strip().lower()
    mode = str(raw.get("open_mode") or DEFAULT_OPEN_MODE).strip().lower()
    return {
        "theme": normalize_theme(str(theme)),
        "show_preview": bool(raw.get("show_preview", False)),
        "show_sidebar": bool(raw.get("show_sidebar", True)),
        "show_left": bool(raw.get("show_left", True)),
        "show_right": bool(raw.get("show_right", True)),
        "thinking": thinking if thinking in ("auto", "on", "off") else "auto",
        "open_mode": mode if mode in OPEN_MODES else DEFAULT_OPEN_MODE,
        # Machine-agnostic settings (persisted here, mirrored into config.env).
        "vault_dir": expand_home(str(raw.get("vault_dir") or DEFAULT_VAULT_DIR)),
        "todos_db": expand_home(str(raw.get("todos_db") or DEFAULT_TODOS_DB)),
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
    exp = os.path.expanduser(path or DEFAULT_UI_PREFS_PATH)
    prefs = _normalize_prefs(
        {
            "theme": env_theme or DEFAULT_THEME,
            "vault_dir": env_vault or DEFAULT_VAULT_DIR,
            "todos_db": env_db or DEFAULT_TODOS_DB,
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
        for legacy in (LEGACY_STATE_UI_PREFS_PATH, LEGACY_UI_PREFS_PATH):
            if legacy == exp or not os.path.isfile(legacy):
                continue
            raw = _read_json(legacy)
            if raw:
                save_ui_prefs(_normalize_prefs(raw, fallback_theme=env_theme), exp)
                break

    if raw:
        current = _normalize_prefs(raw, fallback_theme=env_theme)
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


def save_ui_prefs(prefs: Dict[str, Any], path: Optional[str] = None) -> bool:
    """Atomically merge-write prefs so concurrent TUIs never clobber each other."""
    exp = os.path.expanduser(path or DEFAULT_UI_PREFS_PATH)
    try:
        parent = os.path.dirname(exp)
        if parent:
            os.makedirs(parent, exist_ok=True)
        merged = _read_json(exp)
        merged.update(prefs)
        clean = _normalize_prefs(merged)
        for key in PATH_PREFS:
            clean[key] = compact_home(clean[key])
        tmp = f"{exp}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, indent=2)
            f.write("\n")
        os.replace(tmp, exp)
        return True
    except OSError:
        return False


# ==============================================================================
# SETTINGS: PER-FIELD AUTO-DETECT & CONFIG.ENV SYNC
# ==============================================================================
def detect_vault_dir() -> str:
    """Find the most plausible Classes directory without touching any setting."""
    candidates = [
        env_setting("STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR"),
        os.path.expanduser("~/vault/Classes"),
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
    return DEFAULT_VAULT_DIR


def detect_todos_db() -> str:
    candidates = [
        os.environ.get("TODO_DB_PATH", ""),
        os.path.expanduser("~/.local/share/todo-tui/todos.db"),
        os.path.expanduser("~/Library/Application Support/todo-tui/todos.db"),
    ]
    for cand in candidates:
        exp = expand_home(cand)
        if exp and os.path.isfile(exp):
            return exp
    return DEFAULT_TODOS_DB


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


def detect_hf_models() -> List[Tuple[str, str]]:
    """Return [(label, value)] for locally cached HuggingFace/MLX models."""
    found: List[Tuple[str, str]] = []
    seen = set()
    for root in _hf_cache_roots():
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


def detect_ai_models(include_ollama: bool = True) -> List[Dict[str, str]]:
    """Combine cached MLX/HF models and Ollama tags for the interactive model picker."""
    rows: List[Dict[str, str]] = []
    seen = set()
    for label, value in detect_hf_models():
        if value not in seen:
            seen.add(value)
            rows.append({"label": label, "value": value, "source": "huggingface"})
    if include_ollama:
        for label, value in detect_ollama_models():
            if value not in seen:
                seen.add(value)
                rows.append({"label": label, "value": value, "source": "ollama"})
    return rows


def detect_os_hooks() -> Dict[str, bool]:
    sketchybar = bool(shutil.which("sketchybar")) or os.path.isfile("/opt/homebrew/bin/sketchybar")
    reminders = os.path.isfile(os.path.expanduser("~/.local/bin/reminders-bridge"))
    windowing = bool(find_open_doc_script()) and (
        os.path.isdir("/Applications/Ghostty.app")
        or bool(shutil.which("ghostty"))
    )
    return {"sketchybar": sketchybar, "reminders": reminders, "windowing": windowing}


def resolve_os_hook(value: str, detected: Optional[bool] = None) -> bool:
    setting = _norm_toggle(value)
    if setting == "on":
        return True
    if setting == "off":
        return False
    if detected is None:
        detected = detect_os_hooks().get("sketchybar", False)
    return bool(detected)


def sync_config_env(prefs: Dict[str, Any], path: Optional[str] = None) -> bool:
    """Merge the Settings values into config.env without disturbing other keys."""
    exp = os.path.expanduser(path or DEFAULT_CONFIG_ENV)
    updates: Dict[str, str] = {}
    for pref_key, env_key in CONFIG_ENV_KEYS.items():
        value = prefs.get(pref_key)
        if pref_key == "ai_model" and not value:
            continue
        if pref_key in PATH_PREFS:
            value = compact_home(str(value or ""))
        if value is not None:
            updates[env_key] = str(value)
    try:
        parent = os.path.dirname(exp)
        if parent:
            os.makedirs(parent, exist_ok=True)
        existing: List[str] = []
        if os.path.isfile(exp):
            with open(exp, "r", encoding="utf-8", errors="replace") as f:
                existing = f.read().splitlines()
        written = set()
        out: List[str] = []
        for line in existing:
            stripped = line.strip()
            key = stripped.split("=", 1)[0].strip() if "=" in stripped and not stripped.startswith("#") else ""
            if key in updates:
                out.append(f"{key}={updates[key]}")
                written.add(key)
            else:
                out.append(line)
        missing = [k for k in updates if k not in written]
        if missing:
            if out and out[-1].strip():
                out.append("")
            out.append("# Study Desk settings (managed by the Settings menu)")
            for key in missing:
                out.append(f"{key}={updates[key]}")
        tmp = f"{exp}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(out).rstrip("\n") + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, exp)
        return True
    except OSError:
        return False


def setting_display(prefs: Dict[str, Any], key: str) -> str:
    value = prefs.get(key)
    if key in PATH_PREFS:
        return compact_home(str(value or ""))
    if key == "ai_model":
        return str(value or "(auto / backend default)")
    if key == "open_mode":
        mode = str(value or DEFAULT_OPEN_MODE)
        return f"{mode} · {OPEN_MODE_LABELS.get(mode, mode)}"
    if key in OS_HOOK_KEYS:
        setting = _norm_toggle(value)
        detected = detect_os_hooks().get(key, False)
        state = "detected" if detected else "not found"
        return f"{setting} · {state}"
    if key in ("class_preview_limit", "class_page_size", "due_preview_limit"):
        defaults = {
            "class_preview_limit": DEFAULT_CLASS_PREVIEW_LIMIT,
            "class_page_size": DEFAULT_CLASS_PAGE_SIZE,
            "due_preview_limit": DEFAULT_DUE_PREVIEW_LIMIT,
        }
        return f"{_norm_limit(value, defaults[key])} items"
    return str(value or "")


def apply_auto_detect(prefs: Dict[str, Any], key: str) -> str:
    """Auto-detect exactly one field; never touches any other chosen path."""
    if key == "vault_dir":
        prefs["vault_dir"] = detect_vault_dir()
        return f"Vault -> {compact_home(prefs['vault_dir'])}"
    if key == "todos_db":
        prefs["todos_db"] = detect_todos_db()
        return f"Todos DB -> {compact_home(prefs['todos_db'])}"
    if key == "ai_model":
        models = detect_ai_models()
        if models:
            prefs["ai_model"] = models[0]["value"]
            return f"AI model -> {models[0]['value']}"
        return "No cached HF/MLX or Ollama models found."
    if key == "open_mode":
        prefs["open_mode"] = DEFAULT_OPEN_MODE
        return f"Open mode -> {DEFAULT_OPEN_MODE}"
    if key in OS_HOOK_KEYS:
        prefs[key] = "auto"
        detected = detect_os_hooks().get(key, False)
        return f"{OS_HOOK_LABELS.get(key, key)} -> auto ({'detected' if detected else 'not found'})"
    if key == "class_preview_limit":
        prefs[key] = DEFAULT_CLASS_PREVIEW_LIMIT
        return f"Class Section Preview -> {DEFAULT_CLASS_PREVIEW_LIMIT} items"
    if key == "class_page_size":
        prefs[key] = DEFAULT_CLASS_PAGE_SIZE
        return f"Load-More Step Size -> {DEFAULT_CLASS_PAGE_SIZE} items"
    if key == "due_preview_limit":
        prefs[key] = DEFAULT_DUE_PREVIEW_LIMIT
        return f"Due Soon Initial Limit -> {DEFAULT_DUE_PREVIEW_LIMIT} items"
    return ""


# ==============================================================================
# TEXT / MARKDOWN HELPERS
# ==============================================================================
CANVAS_HOST_PAT = r"(?:[^\s)\]<>\"']*instructure\.com|canvas\.[a-z0-9.-]+)"
CANVAS_MD_LINK_RE = re.compile(
    rf"\[([^\]]*)\]\((https?://{CANVAS_HOST_PAT}[^\s)]*)\)",
    re.IGNORECASE,
)
CANVAS_RAW_URL_RE = re.compile(
    rf"https?://{CANVAS_HOST_PAT}[^\s)\]<>\"']*",
    re.IGNORECASE,
)
GENERIC_URL_RE = re.compile(r"https?://[^\s)\]<>\"']+", re.IGNORECASE)
MD_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[Open in Canvas\]|\[W?\d+\])")
CITE_RE = re.compile(r"^\[(W?\d+)\]$")


def clean_canvas_urls(text: str) -> Tuple[str, List[str]]:
    """Replace noisy Canvas URLs with an `[Open in Canvas]` badge and return them."""
    urls: List[str] = []

    def _add(u: str) -> str:
        clean_u = u.rstrip(".,;:!?")
        if clean_u and clean_u not in urls:
            urls.append(clean_u)
        return "[Open in Canvas]"

    step1 = CANVAS_MD_LINK_RE.sub(lambda m: _add(m.group(2)), text or "")
    step2 = CANVAS_RAW_URL_RE.sub(lambda m: _add(m.group(0)), step1)
    if not urls:
        for m in GENERIC_URL_RE.finditer(step2):
            u = m.group(0).rstrip(".,;:!?")
            if u and u not in urls:
                urls.append(u)
    return step2, urls


def parse_markdown_spans(line: str, base_style: str = "normal") -> List[Tuple[str, str]]:
    """Split a single Markdown line into [(text, style_role), ...]."""
    out: List[Tuple[str, str]] = []
    pos = 0
    for m in MD_INLINE_RE.finditer(line):
        if m.start() > pos:
            out.append((line[pos:m.start()], base_style))
        tok = m.group(0)
        if tok == "[Open in Canvas]":
            out.append((tok, "badge"))
        elif CITE_RE.match(tok):
            out.append((tok, "cite"))
        elif tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            out.append((tok[2:-2], "bold"))
        elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
            out.append((tok[1:-1], "code"))
        else:
            out.append((tok, base_style))
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], base_style))
    return out or [("", base_style)]


def markdown_rows(text: str, width: int) -> List[Tuple[str, List[Tuple[str, str]]]]:
    """Convert Markdown into wrapped `(plain_text, [(chunk, style)])` display rows."""
    w = max(16, width)
    rows: List[Tuple[str, List[Tuple[str, str]]]] = []
    in_code = False

    for raw in (text or "").splitlines():
        line = raw.rstrip("\r")
        s = line.strip()

        if s.startswith("```"):
            in_code = not in_code
            label = s[3:].strip()
            rule = f"╭─ {label} ─" if (in_code and label) else ("╭──" if in_code else "╰──")
            rows.append(("rule", [(rule[:w], "muted")]))
            continue

        if in_code:
            wrapped = textwrap.wrap(
                line, width=max(8, w - 2), replace_whitespace=False, drop_whitespace=False
            ) or [""]
            for chunk in wrapped:
                rows.append(("code", [("│ ", "muted"), (chunk, "code")]))
            continue

        if not s:
            rows.append(("blank", [("", "normal")]))
            continue

        if re.match(r"^(---+|\*\*\*+|===+)\s*$", s):
            rows.append(("rule", [("─" * min(w, 48), "muted")]))
            continue

        if s.startswith("# "):
            for chunk in textwrap.wrap(s[2:].strip(), width=w) or [""]:
                rows.append(("h1", [(chunk, "h1")]))
            continue
        if s.startswith("## "):
            for chunk in textwrap.wrap(s[3:].strip(), width=w) or [""]:
                rows.append(("h2", [(chunk, "h2")]))
            continue
        if s.startswith("### ") or s.startswith("#### "):
            for chunk in textwrap.wrap(s.lstrip("# ").strip(), width=w) or [""]:
                rows.append(("h3", [(chunk, "h3")]))
            continue

        if s.startswith(">"):
            qtxt = s.lstrip(">").strip()
            for chunk in textwrap.wrap(qtxt, width=max(8, w - 2)) or [""]:
                rows.append(("quote", [("▎ ", "muted")] + parse_markdown_spans(chunk)))
            continue

        bm = re.match(r"^(\s*)([-*•]|\d+\.)\s+(.+)$", line)
        if bm:
            indent_len = min(len(bm.group(1)), 4)
            marker = bm.group(2)
            body = bm.group(3)
            bullet = "•" if marker in ("-", "*", "•") else marker
            lead = " " * indent_len + bullet + " "
            sub = " " * len(lead)
            wrapped = textwrap.wrap(body, width=max(8, w - len(lead))) or [""]
            for idx, chunk in enumerate(wrapped):
                pfx = lead if idx == 0 else sub
                rows.append(("bullet", [(pfx, "bullet")] + parse_markdown_spans(chunk)))
            continue

        for chunk in textwrap.wrap(line, width=w) or [""]:
            rows.append(("text", parse_markdown_spans(chunk)))

    return [("".join(part for part, _style in spans), spans) for _kind, spans in rows]


_STYLE_ROLE: Dict[str, Tuple[str, int]] = {
    # style -> (role, bold)
    "normal": ("text", 0),
    "bold": ("text", 1),
    "h1": ("accent", 1),
    "h2": ("success", 1),
    "h3": ("warn", 1),
    "code": ("accent", 0),
    "code_block": ("accent", 0),
    "cite": ("badge", 1),
    "dim": ("muted", 0),
    "badge": ("badge", 1),
    "bullet": ("accent", 0),
    "quote": ("muted", 0),
    "rule": ("muted", 0),
    "muted": ("muted", 0),
    "meta": ("muted", 0),
}


def style_attr(style: str, surface: str = "base") -> int:
    role, bold = _STYLE_ROLE.get(style, ("text", 0))
    return attr(role, surface, bold=bool(bold))


def render_spans(
    stdscr: Any,
    y: int,
    x: int,
    max_w: int,
    spans: Sequence[Tuple[str, str]],
    surface: str = "base",
    base_style: str = "normal",
) -> None:
    """Render one row of (text, style) spans, clipped to `max_w`."""
    cx = x
    rem = max_w
    for txt, style in spans:
        if rem <= 0:
            break
        chunk = txt[:rem]
        if not chunk:
            continue
        st = style if style in _STYLE_ROLE else base_style
        safe_addnstr(stdscr, y, cx, chunk, rem, style_attr(st, surface))
        cx += len(chunk)
        rem -= len(chunk)


def render_markdown_lines(
    stdscr: Any,
    text: str,
    y: int,
    x: int,
    h: int,
    w: int,
    scroll: int = 0,
    base_pair: int = 0,
    surface: str = "base",
) -> Dict[str, Any]:
    """Render wrapped Markdown into `(y, x, h, w)`; returns total lines + badge rects."""
    if h <= 0 or w <= 0:
        return {"total_lines": 0, "canvas_badge_rects": []}

    rows = markdown_rows(text, max(10, w))
    total = len(rows)
    start = max(0, min(scroll, max(0, total - h)))
    visible = rows[start:start + h]
    badge_rects: List[Tuple[int, int, int, int]] = []

    for row_off, (_kind, spans) in enumerate(visible):
        ry = y + row_off
        cx = x
        rem = w
        for chunk, style in spans:
            if rem <= 0:
                break
            draw_txt = chunk[:rem]
            if not draw_txt:
                continue
            if style == "badge" and draw_txt.startswith("[Open in Canvas]"):
                badge_rects.append((ry, cx, 1, len(draw_txt)))
            role = _STYLE_ROLE.get(style, ("text", 0))[0] if style in _STYLE_ROLE else "text"
            bold = _STYLE_ROLE.get(style, ("text", 0))[1]
            safe_addnstr(stdscr, ry, cx, draw_txt, rem, attr(role, surface, bool(bold)))
            cx += len(draw_txt)
            rem -= len(draw_txt)

    return {"total_lines": total, "canvas_badge_rects": badge_rects}


# ==============================================================================
# LOW-LEVEL CURSES HELPERS
# ==============================================================================
def safe_addnstr(
    stdscr: Any,
    y: int,
    x: int,
    text: str,
    max_len: int,
    attr_value: int = 0,
) -> None:
    """addnstr() clipped to the window, never raising at the bottom-right corner."""
    h, w = stdscr.getmaxyx()
    if y < 0 or y >= h or x < 0 or x >= w or max_len <= 0:
        return
    limit = min(max_len, w - x - (1 if y == h - 1 and x + max_len >= w else 0))
    if limit <= 0:
        return
    try:
        stdscr.addnstr(y, x, text, limit, attr_value)
    except curses.error:
        pass


BUTTON1_PRESSED = getattr(curses, "BUTTON1_PRESSED", 0x2)
BUTTON1_RELEASED = getattr(curses, "BUTTON1_RELEASED", 0x1)
BUTTON1_CLICKED = getattr(curses, "BUTTON1_CLICKED", 0x4)
BUTTON1_DOUBLE_CLICKED = getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0x8)
BUTTON4_PRESSED = getattr(curses, "BUTTON4_PRESSED", 0x10000)
BUTTON5_PRESSED = getattr(curses, "BUTTON5_PRESSED", 0x200000)


def enable_mouse() -> bool:
    """Safely enable ncurses click and scroll wheel events."""
    try:
        mask = getattr(curses, "ALL_MOUSE_EVENTS", 0xFFFFFFFF) | getattr(curses, "REPORT_MOUSE_POSITION", 0)
        curses.mousemask(mask)
        if hasattr(curses, "mouseinterval"):
            curses.mouseinterval(180)
        return True
    except Exception:
        return False


def is_double_click(bstate: int) -> bool:
    return bool(bstate & BUTTON1_DOUBLE_CLICKED)


def is_left_click(bstate: int) -> bool:
    return bool(bstate & (BUTTON1_CLICKED | BUTTON1_PRESSED | BUTTON1_DOUBLE_CLICKED))


def is_wheel_up(bstate: int) -> bool:
    return bool(bstate & BUTTON4_PRESSED)


def is_wheel_down(bstate: int) -> bool:
    return bool(bstate & BUTTON5_PRESSED)


def _unread(stdscr: Any, ch: Any) -> None:
    """Best-effort push-back of one character read while disambiguating Esc."""
    try:
        if hasattr(curses, "unget_wch") and isinstance(ch, str):
            curses.unget_wch(ch)
            return
    except Exception:
        pass
    try:
        if isinstance(ch, str) and hasattr(stdscr, "ungetch"):
            stdscr.ungetch(ch)
    except Exception:
        pass


def read_key(stdscr: Any, restore_timeout: Optional[Callable[[], None]] = None) -> Any:
    """Read one key/mouse event, swallowing focus sequences and never stalling on Esc.

    A terminal escape sequence always starts with `ESC [` or `ESC O`.  Anything
    else after a lone `ESC` is ordinary typing that merely arrived while the app
    was busy (e.g. while a search subprocess ran), so it is pushed back instead
    of being swallowed as a bogus sequence.
    """
    ch = stdscr.get_wch()
    if ch == curses.KEY_MOUSE:
        try:
            _id, mx, my, _z, bstate = curses.getmouse()
            return ("MOUSE", (mx, my, bstate))
        except curses.error:
            return "__ESC_SEQ__"
    if ch == "\x1b":
        stdscr.nodelay(True)
        seq: List[str] = []
        try:
            first = stdscr.get_wch()
        except curses.error:
            first = None
        finally:
            if restore_timeout is not None:
                try:
                    restore_timeout()
                except Exception:
                    stdscr.nodelay(False)
            else:
                stdscr.nodelay(False)
        if first is None:
            return "\x1b"
        if str(first) not in ("[", "O"):
            _unread(stdscr, first)
            return "\x1b"
        seq.append(str(first))
        stdscr.nodelay(True)
        try:
            seq.append(str(stdscr.get_wch()))
        except curses.error:
            pass
        finally:
            if restore_timeout is not None:
                try:
                    restore_timeout()
                except Exception:
                    stdscr.nodelay(False)
            else:
                stdscr.nodelay(False)
        joined = "".join(seq)
        if joined == "[O":
            return "__FOCUS_OUT__"
        if joined == "[I":
            return "__FOCUS_IN__"
        if joined == "[Z":
            return "SHIFT_TAB"
        return "__ESC_SEQ__"
    return ch


def prompt_input(stdscr: Any, label: str, initial: str = "") -> Optional[str]:
    """Single-line input on the status row with horizontal scrolling."""
    h, w = stdscr.getmaxyx()
    buf: List[str] = list(initial)
    cur = len(buf)
    curses.curs_set(1)
    try:
        while True:
            h, w = stdscr.getmaxyx()
            max_w = max(8, w - 1)
            lbl = label[: max(4, max_w // 2)]
            avail = max(4, max_w - len(lbl) - 1)
            text = "".join(buf)
            if len(text) <= avail:
                vis = text
                cur_off = cur
            else:
                start = max(0, min(cur - avail + 2, len(text) - avail + 1))
                vis = ("…" if start > 0 else "") + text[start:start + avail - (1 if start > 0 else 0)]
                cur_off = (1 if start > 0 else 0) + (cur - start)
            line = (lbl + vis)[:max_w]
            safe_addnstr(stdscr, h - 1, 0, line.ljust(max_w), max_w, special("header", bold=True))
            try:
                stdscr.move(h - 1, min(max_w - 1, len(lbl) + max(0, cur_off)))
            except curses.error:
                pass
            stdscr.refresh()
            try:
                ch = read_key(stdscr)
            except curses.error:
                return None
            if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
                continue
            if isinstance(ch, tuple) and ch[0] == "MOUSE":
                continue
            if ch in ("\n", "\r", curses.KEY_ENTER):
                return "".join(buf).strip()
            if ch == "\x1b":
                return None
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                if cur > 0:
                    buf.pop(cur - 1)
                    cur -= 1
            elif ch == curses.KEY_DC:
                if cur < len(buf):
                    buf.pop(cur)
            elif ch == curses.KEY_LEFT:
                cur = max(0, cur - 1)
            elif ch == curses.KEY_RIGHT:
                cur = min(len(buf), cur + 1)
            elif ch in (curses.KEY_HOME, "\x01"):
                cur = 0
            elif ch in (curses.KEY_END, "\x05"):
                cur = len(buf)
            elif ch == "\x15":  # Ctrl-U
                buf.clear()
                cur = 0
            elif ch == "\x17":  # Ctrl-W
                while cur > 0 and buf[cur - 1].isspace():
                    buf.pop(cur - 1)
                    cur -= 1
                while cur > 0 and not buf[cur - 1].isspace():
                    buf.pop(cur - 1)
                    cur -= 1
            elif isinstance(ch, str) and ch.isprintable():
                buf.insert(cur, ch)
                cur += 1
    finally:
        curses.curs_set(0)


class HitRegistry:
    """Tracks interactive UI rects for deterministic ncurses mouse hit-testing."""

    def __init__(self) -> None:
        self._rects: List[Tuple[int, int, int, int, str, Any]] = []

    def clear(self) -> None:
        self._rects.clear()

    def add(self, y: int, x: int, h: int, w: int, action: str, payload: Any = None) -> None:
        if h > 0 and w > 0:
            self._rects.append((y, x, y + h, x + w, action, payload))

    def hit(self, my: int, mx: int) -> Optional[Tuple[str, Any]]:
        for y0, x0, y1, x1, action, payload in reversed(self._rects):
            if y0 <= my < y1 and x0 <= mx < x1:
                return action, payload
        return None


# ==============================================================================
# SHARED WIDGETS (boxes, bottom bars, pickers, theme picker, Which-Key)
# ==============================================================================
def ellipsize(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


def draw_box(
    stdscr: Any,
    y0: int,
    x0: int,
    box_h: int,
    box_w: int,
    title: str = "",
    surface: str = "overlay",
    border_role: str = "accent",
) -> None:
    """Fill a rounded box on `surface` and draw its border/title."""
    if box_h < 3 or box_w < 4:
        return
    fill = attr("text", surface)
    for ry in range(y0, y0 + box_h):
        safe_addnstr(stdscr, ry, x0, " " * box_w, box_w, fill)
    border = attr(border_role, surface, bold=True)
    if title:
        head = f" {title} "
        top = "╭─" + head + "─" * max(0, box_w - 3 - len(head)) + "╮"
    else:
        top = "╭" + "─" * (box_w - 2) + "╮"
    safe_addnstr(stdscr, y0, x0, ellipsize(top, box_w), box_w, border)
    for ry in range(y0 + 1, y0 + box_h - 1):
        safe_addnstr(stdscr, ry, x0, "│", 1, border)
        safe_addnstr(stdscr, ry, x0 + box_w - 1, "│", 1, border)
    safe_addnstr(stdscr, y0 + box_h - 1, x0, "╰" + "─" * (box_w - 2) + "╯", box_w, border)


def draw_bottom_bars(
    stdscr: Any,
    hint_items: Sequence[Tuple[str, str]],
    status: str,
    active_input: bool = False,
    right_status: str = "",
) -> None:
    """Row h-2: key hints on the chrome bar. Row h-1: high-contrast status strip.

    Keys are accent+bold, labels are body text (not muted), and the status strip
    uses a second, distinct chrome shade with an accent rail so the two bars read
    as deliberate chrome instead of one washed-out band.
    """
    h, w = stdscr.getmaxyx()
    if h < 2:
        return
    row = h - 2
    safe_addnstr(stdscr, row, 0, " " * max(0, w - 1), max(0, w - 1), special("footer"))
    cx = 0
    sep = "  "
    for idx, (key, label) in enumerate(hint_items):
        piece_key = f"{' ' if idx == 0 else sep}{key}"
        piece_lbl = f" {label}"
        if cx + len(piece_key) + len(piece_lbl) + 1 >= w:
            break
        safe_addnstr(stdscr, row, cx, piece_key, len(piece_key), special("footer_key", bold=True))
        cx += len(piece_key)
        safe_addnstr(stdscr, row, cx, piece_lbl, len(piece_lbl), special("footer"))
        cx += len(piece_lbl)

    if active_input:
        curses.curs_set(1)
        return
    curses.curs_set(0)
    srow = h - 1
    safe_addnstr(stdscr, srow, 0, " " * max(0, w - 1), max(0, w - 1), special("status"))
    safe_addnstr(stdscr, srow, 0, "▌", 1, special("status_accent", bold=True))
    avail = max(0, w - 3)
    right = ellipsize(right_status, max(0, avail // 3))
    left_w = max(0, avail - len(right) - (2 if right else 0))
    safe_addnstr(stdscr, srow, 2, ellipsize(status.lstrip(), left_w), left_w, special("status"))
    if right and len(right) + 2 < w:
        safe_addnstr(stdscr, srow, w - len(right) - 1, right, len(right), special("status_accent"))


class VimNav:
    """Gated list/pane navigation shared by both TUIs.

    Two distinct entry points keep text entry safe:

    * ``feed`` maps only modifier/arrow keys (↑/↓, Home/End, Ctrl-D/U/F/B,
      PgUp/PgDn). It is always safe to call — even while Telescope, a prompt,
      or the chat composer is focused — because printable letters return
      ``None`` and are left for the caller to insert into the buffer.
    * ``feed_vim`` additionally maps the classic motions ``h``/``l`` (pane),
      ``j``/``k`` (row) and ``g``/``G`` (top/bottom). Call it ONLY when no text
      input is focused (idle list/pane navigation), so those letters never get
      swallowed while typing.
    """

    HALF = 5
    VIM_MOTIONS: Dict[str, str] = {
        "h": "left", "l": "right",
        "j": "down", "k": "up",
        "g": "top", "G": "bottom",
    }

    def __init__(self, half: int = HALF) -> None:
        self.half = max(1, half)

    def feed(self, ch: Any) -> Optional[str]:
        if ch == curses.KEY_DOWN:
            return "down"
        if ch == curses.KEY_UP:
            return "up"
        if ch == curses.KEY_HOME:
            return "top"
        if ch == curses.KEY_END:
            return "bottom"
        if ch in ("\x04",):  # Ctrl-D
            return "half_down"
        if ch in ("\x15",):  # Ctrl-U
            return "half_up"
        if ch in (curses.KEY_NPAGE, "\x06"):  # PgDn / Ctrl-F
            return "page_down"
        if ch in (curses.KEY_PPAGE, "\x02"):  # PgUp / Ctrl-B
            return "page_up"
        return None

    def feed_vim(self, ch: Any) -> Optional[str]:
        """Idle-context navigation: arrow/modifier keys plus h/l/j/k/g/G."""
        if isinstance(ch, str) and ch in self.VIM_MOTIONS:
            return self.VIM_MOTIONS[ch]
        return self.feed(ch)


def nav_delta(action: str, half: int = 5, page: int = 10) -> int:
    """Map a VimNav action to a signed list delta (0 for absolute moves)."""
    return {
        "up": -1, "down": 1,
        "half_up": -half, "half_down": half,
        "page_up": -page, "page_down": page,
    }.get(action, 0)


# ==============================================================================
# BOTTOM SHEETS (Which-Key, Telescope, pickers, confirms)
# ==============================================================================
def sheet_height(h: int, content_rows: int, min_h: int = 7, max_frac: float = 0.74) -> int:
    """Clamp a bottom sheet to the space above the two chrome bars."""
    limit = max(5, min(h - 3, int(h * max_frac)))
    return max(min(min_h, h - 3), min(limit, max(3, content_rows)))


def sheet_origin(h: int, box_h: int) -> int:
    return max(1, h - 2 - box_h)


def draw_sheet(
    stdscr: Any,
    y0: int,
    box_h: int,
    title: str = "",
    surface: str = "overlay",
    border_role: str = "accent",
) -> int:
    """Full-bleed bottom sheet: one continuous surface, no floating-box band."""
    h, w = stdscr.getmaxyx()
    box_h = max(3, min(box_h, h - y0 - 2))
    draw_box(stdscr, y0, 0, box_h, w, title, surface=surface, border_role=border_role)
    return box_h


def sheet_footer(stdscr: Any, y0: int, box_h: int, text: str, right: str = "") -> None:
    """Muted hint row just above the sheet's bottom border."""
    h, w = stdscr.getmaxyx()
    row = y0 + box_h - 2
    if row < 0 or row >= h - 2:
        return
    inner = max(0, w - 4)
    right_piece = f" {right} " if right else ""
    body = ellipsize(text, max(0, inner - len(right_piece)))
    safe_addnstr(stdscr, row, 2, body, len(body), attr("muted", "overlay"))
    if right_piece and len(right_piece) + 2 < w:
        safe_addnstr(stdscr, row, w - len(right_piece) - 1, right_piece, len(right_piece),
                     attr("accent", "overlay"))


def key_hints_from_actions(actions: Sequence[Tuple[str, str, str]], limit: int = 0) -> List[Tuple[str, str]]:
    """Build bottom-bar hints from an action table `[(key, label, id)]`."""
    pairs = [(k, lbl) for k, lbl, _aid in actions]
    return pairs[:limit] if limit else pairs


def picker_loop(
    stdscr: Any,
    title: str,
    options: Sequence[Tuple[str, Any]],
    hotkeys: Optional[Dict[Any, Any]] = None,
    draw_bg: Optional[Callable[[], None]] = None,
    footer: str = "↑/↓:Select   Enter:Confirm   Esc:Cancel",
) -> Any:
    """Bottom-sheet list picker (keyboard + mouse). Returns the selected value or None."""
    if not options:
        return None
    opts = list(options)
    sel = 0
    scroll = 0
    hits = HitRegistry()
    last_size: Optional[Tuple[int, int]] = None

    while True:
        # Repaint the pane backdrop only on the first frame (or a resize). Redrawing
        # it every keypress refreshed the full page between sheet frames, which is
        # what made the bottom sheet flicker while navigating.
        h, w = stdscr.getmaxyx()
        if draw_bg is not None and (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        max_disp = max(1, min(len(opts), min(h - 8, int(h * 0.55))))
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + max_disp:
            scroll = sel - max_disp + 1
        box_h = draw_sheet_geometry(h, max_disp)
        y0 = sheet_origin(h, box_h)

        draw_sheet(stdscr, y0, box_h, title, surface="overlay")
        hits.clear()
        for row_i in range(max_disp):
            idx = scroll + row_i
            if idx >= len(opts):
                break
            line = ellipsize(f"  {opts[idx][0]}", max(1, w - 4))
            a = special("sel_focus", bold=True) if idx == sel else attr("text", "overlay")
            safe_addnstr(stdscr, y0 + 1 + row_i, 1, line.ljust(w - 2), w - 2, a)
            hits.add(y0 + 1 + row_i, 1, 1, w - 2, "pick_row", idx)
        if len(opts) > max_disp:
            pos = f"{sel + 1}/{len(opts)}"
            sheet_footer(stdscr, y0, box_h, footer, right=pos)
        else:
            sheet_footer(stdscr, y0, box_h, footer)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return None
        if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                sel = max(0, sel - 1)
            elif is_wheel_down(bstate):
                sel = min(len(opts) - 1, sel + 1)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    return opts[hit[1]][1]
                if not (y0 <= my < y0 + box_h):
                    return None
            continue
        if ch in ("\x1b", "q"):
            return None
        if hotkeys and ch in hotkeys:
            return hotkeys[ch]
        if ch in ("\n", "\r", curses.KEY_ENTER):
            return opts[sel][1]
        nav = VimNav().feed(ch)
        if nav == "down":
            sel = min(len(opts) - 1, sel + 1)
        elif nav == "up":
            sel = max(0, sel - 1)
        elif nav == "top":
            sel = 0
        elif nav == "bottom":
            sel = len(opts) - 1


def draw_sheet_geometry(h: int, body_rows: int, min_h: int = 6) -> int:
    """Sheet height for a body of `body_rows` plus border + footer row."""
    return sheet_height(h, body_rows + 3, min_h=min(min_h, body_rows + 3))


def theme_picker_loop(
    stdscr: Any,
    draw_bg: Callable[[], None],
    on_save: Callable[[str], None],
    current: str,
    labels: Optional[Dict[str, str]] = None,
    footer: str = "↑/↓:Preview   Enter:Save   Esc:Revert",
) -> Optional[str]:
    """Live-preview theme picker rendered as a bottom sheet; Esc reverts."""
    labels = labels or THEME_LABELS
    orig = normalize_theme(current)
    names = list(THEME_NAMES)
    sel = names.index(orig) if orig in names else 0
    scroll = 0
    while True:
        init_theme(names[sel])
        draw_bg()
        h, w = stdscr.getmaxyx()
        box_h = draw_sheet_geometry(h, min(len(names), max(1, h - 6)), min_h=6)
        y0 = sheet_origin(h, box_h)
        draw_sheet(stdscr, y0, box_h, "UI Theme Picker (Live Preview)", surface="overlay")
        visible = max(1, box_h - 3)
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + visible:
            scroll = sel - visible + 1
        hits = HitRegistry()
        for row_i in range(visible):
            idx = scroll + row_i
            if idx >= len(names):
                break
            tname = names[idx]
            mark = "● " if tname == orig else "  "
            line = ellipsize(f"  {mark}{labels.get(tname, tname)}", max(1, w - 4))
            a = special("sel_focus", bold=True) if idx == sel else attr("text", "overlay")
            safe_addnstr(stdscr, y0 + 1 + row_i, 1, line.ljust(w - 2), w - 2, a)
            hits.add(y0 + 1 + row_i, 1, 1, w - 2, "pick_theme", idx)
        sheet_footer(stdscr, y0, box_h, footer, right=f"{sel + 1}/{len(names)}")
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            init_theme(orig)
            return None
        if ch in ("__FOCUS_OUT__", "__FOCUS_IN__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                sel = max(0, sel - 1)
            elif is_wheel_down(bstate):
                sel = min(len(names) - 1, sel + 1)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    chosen = names[hit[1]]
                    init_theme(chosen)
                    on_save(chosen)
                    return chosen
            continue
        if ch in ("\x1b", "q"):
            init_theme(orig)
            return None
        if ch in ("\n", "\r", curses.KEY_ENTER):
            chosen = names[sel]
            init_theme(chosen)
            on_save(chosen)
            return chosen
        if ch == curses.KEY_DOWN:
            sel = (sel + 1) % len(names)
        elif ch == curses.KEY_UP:
            sel = (sel - 1) % len(names)
        elif ch == curses.KEY_HOME:
            sel = 0
        elif ch == curses.KEY_END:
            sel = len(names) - 1


def confirm_loop(
    stdscr: Any,
    title: str,
    message: str,
    draw_bg: Optional[Callable[[], None]] = None,
    danger: bool = True,
    confirm_key: str = "y",
    footer: str = "y:Yes   n/Esc:Cancel",
) -> bool:
    """Bottom-sheet yes/no guard. Defaults to *No*: only `y`/`Y` confirms."""
    last_size: Optional[Tuple[int, int]] = None
    while True:
        h, w = stdscr.getmaxyx()
        if draw_bg is not None and (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        box_h = draw_sheet_geometry(h, 2, min_h=7)
        y0 = sheet_origin(h, box_h)
        draw_sheet(stdscr, y0, box_h, title, surface="overlay",
                   border_role="danger" if danger else "accent")
        rail = special("danger" if danger else "accent", bold=True)
        safe_addnstr(stdscr, y0 + 1, 2, "▌", 1, rail)
        body_w = max(10, w - 5)
        safe_addnstr(stdscr, y0 + 1, 4, ellipsize(message, body_w), body_w, attr("text", "overlay"))
        safe_addnstr(stdscr, y0 + 2, 4, ellipsize(
            f"Press {confirm_key} to confirm — Enter keeps it.", body_w), body_w,
            attr("muted", "overlay"))
        sheet_footer(stdscr, y0, box_h, footer)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return False
        if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            continue
        if ch in (confirm_key, confirm_key.upper()):
            return True
        return False


def _dir_entries(path: str, mode: str) -> List[Tuple[str, str, str]]:
    """Return [(kind, name, full_path)] with `..`/use-folder rows first."""
    rows: List[Tuple[str, str, str]] = []
    parent = os.path.dirname(os.path.abspath(path))
    if mode == "dir":
        rows.append(("use", "[ ✓ Use this folder ]", path))
    if parent and parent != path:
        rows.append(("up", "[ .. ]", parent))
    dirs: List[str] = []
    files: List[str] = []
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            if name.startswith("."):
                continue
            full = os.path.join(path, name)
            if os.path.isdir(full):
                dirs.append(name)
            elif mode == "file" and os.path.isfile(full):
                files.append(name)
    except OSError:
        pass
    for name in dirs:
        rows.append(("dir", name + "/", os.path.join(path, name)))
    for name in files:
        rows.append(("file", name, os.path.join(path, name)))
    return rows


def _path_preview(path: str, kind: str, max_lines: int = 18) -> List[str]:
    if kind == "file" or (kind == "file" and os.path.isfile(path)):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = []
                for i, ln in enumerate(f):
                    if i >= max_lines:
                        lines.append("…")
                        break
                    lines.append(ln.rstrip("\n"))
            return lines or ["(empty file)"]
        except OSError:
            return ["(unreadable file)"]
    rows = []
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            if name.startswith("."):
                continue
            full = os.path.join(path, name)
            rows.append(("▸ " if os.path.isdir(full) else "  ") + name + ("/" if os.path.isdir(full) else ""))
            if len(rows) >= max_lines:
                rows.append("…")
                break
    except OSError:
        return ["(unreadable directory)"]
    return rows or ["(empty directory)"]


def path_picker_loop(
    stdscr: Any,
    start: str = "~",
    draw_bg: Optional[Callable[[], None]] = None,
    mode: str = "dir",
    title: str = "Select Folder",
) -> Optional[str]:
    """Inline file/folder browser with a live-ish contents preview.

    Enter on a directory navigates into it; Ctrl-S (dir mode) selects the
    current folder; typing filters the visible entries. Esc cancels.
    """
    start_path = expand_home(start) or os.path.expanduser("~")
    cwd = start_path if os.path.isdir(start_path) else os.path.dirname(start_path)
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")
    query = ""
    sel = 0
    scroll = 0
    last_size: Optional[Tuple[int, int]] = None
    curses.curs_set(1)
    try:
        while True:
            raw_entries = _dir_entries(cwd, mode)
            entries = [e for e in raw_entries if not query or query.lower() in e[1].lower()]
            if not entries:
                entries = []
            sel = max(0, min(sel, max(0, len(entries) - 1)))
            h, w = stdscr.getmaxyx()
            if draw_bg is not None and (h, w) != last_size:
                draw_bg()
                last_size = (h, w)
            box_h = draw_sheet_geometry(h, max(12, int(h * 0.6)), min_h=10)
            y0 = sheet_origin(h, box_h)
            list_rows = max(3, box_h - 5)
            list_w = max(24, min(max(24, w // 3), w - 26))
            div_x = 1 + list_w
            prev_w = max(10, w - div_x - 2)
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + list_rows:
                scroll = sel - list_rows + 1

            draw_sheet(stdscr, y0, box_h, f"{title} · {compact_home(cwd)}", surface="overlay")
            prompt = f" > {query}▏"
            safe_addnstr(stdscr, y0 + 1, 1, ellipsize(prompt, list_w), list_w,
                         attr("accent", "overlay", bold=True))
            hint = " Ctrl-S:use this folder " if mode == "dir" else " Enter:select file "
            if len(prompt) + len(hint) + 4 < w:
                safe_addnstr(stdscr, y0 + 1, 1 + len(prompt), hint, len(hint),
                             attr("muted", "overlay"))
            rule = "├" + "─" * list_w + "┬" + "─" * prev_w + "┤"
            safe_addnstr(stdscr, y0 + 2, 0, rule[:w], w, attr("muted", "overlay"))
            for ri in range(list_rows):
                ry = y0 + 3 + ri
                safe_addnstr(stdscr, ry, div_x, "│", 1, attr("muted", "overlay"))
                idx = scroll + ri
                if idx >= len(entries):
                    continue
                kind, name, full = entries[idx]
                is_sel = idx == sel
                row = ellipsize(f" {name}", list_w).ljust(list_w)
                if is_sel:
                    safe_addnstr(stdscr, ry, 1, row, list_w, special("sel_focus", bold=True))
                else:
                    role = "accent" if kind in ("dir", "up", "use") else "text"
                    safe_addnstr(stdscr, ry, 1, row, list_w, attr(role, "overlay"))
            prev_lines: List[str] = []
            if entries:
                kind, _name, full = entries[sel]
                if kind == "use":
                    prev_lines = _path_preview(cwd, "dir")
                else:
                    prev_lines = _path_preview(full, kind)
            else:
                prev_lines = ["(no matching entries)"]
            for ri, line in enumerate(prev_lines[:list_rows]):
                style = attr("text", "overlay")
                safe_addnstr(stdscr, y0 + 3 + ri, div_x + 2, ellipsize(line, prev_w - 2),
                             max(1, prev_w - 2), style)
            foot = ("Enter:Open   ^S:Use folder   ^H:Up   Esc:Cancel" if mode == "dir"
                    else "Enter:Select file   ^H:Up   Esc:Cancel")
            count = f"{len(entries)}"
            sheet_footer(stdscr, y0, box_h, foot, right=count)
            try:
                stdscr.move(y0 + 1, min(w - 2, 3 + len(query)))
            except curses.error:
                pass
            stdscr.refresh()

            try:
                ch = read_key(stdscr)
            except curses.error:
                return None
            if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
                continue
            if isinstance(ch, tuple) and ch[0] == "MOUSE":
                mx, my, bstate = ch[1]
                if is_wheel_up(bstate):
                    sel = max(0, sel - 1)
                elif is_wheel_down(bstate):
                    sel = min(max(0, len(entries) - 1), sel + 1)
                elif is_left_click(bstate):
                    if y0 + 3 <= my < y0 + 3 + list_rows:
                        idx = scroll + (my - (y0 + 3))
                        if 0 <= idx < len(entries):
                            sel = idx
                            kind, _name, full = entries[idx]
                            if kind == "use":
                                return cwd
                            if kind == "up":
                                cwd = full
                                query = ""
                                sel = scroll = 0
                            elif kind == "dir":
                                cwd = full
                                query = ""
                                sel = scroll = 0
                            elif kind == "file" and mode == "file":
                                return full
                continue
            if ch == "\x1b":
                return None
            if ch == "\x13":  # Ctrl-S
                return cwd
            if ch == "\x08":  # Ctrl-H
                parent = os.path.dirname(os.path.abspath(cwd))
                if parent and parent != cwd:
                    cwd = parent
                    query = ""
                    sel = scroll = 0
                continue
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                if query:
                    query = query[:-1]
                    sel = scroll = 0
                else:
                    parent = os.path.dirname(os.path.abspath(cwd))
                    if parent and parent != cwd:
                        cwd = parent
                        sel = scroll = 0
                continue
            if ch == "\x15":
                query = ""
                sel = scroll = 0
                continue
            if ch in ("\n", "\r", curses.KEY_ENTER):
                if not entries:
                    continue
                kind, _name, full = entries[sel]
                if kind == "use":
                    return cwd
                if kind == "up":
                    cwd = full
                    query = ""
                    sel = scroll = 0
                    continue
                if kind == "dir":
                    cwd = full
                    query = ""
                    sel = scroll = 0
                    continue
                if kind == "file" and mode == "file":
                    return full
                continue
            if ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(entries) - 1), sel + 1)
            elif ch == curses.KEY_PPAGE:
                sel = max(0, sel - list_rows)
            elif ch == curses.KEY_NPAGE:
                sel = min(max(0, len(entries) - 1), sel + list_rows)
            elif ch == curses.KEY_HOME:
                sel = 0
            elif ch == curses.KEY_END:
                sel = max(0, len(entries) - 1)
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                sel = scroll = 0
    finally:
        curses.curs_set(0)


def model_picker_loop(
    stdscr: Any,
    models: Sequence[Dict[str, str]],
    draw_bg: Optional[Callable[[], None]] = None,
    current: str = "",
    title: str = "Select AI Model",
) -> Optional[str]:
    """Searchable local-model picker (HF/MLX cache + Ollama tags)."""
    rows = list(models)
    query = ""
    sel = 0
    scroll = 0
    last_size: Optional[Tuple[int, int]] = None
    curses.curs_set(1)
    try:
        while True:
            filtered = [m for m in rows if not query or query.lower() in (
                m.get("label", "") + " " + m.get("value", "") + " " + m.get("source", "")
            ).lower()]
            sel = max(0, min(sel, max(0, len(filtered) - 1)))
            h, w = stdscr.getmaxyx()
            if draw_bg is not None and (h, w) != last_size:
                draw_bg()
                last_size = (h, w)
            box_h = draw_sheet_geometry(h, max(10, min(len(filtered) + 2, int(h * 0.6))), min_h=9)
            y0 = sheet_origin(h, box_h)
            body = max(2, box_h - 5)
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + body:
                scroll = sel - body + 1
            draw_sheet(stdscr, y0, box_h, title, surface="overlay")
            prompt = f" > {query}▏"
            safe_addnstr(stdscr, y0 + 1, 1, ellipsize(prompt, max(10, w - 4)), max(10, w - 4),
                         attr("accent", "overlay", bold=True))
            rule = "├" + "─" * max(1, w - 2) + "┤"
            safe_addnstr(stdscr, y0 + 2, 0, rule[:w], w, attr("muted", "overlay"))
            if not filtered:
                safe_addnstr(stdscr, y0 + 3, 2, " no cached models — type a model id and press Enter",
                             max(1, w - 4), attr("muted", "overlay"))
            for ri in range(body):
                idx = scroll + ri
                if idx >= len(filtered):
                    break
                model = filtered[idx]
                label = model.get("label") or model.get("value") or ""
                source = model.get("source", "")
                mark = "● " if model.get("value") == current else "  "
                row = f" {mark}{label}"
                is_sel = idx == sel
                if is_sel:
                    txt = ellipsize(row + ("  " + source if source else ""), w - 2)
                    safe_addnstr(stdscr, y0 + 3 + ri, 1, txt.ljust(w - 2), w - 2,
                                 special("sel_focus", bold=True))
                else:
                    safe_addnstr(stdscr, y0 + 3 + ri, 1, ellipsize(row, max(4, w - 16)),
                                 max(4, w - 16), attr("text", "overlay"))
                    if source:
                        safe_addnstr(stdscr, y0 + 3 + ri, max(2, w - 13),
                                     ellipsize(source, 11), 11, attr("muted", "overlay"))
            sheet_footer(stdscr, y0, box_h, "Enter:Select   ↑/↓:Move   Esc:Cancel",
                         right=f"{len(filtered)}")
            try:
                stdscr.move(y0 + 1, min(w - 2, 3 + len(query)))
            except curses.error:
                pass
            stdscr.refresh()

            try:
                ch = read_key(stdscr)
            except curses.error:
                return None
            if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
                continue
            if isinstance(ch, tuple) and ch[0] == "MOUSE":
                mx, my, bstate = ch[1]
                if is_wheel_up(bstate):
                    sel = max(0, sel - 1)
                elif is_wheel_down(bstate):
                    sel = min(max(0, len(filtered) - 1), sel + 1)
                elif is_left_click(bstate) and y0 + 3 <= my < y0 + 3 + body:
                    idx = scroll + (my - (y0 + 3))
                    if 0 <= idx < len(filtered):
                        return filtered[idx].get("value") or filtered[idx].get("label")
                continue
            if ch == "\x1b":
                return None
            if ch in ("\n", "\r", curses.KEY_ENTER):
                if filtered:
                    return filtered[sel].get("value") or filtered[sel].get("label")
                if query.strip():
                    return query.strip()
                continue
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                query = query[:-1]
                sel = scroll = 0
                continue
            if ch == "\x15":
                query = ""
                sel = scroll = 0
                continue
            if ch == "\x12":  # Ctrl-R refresh
                rows = detect_ai_models()
                sel = scroll = 0
                continue
            if ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(filtered) - 1), sel + 1)
            elif ch == curses.KEY_PPAGE:
                sel = max(0, sel - body)
            elif ch == curses.KEY_NPAGE:
                sel = min(max(0, len(filtered) - 1), sel + body)
            elif ch == curses.KEY_HOME:
                sel = 0
            elif ch == curses.KEY_END:
                sel = max(0, len(filtered) - 1)
            elif ch == "\t" and filtered:
                return filtered[sel].get("value") or filtered[sel].get("label")
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                sel = scroll = 0
    finally:
        curses.curs_set(0)


_INT_CHOICE_MAP: Dict[str, Tuple[int, Tuple[int, ...]]] = {
    "class_preview_limit": (DEFAULT_CLASS_PREVIEW_LIMIT, CLASS_PREVIEW_CHOICES),
    "class_page_size": (DEFAULT_CLASS_PAGE_SIZE, CLASS_PAGE_CHOICES),
    "due_preview_limit": (DEFAULT_DUE_PREVIEW_LIMIT, DUE_PREVIEW_CHOICES),
}


def settings_loop(
    stdscr: Any,
    prefs: Dict[str, Any],
    draw_bg: Optional[Callable[[], None]] = None,
    on_save: Optional[Callable[[Dict[str, Any]], None]] = None,
    title: str = "Settings",
) -> Dict[str, Any]:
    """Full-bleed Settings sheet with per-field auto-detect and live persistence."""
    state = dict(prefs)
    fields = list(SETTINGS_FIELDS)
    sel = 0
    scroll = 0
    status = "Changes save immediately · a auto-detects only the current field"
    last_size: Optional[Tuple[int, int]] = None
    while True:
        h, w = stdscr.getmaxyx()
        if draw_bg is not None and (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        box_h = draw_sheet_geometry(h, len(fields) + 3, min_h=10)
        y0 = sheet_origin(h, box_h)
        body_cap = max(1, box_h - 4)
        if sel < scroll:
            scroll = sel
        elif sel >= scroll + body_cap:
            scroll = sel - body_cap + 1
        scroll = max(0, min(scroll, max(0, len(fields) - body_cap)))

        draw_sheet(stdscr, y0, box_h, title, surface="overlay")
        hits = HitRegistry()
        safe_addnstr(stdscr, y0 + 1, 2,
                     ellipsize("Per-field Auto-detect · Esc closes · changes persist to ui.json", w - 4),
                     max(1, w - 4), attr("muted", "overlay"))
        for vis_i in range(body_cap):
            i = scroll + vis_i
            if i >= len(fields):
                break
            key, label, kind = fields[i]
            ry = y0 + 2 + vis_i
            if ry >= y0 + box_h - 2:
                break
            is_sel = i == sel
            value = setting_display(state, key)
            avail = max(4, w - 4)
            badge = f" {value} "
            badge_w = min(len(badge), max(4, avail // 2))
            label_w = max(1, avail - badge_w - 2)
            if is_sel:
                row = ellipsize(f" {label}  {value}", avail).ljust(avail)
                safe_addnstr(stdscr, ry, 1, row, avail, special("sel_focus", bold=True))
            else:
                safe_addnstr(stdscr, ry, 1, ellipsize(f" {label}", label_w), label_w,
                             attr("text", "overlay"))
                safe_addnstr(stdscr, ry, max(2, w - badge_w - 1), ellipsize(badge, badge_w),
                             badge_w, attr("muted", "overlay"))
            hits.add(ry, 1, 1, avail, "setting_row", i)
        right_txt = f"{sel + 1}/{len(fields)} · {status}" if len(fields) > body_cap else status
        sheet_footer(stdscr, y0, box_h,
                     "Enter:Edit   a:Auto-detect this   Space:Toggle   e:Type path   Esc:Close",
                     right=right_txt)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return state
        if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                sel = max(0, sel - 1)
            elif is_wheel_down(bstate):
                sel = min(len(fields) - 1, sel + 1)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    sel = int(hit[1])
            continue
        if ch in ("\x1b", "q"):
            return state
        nav = VimNav().feed_vim(ch)
        if nav == "up":
            sel = max(0, sel - 1)
            continue
        if nav == "down":
            sel = min(len(fields) - 1, sel + 1)
            continue
        if nav == "top":
            sel = 0
            continue
        if nav == "bottom":
            sel = len(fields) - 1
            continue

        key, label, kind = fields[sel]
        changed = False
        if ch == "a":
            msg = apply_auto_detect(state, key)
            if msg:
                status = msg
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
        if ch == "e" and kind == "path":
            typed = prompt_input(stdscr, f" {label}: ", initial=state.get(key, ""))
            last_size = None
            if typed:
                state[key] = expand_home(typed)
                status = f"{label} -> {compact_home(state[key])}"
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
        if ch == " ":
            if kind == "toggle":
                cur = _norm_toggle(state.get(key))
                state[key] = TOGGLE_VALUES[(TOGGLE_VALUES.index(cur) + 1) % len(TOGGLE_VALUES)]
                status = f"{label} -> {state[key]}"
                changed = True
            elif kind == "choice":
                modes = list(OPEN_MODES)
                cur = str(state.get(key) or DEFAULT_OPEN_MODE)
                state[key] = modes[(modes.index(cur) + 1) % len(modes)] if cur in modes else modes[0]
                status = f"{label} -> {state[key]}"
                changed = True
            elif kind == "int_choice":
                default_v, choices = _INT_CHOICE_MAP[key]
                cur_v = _norm_limit(state.get(key), default_v)
                state[key] = choices[(choices.index(cur_v) + 1) % len(choices)] if cur_v in choices else choices[0]
                status = f"{label} -> {state[key]} items"
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue
        if ch in ("\n", "\r", curses.KEY_ENTER):
            if kind == "path":
                cur = expand_home(state.get(key, ""))
                start = cur if os.path.isdir(cur) else os.path.dirname(cur)
                mode = "file" if key == "todos_db" else "dir"
                picked = path_picker_loop(stdscr, start, draw_bg, mode=mode,
                                          title=f"Select {label}")
                last_size = None
                if picked:
                    state[key] = expand_home(picked)
                    status = f"{label} -> {compact_home(state[key])}"
                    changed = True
            elif kind == "model":
                picked = model_picker_loop(stdscr, detect_ai_models(),
                                           draw_bg=draw_bg, current=state.get(key, ""),
                                           title="Select AI Model")
                last_size = None
                if picked:
                    state[key] = picked
                    status = f"AI model -> {picked}"
                    changed = True
            elif kind == "choice":
                options = [(OPEN_MODE_LABELS.get(m, m), m) for m in OPEN_MODES]
                picked = picker_loop(stdscr, "Default Open Mode", options,
                                     draw_bg=draw_bg,
                                     footer="↑/↓:Select   Enter:Confirm   Esc:Cancel")
                last_size = None
                if picked:
                    state[key] = picked
                    status = f"{label} -> {picked}"
                    changed = True
            elif kind == "int_choice":
                _default_v, choices = _INT_CHOICE_MAP[key]
                options = [(f"{n} items", n) for n in choices]
                picked = picker_loop(stdscr, label, options,
                                     draw_bg=draw_bg,
                                     footer="↑/↓:Select   Enter:Confirm   Esc:Cancel")
                last_size = None
                if picked is not None:
                    state[key] = int(picked)
                    status = f"{label} -> {picked} items"
                    changed = True
            elif kind == "toggle":
                cur = _norm_toggle(state.get(key))
                state[key] = TOGGLE_VALUES[(TOGGLE_VALUES.index(cur) + 1) % len(TOGGLE_VALUES)]
                status = f"{label} -> {state[key]}"
                changed = True
            if changed and on_save is not None:
                on_save(state)
            continue


def render_summary_banner(
    stdscr: Any,
    y: int,
    x: int,
    w: int,
    max_h: int,
    summary_text: str,
    expanded: bool = False,
    collapsed_lines: int = 4,
) -> int:
    """Draw the green AI-summary callout card above the preview; returns rows used.

    This is a virtual overlay: the source document is never modified.
    Uses `callout` surface background and light borders for crisp contrast.
    """
    if w < 8 or max_h < 3:
        return 0
    lines = [ln.strip() for ln in (summary_text or "").splitlines() if ln.strip()]
    if not lines:
        return 0
    visible = lines if expanded else lines[:max(1, collapsed_lines)]
    room = max(1, max_h - 2)
    truncated = len(visible) > room
    if truncated:
        visible = visible[:room]
    box_h = min(max_h, len(visible) + 2)
    if box_h < 3:
        return 0
    fill = attr("text", "callout")
    border = attr("success", "callout", bold=True)
    for ry in range(y, y + box_h):
        safe_addnstr(stdscr, ry, x, " " * w, w, fill)
    title_txt = " ✦ AI Summary "
    top = "╭─" + title_txt + "─" * max(0, w - 3 - len(title_txt)) + "╮"
    safe_addnstr(stdscr, y, x, ellipsize(top, w), w, border)
    inner_w = max(1, w - 4)
    for i, line in enumerate(visible):
        ry = y + 1 + i
        safe_addnstr(stdscr, ry, x, "│ ", 2, border)
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            safe_addnstr(stdscr, ry, x + 2, ellipsize(heading, inner_w), inner_w,
                         attr("success", "callout", bold=True))
        elif line.startswith(("- ", "* ", "• ")):
            safe_addnstr(stdscr, ry, x + 2, "• ", 2, attr("accent", "callout", bold=True))
            if inner_w > 2:
                safe_addnstr(stdscr, ry, x + 4, ellipsize(line[2:].strip(), inner_w - 2),
                             inner_w - 2, attr("text", "callout"))
        else:
            safe_addnstr(stdscr, ry, x + 2, ellipsize(line, inner_w), inner_w,
                         attr("text", "callout"))
        safe_addnstr(stdscr, ry, x + w - 1, "│", 1, border)
    hint = ("╰─ e:collapse · Y:open in Obsidian " if expanded
            else "╰─ e:expand · Y:open in Obsidian ")
    if len(hint) + 3 >= w:
        hint = "╰─ e:collapse · Y:open " if expanded else "╰─ e:expand · Y:open "
    bottom = hint + "─" * max(0, w - len(hint) - 1) + "╯"
    safe_addnstr(stdscr, y + box_h - 1, x, ellipsize(bottom, w), w, border)
    if max_h > box_h:
        safe_addnstr(stdscr, y + box_h, x, " " * w, w, attr("text", "base"))
        return box_h + 1
    return box_h


_WK_GROUP_ICONS: Dict[str, str] = {
    "Open": "◈",
    "AI & Study": "✦",
    "Notes & Course": "✎",
    "Due Soon": "★",
}


def _bucket_groups(
    groups: Sequence[Tuple[str, Sequence[Tuple[str, str, str]]]], cols: int
) -> List[List[Tuple[str, Sequence[Tuple[str, str, str]]]]]:
    """Distribute whole groups across columns, keeping each group intact."""
    buckets: List[List[Tuple[str, Sequence[Tuple[str, str, str]]]]] = [[] for _ in range(cols)]
    if len(groups) <= cols:
        for i, grp in enumerate(groups):
            buckets[i].append(grp)
        return buckets
    for grp in groups:
        idx = min(range(cols), key=lambda i: sum(1 + len(items) for _n, items in buckets[i]))
        buckets[idx].append(grp)
    return buckets


def _which_key_layout(
    h: int, w: int, groups: Sequence[Tuple[str, Sequence[Tuple[str, str, str]]]]
) -> Dict[str, Any]:
    cols = 3 if w >= 84 else (2 if w >= 60 else 1)
    inner_w = max(10, w - 4)
    gap = 2
    col_w = max(18, (inner_w - (cols - 1) * gap) // cols)
    buckets = _bucket_groups(groups, cols)
    heights = []
    for bucket in buckets:
        used = sum(1 + len(items) for _n, items in bucket) + max(0, len(bucket) - 1)
        heights.append(used)
    body_rows = max(heights) if heights else 1
    box_h = min(body_rows + 4, max(6, h - 4))
    y0 = max(1, h - 3 - box_h + 1)
    return {
        "cols": cols, "box_w": w, "box_h": box_h, "inner_w": inner_w,
        "col_w": col_w, "y0": y0, "x0": 0, "bottom": y0 + box_h - 1,
        "body_rows": body_rows, "body_cap": max(1, box_h - 4),
        "buckets": buckets, "gap": gap,
    }


def which_key_loop(
    stdscr: Any,
    groups: Sequence[Tuple[str, Sequence[Tuple[str, str, str]]]],
    title: str,
    draw_bg: Callable[[], None],
    dispatch: Callable[[str], None],
    start_index: int = 0,
    footer: str = "Key:Run now   ↑/↓:Move   ←/→:Column   Enter:Run   Esc/Space:Close",
) -> None:
    """Which-Key drawer as a full-bleed bottom sheet (one surface, one gutter)."""
    flat: List[Tuple[str, str, str]] = [item for _g, items in groups for item in items]
    if not flat:
        return
    gutter = max(1, max(len(k) for k, _l, _a in flat))
    idx = max(0, min(start_index, len(flat) - 1))
    row_off = 0
    last_size: Optional[Tuple[int, int]] = None

    while True:
        h, w = stdscr.getmaxyx()
        if (h, w) != last_size:
            draw_bg()
            last_size = (h, w)
        lay = _which_key_layout(h, w, groups)
        cols, box_h = lay["cols"], lay["box_h"]
        body_cap = lay["body_cap"]
        col_w, y0 = lay["col_w"], lay["y0"]

        # Entries per column: ("group", name) | ("blank",) | ("item", flat_idx, key, label, aid)
        columns: List[List[Tuple[Any, ...]]] = []
        flat_b: List[Tuple[str, str, str]] = []
        for bucket in lay["buckets"]:
            entries: List[Tuple[Any, ...]] = []
            for g_i, (g_name, items) in enumerate(bucket):
                if g_i:
                    entries.append(("blank",))
                entries.append(("group", g_name))
                for k, lbl, aid in items:
                    entries.append(("item", len(flat_b), k, lbl, aid))
                    flat_b.append((k, lbl, aid))
            columns.append(entries)
        col_first = [
            next((e[1] for e in entries if e[0] == "item"), 0) for entries in columns
        ]

        # Keep the highlighted cell inside the visible window.
        sel_col = sel_row = 0
        for c_i, entries in enumerate(columns):
            for r_i, entry in enumerate(entries):
                if entry[0] == "item" and entry[1] == idx:
                    sel_col, sel_row = c_i, r_i
        if sel_row < row_off:
            row_off = sel_row
        elif sel_row >= row_off + body_cap:
            row_off = sel_row - body_cap + 1
        max_rows = max(len(c) for c in columns) if columns else 0
        row_off = max(0, min(row_off, max(0, max_rows - body_cap)))

        sheet_title = title if title.lstrip().startswith(("◈", "✦", "★", "▸")) else f"◈ {title}"
        draw_sheet(stdscr, y0, box_h, sheet_title, surface="overlay")
        hits = HitRegistry()

        column_x = [2 + c_i * (col_w + lay["gap"]) for c_i in range(cols)]
        for c_i in range(1, cols):
            dx = column_x[c_i] - lay["gap"]
            for ry in range(y0 + 1, y0 + box_h - 3):
                safe_addnstr(stdscr, ry, dx, "│", 1, attr("muted", "overlay"))

        for c_i, entries in enumerate(columns):
            cx = column_x[c_i]
            for vis_i in range(body_cap):
                r_i = row_off + vis_i
                if r_i >= len(entries):
                    break
                entry = entries[r_i]
                ry = y0 + 1 + vis_i
                if entry[0] == "blank":
                    continue
                if entry[0] == "group":
                    g_name = entry[1]
                    g_icon = _WK_GROUP_ICONS.get(g_name, "▸")
                    g_head = f"{g_icon} {g_name} "
                    safe_addnstr(stdscr, ry, cx, ellipsize(g_head, col_w), col_w,
                                 attr("accent", "overlay", bold=True))
                    rem_rule = col_w - len(g_head) - 1
                    if rem_rule > 2:
                        safe_addnstr(stdscr, ry, cx + len(g_head), "─" * rem_rule, rem_rule,
                                     attr("muted", "overlay"))
                    continue
                _tag, fi, key, label, aid = entry
                kdisp = f"[{key}]".ljust(gutter + 2)
                arrow = " → "
                lbl_max = max(4, col_w - len(kdisp) - len(arrow))
                if fi == idx:
                    txt = ellipsize(f"{kdisp}{arrow}{label}", col_w)
                    safe_addnstr(stdscr, ry, cx, txt.ljust(col_w), col_w,
                                 special("sel_focus", bold=True))
                else:
                    safe_addnstr(stdscr, ry, cx, " " * col_w, col_w, attr("text", "overlay"))
                    safe_addnstr(stdscr, ry, cx, kdisp, len(kdisp),
                                 attr("accent", "overlay", bold=True))
                    safe_addnstr(stdscr, ry, cx + len(kdisp), arrow, len(arrow),
                                 attr("muted", "overlay"))
                    safe_addnstr(stdscr, ry, cx + len(kdisp) + len(arrow),
                                 ellipsize(label, lbl_max), lbl_max, attr("text", "overlay"))
                hits.add(ry, cx, 1, col_w, "wk_cell", aid)

        if box_h >= 5:
            sep_y = y0 + box_h - 3
            sep_rule = "├" + "─" * max(0, w - 2) + "┤"
            safe_addnstr(stdscr, sep_y, 0, ellipsize(sep_rule, w), w, attr("muted", "overlay"))

        pos = f"{idx + 1}/{len(flat_b)}" + ("  ↑/↓:scroll" if max_rows > body_cap else "")
        sheet_footer(stdscr, y0, box_h, footer, right=pos)
        stdscr.refresh()

        try:
            ch = read_key(stdscr)
        except curses.error:
            return
        if ch in ("__FOCUS_OUT__", "__ESC_SEQ__"):
            continue
        if ch == "__FOCUS_IN__":
            continue
        if isinstance(ch, tuple) and ch[0] == "MOUSE":
            mx, my, bstate = ch[1]
            if is_wheel_up(bstate):
                idx = (idx - 1) % len(flat_b)
            elif is_wheel_down(bstate):
                idx = (idx + 1) % len(flat_b)
            elif is_left_click(bstate):
                hit = hits.hit(my, mx)
                if hit:
                    dispatch(str(hit[1]))
                    return
                if not (y0 <= my < y0 + box_h):
                    return
            continue
        if ch in ("\x1b", " ", "?", "q"):
            return
        if ch == curses.KEY_DOWN:
            idx = (idx + 1) % len(flat_b)
            continue
        if ch == curses.KEY_UP:
            idx = (idx - 1) % len(flat_b)
            continue
        if ch in ("\x04", curses.KEY_NPAGE):
            idx = min(len(flat_b) - 1, idx + 5)
            continue
        if ch in ("\x15", curses.KEY_PPAGE):
            idx = max(0, idx - 5)
            continue
        if ch == curses.KEY_HOME:
            idx = 0
            continue
        if ch == curses.KEY_END:
            idx = len(flat_b) - 1
            continue
        if ch in (curses.KEY_RIGHT, "\t"):
            idx = col_first[min(cols - 1, sel_col + 1)]
            row_off = 0
            continue
        if ch in (curses.KEY_LEFT, "SHIFT_TAB"):
            idx = col_first[max(0, sel_col - 1)]
            row_off = 0
            continue
        if ch in ("\n", "\r", curses.KEY_ENTER):
            dispatch(flat_b[idx][2])
            return
        for k, _lbl, aid in flat_b:
            if k != "Enter" and ch == k:
                dispatch(aid)
                return


# ==============================================================================
# OBSIDIAN + DOCUMENT OPENING
# ==============================================================================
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


_KIT_ROOT = os.path.dirname(os.path.realpath(__file__))
OPEN_DOC_CANDIDATES: Tuple[str, ...] = (
    # Optional windowing bridge owned by ~/dotfiles (not part of study-desk).
    os.path.expanduser(os.environ.get("STUDY_DESK_OPEN_DOC", "")),
    os.path.expanduser("~/dotfiles/scripts/open-doc.sh"),
    os.path.expanduser("~/.local/bin/open-doc"),
)


def find_open_doc_script() -> str:
    for cand in OPEN_DOC_CANDIDATES:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def open_document(
    filepath: str,
    mode: str = DEFAULT_OPEN_MODE,
    line: int = 0,
    title: str = "",
    vault_root: Optional[str] = None,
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

    if headless_enabled():
        return "headless", f"[headless] {mode}: {os.path.basename(filepath)}"
    if mode == "inline":
        return "inline", ""
    if mode == "obsidian":
        ok, msg = open_in_obsidian(filepath, vault_root=vault_root)
        return ("obsidian", msg) if ok else ("error", msg)

    script = find_open_doc_script()
    if not script:
        ok, msg = open_in_obsidian(filepath, vault_root=vault_root)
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
        )
        label = OPEN_MODE_LABELS.get(mode, mode)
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
) -> Tuple[str, str]:
    """Launch an arbitrary command in a new Ghostty window without blocking."""
    if headless_enabled():
        return "headless", f"[headless] {title or 'command'}"
    title = title or (os.path.basename(cmd[0]) if cmd else "command")
    script = find_open_doc_script()
    if script:
        args = [script, "--mode", mode if mode in ("tile", "float") else "tile",
                "--title", title, "--workdir", work_dir, "--exec"]
        args.extend(cmd)
        if pause:
            args.append("--pause")
        try:
            subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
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
    ok = _legacy_spawn(cmd_str, work_dir or os.path.expanduser("~"), title)
    return ("spawned", f"Launched {title} in a new window") if ok else ("error", "Ghostty launch failed")


# ==============================================================================
# FRONTMATTER / NOTE HELPERS
# ==============================================================================
def parse_frontmatter_and_body(text: str) -> Tuple[Dict[str, str], str]:
    """Split a leading YAML frontmatter block from the Markdown body."""
    meta: Dict[str, str] = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            block = text[4:end]
            body = text[end + 5:]
            for line in block.splitlines():
                if ":" in line and not line.lstrip().startswith("#"):
                    k, v = line.split(":", 1)
                    k = k.strip().lower()
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                        v = v[1:-1]
                    meta[k] = v
    return meta, body.lstrip("\n")


def yaml_str(value: str) -> str:
    """Quote a scalar so YAML frontmatter cannot be corrupted by `:`/`#`/quotes."""
    raw = str(value or "").strip()
    if not raw:
        return '""'
    needs_quote = (
        any(ch in raw for ch in (":", "#", "{", "}", "[", "]", ",", "&", "*", "?", "|", ">", "%", "@", "`"))
        or raw[0] in "-'\""
        or raw != raw.strip()
        or "\n" in raw
    )
    if not needs_quote:
        return raw
    escaped = raw.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


_INVALID_STEM = re.compile(r'[:*?"<>|\\]+')


def clean_note_stem(title: str, limit: int = 80) -> str:
    """Filesystem-safe note stem (no date prefix, no .md suffix, no path separators)."""
    stem = _INVALID_STEM.sub("-", str(title or "")).strip(" .")
    if stem.lower().endswith(".md"):
        stem = stem[:-3].strip(" .")
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem[:limit] or "Untitled"


def split_subfolder_title(raw: str) -> Tuple[List[str], str]:
    """Split `Unit 2/Thoughts` into (["Unit 2"], "Thoughts") safely."""
    parts = [p.strip() for p in str(raw or "").replace("\\", "/").split("/")
             if p.strip() and p.strip() not in (".", "..")]
    if not parts:
        return [], ""
    return [clean_note_stem(p) for p in parts[:-1]], parts[-1].strip()


def append_under_section(
    path: str,
    heading: str,
    block: str,
    unique_key: str = "",
) -> bool:
    """Insert `block` at the end of `heading`'s section (creating it if absent).

    Unlike a naive append, this keeps the block inside the section body instead
    of tacking it onto the end of the file. Idempotent when `unique_key` is given.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False

    entry = block.strip()
    if not entry:
        return False
    if unique_key and unique_key in text:
        return False

    heading_re = re.compile(rf"(?m)^{re.escape(heading)}[ \t]*$")
    m = heading_re.search(text)
    if m:
        after = m.end()
        next_h = re.search(r"(?m)^#{1,6}\s", text[after:])
        sec_end = after + next_h.start() if next_h else len(text)
        before = text[:sec_end].rstrip()
        tail = text[sec_end:].lstrip("\n")
        updated = f"{before}\n\n{entry}\n"
        if tail:
            updated += f"\n{tail}"
    else:
        base = text.rstrip()
        updated = (base + "\n\n" if base else "") + f"{heading}\n\n{entry}\n"

    try:
        tmp = f"{path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(updated)
        os.replace(tmp, path)
        return True
    except OSError:
        return False
