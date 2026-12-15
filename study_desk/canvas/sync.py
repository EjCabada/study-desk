"""Run Canvas feed sync and upsert linked todo tasks."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, List
import urllib.error
import urllib.request

from study_desk.integrations import desktop
from study_desk.storage import todos

from .api import sync_canvas_api_enrichment
from .events import parse_course_aliases, parse_ics_events
from .writer import write_vault_files

PAST_CUTOFF_DAYS = 14


def upsert_todos(
    events: List[Dict[str, Any]],
    db_path: str,
    include_past: bool = False,
    dry_run: bool = False,
) -> Dict[str, int]:
    stats = {"inserted": 0, "updated": 0, "skipped_done": 0, "skipped_past": 0, "unchanged": 0}
    now = int(time.time())
    past_cutoff = now - PAST_CUTOFF_DAYS * 86400

    with todos.sync_connection(db_path, dry_run=dry_run) as conn:
        for event in events:
            due = event["due_epoch"]
            skip_new = not include_past and due is not None and due < past_cutoff
            result = todos.sync_task(conn, event, now, skip_new=skip_new, dry_run=dry_run)
            stats[result] += 1
    return stats


def run_sync(
    cfg: Dict[str, str],
    *,
    config_path: str,
    vault_dir: str,
    db_path: str,
    ics_file: str = "",
    include_past: bool = False,
    no_reminders: bool = False,
    dry_run: bool = False,
    quiet: bool = False,
) -> int:
    ics_url = os.environ.get("CANVAS_ICS_URL") or cfg.get("CANVAS_ICS_URL", "")
    base_url = os.environ.get("CANVAS_BASE_URL") or cfg.get("CANVAS_BASE_URL", "")
    api_token = os.environ.get("CANVAS_API_TOKEN") or cfg.get("CANVAS_API_TOKEN", "")
    aliases = parse_course_aliases(
        os.environ.get("COURSE_ALIASES") or cfg.get("COURSE_ALIASES", "")
    )

    if ics_file:
        ics_path = os.path.expanduser(ics_file)
        if not os.path.isfile(ics_path):
            print(f"canvas-sync: ICS file not found: {ics_path}", file=sys.stderr)
            return 1
        with open(ics_path, "r", encoding="utf-8", errors="replace") as f:
            ics_text = f.read()
    else:
        if not ics_url:
            print(
                f"canvas-sync: CANVAS_ICS_URL is not set. Run `canvas-sync --init` and edit {config_path}",
                file=sys.stderr,
            )
            return 1
        try:
            req = urllib.request.Request(ics_url, headers={"User-Agent": "canvas-sync/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                ics_text = resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            print(f"canvas-sync: failed to fetch ICS feed: {exc}", file=sys.stderr)
            return 1

    events = parse_ics_events(ics_text, aliases=aliases)

    api_written = 0
    api_warnings: List[str] = []
    if base_url and api_token and not ics_file:
        api_written, api_warnings = sync_canvas_api_enrichment(
            base_url, api_token, vault_dir, dry_run=dry_run, aliases=aliases
        )

    # Build course indexes after enrichment so they can link the new resources.
    files_written, courses_count = write_vault_files(events, vault_dir, dry_run=dry_run)

    db_stats = upsert_todos(
        events,
        db_path,
        include_past=include_past,
        dry_run=dry_run,
    )

    if not dry_run and (db_stats["inserted"] > 0 or db_stats["updated"] > 0):
        desktop.notify_bar_and_reminders(sync_reminders=not no_reminders)

    total_files = files_written + api_written
    prefix = "[DRY RUN] " if dry_run else ""
    summary = (
        f"{prefix}Synced {len(events)} events across {courses_count} course(s): "
        f"+{db_stats['inserted']} new, ~{db_stats['updated']} updated, "
        f"{db_stats['skipped_past']} past skipped, {total_files} vault file(s) written"
    )
    print(summary)
    if not quiet:
        for w in api_warnings:
            print(f"warning: {w}", file=sys.stderr)
    return 0
