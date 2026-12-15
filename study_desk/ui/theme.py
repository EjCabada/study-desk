"""Semantic curses palette and the active theme."""

from __future__ import annotations

import curses
from typing import Any, Dict, Optional, Tuple

from study_desk.config import prefs as _prefs
from study_desk.config.prefs import DEFAULT_THEME, THEME_NAMES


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
    return _prefs.normalize_theme(name, names=THEME_NAMES, default=DEFAULT_THEME)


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
