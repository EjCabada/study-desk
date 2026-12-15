"""Command-line interface for Study Desk."""

from __future__ import annotations

import argparse
import curses
import locale
import os
import signal
import sys
from typing import Any, List, Optional

from study_desk.config.paths import DEFAULT_DB_PATH, DEFAULT_VAULT_DIR

from . import ui
from .controller import CourseTUI
from .store import CourseStore


def main(argv: Optional[List[str]] = None) -> int:
    locale.setlocale(locale.LC_ALL, "")
    signal.signal(signal.SIGHUP, lambda *_: os._exit(0))
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))

    parser = argparse.ArgumentParser(prog="course", description="Course & Assignment Hub TUI")
    parser.add_argument("--vault-dir", default=None, help="Override the Classes directory (default: Settings/ui.json)")
    parser.add_argument("--db-path", default=None, help="Override todos.db (default: Settings/ui.json)")
    parser.add_argument("--course", default="", help="Jump directly into a course (skips the Home screen)")
    parser.add_argument("--home", action="store_true", help="Force the Home screen even with --course")
    parser.add_argument(
        "--migrate-note-titles", action="store_true",
        help="Report legacy YYYY-MM-DD- note filenames (dry run)",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="With --migrate-note-titles: rename files and rewrite wikilinks",
    )
    args = parser.parse_args(argv)

    prefs = ui.load_ui_prefs(config_env=CourseTUI._load_config_env())
    vault_dir = os.path.expanduser(args.vault_dir or prefs.get("vault_dir") or DEFAULT_VAULT_DIR)
    db_path = os.path.expanduser(args.db_path or prefs.get("todos_db") or DEFAULT_DB_PATH)

    if args.migrate_note_titles:
        store = CourseStore(vault_dir=vault_dir, db_path=db_path)
        report = store.migrate_note_titles(apply=args.apply)
        if not report:
            print("No dated note filenames found.")
            return 0
        for old_path, new_path, title in report:
            print(f"{os.path.basename(old_path)}  ->  {os.path.basename(new_path)}" + ("" if args.apply else "  (dry run)"))
        print(f"{len(report)} note(s) {'renamed' if args.apply else 'would be renamed'}; add --apply to write.")
        return 0

    if not sys.stdin.isatty() or not os.isatty(0):
        return 0

    ui.sanitize_curses_term()

    def _run(stdscr: Any) -> None:
        tui = CourseTUI(stdscr, vault_dir, db_path)
        tui.show_home = not bool(args.course) or bool(args.home)
        if args.course and not args.home:
            for i, co in enumerate(tui.store.courses):
                if co["name"].lower() == args.course.strip().lower():
                    tui.course_idx = i + 1
                    tui.pane = 1
                    tui._reset_course_state()
                    break
        tui.run()

    try:
        curses.wrapper(_run)
    except (EOFError, curses.error, KeyboardInterrupt, OSError):
        return 0
    return 0
