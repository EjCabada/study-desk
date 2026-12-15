"""Fetch syllabus and module data from the Canvas REST API."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple
import urllib.request

from study_desk.vault.layout import normalize_course_name

from .html import html_to_markdown
from .writer import write_canvas_modules, write_canvas_syllabus


def _canvas_api_get(base_url: str, token: str, path: str) -> Any:
    url = base_url.rstrip("/") + path
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "canvas-sync/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def sync_canvas_api_enrichment(
    base_url: str,
    token: str,
    vault_dir: str,
    dry_run: bool = False,
    aliases: Optional[Dict[str, str]] = None,
) -> Tuple[int, List[str]]:
    """Fetch Syllabi & Modules via Canvas REST API when CANVAS_API_TOKEN is set."""
    written = 0
    warnings: List[str] = []
    try:
        courses = _canvas_api_get(
            base_url,
            token,
            "/api/v1/courses?enrollment_state=active&include[]=syllabus_body&per_page=50",
        )
        if not isinstance(courses, list):
            return 0, ["Canvas API returned non-list for /courses"]
    except Exception as exc:
        return 0, [f"Canvas API enrichment skipped: {exc}"]

    for c in courses:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        raw_code = c.get("course_code") or c.get("sis_course_id") or c.get("name") or ""
        course_code = normalize_course_name(str(raw_code), aliases=aliases)
        course_name = str(c.get("name") or course_code).strip()
        course_dir = os.path.join(vault_dir, course_code)

        # Syllabus.md
        syllabus_html = c.get("syllabus_body") or ""
        if syllabus_html.strip():
            syl_md = html_to_markdown(syllabus_html)
            if write_canvas_syllabus(course_code, course_name, course_dir, syl_md, dry_run=dry_run):
                written += 1

        # Modules.md
        try:
            modules = _canvas_api_get(
                base_url,
                token,
                f"/api/v1/courses/{c['id']}/modules?include[]=items&per_page=50",
            )
            if isinstance(modules, list) and modules:
                if write_canvas_modules(course_code, course_name, course_dir, modules, dry_run=dry_run):
                    written += 1
        except Exception as exc:
            warnings.append(f"Modules fetch failed for {course_code}: {exc}")

    return written, warnings
