"""Course files and note maintenance."""

from __future__ import annotations

import datetime
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from study_desk.storage import todos
from study_desk.vault import layout
from study_desk.vault.files import atomic_write, write_new_markdown
from study_desk.vault.frontmatter import (
    parse_frontmatter_and_body as _parse_frontmatter_and_body,
)
from study_desk.vault.frontmatter import yaml_str
from study_desk.vault.notes import (
    append_wikilink_under_section,
    clean_note_stem,
    retarget_wikilinks,
    split_subfolder_title,
)


def parse_frontmatter_and_body(text: str) -> Tuple[Dict[str, str], str]:
    return _parse_frontmatter_and_body(text, skip_comments=False)


def _extract_clean_note_title(fpath: str, stem: str) -> str:
    """Return frontmatter `title:` if set, otherwise strip any legacy YYYY-MM-DD- prefix."""
    try:
        with open(fpath, "r", encoding="utf-8", errors="replace") as f:
            head = "".join(next(f, "") for _ in range(18))
        meta, _b = parse_frontmatter_and_body(head)
        t = (meta.get("title") or "").strip()
        if t:
            return t
    except OSError:
        pass
    m = re.match(r"^\d{4}-\d{2}-\d{2}-(.+)$", stem)
    if m:
        return m.group(1).replace("-", " ").strip().title() or stem
    return stem


def create_course(vault_dir: str, course_name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]+", "-", course_name.strip()).strip("-")
    if not clean:
        return ""
    cdir = os.path.join(vault_dir, clean)
    layout.ensure_course_dirs(cdir)
    idx = os.path.join(cdir, "Index.md")
    if not os.path.exists(idx):
        with open(idx, "w", encoding="utf-8") as f:
            f.write(
                f"---\ncourse: {clean}\ntype: study-desk\n---\n\n"
                f"# {clean}\n\n## Course Resources\n\n## Quizzes & Exams\n\n## Assignments\n\n## My Notes\n\n"
            )
    return clean


def create_dated_note(vault_dir: str, course_name: str, note_title: str) -> Optional[str]:
    """Create a clean-titled note in Notes/ (supports `Subfolder/Title`; date lives in YAML)."""
    parts, raw_title = split_subfolder_title(note_title)
    if not raw_title:
        return None
    today_str = datetime.date.today().isoformat()
    notes_root = os.path.join(vault_dir, course_name, "Notes")
    target_dir = os.path.join(notes_root, *parts) if parts else notes_root
    os.makedirs(target_dir, exist_ok=True)
    clean_stem = clean_note_stem(raw_title)
    content = (
        "---\n"
        f"course: {yaml_str(course_name)}\n"
        f"date: {today_str}\n"
        f"title: {yaml_str(raw_title)}\n"
        "type: course-note\n"
        "---\n\n"
        f"# {raw_title}\n\n"
    )
    return write_new_markdown(target_dir, clean_stem, content)


def rename_note(old_path: str, new_title_input: str) -> Tuple[Optional[str], str]:
    """Rename a note (optionally moving it into a subfolder) and fix its frontmatter."""
    if not old_path or not os.path.isfile(old_path):
        return None, "File not found."
    parts, raw_title = split_subfolder_title(new_title_input)
    if not raw_title:
        return None, "Empty title."
    notes_root = os.path.dirname(old_path)
    # If the old file is inside Notes/, honour subfolder segments from Notes/.
    marker = f"{os.sep}Notes{os.sep}"
    if marker in old_path:
        notes_root = old_path.split(marker, 1)[0] + marker[:-1]
    else:
        notes_root = os.path.dirname(old_path)
    target_dir = os.path.join(notes_root, *parts) if parts else notes_root
    os.makedirs(target_dir, exist_ok=True)
    clean_stem = clean_note_stem(raw_title)
    new_path = os.path.join(target_dir, f"{clean_stem}.md")
    counter = 2
    while os.path.exists(new_path) and os.path.abspath(new_path) != os.path.abspath(old_path):
        new_path = os.path.join(target_dir, f"{clean_stem} ({counter}).md")
        counter += 1
    try:
        with open(old_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        meta, body = _parse_frontmatter_and_body(text)
        old_title = (meta.get("title") or "").strip()
        meta["title"] = raw_title
        head = ["---"] + [f"{k}: {yaml_str(v)}" for k, v in meta.items()] + ["---", ""]
        lines = body.splitlines()
        for i, ln in enumerate(lines):
            if ln.strip():
                if ln.startswith("# ") and old_title and ln[2:].strip() == old_title:
                    lines[i] = f"# {raw_title}"
                break
        new_text = "\n".join(head) + "\n" + "\n".join(lines)
        if not new_text.endswith("\n"):
            new_text += "\n"
        with open(old_path, "w", encoding="utf-8") as f:
            f.write(new_text)
        if os.path.abspath(new_path) != os.path.abspath(old_path):
            os.replace(old_path, new_path)
    except OSError as exc:
        return None, f"Rename failed: {exc}"
    return new_path, ""


def migrate_note_titles(vault_dir: str, apply: bool = False) -> List[Tuple[str, str, str]]:
    """Strip legacy `YYYY-MM-DD-` note filenames; report or apply (with link rewrite)."""
    import glob

    report: List[Tuple[str, str, str]] = []
    renamed: List[Tuple[str, str, str]] = []
    classes = vault_dir.rstrip(os.sep)
    vault_root = layout.vault_root_for(classes)
    pattern = os.path.join(classes, "**", "Notes", "**", "*.md")
    for old_path in sorted(glob.glob(pattern, recursive=True)):
        stem = os.path.splitext(os.path.basename(old_path))[0]
        m = re.match(r"^(\d{4}-\d{2}-\d{2})[-_ ]+(.+)$", stem)
        if not m:
            continue
        legacy_date, rest = m.group(1), m.group(2)
        try:
            with open(old_path, "r", encoding="utf-8", errors="replace") as f:
                head = "".join(next(f, "") for _ in range(24))
        except OSError:
            continue
        meta, _body = _parse_frontmatter_and_body(head)
        title = (meta.get("title") or "").strip() or rest.replace("-", " ").replace("_", " ").strip()
        if title and title == title.lower():
            title = title[0].upper() + title[1:]
        new_stem = clean_note_stem(title)
        new_path = os.path.join(os.path.dirname(old_path), f"{new_stem}.md")
        counter = 2
        while os.path.exists(new_path) and os.path.abspath(new_path) != os.path.abspath(old_path):
            new_path = os.path.join(os.path.dirname(old_path), f"{new_stem} ({counter}).md")
            counter += 1
        report.append((old_path, new_path, title))
        if not apply:
            continue
        try:
            with open(old_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            if not text.startswith("---\n"):
                text = f"---\ndate: {legacy_date}\ntitle: {yaml_str(title)}\n---\n\n" + text
            with open(old_path, "w", encoding="utf-8") as f:
                f.write(text)
            if os.path.abspath(new_path) != os.path.abspath(old_path):
                os.replace(old_path, new_path)
                renamed.append((old_path, new_path, title))
        except OSError:
            continue
    if apply:
        _rewrite_links(vault_root, renamed)
    return report


def _rewrite_links(vault_root: str, report: Sequence[Tuple[str, str, str]]) -> None:
    """Rewrite `[[...old-stem]]` wikilinks after a note rename."""
    import glob

    mapping: Dict[str, str] = {}
    for old_path, new_path, _title in report:
        old_stem = os.path.splitext(os.path.basename(old_path))[0]
        new_stem = os.path.splitext(os.path.basename(new_path))[0]
        if old_stem != new_stem:
            mapping[old_stem] = new_stem
    if not mapping:
        return
    for md in glob.glob(os.path.join(vault_root, "**", "*.md"), recursive=True):
        try:
            with open(md, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        updated = text
        for old_stem, new_stem in mapping.items():
            updated = retarget_wikilinks(updated, old_stem, new_stem)
        if updated != text:
            try:
                atomic_write(md, updated)
            except OSError:
                continue


def link_note_and_assignment(note_path: str, assign_path: str) -> Tuple[bool, bool]:
    """Bidirectionally link a course note and an assignment/exam."""
    assign_slug = Path(assign_path).stem
    note_stem = Path(note_path).stem
    note_changed = append_wikilink_under_section(
        note_path, "## Linked Assignments", f"Assignments/{assign_slug}"
    )
    assign_changed = append_wikilink_under_section(
        assign_path, "## Linked Notes", f"Notes/{note_stem}"
    )
    return note_changed, assign_changed


def move_item_to_course(vault_dir: str, db_path: str, item: Dict[str, Any], target_course_input: str) -> Tuple[Optional[str], bool]:
    """Move an assignment, exam, or note to another course folder (+ update todos.db)."""
    src_path = item.get("path", "")
    if not src_path or not os.path.isfile(src_path):
        return None, False

    target = ""
    if os.path.isdir(vault_dir):
        for name in os.listdir(vault_dir):
            if (
                os.path.isdir(os.path.join(vault_dir, name))
                and name.lower() == target_course_input.strip().lower()
            ):
                target = name
                break
    if not target:
        target = create_course(vault_dir, target_course_input)
    if not target or target == item.get("course"):
        return None, False

    parent_sub = os.path.basename(os.path.dirname(src_path))
    if item.get("kind") == "course_note":
        if parent_sub in ("Transcripts", "Files"):
            sub_dir = parent_sub
        else:
            sub_dir = "Notes"
    else:
        sub_dir = "Assignments"
    dst_dir = os.path.join(vault_dir, target, sub_dir)
    os.makedirs(dst_dir, exist_ok=True)
    # Ensure target course Index.md exists if folder already existed
    create_course(vault_dir, target)

    base = os.path.basename(src_path)
    stem, ext = os.path.splitext(base)
    dst_path = os.path.join(dst_dir, base)
    counter = 2
    while os.path.exists(dst_path):
        dst_path = os.path.join(dst_dir, f"{stem}-{counter}{ext}")
        counter += 1

    with open(src_path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()

    updated = re.sub(r"(?m)^course:[ \t]*.*$", f"course: {target}", raw, count=1)
    updated = re.sub(
        r"(?m)^\*\*Course:\*\*[ \t]*.*$",
        f"**Course:** {target}  ",
        updated,
        count=1,
    )
    atomic_write(dst_path, updated)
    try:
        os.remove(src_path)
    except OSError:
        pass

    old_course = item.get("course", "")
    uid = item.get("uid", "")
    task_id = item.get("task_id")
    new_slug = os.path.splitext(os.path.basename(dst_path))[0]

    moved_task = todos.move_task(db_path, task_id, uid, old_course, target, new_slug)

    return dst_path, moved_task
