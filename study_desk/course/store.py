"""Load Course data from the vault and the shared todos database."""

from __future__ import annotations

import datetime
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from study_desk.config.paths import DEFAULT_DB_PATH, DEFAULT_VAULT_DIR
from study_desk.integrations import desktop
from study_desk.integrations.desktop import SKETCHYBAR_CANDIDATES
from study_desk.integrations.tools import find_exec
from study_desk.storage import todos
from study_desk.vault import layout, summaries
from study_desk.vault.layout import EXAM_RE

from . import notes
from .notes import _extract_clean_note_title, parse_frontmatter_and_body

ASSIGNMENT_RE = re.compile(
    r"\b(assignment|homework|hw|project|lab|paper|essay|report|worksheet|problem\s*set|pset|discussion|reading|submission|draft|milestone)\b",
    re.IGNORECASE,
)


def parse_due_str(due_str: str) -> Tuple[Optional[int], int]:
    """Parse ISO `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM` into (epoch, has_time)."""
    s = (due_str or "").strip()
    if not s or s.upper() == "TBD":
        return None, 0
    local_tz = datetime.datetime.now().astimezone().tzinfo
    try:
        if len(s) == 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            d = datetime.date.fromisoformat(s)
            dt = datetime.datetime.combine(d, datetime.time(23, 59, 0)).replace(tzinfo=local_tz)
            return int(dt.timestamp()), 0
        s_norm = s.replace(" ", "T")[:16]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", s_norm):
            dt = datetime.datetime.strptime(s_norm, "%Y-%m-%dT%H:%M").replace(tzinfo=local_tz)
            return int(dt.timestamp()), 1
    except ValueError:
        pass
    return None, 0


class CourseStore:
    def __init__(self, vault_dir: str = DEFAULT_VAULT_DIR, db_path: str = DEFAULT_DB_PATH) -> None:
        self.vault_dir = os.path.expanduser(vault_dir)
        self.db_path = os.path.expanduser(db_path)
        self.courses: List[Dict[str, Any]] = []
        self.last_db_version: int = -1
        self.last_db_signature = ()
        self.last_vault_sig: Tuple[int, float] = (0, 0.0)
        self.sketchybar_enabled: bool = True

    # ---------------------------------------------------------- summary paths
    def summary_path_for(self, course_name: str, file_path: str) -> str:
        return summaries.summary_path_for(file_path, course_dir=os.path.join(self.vault_dir, course_name))

    def legacy_summary_paths(self, course_name: str, file_path: str) -> List[str]:
        return summaries.legacy_summary_paths(file_path, course_dir=os.path.join(self.vault_dir, course_name))

    def find_summary_path(self, course_name: str, file_path: str) -> str:
        return summaries.find_summary_path(file_path, course_dir=os.path.join(self.vault_dir, course_name))

    def read_summary(self, course_name: str, file_path: str) -> str:
        path = self.find_summary_path(course_name, file_path)
        return summaries.read_summary_body(path) if path else ""

    def _db_version(self) -> int:
        return todos.todo_data_version(self.db_path)

    def _db_signature(self) -> Tuple[Optional[Tuple[int, int, int, int, int]], ...]:
        # data_version is connection-local. Track the database and WAL so a
        # commit is observable even when both fresh readers report the same value.
        signature = []
        for path in (self.db_path, self.db_path + "-wal"):
            try:
                st = os.stat(path)
                signature.append((st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
            except FileNotFoundError:
                signature.append(None)
        return tuple(signature)

    def _vault_signature(self) -> Tuple[int, float]:
        if not os.path.isdir(self.vault_dir):
            return (0, 0.0)
        count = 0
        max_mt = 0.0
        try:
            for root, _dirs, files in os.walk(self.vault_dir):
                for fn in files:
                    if fn.endswith((".md", ".txt", ".srt")):
                        count += 1
                        try:
                            mt = os.path.getmtime(os.path.join(root, fn))
                            if mt > max_mt:
                                max_mt = mt
                        except OSError:
                            pass
        except OSError:
            pass
        return (count, max_mt)

    def has_external_changes(self) -> bool:
        dv = self._db_version()
        vs = self._vault_signature()
        return (
            dv != self.last_db_version
            or self._db_signature() != self.last_db_signature
            or vs != self.last_vault_sig
        )

    def reload(self) -> None:
        os.makedirs(self.vault_dir, exist_ok=True)
        # Sample before loading so a commit during the read triggers another refresh.
        self.last_db_signature = self._db_signature()
        uid_map, title_map, self.last_db_version = todos.load_task_maps(self.db_path)

        courses: List[Dict[str, Any]] = []
        entries = layout.list_courses(self.vault_dir)

        for course_name in entries:
            cdir = os.path.join(self.vault_dir, course_name)
            notes_dir = os.path.join(cdir, "Notes")

            exams: List[Dict[str, Any]] = []
            assignments: List[Dict[str, Any]] = []
            docs: List[Dict[str, Any]] = []
            notes: List[Dict[str, Any]] = []

            for fpath in layout.browser_assignments(cdir):
                item = self._load_assignment_item(course_name, fpath, uid_map, title_map)
                if item["kind"] == "exam":
                    exams.append(item)
                else:
                    assignments.append(item)

            sort_key = lambda x: (
                1 if x["completed"] else 0,
                x["due_epoch"] if x["due_epoch"] is not None else 9999999999,
                x["title"].lower(),
            )
            exams.sort(key=sort_key)
            assignments.sort(key=sort_key)

            for fn in layout.browser_documents(cdir):
                doc_sum = self.find_summary_path(course_name, os.path.join(cdir, fn))
                has_doc_sum = bool(doc_sum)
                docs.append({
                    "kind": "doc",
                    "course": course_name,
                    "title": fn[:-3],
                    "filename": fn,
                    "display_name": f"{fn[:-3]} [sum]" if has_doc_sum else fn[:-3],
                    "has_summary": has_doc_sum,
                    "summary_path": doc_sum if has_doc_sum else "",
                    "path": os.path.join(cdir, fn),
                    "completed": False,
                    "due_epoch": None,
                    "has_time": 0,
                    "task_id": None,
                })

            # Notes/ (.md only), Transcripts/ (.md/.txt/.srt), Files/ (.txt/.srt),
            # and AI/ (.md). Generated `-summary.md` files and the hidden `.ai/`
            # folder are never listed, so summaries cannot clutter Notes.
            note_entries: List[Tuple[float, str, str, str, str, bool, bool, str, str, str]] = []
            transcript_entries: List[Tuple[float, str, str, str, str, bool, bool, str, str, str]] = []
            ai_entries: List[Tuple[float, str, str, str, str, str, str]] = []
            tr_dir = os.path.join(cdir, "Transcripts")
            ai_dir = os.path.join(cdir, "AI")

            for fpath in layout.browser_notes(cdir):
                fn = os.path.basename(fpath)
                low = fn.lower()
                try:
                    mt = os.path.getmtime(fpath)
                except OSError:
                    mt = 0.0
                rel_sub = os.path.relpath(fpath, notes_dir).replace(os.sep, "/")
                sub_dir = os.path.dirname(rel_sub)
                is_tr = low.endswith(".txt")
                stem = os.path.splitext(fn)[0]
                sum_path = self.find_summary_path(course_name, fpath)
                has_sum = bool(sum_path)
                clean_t = _extract_clean_note_title(fpath, stem)
                if is_tr:
                    disp = f"{clean_t} [txt·sum]" if has_sum else f"{clean_t} [txt]"
                    transcript_entries.append((
                        mt, clean_t, fpath, f"Notes/{rel_sub}", disp, True,
                        has_sum, sum_path if has_sum else "", sub_dir, rel_sub,
                    ))
                else:
                    disp = f"{clean_t} [sum]" if has_sum else clean_t
                    note_entries.append((
                        mt, clean_t, fpath, f"Notes/{rel_sub}", disp, False,
                        has_sum, sum_path if has_sum else "", sub_dir, rel_sub,
                    ))

            for fpath in layout.browser_transcripts(cdir):
                fn = os.path.basename(fpath)
                low = fn.lower()
                try:
                    mt = os.path.getmtime(fpath)
                except OSError:
                    mt = 0.0
                rel_sub = os.path.relpath(fpath, tr_dir).replace(os.sep, "/")
                sub_dir = os.path.dirname(rel_sub)
                stem = os.path.splitext(fn)[0]
                tag = "srt" if low.endswith(".srt") else ("txt" if low.endswith(".txt") else "tr")
                sum_path = self.find_summary_path(course_name, fpath)
                has_sum = bool(sum_path)
                clean_t = _extract_clean_note_title(fpath, stem)
                disp = f"{clean_t} [{tag}·sum]" if has_sum else f"{clean_t} [{tag}]"
                transcript_entries.append((
                    mt, clean_t, fpath, f"Transcripts/{rel_sub}", disp, True,
                    has_sum, sum_path if has_sum else "", sub_dir, rel_sub,
                ))

            for fpath in layout.browser_media_transcripts(cdir):
                fn = os.path.basename(fpath)
                low = fn.lower()
                try:
                    mt = os.path.getmtime(fpath)
                except OSError:
                    mt = 0.0
                stem = os.path.splitext(fn)[0]
                sum_path = self.find_summary_path(course_name, fpath)
                has_sum = bool(sum_path)
                tag = "srt" if low.endswith(".srt") else "txt"
                disp = f"{stem} [{tag}·sum]" if has_sum else f"{stem} [{tag}]"
                transcript_entries.append((
                    mt, stem, fpath, f"Files/{fn}", disp, True, has_sum,
                    sum_path if has_sum else "", "", fn,
                ))

            for fpath in layout.browser_exports(cdir):
                fn = os.path.basename(fpath)
                try:
                    mt = os.path.getmtime(fpath)
                except OSError:
                    mt = 0.0
                rel_sub = os.path.relpath(fpath, ai_dir).replace(os.sep, "/")
                sub_dir = os.path.dirname(rel_sub)
                stem = os.path.splitext(fn)[0]
                clean_t = _extract_clean_note_title(fpath, stem)
                ai_entries.append((mt, clean_t, fpath, f"AI/{rel_sub}", clean_t, sub_dir, rel_sub))

            note_entries.sort(key=lambda t: (-t[0], t[3].lower()))
            for mt, clean_t, fpath, rel_fn, disp, is_tr, has_sum, sum_path, sub_dir, _rs in note_entries:
                notes.append({
                    "kind": "course_note",
                    "course": course_name,
                    "title": clean_t,
                    "filename": rel_fn,
                    "subfolder": sub_dir,
                    "display_name": disp,
                    "is_transcript": is_tr,
                    "has_summary": has_sum,
                    "summary_path": sum_path,
                    "mtime": mt,
                    "path": fpath,
                    "completed": False,
                    "due_epoch": None,
                    "has_time": 0,
                    "task_id": None,
                })

            transcripts: List[Dict[str, Any]] = []
            transcript_entries.sort(key=lambda t: (-t[0], t[3].lower()))
            for mt, clean_t, fpath, rel_fn, disp, is_tr, has_sum, sum_path, sub_dir, _rs in transcript_entries:
                transcripts.append({
                    "kind": "course_note",
                    "course": course_name,
                    "title": clean_t,
                    "filename": rel_fn,
                    "subfolder": sub_dir,
                    "display_name": disp,
                    "is_transcript": is_tr,
                    "has_summary": has_sum,
                    "summary_path": sum_path,
                    "mtime": mt,
                    "path": fpath,
                    "completed": False,
                    "due_epoch": None,
                    "has_time": 0,
                    "task_id": None,
                })

            ai_chats: List[Dict[str, Any]] = []
            ai_entries.sort(key=lambda t: (-t[0], t[3].lower()))
            for mt, clean_t, fpath, rel_fn, disp, sub_dir, _rs in ai_entries:
                ai_chats.append({
                    "kind": "ai_chat",
                    "course": course_name,
                    "title": clean_t,
                    "filename": rel_fn,
                    "subfolder": sub_dir,
                    "display_name": disp,
                    "is_transcript": False,
                    "has_summary": False,
                    "summary_path": "",
                    "mtime": mt,
                    "path": fpath,
                    "completed": False,
                    "due_epoch": None,
                    "has_time": 0,
                    "task_id": None,
                })

            open_count = sum(1 for a in exams + assignments if not a["completed"])
            courses.append({
                "name": course_name,
                "path": cdir,
                "exams": exams,
                "assignments": assignments,
                "docs": docs,
                "notes": notes,
                "transcripts": transcripts,
                "ai_chats": ai_chats,
                "has_syllabus": os.path.isfile(os.path.join(cdir, "Syllabus.md")),
                "open_count": open_count,
            })

        self.courses = courses
        self.last_vault_sig = self._vault_signature()

    def _load_assignment_item(
        self,
        course_name: str,
        fpath: str,
        uid_map: Dict[str, Dict[str, Any]],
        title_map: Dict[Tuple[str, str], Dict[str, Any]],
    ) -> Dict[str, Any]:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                raw = f.read()
        except OSError:
            raw = ""
        meta, body = parse_frontmatter_and_body(raw)
        title = ""
        for ln in body.splitlines():
            s = ln.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
        if not title:
            title = os.path.splitext(os.path.basename(fpath))[0].replace("-", " ").title()

        kind_meta = meta.get("kind", "").lower()
        kind = "exam" if (kind_meta == "exam" or EXAM_RE.search(title)) else "assignment"
        if kind == "exam":
            category = "exam"
        elif kind_meta in ("assignment", "homework", "project") or ASSIGNMENT_RE.search(title):
            category = "assignment"
        else:
            category = "other"

        uid = meta.get("uid", "")
        due_str = meta.get("due", "")
        due_epoch, has_time = parse_due_str(due_str)

        trow = uid_map.get(uid) if uid else None
        if trow is None:
            trow = (
                title_map.get((course_name.lower(), f"{course_name}: {title}".lower()))
                or title_map.get((course_name.lower(), title.lower()))
            )

        task_id = int(trow["id"]) if trow else None
        completed = bool(trow["completed"]) if trow else False
        if trow and trow.get("due_epoch") is not None:
            due_epoch = int(trow["due_epoch"])
            has_time = int(trow.get("has_time") or 0)

        return {
            "kind": kind,
            "category": category,
            "course": course_name,
            "title": title,
            "path": fpath,
            "uid": uid,
            "due": due_str,
            "due_epoch": due_epoch,
            "has_time": has_time,
            "url": meta.get("url", ""),
            "task_id": task_id,
            "completed": completed,
        }

    def ensure_task_row(self, item: Dict[str, Any]) -> Optional[int]:
        """Ensure an assignment/exam has a row in todos.db (useful for >14d-old tasks)."""
        if item.get("task_id") is not None:
            return int(item["task_id"])
        return todos.ensure_task(self.db_path, item)

    def reopen_task(self, task_id: int) -> None:
        todos.reopen_task(self.db_path, task_id)

    rename_note = staticmethod(notes.rename_note)
    link_note_and_assignment = staticmethod(notes.link_note_and_assignment)
    _append_wikilink_under_section = staticmethod(notes.append_wikilink_under_section)

    def create_course(self, course_name: str) -> str:
        return notes.create_course(self.vault_dir, course_name)

    def create_dated_note(self, course_name: str, note_title: str) -> Optional[str]:
        return notes.create_dated_note(self.vault_dir, course_name, note_title)

    def migrate_note_titles(self, apply: bool = False) -> List[Tuple[str, str, str]]:
        return notes.migrate_note_titles(self.vault_dir, apply)

    def move_item_to_course(self, item: Dict[str, Any], target_course_input: str) -> Optional[str]:
        path, moved_task = notes.move_item_to_course(self.vault_dir, self.db_path, item, target_course_input)
        if moved_task and self.sketchybar_enabled:
            desktop.trigger_todo_updated(find_exec(SKETCHYBAR_CANDIDATES))
        return path
