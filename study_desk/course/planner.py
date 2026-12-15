"""Build deterministic study plans and request optional model assistance."""

from __future__ import annotations

import datetime
import re
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from study_desk.integrations.tools import gui_env

from .rows import format_due_badge
from .store import CourseStore


def collect_due_tasks(courses: Sequence[Dict[str, Any]], days_ahead: int, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
    now_val = time.time() if now_ts is None else now_ts
    cutoff = now_val + days_ahead * 86400
    out: List[Dict[str, Any]] = []
    for c in courses:
        for k in ("exams", "assignments"):
            for item in c.get(k, []):
                ep = item.get("due_epoch")
                if not item.get("completed") and ep and ep <= cutoff:
                    out.append(dict(item))
    out.sort(key=lambda it: (it.get("due_epoch") or 0, it.get("title", "")))
    return out


def build_heuristic_plan(tasks: Sequence[Dict[str, Any]], days_ahead: int, now_ts: Optional[float] = None) -> str:
    if not tasks:
        return (
            f"## No Deadlines in Next {days_ahead} Days\n\n"
            "- You are all caught up for this window.\n"
            "- Try `W` to widen the window to 14d or 30d, or review notes in a course."
        )
    now_val = time.time() if now_ts is None else now_ts

    def _urgency(it: Dict[str, Any]) -> Tuple[int, float]:
        ep = float(it.get("due_epoch") or 0)
        if ep < now_val:
            return (0, ep)
        if it.get("kind") == "exam" and ep <= now_val + 5 * 86400:
            return (1, ep)
        return (2, ep)

    ranked = sorted(tasks, key=_urgency)
    lines: List[str] = ["## Tackle Next"]
    for it in ranked[:3]:
        badge, _sev = format_due_badge(it.get("due_epoch"), it.get("has_time", 0), False, now_val)
        kind_lbl = "Quiz/Exam" if it.get("kind") == "exam" else "Assignment"
        lines.append(f"- **{it.get('course', '')}**: {it.get('title', '')} ({kind_lbl} · {badge})")

    # Flag clustered deadlines (>=2 on the same calendar day) and upcoming quizzes/exams.
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    upcoming_exams: List[Dict[str, Any]] = []
    for it in tasks:
        ep = float(it.get("due_epoch") or 0)
        day_key = datetime.date.fromtimestamp(ep).strftime("%a %b %d")
        by_day.setdefault(day_key, []).append(it)
        if it.get("kind") == "exam" and now_val <= ep <= now_val + 7 * 86400:
            upcoming_exams.append(it)

    warnings: List[str] = []
    for day_key, items_on_day in by_day.items():
        if len(items_on_day) >= 2:
            courses_str = ", ".join(sorted({str(x.get("course") or "") for x in items_on_day}))
            warnings.append(f"- **Cluster on {day_key}**: {len(items_on_day)} items due ({courses_str})")
    for ex in upcoming_exams[:3]:
        badge, _sev = format_due_badge(ex.get("due_epoch"), ex.get("has_time", 0), False, now_val)
        warnings.append(f"- **Upcoming exam/quiz**: {ex.get('course', '')} — {ex.get('title', '')} ({badge})")
    if warnings:
        lines.extend(["", "## Watch Out For", *warnings])

    lines.extend(["", f"## Suggested Study Order ({min(8, len(tasks))} of {len(tasks)})"])
    for idx, it in enumerate(tasks[:8], 1):
        badge, _sev = format_due_badge(it.get("due_epoch"), it.get("has_time", 0), False, now_val)
        tag = "◆" if it.get("kind") == "exam" else "•"
        lines.append(f"{idx}. {tag} [{it.get('course', '')}] {it.get('title', '')} ({badge})")
    return "\n".join(lines)


class StudyPlanner:
    """Keep worker results scoped to the latest request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key = None
        self._request = 0
        self._cache = {}
        self._state = "idle"
        self._text = ""

    def snapshot(self) -> Tuple[str, str]:
        with self._lock:
            return self._state, self._text

    def ensure(
        self, store: CourseStore, days_ahead: int, executable: Optional[str], *, force: bool = False,
    ) -> bool:
        now = time.time()
        tasks = collect_due_tasks(store.courses, days_ahead, now)
        task_key = tuple(
            (task.get("course"), task.get("title"), task.get("due_epoch"), task.get("kind"), task.get("has_time"))
            for task in tasks
        )
        key = (store.vault_dir, store.db_path, days_ahead, executable, task_key)
        with self._lock:
            if not force and key == self._key:
                return False
            self._key = key
            self._request += 1
            request = self._request
            if not force and key in self._cache:
                self._text = self._cache[key]
                self._state = "ai"
                return True
            self._text = build_heuristic_plan(tasks, days_ahead, now)
            self._state = "loading" if tasks and executable else "heuristic"

        if tasks and executable:
            cmd = [
                executable, "--once", "--no-embeddings",
                "--vault-dir", store.vault_dir, "--db-path", store.db_path,
                study_plan_prompt(tasks, days_ahead, now),
            ]
            threading.Thread(target=self._generate, args=(cmd, key, request), daemon=True).start()
        return True

    def _generate(self, cmd, key, request) -> None:
        try:
            result = subprocess.run(
                cmd, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=45, env=gui_env(),
            )
            plan = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout or "").strip() if result.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            plan = ""
        with self._lock:
            if request != self._request:
                return
            if plan:
                self._cache[key] = self._text = plan
            self._state = "ai" if plan else "heuristic"


def study_plan_prompt(tasks: Sequence[Dict[str, Any]], days_ahead: int, now_ts: float) -> str:
    summary_lines = []
    for item in tasks[:25]:
        badge, _ = format_due_badge(item.get("due_epoch"), item.get("has_time", 0), False, now_ts)
        kind = "Quiz/Exam" if item.get("kind") == "exam" else "Assignment"
        summary_lines.append(f"- [{item.get('course', '')}] {item.get('title', '')} ({kind}, {badge})")
    return (
        f"Create a concise, actionable study plan in Markdown for the next {days_ahead} days "
        f"based on these open tasks:\n" + "\n".join(summary_lines) + "\n\n"
        "Use short sections: '## Tackle Next', '## Watch Out For', and '## Suggested Study Order'. "
        "Highlight clustered deadlines and quizzes/exams to prep early. Be concise."
    )
