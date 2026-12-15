"""Command-line entry point for Canvas Sync."""

from __future__ import annotations

import argparse
import os
from typing import List, Optional

from study_desk.config.env import cfg_setting, load_env_config
from study_desk.config.paths import DEFAULT_CONFIG_PATH, DEFAULT_DB_PATH, DEFAULT_VAULT_DIR

from .archive import archive_course
from .syllabus import import_syllabus
from .sync import run_sync

CONFIG_TEMPLATE = """# canvas-sync configuration (chmod 600 — never commit to git)
# Primary zero-auth source: Canvas -> Calendar -> Calendar Feed (.ics URL)
CANVAS_ICS_URL=""

# Optional Canvas REST API enrichment (for Syllabus.md & Modules.md)
# CANVAS_BASE_URL="https://canvas.asu.edu"
# CANVAS_API_TOKEN=""

# Optional course name/pattern aliases -> Vault folder name (comma-separated key=value or JSON)
# COURSE_ALIASES="Religion in America=REL321, Data Structures=CSE310"

# Optional path overrides
# STUDY_DESK_VAULT_DIR="~/vault/Classes"
# TODO_DB_PATH="~/.local/share/todo-tui/todos.db"

# Local Vault RAG & Quiz CLI / Study TUI settings
# Backends: auto (prefers MLX on Apple Silicon), mlx, ollama
# VAULT_ASK_BACKEND="auto"
# VAULT_ASK_MODEL="mlx-community/Qwen3.5-4B-4bit"
# VAULT_ASK_OLLAMA_MODEL="qwen2.5:7b"
# VAULT_ASK_EMBED_MODEL="nomic-embed-text"
# VAULT_ASK_THINKING="auto"
# STUDY_TUI_THEME="catppuccin-mocha"
"""


def init_config(config_path: str) -> int:
    cfg_dir = os.path.dirname(config_path)
    os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
    try:
        os.chmod(cfg_dir, 0o700)
    except OSError:
        pass

    if os.path.exists(config_path):
        try:
            os.chmod(config_path, 0o600)
        except OSError:
            pass
        print(f"Config already exists (left untouched): {config_path}")
        return 0

    fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(CONFIG_TEMPLATE)
    os.chmod(config_path, 0o600)
    print(f"Created config template (chmod 600): {config_path}")
    print("Set CANVAS_ICS_URL inside that file, then run: canvas-sync")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="canvas-sync",
        description="Sync ASU Canvas .ics feed (+ optional REST API) to Obsidian & todos.db",
    )
    parser.add_argument("--init", action="store_true", help="Create ~/.config/canvas-sync/config.env (chmod 600)")
    parser.add_argument("--import-syllabus", nargs=2, metavar=("COURSE", "FILE_PATH"), help="Import .md/.txt/.pdf syllabus into course Files/ & Syllabus.md")
    parser.add_argument("--archive", metavar="COURSE", help="Archive course Notes/Syllabus/Index to ~/vault/Archive/<term>/<Course>/ and purge todos")
    parser.add_argument("--term", default="", help="Term label for --archive (default: current YYYY-Term)")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH, help="Path to config.env")
    parser.add_argument("--ics-file", default="", help="Read .ics from a local file instead of fetching CANVAS_ICS_URL")
    parser.add_argument("--vault-dir", default="", help="Override Obsidian Classes directory")
    parser.add_argument("--db-path", default="", help="Override todos.db SQLite path")
    parser.add_argument("--include-past", action="store_true", help="Also insert assignments due >14 days ago into todos.db")
    parser.add_argument("--no-reminders", action="store_true", help="Skip Apple Reminders sync (todo sync)")
    parser.add_argument("--dry-run", action="store_true", help="Parse and preview changes without writing files or DB")
    parser.add_argument("--quiet", action="store_true", help="Print a single compact summary line")
    args = parser.parse_args(argv)

    config_path = os.path.expanduser(args.config)
    if args.init:
        return init_config(config_path)

    cfg = load_env_config(config_path)
    vault_dir = os.path.expanduser(args.vault_dir or cfg_setting(cfg, "STUDY_DESK_VAULT_DIR", "COURSE_VAULT_DIR") or DEFAULT_VAULT_DIR)
    db_path = os.path.expanduser(args.db_path or cfg.get("TODO_DB_PATH") or DEFAULT_DB_PATH)

    if args.import_syllabus:
        return import_syllabus(
            args.import_syllabus[0],
            args.import_syllabus[1],
            vault_dir=vault_dir,
            dry_run=args.dry_run,
        )

    if args.archive:
        return archive_course(
            args.archive,
            term_label=args.term,
            vault_dir=vault_dir,
            db_path=db_path,
            dry_run=args.dry_run,
        )

    return run_sync(
        cfg,
        config_path=config_path,
        vault_dir=vault_dir,
        db_path=db_path,
        ics_file=args.ics_file,
        include_past=args.include_past,
        no_reminders=args.no_reminders,
        dry_run=args.dry_run,
        quiet=args.quiet,
    )
