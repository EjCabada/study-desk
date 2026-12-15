"""Command-line entry point for Vault AI."""

import argparse
import curses
import locale
import os
import signal
import sys
from typing import List, Optional

from study_desk.ask.runtime import load_env_config, resolve_runtime_settings
from study_desk.config.paths import (
    DEFAULT_CHATS_DB,
    DEFAULT_CONCEPTS_DIR,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DB_PATH,
    DEFAULT_EMBED_CACHE,
    DEFAULT_VAULT_DIR,
)
from study_desk.storage.chats import ChatStore as ChatStore

from ._ui import ui
from .controller import VaultAITUI as VaultAITUI
from .views import render_markdown_lines as render_markdown_lines


def main(argv: Optional[List[str]] = None) -> int:
    signal.signal(signal.SIGHUP, lambda *_: os._exit(0))

    parser = argparse.ArgumentParser(prog="vault-ai", description="Persistent Vault AI TUI")
    parser.add_argument("--course", help="Initial course scope")
    parser.add_argument("--file", dest="focus_file", help="Initial focused note or transcript")
    parser.add_argument("--web", action="store_true", help="Enable Wikipedia/DuckDuckGo lookup on start")
    parser.add_argument("--prompt", default="", help="Send an initial prompt immediately on launch")
    parser.add_argument("--new", action="store_true", help="Always open a fresh chat session")
    parser.add_argument("--backend", choices=["auto", "mlx", "ollama"], help="Inference backend override")
    parser.add_argument("--thinking", choices=["auto", "on", "off"], help="Reasoning <think> mode override")
    parser.add_argument("--model", help="Override VAULT_ASK_MODEL")
    parser.add_argument("--vault-dir", help="Override ~/vault/Classes")
    parser.add_argument("--concepts-dir", default=DEFAULT_CONCEPTS_DIR, help="Override ~/vault/Concepts")
    parser.add_argument("--db-path", default=DEFAULT_DB_PATH, help="Override todos.db")
    parser.add_argument("--chats-db", default=DEFAULT_CHATS_DB, help="Override chats.db")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Override config.env")
    args = parser.parse_args(argv)

    cfg = load_env_config(os.path.expanduser(args.config))
    prefs = ui.load_ui_prefs(config_env=cfg)
    rt = resolve_runtime_settings(
        cfg=cfg,
        args_backend=args.backend,
        args_model=args.model or prefs.get("ai_model") or None,
        args_thinking=args.thinking,
    )
    vault_dir = os.path.expanduser(
        args.vault_dir or prefs.get("vault_dir")
        or ui.cfg_setting(cfg, "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR")
        or DEFAULT_VAULT_DIR
    )
    model = rt["model"]
    embed_model = rt["embed_model"]
    keep_alive = rt["keep_alive"]

    if not sys.stdin.isatty() or not os.isatty(0):
        return 0
    locale.setlocale(locale.LC_ALL, "")
    ui.sanitize_curses_term()
    try:
        curses.wrapper(
            lambda stdscr: VaultAITUI(
                stdscr=stdscr,
                vault_dir=vault_dir,
                concepts_dir=os.path.expanduser(args.concepts_dir),
                db_path=os.path.expanduser(
                    args.db_path or prefs.get("todos_db") or cfg.get("TODO_DB_PATH") or DEFAULT_DB_PATH
                ),
                chats_db=os.path.expanduser(args.chats_db),
                embed_cache=DEFAULT_EMBED_CACHE,
                model=model,
                embed_model=embed_model,
                keep_alive=keep_alive,
                initial_course=args.course,
                initial_file=args.focus_file,
                initial_web=args.web,
                initial_prompt=args.prompt,
                force_new=args.new,
                config_path=os.path.expanduser(args.config),
                backend=args.backend,
                thinking=args.thinking,
            ).run()
        )
    except (EOFError, curses.error, KeyboardInterrupt, OSError):
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
