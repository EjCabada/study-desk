"""Course directories and file discovery for the browser and retrieval index."""

from __future__ import annotations

import datetime
import os
import re
from typing import List, Optional


EXAM_RE = re.compile(r"\b(quiz|exam|midterm|final|test|check-in)\b", re.IGNORECASE)
ASU_COURSE_RE = re.compile(
    r"(?:^|[^A-Za-z0-9])([A-Za-z]{2,5})[\s-]?(\d{3}[A-Za-z]?)(?=$|[^A-Za-z0-9])"
)
PREFIX_COURSE_RE = re.compile(
    r"^\s*([A-Za-z]{2,5})[\s-]?(\d{3}[A-Za-z]?)\s*[:\-–—]\s*(.+)$"
)

def default_term_label() -> str:
    today = datetime.date.today()
    if today.month >= 8:
        sem = "Fall"
    elif today.month >= 6:
        sem = "Summer"
    else:
        sem = "Spring"
    return f"{today.year}-{sem}"


def normalize_course_name(raw_name: str, aliases: Optional[Dict[str, str]] = None) -> str:
    if aliases:
        for k, v in aliases.items():
            if k.strip().lower() == (raw_name or "").strip().lower():
                raw_name = v
                break
    m_asu = ASU_COURSE_RE.search(raw_name or "")
    if m_asu:
        return f"{m_asu.group(1).upper()}{m_asu.group(2).upper()}"
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", (raw_name or "").strip()).strip("-")
    return cleaned[:32] or "General"


def resolve_existing_course_dir(vault_dir: str, course_input: str) -> str:
    """Resolve an existing course directory case-insensitively, else normalize."""
    target = course_input.strip()
    if os.path.isdir(vault_dir):
        for name in os.listdir(vault_dir):
            if os.path.isdir(os.path.join(vault_dir, name)) and name.lower() == target.lower():
                return name
    return normalize_course_name(target)


def ensure_course_dirs(course_dir: str) -> None:
    for sub in ("Assignments", "Notes", "Files"):
        os.makedirs(os.path.join(course_dir, sub), exist_ok=True)


def course_dir_for(file_path: str) -> str:
    """Walk up from a course file to its `Classes/<Course>/` folder (or '')."""
    parent = os.path.dirname(os.path.abspath(os.path.expanduser(file_path)))
    cur = parent
    for _ in range(8):
        if os.path.basename(os.path.dirname(cur)) == "Classes":
            return cur
        nxt = os.path.dirname(cur)
        if nxt == cur:
            break
        cur = nxt
    return ""


def list_courses(vault_dir: str) -> List[str]:
    if not os.path.isdir(vault_dir):
        return []
    try:
        return sorted(
            d for d in os.listdir(vault_dir)
            if not d.startswith(".") and os.path.isdir(os.path.join(vault_dir, d))
        )
    except OSError:
        return []

def vault_root_for(classes_dir: str) -> str:
    return os.path.dirname(classes_dir) if os.path.basename(classes_dir) == "Classes" else classes_dir


def _visible_files(root, extensions, *, ignore_summaries=False, case_sensitive=False):
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        ext_name = name if case_sensitive else name.lower()
        if name.startswith(".") or not ext_name.endswith(extensions):
            continue
        if ignore_summaries and ext_name.endswith("-summary.md"):
            continue
        path = os.path.join(root, name)
        if os.path.isfile(path):
            yield path


def _walk_visible_files(root, extensions, *, ignore_summaries=False, skip_dirs=()):
    for dirname, directories, files in os.walk(root):
        directories[:] = sorted(
            name for name in directories if not name.startswith(".") and name not in skip_dirs
        )
        for name in sorted(files):
            lower = name.lower()
            if name.startswith(".") or not lower.endswith(extensions):
                continue
            if ignore_summaries and lower.endswith("-summary.md"):
                continue
            path = os.path.join(dirname, name)
            if os.path.isfile(path):
                yield path


def browser_assignments(course_dir):
    return _visible_files(os.path.join(course_dir, "Assignments"), (".md",), case_sensitive=True)


def browser_documents(course_dir):
    priority = {"Index.md": 0, "Syllabus.md": 1, "Modules.md": 2}
    try:
        names = [os.path.basename(path) for path in _visible_files(course_dir, (".md",), case_sensitive=True)]
    except OSError:
        return []
    return sorted(names, key=lambda name: (priority.get(name, 10), name.lower()))


def browser_notes(course_dir):
    return _walk_visible_files(os.path.join(course_dir, "Notes"), (".md", ".txt"), ignore_summaries=True)


def browser_transcripts(course_dir):
    return _walk_visible_files(
        os.path.join(course_dir, "Transcripts"), (".md", ".txt", ".srt"), ignore_summaries=True,
    )


def browser_media_transcripts(course_dir):
    return _visible_files(os.path.join(course_dir, "Files"), (".txt", ".srt"))


def browser_exports(course_dir):
    return _walk_visible_files(
        os.path.join(course_dir, "AI"), (".md",), ignore_summaries=True, skip_dirs=("summaries",),
    )


def index_course_files(course_dir):
    """Yield (category, path) for the index's top-level course scans."""
    try:
        for path in _visible_files(course_dir, (".md",)):
            name = os.path.basename(path).lower()
            yield {"syllabus.md": "syllabus", "index.md": "index"}.get(name, "doc"), path
    except OSError:
        pass
    for path in _visible_files(os.path.join(course_dir, "Assignments"), (".md",)):
        yield "assignment", path
    for path in _visible_files(os.path.join(course_dir, "Notes"), (".md", ".txt")):
        yield "transcript" if path.lower().endswith(".txt") else "note", path
    for path in _visible_files(os.path.join(course_dir, "Transcripts"), (".md", ".txt")):
        yield "transcript", path
    for path in _visible_files(os.path.join(course_dir, "Files"), (".md", ".txt")):
        yield "transcript" if path.lower().endswith(".txt") else "doc", path


def index_vault_files(vault_root, concepts_dir, *, include_concepts, include_global):
    if include_concepts:
        for path in _walk_visible_files(concepts_dir, (".md", ".txt")):
            yield "Concepts", "concept", path
    if not include_global or not os.path.isdir(vault_root):
        return
    skip_dirs = {"classes", "concepts", "archive", ".obsidian", ".trash"}
    try:
        for entry in sorted(os.listdir(vault_root)):
            if entry.startswith("."):
                continue
            path = os.path.join(vault_root, entry)
            if os.path.isfile(path) and entry.lower().endswith(".md"):
                yield "Vault", "doc", path
            elif os.path.isdir(path) and entry.lower() not in skip_dirs:
                for note in _walk_visible_files(path, (".md", ".txt")):
                    yield entry, "note", note
    except OSError:
        pass
