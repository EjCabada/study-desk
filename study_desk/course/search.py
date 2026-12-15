"""Collect, search, and preview Telescope candidates."""

from __future__ import annotations

import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

from study_desk.integrations.tools import (
    find_exec as _find_exec,
)
from study_desk.vault.frontmatter import parse_frontmatter_and_body
from study_desk.vault.layout import EXAM_RE as EXAM_RE


def collect_files(
    scope: str, courses: Sequence[Dict[str, Any]], vault_root: str,
    c: Optional[Dict[str, Any]], course_idx: int, sel_item: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    seen_paths: set = set()

    def _add_items(c_i: int, co: Dict[str, Any]) -> None:
        cname = co["name"]
        for sec_lbl, key in (("Exam", "exams"), ("Task", "assignments"),
                             ("Doc", "docs"), ("Note", "notes"),
                             ("Transcript", "transcripts"), ("AI", "ai_chats")):
            for it in co.get(key, []):
                fp = it.get("path", "")
                if not fp or fp in seen_paths:
                    continue
                seen_paths.add(fp)
                disp = it.get("display_name") or it.get("title") or it.get("filename") or os.path.basename(fp)
                sub = (it.get("subfolder") or "").strip()
                sub_pfx = f"{sub}/" if sub else ""
                entries.append({
                    "course_idx": c_i,
                    "label": f"[{cname}] {sub_pfx}{disp}",
                    "basename": os.path.basename(fp),
                    "detail": f"{cname}/{sub_pfx}",
                    "tag": sec_lbl,
                    "search_hay": f"{cname} {sec_lbl} {sub} {disp} {it.get('filename', '')}",
                    "path": fp,
                    "line_no": 1,
                })

    if scope == "file" and sel_item and sel_item.get("path") and os.path.isfile(sel_item["path"]):
        fp = sel_item["path"]
        return [{
            "course_idx": None, "label": os.path.basename(fp), "basename": os.path.basename(fp),
            "detail": "", "tag": "File", "search_hay": fp, "path": fp, "line_no": 1,
        }]

    if scope == "course" and c is not None:
        _add_items(course_idx - 1, c)
        return entries

    for c_i, co in enumerate(courses):
        _add_items(c_i, co)

    if os.path.isdir(vault_root):
        for root_dp, dirnames, filenames in os.walk(vault_root):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and d != "summaries")
            for fn in sorted(filenames):
                if fn.startswith(".") or not fn.lower().endswith((".md", ".txt", ".srt")):
                    continue
                fp = os.path.join(root_dp, fn)
                if fp in seen_paths or len(entries) >= 800:
                    continue
                seen_paths.add(fp)
                rel = os.path.relpath(fp, vault_root).replace(os.sep, "/")
                entries.append({
                    "course_idx": None, "label": rel, "basename": fn,
                    "detail": os.path.dirname(rel), "tag": "Vault",
                    "search_hay": rel, "path": fp, "line_no": 1,
                })
    return entries


def grep_files(query: str, target: str, single: bool, limit: int = 120) -> List[Dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    if not os.path.exists(target):
        return []
    base_dir = os.path.dirname(target) if single else target
    hits: List[Dict[str, Any]] = []
    rg_bin = _find_exec(("/opt/homebrew/bin/rg", "/usr/local/bin/rg", "/usr/bin/rg"))
    if rg_bin:
        cmd = [
            rg_bin, "--line-number", "--no-heading", "--color=never", "--smart-case",
            "--max-count", "6", "--max-filesize", "2M", "--max-columns", "200",
            "--max-columns-preview", "--glob", "!**/.git/**", "-F", "--", q, target,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5)
            for raw in res.stdout.splitlines():
                if single:
                    m = re.match(r"^(\d+):(.*)$", raw)
                    if not m:
                        continue
                    fp, lno_s, txt = target, m.group(1), m.group(2)
                else:
                    parts = raw.split(":", 2)
                    if len(parts) < 3 or not parts[1].isdigit():
                        continue
                    fp, lno_s, txt = parts[0], parts[1], parts[2]
                rel = os.path.basename(fp) if single else os.path.relpath(fp, base_dir).replace(os.sep, "/")
                hits.append({
                    "course_idx": None,
                    "label": f"{rel}:{lno_s}  {txt.strip()}",
                    "basename": os.path.basename(fp),
                    "detail": f"{rel}:{lno_s}",
                    "tag": "Hit",
                    "search_hay": f"{rel} {txt}",
                    "snippet": txt.strip(),
                    "path": fp,
                    "line_no": int(lno_s),
                })
                if len(hits) >= limit:
                    break
            return hits
        except Exception:
            hits.clear()

    q_low = q.lower()
    walk_files: List[str] = [target] if single else []
    if not walk_files:
        for rdp, dnames, fnames in os.walk(target):
            dnames[:] = sorted(
                d for d in dnames if not d.startswith(".") and d != "summaries")
            for fn in sorted(fnames):
                if fn.lower().endswith((".md", ".txt", ".srt")):
                    walk_files.append(os.path.join(rdp, fn))
    for fp in walk_files:
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                for lno, ln in enumerate(f, 1):
                    if q_low in ln.lower():
                        rel = os.path.basename(fp) if single else os.path.relpath(fp, base_dir).replace(os.sep, "/")
                        hits.append({
                            "course_idx": None,
                            "label": f"{rel}:{lno}  {ln.strip()}",
                            "basename": os.path.basename(fp),
                            "detail": f"{rel}:{lno}",
                            "tag": "Hit",
                            "search_hay": f"{rel} {ln}",
                            "snippet": ln.strip(),
                            "path": fp,
                            "line_no": lno,
                        })
                        if len(hits) >= limit:
                            return hits
        except OSError:
            continue
    return hits


def preview_text(entry: Dict[str, Any], mode: str, max_lines: int = 160) -> str:
    path = entry.get("path", "")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return "Unable to read file."
    meta, body = parse_frontmatter_and_body(raw)
    head: List[str] = []
    if meta:
        bits = [f"**{meta.get('course', '')}**" if meta.get("course") else ""]
        if meta.get("due"):
            bits.append(f"Due: **{meta['due']}**")
        if meta.get("title"):
            bits.append(meta["title"])
        line = " · ".join(b for b in bits if b)
        if line:
            head.append(line)
            head.append("---")
    body_lines = body.splitlines()
    lno = int(entry.get("line_no") or 1)
    if mode == "grep" and lno > 1:
        start = max(0, lno - 6)
        body_lines = body_lines[start:start + max_lines]
    else:
        body_lines = body_lines[:max_lines]
    return "\n".join(head + body_lines)


def telescope_scopes(pane: int, has_course: bool, sel_it: Optional[Dict[str, Any]]) -> Tuple[List[str], int]:
    """Scope ladder is narrow->wide; the start follows the focused pane.

    pane 1 (courses)  -> Whole Vault
    pane 2 (items)    -> This Course
    pane 3 (preview)  -> Current File
    """
    has_file = bool(sel_it and sel_it.get("path") and os.path.isfile(sel_it["path"]))
    ladder: List[str] = []
    if has_file:
        ladder.append("file")
    if has_course:
        ladder.append("course")
    ladder.append("vault")
    if pane == 2 and has_file:
        return ladder, 0
    if pane == 1 and has_course:
        return ladder, ladder.index("course")
    return ladder, len(ladder) - 1
