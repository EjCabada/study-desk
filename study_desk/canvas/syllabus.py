"""Import local syllabi and retain their original source files."""

from __future__ import annotations

import datetime
import os
import re
import shutil
import subprocess
import sys
from typing import List

from study_desk.vault.files import atomic_write_if_changed
from study_desk.vault.frontmatter import yaml_scalar
from study_desk.vault.layout import ensure_course_dirs, resolve_existing_course_dir
from study_desk.vault.notes import preserve_notes_section

from .html import html_to_markdown
from .writer import write_course_index


PDFTOTEXT_BIN = "/opt/homebrew/bin/pdftotext"
MDLS_BIN = "/usr/bin/mdls"
TEXTUTIL_BIN = "/usr/bin/textutil"


def clean_input_path(raw: str) -> str:
    """Clean drag-and-drop terminal file paths (quotes & backslash-escaped spaces/symbols)."""
    p = (raw or "").strip()
    if len(p) >= 2 and p[0] == p[-1] and p[0] in ('"', "'"):
        p = p[1:-1]
    elif "\\" in p:
        p = re.sub(r"\\(.)", r"\1", p)
    return os.path.expanduser(p.strip())


def _clean_extracted_text(raw_text: str) -> str:
    txt = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    txt = txt.replace("\x0c", "\n\n---\n\n")
    lines = [ln.rstrip() for ln in txt.splitlines()]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def _extract_pdf_text_fallback(pdf_path: str) -> str:
    """Pure-Python minimal fallback to extract literal text runs from uncompressed PDFs."""
    try:
        with open(pdf_path, "rb") as f:
            data = f.read()
        chunks: List[str] = []
        for m in re.finditer(rb"\(([^()\\]{2,200}(?:\\.[^()\\]{0,200})*)\)\s*(?:Tj|')", data):
            raw = m.group(1)
            raw = raw.replace(rb"\(", b"(").replace(rb"\)", b")").replace(rb"\\", b"\\")
            decoded = raw.decode("latin-1", errors="ignore").strip()
            if decoded and any(c.isalnum() for c in decoded):
                chunks.append(decoded)
        return "\n".join(chunks)
    except OSError:
        return ""


def extract_document_to_markdown(src_path: str) -> str:
    ext = os.path.splitext(src_path)[1].lower()
    if ext in (".md", ".markdown", ".txt"):
        with open(src_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        if ext in (".md", ".markdown") and raw.startswith("---\n"):
            end = raw.find("\n---\n", 4)
            if end != -1:
                raw = raw[end + 5:]
        return _clean_extracted_text(raw)

    if ext == ".pdf":
        if os.path.isfile(PDFTOTEXT_BIN) and os.access(PDFTOTEXT_BIN, os.X_OK):
            try:
                res = subprocess.run(
                    [PDFTOTEXT_BIN, "-layout", src_path, "-"],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if res.returncode == 0 and res.stdout.strip():
                    return _clean_extracted_text(res.stdout)
            except Exception:
                pass
        if os.path.isfile(MDLS_BIN) and os.access(MDLS_BIN, os.X_OK):
            try:
                res = subprocess.run(
                    [MDLS_BIN, "-raw", "-name", "kMDItemTextContent", src_path],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                out = res.stdout.strip()
                if res.returncode == 0 and out and out != "(null)":
                    return _clean_extracted_text(out)
            except Exception:
                pass
        fb = _extract_pdf_text_fallback(src_path)
        if fb.strip():
            return _clean_extracted_text(fb)
        return "_PDF imported to `Files/`. Text extraction yielded no readable text (possibly scanned PDF)._"

    if ext in (".html", ".htm"):
        with open(src_path, "r", encoding="utf-8", errors="replace") as f:
            return html_to_markdown(f.read())

    if os.path.isfile(TEXTUTIL_BIN) and os.access(TEXTUTIL_BIN, os.X_OK):
        try:
            res = subprocess.run(
                [TEXTUTIL_BIN, "-convert", "txt", "-stdout", src_path],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode == 0 and res.stdout.strip():
                return _clean_extracted_text(res.stdout)
        except Exception:
            pass

    with open(src_path, "r", encoding="utf-8", errors="replace") as f:
        return _clean_extracted_text(f.read())


def _patch_index_with_syllabus(course: str, course_dir: str) -> None:
    index_path = os.path.join(course_dir, "Index.md")
    if not os.path.isfile(index_path):
        write_course_index(course, course_dir, [], dry_run=False)
        return
    with open(index_path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if "[[Syllabus]]" in text:
        return
    if "## Course Resources" in text:
        updated = text.replace("## Course Resources\n\n", "## Course Resources\n\n- [[Syllabus]]\n", 1)
        updated = updated.replace(
            "- _(Import a syllabus with `S` in `course` or `canvas-sync --import-syllabus`)_\n", ""
        )
        updated = updated.replace(
            "- _(Add `Syllabus.md` or set `CANVAS_API_TOKEN` for modules/syllabus)_\n", ""
        )
        atomic_write_if_changed(index_path, updated)


def import_syllabus(
    course_input: str,
    file_input: str,
    vault_dir: str,
    dry_run: bool = False,
) -> int:
    src_path = clean_input_path(file_input)
    if not os.path.isfile(src_path):
        print(f"canvas-sync: syllabus file not found: {src_path}", file=sys.stderr)
        return 1

    course = resolve_existing_course_dir(vault_dir, course_input)
    course_dir = os.path.join(vault_dir, course)
    files_dir = os.path.join(course_dir, "Files")
    basename = os.path.basename(src_path)
    dst_file = os.path.join(files_dir, basename)
    syl_path = os.path.join(course_dir, "Syllabus.md")

    extracted = extract_document_to_markdown(src_path)
    notes = preserve_notes_section(syl_path)
    today_str = datetime.date.today().isoformat()

    content = (
        "---\n"
        f"course: {yaml_scalar(course)}\n"
        f"title: {yaml_scalar(course + ' Syllabus')}\n"
        f"source_file: {yaml_scalar('Files/' + basename)}\n"
        f"imported: {yaml_scalar(today_str)}\n"
        "---\n\n"
        f"# {course} Syllabus\n\n"
        f"**Source:** [[Files/{basename}]]  \n"
        f"**Imported:** {today_str}\n\n"
        "---\n\n"
        f"{extracted}\n\n"
        f"{notes}"
    )

    if dry_run:
        print(f"[DRY RUN] Would import {basename} -> {syl_path} (original -> {dst_file})")
        return 0

    ensure_course_dirs(course_dir)
    if os.path.abspath(src_path) != os.path.abspath(dst_file):
        shutil.copy2(src_path, dst_file)
    atomic_write_if_changed(syl_path, content)
    try:
        os.chmod(syl_path, 0o444)  # finalized syllabus: read-only in the Study Desk
    except OSError:
        pass
    _patch_index_with_syllabus(course, course_dir)
    print(f"Imported syllabus for {course}: {basename} -> Syllabus.md (+ Files/{basename})")
    return 0
