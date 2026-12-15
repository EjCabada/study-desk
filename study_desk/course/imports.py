"""Import a local file into a course."""

from __future__ import annotations

import datetime
import os
import shutil
from typing import List, Tuple

from study_desk.integrations.tools import (
    find_exec as _find_exec,
)
from study_desk.vault.layout import EXAM_RE as EXAM_RE

from . import ui
from .commands import (
    CANVAS_SYNC_CANDIDATES,
    LECTUREDL_CANDIDATES,
    canvas_argv,
    lecture_argv,
)


class CourseImports:
    def _latest_transcript(self, course_name: str) -> str:
        cdir = os.path.join(self.store.vault_dir, course_name)
        txt: List[Tuple[float, str]] = []
        srt: List[Tuple[float, str]] = []
        for sub in ("Transcripts", "Notes", "Files"):
            root = os.path.join(cdir, sub)
            if not os.path.isdir(root):
                continue
            for dp, dirnames, fns in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in fns:
                    low = fn.lower()
                    if not low.endswith((".txt", ".srt")):
                        continue
                    fp = os.path.join(dp, fn)
                    try:
                        (txt if low.endswith(".txt") else srt).append((os.path.getmtime(fp), fp))
                    except OSError:
                        pass
        txt.sort(reverse=True)
        srt.sort(reverse=True)
        if txt:
            return txt[0][1]
        return srt[0][1] if srt else ""

    def _run_upload_import(self) -> None:
        """Interactive file upload/import TUI shared by Home and the Hub."""
        start = os.path.expanduser("~/Downloads")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        path = ui.path_picker_loop(
            self.stdscr, start, self.draw, mode="file",
            title="Upload / Import — Select a File",
        )
        if not path:
            return
        courses = [c["name"] for c in self.store.courses]
        if not courses:
            self.status_msg = "Create a course first (N), then import the file."
            return
        active = self._active_course()
        ordered = ([active["name"]] if active else []) + [c for c in courses if not active or c != active["name"]]
        picked_course = self._pick_from_list(
            "Import To Course", [(f"{c}", c) for c in ordered],
        )
        if not picked_course:
            return
        doc_type = self._pick_from_list(
            "Document Type",
            [
                ("Lecture Video / Audio  →  lecturedl (transcript + Files/ + AI summary)", "lecture"),
                ("Syllabus (PDF / MD / TXT)  →  canvas-sync --import-syllabus", "syllabus"),
                ("Reference File  →  Files/", "reference"),
                ("Note (Markdown / Text)  →  Notes/", "note"),
            ],
        )
        if not doc_type:
            return
        want_summary = ui.confirm_loop(
            self.stdscr, "AI Summary",
            "Generate the AI summary in the background after importing?",
            draw_bg=self.draw, danger=False, footer="y:Yes   n:No",
        )
        cdir = os.path.join(self.store.vault_dir, picked_course)
        target = ""
        if doc_type == "lecture":
            ldl = _find_exec(LECTUREDL_CANDIDATES)
            if not ldl:
                self.status_msg = "lecturedl not found."
                return
            transcript_dir = os.path.join(cdir, "Transcripts")
            os.makedirs(transcript_dir, exist_ok=True)
            if not self._run_cmd_inline(
                lecture_argv(ldl, picked_course, transcript_dir, path),
                work_dir=cdir, label=f"Importing lecture -> {picked_course}",
            ):
                return
            latest = self._latest_transcript(picked_course)
            if latest:
                target = latest
            if want_summary and latest:
                self._start_background_summary(latest, picked_course)
        elif doc_type == "syllabus":
            cs = _find_exec(CANVAS_SYNC_CANDIDATES)
            if not cs:
                self.status_msg = "canvas-sync not found."
                return
            if not self._run_cmd_inline(
                canvas_argv(cs, self.store.vault_dir, self.store.db_path, "--import-syllabus", picked_course, path),
                work_dir=cdir, label=f"Importing syllabus -> {picked_course}",
            ):
                return
            target = os.path.join(cdir, "Syllabus.md")
            if want_summary and os.path.isfile(target):
                self._start_background_summary(target, picked_course)
        elif doc_type == "reference":
            dst_dir = os.path.join(cdir, "Files")
            os.makedirs(dst_dir, exist_ok=True)
            target = os.path.join(dst_dir, os.path.basename(path))
            try:
                shutil.copy2(path, target)
                self.status_msg = f"Copied reference -> Files/{os.path.basename(target)}"
            except OSError as exc:
                self.status_msg = f"Copy failed: {exc}"
                return
            self.store.reload()
            if want_summary and target.lower().endswith((".md", ".txt")):
                self._start_background_summary(target, picked_course)
        elif doc_type == "note":
            notes_dir = os.path.join(cdir, "Notes")
            os.makedirs(notes_dir, exist_ok=True)
            stem = ui.clean_note_stem(os.path.splitext(os.path.basename(path))[0])
            target = os.path.join(notes_dir, f"{stem}.md")
            counter = 2
            while os.path.exists(target):
                target = os.path.join(notes_dir, f"{stem} ({counter}).md")
                counter += 1
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read()
            except OSError as exc:
                self.status_msg = f"Read failed: {exc}"
                return
            title = os.path.splitext(os.path.basename(path))[0]
            if raw.startswith("---\n") and "\n---\n" in raw:
                meta, note_body = ui.parse_frontmatter_and_body(raw)
                meta["course"] = picked_course
                meta.setdefault("title", title)
                meta["type"] = "course-note"
                head = ["---"] + [f"{k}: {ui.yaml_str(v)}" for k, v in meta.items()] + ["---", ""]
                body = "\n".join(head) + "\n" + note_body
            elif path.lower().endswith(".md"):
                body = (
                    "---\n"
                    f"course: {ui.yaml_str(picked_course)}\n"
                    f"date: {datetime.date.today().isoformat()}\n"
                    f"title: {ui.yaml_str(title)}\n"
                    "type: course-note\n"
                    "---\n\n"
                    f"{raw}"
                )
            else:
                body = (
                    "---\n"
                    f"course: {ui.yaml_str(picked_course)}\n"
                    f"date: {datetime.date.today().isoformat()}\n"
                    f"title: {ui.yaml_str(title)}\n"
                    "type: course-note\n"
                    "---\n\n"
                    f"# {title}\n\n{raw}\n"
                )
            try:
                with open(target, "w", encoding="utf-8") as f:
                    f.write(body)
                self.status_msg = f"Imported note -> Notes/{os.path.basename(target)}"
            except OSError as exc:
                self.status_msg = f"Write failed: {exc}"
                return
            self.store.reload()
            if want_summary:
                self._start_background_summary(target, picked_course)
        if target:
            self.show_home = False
            self._jump_to_file_target(target)
