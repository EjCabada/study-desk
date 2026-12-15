"""Summary paths, compatibility reads, and cache writes."""

import datetime
import os
from typing import List, Optional, Tuple

from .files import atomic_write, file_sha256
from .frontmatter import parse_frontmatter, parse_frontmatter_and_body
from .layout import course_dir_for


def _summary_location(file_path, course_dir):
    source = os.path.abspath(os.path.expanduser(file_path))
    name = f"{os.path.splitext(os.path.basename(source))[0]}-summary.md"
    return source, name, course_dir if course_dir is not None else course_dir_for(source)


def summary_path_for(file_path: str, *, course_dir: Optional[str] = None) -> str:
    """Use the course cache, or an adjacent file when there is no course."""
    source, name, root = _summary_location(file_path, course_dir)
    if root:
        return os.path.join(root, "AI", "summaries", name)
    return os.path.join(os.path.dirname(source), name)


def legacy_summary_paths(file_path: str, *, course_dir: Optional[str] = None) -> List[str]:
    source, name, root = _summary_location(file_path, course_dir)
    if root:
        return [os.path.join(root, ".ai", "summaries", name), os.path.join(root, "Notes", name)]
    return [os.path.join(os.path.dirname(source), name)]


def find_summary_path(file_path: str, *, course_dir: Optional[str] = None) -> str:
    candidates = (summary_path_for(file_path, course_dir=course_dir),
                  *legacy_summary_paths(file_path, course_dir=course_dir))
    return next((path for path in candidates if os.path.isfile(path)), "")


def read_summary_body(summary_path: str) -> str:
    try:
        with open(summary_path, "r", encoding="utf-8", errors="replace") as handle:
            _meta, body = parse_frontmatter_and_body(handle.read(), skip_comments=False)
        return body.strip()
    except OSError:
        return ""


def summary_header_is_fresh(summary_path: str, source_path: str) -> bool:
    if not os.path.isfile(summary_path) or not os.path.isfile(source_path):
        return False
    try:
        src_hash = file_sha256(source_path)
        with open(summary_path, "r", encoding="utf-8", errors="replace") as f:
            head = [next(f, "") for _ in range(16)]
        for ln in head:
            if f"source_sha256: {src_hash}" in ln:
                return True
    except OSError:
        return False
    return False


def read_cached_summary(file_path: str, *, course_dir: Optional[str] = None) -> Optional[Tuple[str, str, bool]]:
    """Returns (summary_path, body_text, is_fresh) if a cached summary file exists."""
    sp = find_summary_path(file_path, course_dir=course_dir)
    if not sp:
        return None
    try:
        with open(sp, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        cur_sha = file_sha256(file_path)
    except OSError:
        return None
    meta, body, _bsl = parse_frontmatter(raw)
    cached_sha = meta.get("source_sha256", "").strip()
    is_fresh = bool(cached_sha and cached_sha == cur_sha and body.strip())
    return sp, body.strip(), is_fresh


def write_cached_summary(
    file_path: str,
    summary_text: str,
    course: str,
    model: str,
    *,
    course_dir: Optional[str] = None,
) -> str:
    sp = summary_path_for(file_path, course_dir=course_dir)
    os.makedirs(os.path.dirname(sp), exist_ok=True)
    stem = os.path.splitext(os.path.basename(file_path))[0]
    sha = file_sha256(file_path)
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    body = summary_text.strip()
    if not body.startswith("# "):
        body = f"# {stem} — Summary\n\n{body}"
    content = (
        "---\n"
        f"course: {course or 'Vault'}\n"
        "type: lecture-summary\n"
        f"source_file: {os.path.basename(file_path)}\n"
        f"source_sha256: {sha}\n"
        f"model: {model}\n"
        f"generated_at: {now_str}\n"
        "---\n\n"
        f"{body}\n"
    )
    atomic_write(sp, content)
    return sp
