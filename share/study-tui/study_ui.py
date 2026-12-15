#!/usr/bin/env python3
# @subsystem: courses
# @triggers: imported by bin/.local/bin/course and bin/.local/bin/vault-ai
# @reads: ~/.local/state/study-desk/ui.json (legacy ~/.local/state/course-hub/ui.json, ~/.config/course-hub/ui.json), ~/vault
# @writes: ~/.local/state/study-desk/ui.json, ~/.config/canvas-sync/config.env (Settings sync), ~/vault (link/append helpers only)
# @calls: scripts/open-doc.sh (tile/float), open (Obsidian URI), $EDITOR (inline)

"""Compatibility exports for the shared Study Desk curses kit."""

from __future__ import annotations

import curses
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import textwrap
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
import urllib.parse

# The installer also imports this file directly from outside the checkout.
_layout_root = Path(__file__).resolve().parent.parent.parent
_import_root = _layout_root
if _layout_root.name == "_vendor" and _layout_root.parent.name == "study_desk":
    _import_root = _layout_root.parent.parent
if (_import_root / "study_desk").is_dir() and str(_import_root) not in sys.path:
    sys.path.insert(0, str(_import_root))

from study_desk.vault.frontmatter import parse_frontmatter_and_body, yaml_str
from study_desk.vault.notes import append_under_section, clean_note_stem, split_subfolder_title
from study_desk.config import detection as _detection, prefs as _prefs
from study_desk.config.detection import _hf_cache_roots, detect_ollama_models
from study_desk.config.env import cfg_setting, env_flag, env_setting
from study_desk.config.paths import (
    DEFAULT_CONFIG_PATH as DEFAULT_CONFIG_ENV,
    DEFAULT_DB_PATH as DEFAULT_TODOS_DB,
    DEFAULT_VAULT_DIR, compact_home, expand_home, ui_pref_paths,
)
from study_desk.config.prefs import (
    CLASS_PAGE_CHOICES, CLASS_PREVIEW_CHOICES, CONFIG_ENV_KEYS,
    DEFAULT_CLASS_PAGE_SIZE, DEFAULT_CLASS_PREVIEW_LIMIT, DEFAULT_DUE_PREVIEW_LIMIT,
    DEFAULT_OPEN_MODE, DEFAULT_THEME, DUE_PREVIEW_CHOICES, OPEN_MODES, OS_HOOK_KEYS,
    PANE_PREFS, PATH_PREFS, THEME_NAMES, TOGGLE_VALUES, _norm_limit, _norm_toggle,
)
from study_desk.integrations.tools import find_exec, local_tool


from study_desk.integrations import desktop as _desktop, documents as _documents
from study_desk.ui import settings as _settings, terminal as _terminal, theme as _theme, widgets as _widgets
from study_desk.ui.theme import (
    THEME_LABELS, ROLES, SURFACES, SPECIALS, _BAR_REVERSED, _ROLE_SURFACE_KEYS, _PAIR_KEYS,
    PAIR_IDS, THEME_PAIR_COUNT, THEME_SPECS, _FALLBACK_8, CP_HEADER, CP_HEADER_ACCENT,
    CP_ACTIVE_TAB, CP_SIDEBAR, CP_SIDEBAR_SEL, CP_MAIN_SEL, CP_INACTIVE_SEL, CP_ACCENT, CP_SUCCESS,
    CP_WARN, CP_DANGER, CP_MUTED, CP_BADGE, CP_DRAWER, CP_FOOTER, CP_FOOTER_KEY, CP_STATUS,
    CP_STATUS_ACCENT, CP_SCROLL, pair_spec, normalize_theme, init_theme, attr, special,
)
from study_desk.ui.terminal import (
    sanitize_curses_term, set_escdelay, safe_addnstr, BUTTON1_PRESSED, BUTTON1_RELEASED,
    BUTTON1_CLICKED, BUTTON1_DOUBLE_CLICKED, BUTTON4_PRESSED, BUTTON5_PRESSED, enable_mouse,
    is_double_click, is_left_click, is_wheel_up, is_wheel_down, _unread, read_key, prompt_input,
    HitRegistry, ellipsize, draw_box, draw_bottom_bars, VimNav, nav_delta, hovered_pane,
)
from study_desk.ui.markdown import (
    CANVAS_HOST_PAT, CANVAS_MD_LINK_RE, CANVAS_RAW_URL_RE, GENERIC_URL_RE, MD_INLINE_RE, CITE_RE,
    clean_canvas_urls, parse_markdown_spans, markdown_rows, _STYLE_ROLE, style_attr, render_spans,
    render_markdown_lines, render_summary_banner,
)
from study_desk.ui.widgets import (
    sheet_height, sheet_origin, draw_sheet, sheet_footer, key_hints_from_actions, picker_loop,
    draw_sheet_geometry, theme_picker_loop, confirm_loop, _WK_GROUP_ICONS, _bucket_groups,
    _which_key_layout, which_key_loop,
)
from study_desk.ui.settings import (
    OS_HOOK_LABELS, SETTINGS_FIELDS, _dir_entries, _path_preview, path_picker_loop,
    _INT_CHOICE_MAP,
)
from study_desk.integrations.documents import (
    OPEN_MODE_LABELS, build_obsidian_uri, open_in_obsidian, OPEN_DOC_CANDIDATES,
    _LEGACY_APPLESCRIPT, _legacy_spawn,
)

STATE_HOME, DEFAULT_UI_PREFS_PATH, LEGACY_STATE_UI_PREFS_PATH, LEGACY_UI_PREFS_PATH = ui_pref_paths()


def headless_enabled() -> bool:
    return env_flag("STUDY_DESK_HEADLESS", "COURSE_HUB_HEADLESS")


def no_probe_enabled() -> bool:
    return env_flag("STUDY_DESK_NO_PROBE", "COURSE_HUB_NO_PROBE")


def _normalize_prefs(raw: Dict[str, Any], fallback_theme: str = "") -> Dict[str, Any]:
    return _prefs.normalize_prefs(
        raw, fallback_theme, theme_normalizer=normalize_theme,
        vault_default=DEFAULT_VAULT_DIR, db_default=DEFAULT_TODOS_DB,
    )


def load_ui_prefs(
    config_env: Optional[Dict[str, str]] = None,
    path: Optional[str] = None,
) -> Dict[str, Any]:
    return _prefs.load_ui_prefs(
        config_env, path, default_path=DEFAULT_UI_PREFS_PATH,
        legacy_paths=(LEGACY_STATE_UI_PREFS_PATH, LEGACY_UI_PREFS_PATH),
        normalize=_normalize_prefs,
    )


def save_ui_prefs(prefs: Dict[str, Any], path: Optional[str] = None) -> bool:
    return _prefs.save_ui_prefs(prefs, path or DEFAULT_UI_PREFS_PATH, normalize=_normalize_prefs)


def sync_config_env(prefs: Dict[str, Any], path: Optional[str] = None) -> bool:
    return _prefs.sync_config_env(prefs, path or DEFAULT_CONFIG_ENV, keys=CONFIG_ENV_KEYS)


def save_settings(state: Dict[str, Any], config_path: str) -> None:
    # Settings edits use this sheet's fields, independent of pane/theme actions.
    save_ui_prefs({key: state[key] for key, _, _ in SETTINGS_FIELDS if key in state})
    sync_config_env(state, config_path)


def detect_vault_dir() -> str:
    return _detection.detect_vault_dir(DEFAULT_VAULT_DIR)


def detect_todos_db() -> str:
    return _detection.detect_todos_db(DEFAULT_TODOS_DB)


def detect_hf_models() -> List[Tuple[str, str]]:
    return _detection.detect_hf_models(_hf_cache_roots)


def detect_ai_models(include_ollama: bool = True) -> List[Dict[str, str]]:
    return _detection.detect_ai_models(
        include_ollama, hf_models=detect_hf_models, ollama_models=detect_ollama_models,
    )


def detect_os_hooks() -> Dict[str, bool]:
    return _desktop.detect_os_hooks(find_open_doc_script)


def resolve_os_hook(value: str, detected: Optional[bool] = None) -> bool:
    return _detection.resolve_os_hook(value, detected, detect=detect_os_hooks)


_KIT_ROOT = os.path.dirname(os.path.realpath(__file__))


def __getattr__(name: str) -> Any:
    if name == "_ACTIVE_THEME":
        return _theme._ACTIVE_THEME
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def init_curses(stdscr: Any, theme_name: str) -> str:
    return _terminal.init_curses(stdscr, theme_name, mouse_setup=enable_mouse, theme_setup=init_theme)


def pick_theme(
    stdscr: Any, current: str, draw_bg: Callable[[], None], prefs: Dict[str, Any],
) -> Tuple[str, str]:
    return _widgets.pick_theme(
        stdscr, current, draw_bg, prefs, save_ui_prefs,
        picker=theme_picker_loop, restore_theme=init_theme, labels=THEME_LABELS,
    )


def setting_display(prefs: Dict[str, Any], key: str) -> str:
    return _settings.setting_display(prefs, key, detect_hooks=detect_os_hooks)


def apply_auto_detect(prefs: Dict[str, Any], key: str) -> str:
    return _settings.apply_auto_detect(
        prefs, key, detect_vault=detect_vault_dir, detect_db=detect_todos_db,
        detect_models=detect_ai_models, detect_hooks=detect_os_hooks,
    )


def model_picker_loop(
    stdscr: Any,
    models: Sequence[Dict[str, str]],
    draw_bg: Optional[Callable[[], None]] = None,
    current: str = "",
    title: str = "Select AI Model",
) -> Optional[str]:
    return _settings.model_picker_loop(stdscr, models, draw_bg, current, title,
                                       detect_models=detect_ai_models)


def settings_loop(
    stdscr: Any,
    prefs: Dict[str, Any],
    draw_bg: Optional[Callable[[], None]] = None,
    on_save: Optional[Callable[[Dict[str, Any]], None]] = None,
    title: str = "Settings",
) -> Dict[str, Any]:
    return _settings.settings_loop(
        stdscr, prefs, draw_bg, on_save, title, fields=SETTINGS_FIELDS,
        display=setting_display, auto_detect=apply_auto_detect, detect_models=detect_ai_models,
        pick_path=path_picker_loop, pick_model=model_picker_loop, pick_option=picker_loop,
        prompt=prompt_input,
    )


def find_open_doc_script() -> str:
    return find_exec(OPEN_DOC_CANDIDATES) or ""


def open_document(
    filepath: str, mode: str = DEFAULT_OPEN_MODE, line: int = 0, title: str = "",
    vault_root: Optional[str] = None,
) -> Tuple[str, str]:
    return _documents.open_document(
        filepath, mode, line, title, vault_root, headless=headless_enabled,
        find_bridge=find_open_doc_script, open_obsidian=open_in_obsidian, labels=OPEN_MODE_LABELS,
    )


def open_command(
    cmd: Sequence[str], work_dir: str, title: str = "", mode: str = "tile", pause: bool = False,
) -> Tuple[str, str]:
    return _documents.open_command(
        cmd, work_dir, title, mode, pause, headless=headless_enabled,
        find_bridge=find_open_doc_script, legacy_spawn=_legacy_spawn,
    )
