"""Launch Course sibling tools and desktop integrations."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

from study_desk.ask.runtime import backend_status
from study_desk.integrations import desktop, documents
from study_desk.integrations.desktop import SKETCHYBAR_CANDIDATES
from study_desk.integrations.tools import find_exec as _find_exec
from study_desk.integrations.tools import gui_env as _gui_env
from study_desk.integrations.tools import (
    local_tool,
    packaged_bin_dir,
    sibling_candidates,
)
from study_desk.ui.terminal import suspend_curses
from study_desk.vault import summaries
from study_desk.vault.layout import default_term_label

from . import ui

BIN_DIR = packaged_bin_dir()

TODO_CANDIDATES = (local_tool("todo"), os.path.join(BIN_DIR, "todo"))
CANVAS_SYNC_CANDIDATES = sibling_candidates(BIN_DIR, "canvas-sync")
LECTUREDL_CANDIDATES = sibling_candidates(BIN_DIR, "lecturedl")
VAULT_ASK_CANDIDATES = sibling_candidates(BIN_DIR, "vault-ask")
VAULT_AI_CANDIDATES = sibling_candidates(BIN_DIR, "vault-ai")
TOGGLE_STUDY_CANDIDATES = (
    os.path.expanduser("~/.config/sketchybar/plugins/toggle_study_mode.sh"),
    os.path.expanduser("~/dotfiles/sketchybar/.config/sketchybar/plugins/toggle_study_mode.sh"),
)


def canvas_argv(binary: str, vault_dir: str, db_path: str, *flags: str) -> List[str]:
    return [binary, *flags, "--vault-dir", vault_dir, "--db-path", db_path]


def lecture_argv(
    binary: str, course: str, transcript_dir: str, source: str = "",
) -> List[str]:
    command = [binary, "transcribe", source] if source else [binary]
    return [*command, "--course", course, "--transcript-dir", transcript_dir]


def vault_tool_argv(
    binary: str, vault_dir: str, db_path: str, *, course: str = "", focus: str = "",
    options: Tuple[str, ...] = (),
) -> List[str]:
    command = [binary, "--vault-dir", vault_dir, "--db-path", db_path]
    if course:
        command.extend(["--course", course])
    if focus:
        command.extend(["--file", focus])
    return [*command, *options]


class CourseCommands:
    _summary_is_fresh = staticmethod(summaries.summary_header_is_fresh)
    def _maybe_prewarm(self) -> None:
        # Loading a 4B model on every TUI launch stalls the first window open;
        # pre-warming is now opt-in (VAULT_ASK_PREWARM=1).
        if os.environ.get("VAULT_ASK_NO_WARM") == "1":
            return
        if os.environ.get("VAULT_ASK_PREWARM") != "1":
            return
        if not sys.stdout.isatty():
            return
        va_bin = _find_exec(VAULT_ASK_CANDIDATES)
        if not va_bin:
            return
        try:
            subprocess.Popen(
                [va_bin, "--warm", "--idle-timeout", "180"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=_gui_env(),
                start_new_session=True,
            )
        except Exception:
            pass

    def _get_backend_label(self) -> str:
        now = time.monotonic()
        # A 150 ms HTTP probe from draw() used to fire every 4 s; cache for a minute.
        if self._backend_cache[1] and (now - self._backend_cache[0]) < 60.0:
            return self._backend_cache[1]
        if ui.no_probe_enabled() or ui.headless_enabled():
            return self._backend_cache[1]
        try:
            lbl = str(backend_status(cfg=self.config_env).get("label") or "")
        except Exception:
            lbl = ""
        self._backend_cache = (now, lbl)
        return lbl

    def _start_background_summary(self, filepath: str, course_name: str) -> bool:
        va_bin = _find_exec(VAULT_ASK_CANDIDATES)
        if not va_bin:
            self.status_msg = "vault-ask not found; cannot queue the summary."
            return False
        try:
            subprocess.Popen(
                [va_bin, "--course", course_name, "--summarize-file", filepath],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, env=_gui_env(), start_new_session=True,
            )
            self.status_msg = "AI summary queued in the background."
            return True
        except Exception as exc:
            self.status_msg = f"Summary queue failed: {exc}"
            return False

    def _run_canvas_sync(self) -> None:
        sync_bin = _find_exec(CANVAS_SYNC_CANDIDATES)
        if not sync_bin:
            self.status_msg = "canvas-sync binary not found in ~/.local/bin"
            return
        self.status_msg = "Syncing Canvas feed..."
        self.draw()
        sync_cmd = canvas_argv(sync_bin, self.store.vault_dir, self.store.db_path, "--quiet")
        if not getattr(self, "reminders_enabled", True):
            sync_cmd.append("--no-reminders")
        try:
            res = subprocess.run(
                sync_cmd,
                capture_output=True,
                text=True,
                env=_gui_env(),
                timeout=45,
            )
            out = (res.stdout or res.stderr or "").strip().splitlines()
            self.status_msg = out[-1] if out else ("Canvas synced" if res.returncode == 0 else f"canvas-sync exited {res.returncode}")
        except Exception as exc:
            self.status_msg = f"canvas-sync failed: {exc}"
        self.store.reload()

    def _import_syllabus_prompt(self) -> None:
        c = self._active_course()
        if not c:
            self.status_msg = "Create or select a course first."
            return
        sync_bin = _find_exec(CANVAS_SYNC_CANDIDATES)
        if not sync_bin:
            self.status_msg = "canvas-sync binary not found in ~/.local/bin"
            return
        fpath = self.prompt_input(f"Import Syllabus into {c['name']} (file path or drag-drop): ")
        if not fpath:
            self.status_msg = "Cancelled."
            return
        self.status_msg = f"Importing syllabus for {c['name']}..."
        self.draw()
        try:
            res = subprocess.run(
                canvas_argv(sync_bin, self.store.vault_dir, self.store.db_path, "--import-syllabus", c["name"], fpath),
                capture_output=True,
                text=True,
                env=_gui_env(),
                timeout=30,
            )
            out = (res.stdout or res.stderr or "").strip().splitlines()
            self.status_msg = out[-1] if out else ("Syllabus imported" if res.returncode == 0 else f"Import failed ({res.returncode})")
        except Exception as exc:
            self.status_msg = f"Import failed: {exc}"
        self.store.reload()

    def _archive_course_prompt(self) -> None:
        c = self._active_course()
        if not c:
            self.status_msg = "No course selected to archive."
            return
        sync_bin = _find_exec(CANVAS_SYNC_CANDIDATES)
        if not sync_bin:
            self.status_msg = "canvas-sync binary not found in ~/.local/bin"
            return
        def_term = default_term_label()
        reply = self.prompt_input(
            f"Archive {c['name']} -> Archive/<term>? Enter term [{def_term}] or 'n': "
        )
        if reply is None or reply.lower() in ("n", "no"):
            self.status_msg = "Archive cancelled."
            return
        term = def_term if reply in ("", "y", "yes") else reply
        self.status_msg = f"Archiving {c['name']}..."
        self.draw()
        try:
            res = subprocess.run(
                canvas_argv(sync_bin, self.store.vault_dir, self.store.db_path, "--archive", c["name"], "--term", term),
                capture_output=True,
                text=True,
                env=_gui_env(),
                timeout=30,
            )
            out = (res.stdout or res.stderr or "").strip().splitlines()
            self.status_msg = out[-1] if out else ("Archived" if res.returncode == 0 else f"Archive failed ({res.returncode})")
        except Exception as exc:
            self.status_msg = f"Archive failed: {exc}"
        self.store.reload()
        self.course_idx = max(0, min(self.course_idx, max(0, len(self.store.courses) - 1)))
        self._reset_course_state()

    def _launch_cmd_in_tiled_ghostty(
        self,
        cmd_args: List[str],
        work_dir: str,
        title_label: str,
        wait_close: bool = True,
    ) -> None:
        if ui.headless_enabled():
            self.status_msg = f"[headless] Tiled command: {title_label}"
            return
        if not getattr(self, "windowing_enabled", True):
            # No Ghostty/AeroSpace hook: run the tool in this terminal instead.
            self._run_cmd_inline(cmd_args, work_dir, title_label, pause=wait_close)
            return
        action, msg = ui.open_command(cmd_args, work_dir, title=title_label, pause=wait_close)
        self.status_msg = msg if action != "error" else f"Launch failed: {msg}"

    def _run_cmd_inline(self, cmd_args: List[str], work_dir: str, label: str, pause: bool = True) -> bool:
        success = False
        with suspend_curses(self.stdscr):
            prompt = f"\n{label} finished. Press Enter to return to Study Desk..." if pause else ""
            try:
                exit_code = documents.run_inline_command(cmd_args, cwd=work_dir, pause=prompt)
                success = exit_code == 0
                self.status_msg = f"Finished {label}" if success else f"{label} exited {exit_code}"
            except OSError as exc:
                self.status_msg = f"{label} error: {exc}"
        self.store.reload()
        return success

    def _run_lecturedl(self) -> None:
        lecturedl_bin = _find_exec(LECTUREDL_CANDIDATES)
        if not lecturedl_bin:
            self.status_msg = "lecturedl binary not found in ~/.local/bin"
            return

        c = self._active_course()
        if c:
            options: List[Tuple[str, str]] = [
                ("Inline: Save media + transcript in Files/", "inline_files"),
                ("Inline: Media in Files/, transcript (.txt/.srt) in Notes/", "inline_notes"),
                ("New Tiled Ghostty Window: Files/", "tiled_files"),
                ("New Tiled Ghostty Window: Transcript -> Notes/", "tiled_notes"),
            ]
            choice = self._pick_from_list(f"Lecture DL / Transcribe ({c['name']})", options)
            if not choice:
                self.status_msg = "Lecture download/transcribe cancelled."
                return
            use_notes = choice.endswith("_notes")
            use_tiled = choice.startswith("tiled_")
            t_dir = os.path.join(c["path"], "Notes" if use_notes else "Files")
            cmd_args = lecture_argv(lecturedl_bin, c["name"], t_dir)
            work_dir = os.path.join(c["path"], "Files")
            os.makedirs(work_dir, exist_ok=True)
        else:
            choice = self._pick_from_list(
                "Lecture DL / Transcribe",
                [
                    ("Inline: Run lecturedl wizard here", "inline_files"),
                    ("New Tiled Ghostty Window: Run lecturedl wizard", "tiled_files"),
                ],
            )
            if not choice:
                self.status_msg = "Lecture download/transcribe cancelled."
                return
            use_tiled = choice.startswith("tiled_")
            cmd_args = [lecturedl_bin]
            work_dir = self.store.vault_dir

        lbl = f"lecturedl ({c['name'] if c else 'wizard'})"
        if use_tiled:
            self._launch_cmd_in_tiled_ghostty(cmd_args, work_dir, lbl)
            return
        self._run_cmd_inline(cmd_args, work_dir, lbl, pause=True)

    def _run_vault_ai(self, web: bool = False) -> None:
        vault_ai_bin = _find_exec(VAULT_AI_CANDIDATES)
        if not vault_ai_bin:
            self._run_vault_ask(quiz=False, web=web)
            return

        sel_item = self._selected_middle_item()
        c = self._course_for_item(sel_item)
        scope_name = c["name"] if c else "Entire Vault"
        focus_file_path: Optional[str] = None
        focus_label = ""
        use_vault_wide = c is None

        if (
            sel_item
            and sel_item.get("kind") in ("course_note", "doc", "assignment", "exam")
            and sel_item.get("path")
            and os.path.isfile(sel_item["path"])
        ):
            disp_name = sel_item.get("display_name") or sel_item.get("title") or os.path.basename(sel_item["path"])
            if len(disp_name) > 36:
                disp_name = disp_name[:33] + "..."
            opts: List[Tuple[str, str]] = []
            hks: Dict[str, str] = {"f": "file", "v": "vault"}
            if c:
                opts.append((f"[c] Whole Course ({scope_name})", "course"))
                hks["c"] = "course"
            opts.append((f"[f] This File ({disp_name})", "file"))
            opts.append(("[v] Entire Vault (All Courses + Concepts)", "vault"))
            scope_title = "Vault AI + Web Scope" if web else "Vault AI Scope"
            scope_choice = self._pick_from_list(scope_title, opts, hotkeys=hks)
            if not scope_choice:
                self.status_msg = f"{scope_title} cancelled."
                return
            if scope_choice == "file":
                focus_file_path = sel_item["path"]
                focus_label = disp_name
            elif scope_choice == "vault":
                use_vault_wide = True

        mode_target = focus_label or ("Entire Vault" if use_vault_wide else scope_name)
        cmd_args = vault_tool_argv(
            vault_ai_bin, self.store.vault_dir, self.store.db_path,
            course=c["name"] if c and not use_vault_wide else "", focus=focus_file_path or "",
            options=("--web",) if web else (),
        )
        raw_work = c["path"] if (c and not use_vault_wide) else os.path.dirname(os.path.abspath(self.store.vault_dir))
        work_dir = raw_work if (raw_work and os.path.isdir(raw_work)) else os.path.expanduser("~")

        lbl = f"vault-ai ({mode_target})"
        self._launch_cmd_in_tiled_ghostty(cmd_args, work_dir, lbl, wait_close=False)

    def _summarize_selected_file(self) -> None:
        sel_item = self._selected_middle_item()
        if not sel_item or not sel_item.get("path") or not os.path.isfile(sel_item["path"]):
            self.status_msg = "Select a transcript or note first (or press U for all missing)."
            return

        src_path = sel_item["path"]
        base = os.path.basename(src_path)
        if base.endswith("-summary.md"):
            self._open_in_editor(src_path)
            return

        c = self._course_for_item(sel_item)
        stem = os.path.splitext(base)[0]
        cname = c["name"] if c else ""
        sum_path = (self.store.summary_path_for(cname, src_path) if c
                    else summaries.summary_path_for(src_path, course_dir=""))
        cached_path = self.store.find_summary_path(cname, src_path) if c else (
            sum_path if os.path.isfile(sum_path) else "")

        force_regen = False
        if cached_path and os.path.isfile(cached_path):
            fresh = self._summary_is_fresh(cached_path, src_path)
            if fresh:
                choice = self._pick_from_list(
                    f"Cached Summary Ready ({stem})",
                    [
                        ("[o] Open Cached Summary (Instant, 0 AI)", "open"),
                        ("[r] Regenerate Summary with AI", "regen"),
                    ],
                    hotkeys={"o": "open", "r": "regen"},
                )
                if not choice:
                    self.status_msg = "Summary cancelled."
                    return
                if choice == "open":
                    self._open_path(cached_path, 1, "obsidian")
                    self.status_msg = f"Opened cached summary: {os.path.basename(cached_path)}"
                    return
                force_regen = True

        vault_ask_bin = _find_exec(VAULT_ASK_CANDIDATES)
        if not vault_ask_bin:
            self.status_msg = "vault-ask binary not found in ~/.local/bin"
            return

        cmd_args = [
            vault_ask_bin,
            "--vault-dir",
            self.store.vault_dir,
            "--db-path",
            self.store.db_path,
            "--summarize-file",
            src_path,
        ]
        if c:
            cmd_args.extend(["--course", c["name"]])
        if force_regen:
            cmd_args.append("--force-summary")
        work_dir = c["path"] if c else self.store.vault_dir
        self._run_cmd_inline(cmd_args, work_dir, f"summarize {stem}", pause=True)
        self.store.reload()
        final_path = self.store.find_summary_path(cname, src_path) if c else (
            sum_path if os.path.isfile(sum_path) else "")
        if final_path:
            self.status_msg = f"Summary ready: {os.path.basename(final_path)}"

    def _summarize_missing_transcripts(self) -> None:
        vault_ask_bin = _find_exec(VAULT_ASK_CANDIDATES)
        if not vault_ask_bin:
            self.status_msg = "vault-ask binary not found in ~/.local/bin"
            return

        c = self._active_course()
        scope_course: Optional[str] = None
        if c:
            choice = self._pick_from_list(
                "Batch Summarize Missing Transcripts",
                [
                    (f"[c] This Course Only ({c['name']})", "course"),
                    ("[a] All Active Courses", "all"),
                ],
                hotkeys={"c": "course", "a": "all"},
            )
            if not choice:
                self.status_msg = "Batch summary cancelled."
                return
            if choice == "course":
                scope_course = c["name"]

        cmd_args = [
            vault_ask_bin,
            "--vault-dir",
            self.store.vault_dir,
            "--db-path",
            self.store.db_path,
            "--summarize-missing",
        ]
        if scope_course:
            cmd_args.extend(["--course", scope_course])
        work_dir = c["path"] if (c and scope_course) else self.store.vault_dir
        self._run_cmd_inline(cmd_args, work_dir, "summarize-missing", pause=True)

    def _run_vault_ask(self, quiz: bool = False, completed_only: bool = False, web: bool = False) -> None:
        vault_ask_bin = _find_exec(VAULT_ASK_CANDIDATES)
        if not vault_ask_bin:
            self.status_msg = "vault-ask binary not found in ~/.local/bin"
            return

        sel_item = self._selected_middle_item()
        c = self._course_for_item(sel_item)
        scope_name = c["name"] if c else "All Courses"
        focus_file_path: Optional[str] = None
        focus_label = ""

        if (
            not completed_only
            and sel_item
            and sel_item.get("kind") in ("course_note", "doc", "assignment", "exam")
            and sel_item.get("path")
            and os.path.isfile(sel_item["path"])
        ):
            disp_name = sel_item.get("display_name") or sel_item.get("title") or os.path.basename(sel_item["path"])
            if len(disp_name) > 36:
                disp_name = disp_name[:33] + "..."
            scope_title = "Quiz Scope" if quiz else "Ask AI Scope"
            scope_choice = self._pick_from_list(
                scope_title,
                [
                    (f"[c] Whole Course ({scope_name})", "course"),
                    (f"[f] This File Only ({disp_name})", "file"),
                ],
                hotkeys={"c": "course", "f": "file"},
            )
            if not scope_choice:
                self.status_msg = f"{scope_title} cancelled."
                return
            if scope_choice == "file":
                focus_file_path = sel_item["path"]
                focus_label = disp_name

        mode_target = focus_label or scope_name
        if completed_only:
            mode_title = f"Completed-Material Exam Quiz ({mode_target})"
        else:
            mode_title = f"Quiz Me ({mode_target})" if quiz else f"Ask Course AI ({mode_target})"
        choice = self._pick_from_list(
            mode_title,
            [
                ("[i] Inline: Run in this terminal", "inline"),
                ("[t] New Tiled Ghostty Window", "tiled"),
            ],
            hotkeys={"i": "inline", "t": "tiled"},
        )
        if not choice:
            self.status_msg = f"{mode_title} cancelled."
            return

        options = tuple(flag for enabled, flag in (
            (quiz, "--quiz"), (completed_only, "--completed"), (web, "--web"),
        ) if enabled)
        cmd_args = vault_tool_argv(
            vault_ask_bin, self.store.vault_dir, self.store.db_path,
            course=c["name"] if c else "", focus=focus_file_path or "", options=options,
        )
        work_dir = c["path"] if c else self.store.vault_dir

        lbl = f"vault-ask{' --quiz' if quiz else ''} ({mode_target})"
        if choice == "tiled":
            self._launch_cmd_in_tiled_ghostty(cmd_args, work_dir, lbl)
            return
        self._run_cmd_inline(cmd_args, work_dir, lbl, pause=quiz)

    def _set_study_intention(self) -> None:
        item = self._selected_middle_item()
        if not item or item["kind"] not in ("assignment", "exam"):
            self.status_msg = "Select an assignment or exam to set as Study Intention."
            return
        if item["completed"]:
            self.status_msg = "Item is already marked done."
            return
        tid = self.store.ensure_task_row(item)
        if tid is None:
            self.status_msg = "Unable to link item in todos.db."
            return
        toggle_script = _find_exec(TOGGLE_STUDY_CANDIDATES)
        if not toggle_script:
            self.status_msg = "toggle_study_mode.sh not found."
            return
        try:
            subprocess.run(
                [toggle_script, "set_intent_task", str(tid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=_gui_env(),
                timeout=8,
                check=True,
            )
            self.store.reload()
            self.status_msg = f"★ Study Intention set: {item['title']}"
        except Exception as exc:
            self.status_msg = f"Failed to set intention: {exc}"

    def _toggle_done(self) -> None:
        item = self._selected_middle_item()
        if not item or item["kind"] not in ("assignment", "exam"):
            self.status_msg = "Select an assignment or exam to toggle completion."
            return
        tid = self.store.ensure_task_row(item)
        if tid is None:
            self.status_msg = "Unable to link item in todos.db."
            return
        todo_bin = _find_exec(TODO_CANDIDATES)
        if not item["completed"]:
            if todo_bin:
                try:
                    subprocess.run(
                        [todo_bin, "done", str(tid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        env=_gui_env(),
                        timeout=12,
                        check=True,
                    )
                    self.store.reload()
                    self.status_msg = f"Completed: {item['title']}"
                    return
                except Exception as exc:
                    self.status_msg = f"todo done failed: {exc}"
                    return
            self.status_msg = "todo binary not found."
        else:
            self.store.reopen_task(tid)
            if self.store.sketchybar_enabled:
                desktop.trigger_todo_updated(_find_exec(SKETCHYBAR_CANDIDATES))
            if getattr(self, "reminders_enabled", True):
                desktop.sync_todo_reminders(todo_bin)
            self.store.reload()
            self.status_msg = f"Reopened: {item['title']}"
