"""Archive course material and remove that course's synced tasks."""

from __future__ import annotations

import os
import re
import shutil
import sys
from typing import List

from study_desk.integrations import desktop
from study_desk.storage import todos
from study_desk.vault.files import atomic_write_if_changed
from study_desk.vault.layout import default_term_label, resolve_existing_course_dir
from study_desk.vault.notes import strip_assignment_links_from_markdown


def archive_course(
    course_input: str,
    term_label: str,
    vault_dir: str,
    db_path: str,
    dry_run: bool = False,
) -> int:
    course = resolve_existing_course_dir(vault_dir, course_input)
    course_dir = os.path.join(vault_dir, course)
    if not os.path.isdir(course_dir):
        print(f"canvas-sync: course folder not found: {course_dir}", file=sys.stderr)
        return 1

    term = re.sub(r"[^A-Za-z0-9_-]+", "-", (term_label or default_term_label()).strip()).strip("-") or default_term_label()
    vault_parent = os.path.dirname(os.path.abspath(vault_dir))
    archive_dir = os.path.join(vault_parent, "Archive", term, course)

    if dry_run:
        print(f"[DRY RUN] Would archive {course_dir} -> {archive_dir} and purge {course} from {db_path}")
        return 0

    os.makedirs(archive_dir, exist_ok=True)
    moved_items: List[str] = []

    for item_name in ("Notes", "Syllabus.md", "Modules.md", "Index.md", "Files"):
        src = os.path.join(course_dir, item_name)
        if not os.path.exists(src):
            continue
        if item_name == "Files" and os.path.isdir(src) and not os.listdir(src):
            continue
        dst = os.path.join(archive_dir, item_name)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
            shutil.rmtree(src)
        else:
            shutil.move(src, dst)
        moved_items.append(item_name)

    shutil.rmtree(course_dir, ignore_errors=True)

    # Strip [[Assignments/...]] links from archived notes since Assignments/ is not archived
    archived_notes_dir = os.path.join(archive_dir, "Notes")
    if os.path.isdir(archived_notes_dir):
        for root, _dirs, files in os.walk(archived_notes_dir):
            for fn in files:
                if not fn.endswith(".md") or fn.startswith("."):
                    continue
                npath = os.path.join(root, fn)
                try:
                    with open(npath, "r", encoding="utf-8", errors="replace") as f:
                        orig = f.read()
                    stripped = strip_assignment_links_from_markdown(orig)
                    if stripped != orig:
                        atomic_write_if_changed(npath, stripped)
                except OSError:
                    pass

    deleted_tasks = todos.archive_course_tasks(db_path, course)
    if deleted_tasks is not None:
        desktop.notify_bar_and_reminders(sync_reminders=False)

    moved_desc = ", ".join(moved_items) if moved_items else "empty"
    print(f"Archived {course} -> Archive/{term}/{course} ({moved_desc}); removed {deleted_tasks} task(s)")
    return 0
