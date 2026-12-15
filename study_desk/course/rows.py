"""Build course, Home and Due Soon rows from course data."""

from __future__ import annotations

import datetime
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple


def fuzzy_match(query: str, text: str) -> bool:
    """Case-insensitive substring match or ordered subsequence match."""
    q = (query or "").strip().lower()
    if not q:
        return True
    hay = (text or "").lower()
    if q in hay:
        return True
    it = iter(hay)
    return all(ch in it for ch in q if not ch.isspace())


def format_due_badge(due_epoch: Optional[int], has_time: int, completed: bool, now_ts: Optional[float] = None) -> Tuple[str, int]:
    """Returns (badge_text, severity): 0=none/dim, 1=upcoming, 2=today/soon, 3=overdue."""
    if not due_epoch:
        return ("", 0)
    now_ts = now_ts if now_ts is not None else time.time()
    dt = datetime.datetime.fromtimestamp(due_epoch)
    now_dt = datetime.datetime.fromtimestamp(now_ts)
    if completed:
        return (dt.strftime("%b %d"), 0)

    if not has_time:
        days = (dt.date() - now_dt.date()).days
        if days < 0:
            return (f"!{-days}d", 3)
        if days == 0:
            return ("Today", 2)
        if days == 1:
            return ("Tom", 1)
        return (dt.strftime("%b %d"), 1)

    diff = int(due_epoch - now_ts)
    if diff < 0:
        ad = abs(diff)
        if ad < 3600:
            return (f"!{max(1, ad // 60)}m", 3)
        if ad < 86400:
            return (f"!{ad // 3600}h", 3)
        return (f"!{ad // 86400}d", 3)
    if diff < 10800:
        return (f"{max(1, diff // 60)}m" if diff < 3600 else f"{diff // 3600}h", 2)
    if dt.date() == now_dt.date():
        return (f"Tod {dt.strftime('%H:%M')}", 2)
    if dt.date() == (now_dt.date() + datetime.timedelta(days=1)):
        return (f"Tom {dt.strftime('%H:%M')}", 1)
    return (dt.strftime("%b %d"), 1)


def build_sidebar_rows(
    courses: Sequence[Dict[str, Any]], days_ahead: int, now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    now = time.time() if now_ts is None else now_ts
    cutoff = now + days_ahead * 86400
    count = sum(
        1 for course in courses for key in ("exams", "assignments") for item in course.get(key, [])
        if not item.get("completed") and item.get("due_epoch") and item["due_epoch"] <= cutoff
    )
    rows = [{"kind": "due_soon", "label": "★ Due Soon", "count": count}]
    rows.extend({"kind": "course", "course": course} for course in courses)
    rows.append({"kind": "action_new_course", "label": "[+ New Course]"})
    return rows


def _group_by_folder(items: Sequence[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Split items into root items and a folder tree keyed by `Notes/`-relative path."""
    root_items: List[Dict[str, Any]] = []
    tree: Dict[str, Dict[str, Any]] = {}

    def _ensure(path: str) -> None:
        if not path or path in tree:
            return
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        node = {"items": [], "children": []}
        tree[path] = node
        if parent:
            _ensure(parent)
            if path not in tree[parent]["children"]:
                tree[parent]["children"].append(path)

    for it in items:
        sub = (it.get("subfolder") or "").strip().strip("/")
        if sub:
            _ensure(sub)
            tree[sub]["items"].append(it)
        else:
            root_items.append(it)
    for node in tree.values():
        node["children"].sort(key=str.lower)
    return root_items, tree


def build_middle_rows(
    course: Optional[Dict[str, Any]],
    expanded: Dict[str, bool],
    search_query: str = "",
    folder_state: Optional[Dict[str, bool]] = None,
    section_limits: Optional[Dict[str, int]] = None,
    preview_limit: int = 5,
    page_size: int = 10,
) -> List[Dict[str, Any]]:
    """Build the middle pane as distinct, collapsible sections.

    Course Docs -> Assignments & Homework -> Tests & Quizzes -> (Other Tasks) ->
    Notes -> Transcripts -> AI Chats.
    In non-search mode each section caps at `preview_limit` (default 5, with
    open items shown first in task sections) and emits a selectable `load_more`
    row so the user can reveal `page_size` (default 10) at a time.
    Generated summaries live in `AI/summaries/` and never appear in any list.
    """
    if not course:
        return []
    folder_state = folder_state or {}
    limits = section_limits or {}
    cap_default = max(1, int(preview_limit))
    step = max(1, int(page_size))

    q = (search_query or "").strip()
    exams = course.get("exams", [])
    assigns = course.get("assignments", [])
    hw_assigns = [it for it in assigns if it.get("category", "assignment") != "other"]
    other_tasks = [it for it in assigns if it.get("category") == "other"]
    docs = course.get("docs", [])
    notes = course.get("notes", [])
    transcripts = course.get("transcripts", [])
    ai_chats = course.get("ai_chats", [])

    task_sort_key = lambda it: (
        1 if it.get("completed") else 0,
        it.get("due_epoch") or 9999999999,
        it.get("title", ""),
    )

    def _fuzzy(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [i for i in items if fuzzy_match(q, " ".join(
            str(i.get(k) or "") for k in ("title", "display_name", "filename", "subfolder")))]

    def _append_section(
        rows: List[Dict[str, Any]],
        section: str,
        label: str,
        items: Sequence[Dict[str, Any]],
        use_tree: bool = False,
        force_open: bool = False,
    ) -> None:
        if rows:
            rows.append({"kind": "spacer"})
        is_open = True if force_open else bool(expanded.get(section, True))
        all_items = list(items)
        rows.append({
            "kind": "section_toggle",
            "section": section,
            "label": label,
            "count": len(all_items),
            "open": is_open,
        })
        if not all_items:
            if is_open:
                rows.append({"kind": "section_empty", "label": label})
            return
        if not is_open:
            return

        shown_items = all_items
        if not force_open and section not in limits and section in ("assignments", "exams", "other"):
            open_only = [it for it in all_items if not it.get("completed")]
            if open_only:
                shown_items = open_only

        hidden_extra = 0
        if not force_open:
            lim = max(1, int(limits.get(section, cap_default)))
            if len(shown_items) > lim:
                shown_items = shown_items[:lim]
            hidden_extra = max(0, len(all_items) - len(shown_items))
            if hidden_extra == 0 and len(shown_items) < len(all_items):
                hidden_extra = len(all_items) - len(shown_items)

        if not use_tree:
            rows.extend(shown_items)
        else:
            root_items, tree = _group_by_folder(shown_items)
            rows.extend(root_items)

            def _emit(path: str, depth: int) -> None:
                node = tree[path]
                folder_open = bool(folder_state.get(path, True))
                rows.append({
                    "kind": "folder",
                    "subfolder": path,
                    "label": path.rsplit("/", 1)[-1],
                    "depth": depth,
                    "count": len(node["items"]) + sum(len(tree[c]["items"]) for c in node["children"]),
                    "open": folder_open,
                })
                if not folder_open:
                    return
                for it in node["items"]:
                    rows.append({**it, "folder_depth": depth})
                for child in node["children"]:
                    _emit(child, depth + 1)

            for top in sorted((p for p in tree if "/" not in p), key=str.lower):
                _emit(top, 0)

        if not force_open and hidden_extra > 0:
            next_n = min(step, hidden_extra)
            rows.append({
                "kind": "load_more",
                "section": section,
                "shown": len(shown_items),
                "total": len(all_items),
                "next_step": step,
                "label": f"Show {next_n} more ({hidden_extra} hidden · {len(all_items)} total)",
            })

    rows: List[Dict[str, Any]] = []

    if q:
        # Search shows matches in their real sections and ignores collapse/limit state.
        doc_items = list(_fuzzy(docs))
        if not course.get("has_syllabus"):
            doc_items.append({
                "kind": "action_import_syllabus",
                "label": "[Import Syllabus (S)]",
                "title": "Import Syllabus",
            })
        _append_section(rows, "docs", "Course Docs", doc_items, force_open=True)
        _append_section(rows, "assignments", "Assignments & Homework",
                        _fuzzy(hw_assigns), force_open=True)
        _append_section(rows, "exams", "Tests & Quizzes",
                        _fuzzy(exams), force_open=True)
        other_hits = _fuzzy(other_tasks)
        if other_hits:
            _append_section(rows, "other", "Other Tasks", other_hits, force_open=True)
        _append_section(rows, "notes", "Notes", _fuzzy(notes), use_tree=True, force_open=True)
        _append_section(rows, "transcripts", "Transcripts", _fuzzy(transcripts),
                        use_tree=True, force_open=True)
        _append_section(rows, "ai_chats", "AI Chats", _fuzzy(ai_chats),
                        use_tree=True, force_open=True)
        return rows

    doc_items: List[Dict[str, Any]] = list(docs)
    if not course.get("has_syllabus"):
        doc_items.append({
            "kind": "action_import_syllabus",
            "label": "[Import Syllabus (S)]",
            "title": "Import Syllabus",
        })
    _append_section(rows, "docs", "Course Docs", doc_items)
    _append_section(rows, "assignments", "Assignments & Homework", sorted(hw_assigns, key=task_sort_key))
    _append_section(rows, "exams", "Tests & Quizzes", sorted(exams, key=task_sort_key))
    if other_tasks:
        _append_section(rows, "other", "Other Tasks", sorted(other_tasks, key=task_sort_key))
    _append_section(rows, "notes", "Notes", notes, use_tree=True)
    _append_section(rows, "transcripts", "Transcripts", transcripts, use_tree=True)

    if course.get("name", "").lower() == "general" and (exams or assigns or notes):
        rows.append({"kind": "action_move_item", "label": "[Move Item to Course (m)]"})

    _append_section(rows, "ai_chats", "AI Chats", ai_chats, use_tree=True)
    return rows


def build_due_soon_rows(
    courses: Sequence[Dict[str, Any]],
    search_query: str = "",
    days_ahead: int = 14,
    now_ts: Optional[float] = None,
    view_mode: str = "separated",
    expanded: Optional[Dict[str, bool]] = None,
    section_limits: Optional[Dict[str, int]] = None,
    preview_limit: int = 15,
    page_size: int = 10,
) -> List[Dict[str, Any]]:
    """Aggregate overdue & upcoming open tasks across all courses.

    Supports `view_mode="separated"` (Assignments & Projects separated from
    Quizzes & Exams, plus Overdue) and `view_mode="timeline"` (chronological
    horizon bands: Overdue, Today & Tomorrow, This Week, Next Week, Later).
    """
    now_val = now_ts if now_ts is not None else time.time()
    cutoff = now_val + days_ahead * 86400
    q = (search_query or "").strip()
    exp = expanded or {}
    limits = section_limits or {}
    cap_default = max(1, int(preview_limit))
    step = max(1, int(page_size))

    overdue: List[Dict[str, Any]] = []
    upcoming_assigns: List[Dict[str, Any]] = []
    upcoming_exams: List[Dict[str, Any]] = []
    upcoming_other: List[Dict[str, Any]] = []
    for c in courses:
        for lst_key in ("exams", "assignments"):
            for item in c.get(lst_key, []):
                if item.get("completed"):
                    continue
                ep = item.get("due_epoch")
                if not ep or ep > cutoff:
                    continue
                if q and not (fuzzy_match(q, item.get("title", "")) or fuzzy_match(q, c.get("name", ""))):
                    continue
                cloned = dict(item)
                cloned["show_course_tag"] = True
                if ep < now_val:
                    overdue.append(cloned)
                elif cloned.get("kind") == "exam":
                    upcoming_exams.append(cloned)
                elif cloned.get("category") == "other":
                    upcoming_other.append(cloned)
                else:
                    upcoming_assigns.append(cloned)

    sort_key = lambda x: (x.get("due_epoch") or 0, x.get("title", ""))
    overdue.sort(key=sort_key)
    upcoming_assigns.sort(key=sort_key)
    upcoming_exams.sort(key=sort_key)
    upcoming_other.sort(key=sort_key)

    if view_mode == "timeline":
        combined = sorted(overdue + upcoming_assigns + upcoming_exams + upcoming_other, key=sort_key)
        if not combined:
            return [
                {"kind": "header", "label": f"Timeline · Next {days_ahead} Days (0)"},
                {"kind": "empty_hint", "label": "(no upcoming deadlines — clear schedule!)"},
            ]
        lim = max(1, int(limits.get("due_timeline", cap_default))) if not q else len(combined)
        shown = combined[:lim]
        buckets: List[Tuple[str, List[Dict[str, Any]]]] = [
            ("▲ Overdue", []),
            ("● Today & Tomorrow", []),
            ("◐ This Week (3–7d)", []),
            ("◑ Next Week (8–14d)", []),
            ("○ Later This Month (15–30d)", []),
        ]
        for it in shown:
            ep = float(it.get("due_epoch") or 0)
            row = {**it, "timeline_row": True}
            if ep < now_val:
                buckets[0][1].append(row)
            elif ep <= now_val + 2 * 86400:
                buckets[1][1].append(row)
            elif ep <= now_val + 7 * 86400:
                buckets[2][1].append(row)
            elif ep <= now_val + 14 * 86400:
                buckets[3][1].append(row)
            else:
                buckets[4][1].append(row)

        rows: List[Dict[str, Any]] = []
        for label, items_in_band in buckets:
            if not items_in_band:
                continue
            if rows:
                rows.append({"kind": "spacer"})
            rows.append({"kind": "header", "label": f"{label} · {len(items_in_band)}"})
            rows.extend(items_in_band)
        hidden = len(combined) - len(shown)
        if not q and hidden > 0:
            next_n = min(step, hidden)
            rows.append({
                "kind": "load_more",
                "section": "due_timeline",
                "shown": len(shown),
                "total": len(combined),
                "next_step": step,
                "label": f"Show {next_n} more ({hidden} hidden · {len(combined)} total)",
            })
        return rows

    def _emit_due_section(
        out: List[Dict[str, Any]],
        section: str,
        label: str,
        items: List[Dict[str, Any]],
    ) -> None:
        if out:
            out.append({"kind": "spacer"})
        is_open = True if q else bool(exp.get(section, True))
        out.append({
            "kind": "section_toggle",
            "section": section,
            "label": label,
            "count": len(items),
            "open": is_open,
        })
        if not items:
            if is_open:
                out.append({"kind": "section_empty", "label": label})
            return
        if not is_open:
            return
        lim = len(items) if q else max(1, int(limits.get(section, cap_default)))
        shown = items[:lim]
        out.extend(shown)
        hidden = len(items) - len(shown)
        if not q and hidden > 0:
            next_n = min(step, hidden)
            out.append({
                "kind": "load_more",
                "section": section,
                "shown": len(shown),
                "total": len(items),
                "next_step": step,
                "label": f"Show {next_n} more ({hidden} hidden · {len(items)} total)",
            })

    rows = []
    if overdue:
        _emit_due_section(rows, "due_overdue", "Overdue", overdue)
    if upcoming_assigns or upcoming_exams or upcoming_other:
        _emit_due_section(
            rows, "due_assignments",
            f"Assignments & Homework ({days_ahead}d)", upcoming_assigns,
        )
        _emit_due_section(
            rows, "due_exams",
            f"Tests & Quizzes ({days_ahead}d)", upcoming_exams,
        )
        if upcoming_other:
            _emit_due_section(
                rows, "due_other",
                f"Other Tasks ({days_ahead}d)", upcoming_other,
            )
    if not rows:
        rows.append({"kind": "header", "label": f"Due in Next {days_ahead} Days (0)"})
        rows.append({"kind": "empty_hint", "label": "(no upcoming deadlines — clear schedule!)"})
    return rows


def top_courses(courses: Sequence[Dict[str, Any]], limit: int = 3) -> List[Dict[str, Any]]:
    scored: List[Tuple[float, int, str, Dict[str, Any], Optional[Dict[str, Any]]]] = []
    for c in courses:
        open_items = [
            it for key in ("exams", "assignments")
            for it in c.get(key, [])
            if not it.get("completed")
        ]
        dated = [it for it in open_items if it.get("due_epoch")]
        dated.sort(key=lambda it: it.get("due_epoch") or 0)
        next_item = dated[0] if dated else None
        next_due = float(next_item.get("due_epoch") or 0) if next_item else 9999999999.0
        scored.append((next_due, -len(open_items), c.get("name", "").lower(), c, next_item))
    scored.sort(key=lambda row: (row[0], row[1], row[2]))
    return [
        {"course": co, "next_item": nxt, "open": len([
            it for key in ("exams", "assignments") for it in co.get(key, [])
            if not it.get("completed")
        ])}
        for _due, _neg, _name, co, nxt in scored[:limit]
    ]


def home_rows(courses: Sequence[Dict[str, Any]], now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
    now = time.time() if now_ts is None else now_ts
    rows: List[Dict[str, Any]] = [
        {"kind": "action", "id": "hub", "key": "Enter", "label": "Open Study Desk"},
        {"kind": "action", "id": "settings", "key": "s", "label": "Settings"},
        {"kind": "action", "id": "theme", "key": "t", "label": "Theme"},
        {"kind": "action", "id": "vault_ai", "key": "a", "label": "Vault AI"},
        {"kind": "action", "id": "upload", "key": "u", "label": "Upload"},
        {"kind": "header", "label": "Top 3 Active / Upcoming Courses"},
    ]
    for entry in top_courses(courses, 3):
        co = entry["course"]
        nxt = entry["next_item"]
        label = f"{co.get('name', '')} · {entry['open']} open"
        if nxt:
            badge, _sev = format_due_badge(nxt.get("due_epoch"), nxt.get("has_time", 0), False, now)
            label += f" · next: {nxt.get('title', '')[:28]} {badge}".rstrip()
        else:
            label += " · all clear"
        rows.append({"kind": "course", "course": co, "label": label})
    return rows
