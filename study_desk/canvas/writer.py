"""Write generated Canvas Markdown while preserving user notes."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from study_desk.vault.files import atomic_write_if_changed
from study_desk.vault.frontmatter import yaml_scalar
from study_desk.vault.layout import ensure_course_dirs
from study_desk.vault.notes import preserve_notes_section

from .events import assign_unique_slugs


def write_course_index(
    course: str,
    course_dir: str,
    c_events: List[Dict[str, Any]],
    dry_run: bool = False,
) -> bool:
    """Build or update `<Course>/Index.md` grouped into Resources, Quizzes & Exams, and Assignments."""
    index_path = os.path.join(course_dir, "Index.md")
    notes = preserve_notes_section(index_path)
    has_syllabus = os.path.isfile(os.path.join(course_dir, "Syllabus.md"))
    has_modules = os.path.isfile(os.path.join(course_dir, "Modules.md"))

    notes_dir = os.path.join(course_dir, "Notes")
    recent_notes: List[str] = []
    if os.path.isdir(notes_dir):
        note_files = [
            fn for fn in os.listdir(notes_dir)
            if fn.endswith(".md") and not fn.startswith(".")
        ]
        note_files.sort(
            key=lambda fn: os.path.getmtime(os.path.join(notes_dir, fn)),
            reverse=True,
        )
        recent_notes = note_files[:5]

    idx_lines = [
        "---",
        f"course: {yaml_scalar(course)}",
        "type: study-desk",
        "---",
        "",
        f"# {course}",
        "",
        "## Course Resources",
        "",
    ]
    if has_syllabus:
        idx_lines.append("- [[Syllabus]]")
    if has_modules:
        idx_lines.append("- [[Modules]]")
    for nf in recent_notes:
        stem = nf[:-3]
        idx_lines.append(f"- [[Notes/{stem}|{stem}]]")
    if not has_syllabus and not has_modules and not recent_notes:
        idx_lines.append("- _(Import a syllabus with `S` in `course` or `canvas-sync --import-syllabus`)_")

    sorted_evs = sorted(
        c_events,
        key=lambda e: (e["due_epoch"] if e["due_epoch"] is not None else 9999999999, e["title"].lower()),
    )
    exams = [e for e in sorted_evs if e.get("kind") == "exam"]
    assigns = [e for e in sorted_evs if e.get("kind") != "exam"]

    idx_lines.extend(["", "## Quizzes & Exams", ""])
    if exams:
        for ev in exams:
            due_txt = ev["due_iso"] or "TBD"
            idx_lines.append(f"- [[Assignments/{ev['slug']}|{ev['title']}]] — `{due_txt}`")
    else:
        idx_lines.append("- _(None)_")

    idx_lines.extend(["", "## Assignments", ""])
    if assigns:
        for ev in assigns:
            due_txt = ev["due_iso"] or "TBD"
            idx_lines.append(f"- [[Assignments/{ev['slug']}|{ev['title']}]] — `{due_txt}`")
    else:
        idx_lines.append("- _(None)_")

    idx_content = "\n".join(idx_lines).rstrip() + "\n\n" + notes
    if dry_run:
        return True
    return atomic_write_if_changed(index_path, idx_content)


def write_vault_files(
    events: List[Dict[str, Any]],
    vault_dir: str,
    dry_run: bool = False,
) -> Tuple[int, int]:
    """Write Assignments/<slug>.md and Index.md per course. Returns (files_written, courses_touched)."""
    assign_unique_slugs(events)
    by_course: Dict[str, List[Dict[str, Any]]] = {}
    for ev in events:
        by_course.setdefault(ev["course"], []).append(ev)

    files_written = 0
    for course, c_events in sorted(by_course.items()):
        course_dir = os.path.join(vault_dir, course)
        assign_dir = os.path.join(course_dir, "Assignments")
        if not dry_run:
            ensure_course_dirs(course_dir)

        for ev in c_events:
            md_path = os.path.join(assign_dir, f"{ev['slug']}.md")
            notes = preserve_notes_section(md_path)
            due_display = ev["due_iso"] or "TBD"
            meta_lines = [f"**Course:** {course}  ", f"**Due:** {due_display}  "]
            if ev["url"]:
                meta_lines.append(f"**Canvas:** [{ev['url']}]({ev['url']})")
            body = ev["body_md"] or "_No assignment description provided in calendar feed._"

            content = (
                "---\n"
                f"course: {yaml_scalar(course)}\n"
                f"kind: {yaml_scalar(ev['kind'])}\n"
                f"due: {yaml_scalar(ev['due_iso'])}\n"
                f"uid: {yaml_scalar(ev['uid'])}\n"
                f"url: {yaml_scalar(ev['url'])}\n"
                "---\n\n"
                f"# {ev['title']}\n\n"
                + "\n".join(meta_lines)
                + "\n\n---\n\n"
                + body
                + "\n\n"
                + notes
            )
            if dry_run:
                files_written += 1
            elif atomic_write_if_changed(md_path, content):
                files_written += 1

        if write_course_index(course, course_dir, c_events, dry_run=dry_run):
            files_written += 1

    return files_written, len(by_course)


def write_canvas_syllabus(
    course_code: str, course_name: str, course_dir: str, syl_md: str, *, dry_run: bool = False
) -> bool:
    syl_path = os.path.join(course_dir, "Syllabus.md")
    notes = preserve_notes_section(syl_path)
    content = (
        f"---\n"
        f"course: {yaml_scalar(course_code)}\n"
        f"title: {yaml_scalar(course_name + ' Syllabus')}\n"
        f"---\n\n"
        f"# {course_code} Syllabus\n\n"
        f"{syl_md}\n\n"
        f"{notes}"
    )
    return dry_run or atomic_write_if_changed(syl_path, content)


def write_canvas_modules(
    course_code: str, course_name: str, course_dir: str, modules: List[Dict[str, Any]],
    *, dry_run: bool = False,
) -> bool:
    lines = [
        "---",
        f"course: {yaml_scalar(course_code)}",
        f"title: {yaml_scalar(course_name + ' Modules')}",
        "---",
        "",
        f"# {course_code} Modules",
        "",
    ]
    for mod in modules:
        m_name = str(mod.get("name") or "Untitled Module").strip()
        lines.append(f"## {m_name}")
        items = mod.get("items") or []
        if not items:
            lines.append("- _(No items)_")
        for it in items:
            it_title = str(it.get("title") or "Item").strip()
            it_type = str(it.get("type") or "").strip()
            it_url = str(it.get("html_url") or it.get("external_url") or "").strip()
            suffix = f" ({it_type})" if it_type else ""
            if it_url:
                lines.append(f"- [{it_title}]({it_url}){suffix}")
            else:
                lines.append(f"- {it_title}{suffix}")
        lines.append("")
    mod_path = os.path.join(course_dir, "Modules.md")
    notes = preserve_notes_section(mod_path)
    content = "\n".join(lines).rstrip() + "\n\n" + notes
    return dry_run or atomic_write_if_changed(mod_path, content)
