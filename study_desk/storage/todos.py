"""Read and update the shared dotfiles todo database."""

from __future__ import annotations

from contextlib import contextmanager
import datetime
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional

from study_desk.config.paths import DEFAULT_DB_PATH
from .sqlite import PROGRESS_TIMEOUT, WRITER_TIMEOUT, connect_reader, connect_writer


def ensure_todo_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            parent_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            completed INTEGER NOT NULL DEFAULT 0,
            due_epoch INTEGER,
            has_time INTEGER NOT NULL DEFAULT 0,
            est_mins INTEGER,
            spent_mins INTEGER NOT NULL DEFAULT 0,
            priority INTEGER NOT NULL DEFAULT 0,
            tag TEXT NOT NULL DEFAULT '',
            recur TEXT NOT NULL DEFAULT '',
            collapsed INTEGER NOT NULL DEFAULT 0,
            position INTEGER NOT NULL DEFAULT 0,
            reminder_uuid TEXT,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS canvas_links (
            uid TEXT PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
            course TEXT NOT NULL,
            slug TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '',
            updated_at INTEGER NOT NULL
        );
        """
    )


def _has_table(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


def _read_connection(path, *, timeout=WRITER_TIMEOUT, tolerate_errors=False):
    if not path or not os.path.isfile(path):
        return None
    try:
        return connect_reader(path, timeout=timeout)
    except sqlite3.Error:
        if not tolerate_errors and os.path.isfile(path):
            raise
        return None


def _data_version(conn):
    row = conn.execute("PRAGMA data_version").fetchone()
    return int(row[0]) if row else 0


def todo_data_version(path):
    conn = _read_connection(path)
    if conn is None:
        return -1
    try:
        return _data_version(conn)
    finally:
        conn.close()


def load_task_maps(path):
    """Return UID and top-level title/tag maps for the course browser."""
    by_uid, by_title = {}, {}
    conn = _read_connection(path)
    if conn is None:
        return by_uid, by_title, -1
    try:
        if _has_table(conn, "tasks"):
            if _has_table(conn, "canvas_links"):
                for row in conn.execute(
                    "SELECT cl.uid, t.* FROM canvas_links cl JOIN tasks t ON t.id = cl.task_id"
                ):
                    by_uid[row["uid"]] = dict(row)
            for row in conn.execute("SELECT * FROM tasks WHERE parent_id IS NULL"):
                by_title[(row["tag"].lower(), row["title"].lower())] = dict(row)
        return by_uid, by_title, _data_version(conn)
    finally:
        conn.close()


def load_course_progress(course_name: str, db_path: str = DEFAULT_DB_PATH) -> Dict[str, Any]:
    """Read completed & upcoming tasks for a course from todos.db (read-only WAL)."""
    out: Dict[str, Any] = {
        "completed_tasks": [],
        "upcoming_tasks": [],
        "completed_slugs": [],
    }
    if not course_name:
        return out
    conn = _read_connection(db_path, timeout=PROGRESS_TIMEOUT, tolerate_errors=True)
    if conn is None:
        return out
    try:
        if not _has_table(conn, "tasks"):
            return out
        if _has_table(conn, "canvas_links"):
            slug_column = "cl.slug"
            link_join = "LEFT JOIN canvas_links cl ON cl.task_id = t.id"
        else:
            slug_column = "NULL AS slug"
            link_join = ""
        rows = conn.execute(
            f"""
            SELECT t.id, t.title, t.completed, t.due_epoch, t.has_time, {slug_column}
            FROM tasks t
            {link_join}
            WHERE LOWER(t.tag) = LOWER(?) AND t.parent_id IS NULL
            ORDER BY t.completed ASC, COALESCE(t.due_epoch, 9999999999) ASC
            """,
            (course_name,),
        ).fetchall()
        for r in rows:
            due_str = ""
            if r["due_epoch"]:
                fmt = "%Y-%m-%d %H:%M" if r["has_time"] else "%Y-%m-%d"
                due_str = datetime.datetime.fromtimestamp(int(r["due_epoch"])).strftime(fmt)
            entry = {"id": int(r["id"]), "title": str(r["title"]), "due": due_str}
            if r["completed"]:
                out["completed_tasks"].append(entry)
                if r["slug"]:
                    out["completed_slugs"].append(str(r["slug"]))
            else:
                out["upcoming_tasks"].append(entry)
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return out


def load_all_completed_slugs(db_path: str = DEFAULT_DB_PATH) -> List[str]:
    conn = _read_connection(db_path, timeout=PROGRESS_TIMEOUT, tolerate_errors=True)
    if conn is None:
        return []
    try:
        if not (_has_table(conn, "tasks") and _has_table(conn, "canvas_links")):
            return []
        rows = conn.execute(
            """
            SELECT cl.slug
            FROM tasks t
            JOIN canvas_links cl ON cl.task_id = t.id
            WHERE t.completed = 1 AND cl.slug != ''
            """
        ).fetchall()
        return [str(r[0]) for r in rows if r[0]]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _task_for_uid(conn, uid):
    if uid and _has_table(conn, "canvas_links"):
        return conn.execute(
            "SELECT t.* FROM canvas_links cl JOIN tasks t ON t.id = cl.task_id WHERE cl.uid = ?",
            (uid,),
        ).fetchone()
    return None


def _task_for_title(conn, course, title):
    if not _has_table(conn, "tasks"):
        return None
    return conn.execute(
        """
        SELECT * FROM tasks
        WHERE parent_id IS NULL AND LOWER(tag) = LOWER(?)
          AND (LOWER(title) = LOWER(?) OR LOWER(title) = LOWER(?))
        ORDER BY id ASC LIMIT 1
        """,
        (course, f"{course}: {title}", title),
    ).fetchone()


def _insert_task(conn, course, title, due, has_time, now):
    cur = conn.execute(
        """
        INSERT INTO tasks (
            title, due_epoch, has_time, tag, position, created_at, updated_at
        ) VALUES (?, ?, ?, ?, (SELECT COALESCE(MAX(position), 0) + 10
                               FROM tasks WHERE parent_id IS NULL), ?, ?)
        """,
        (title, due, has_time, course, now, now),
    )
    return int(cur.lastrowid)


def _save_link(conn, uid, task_id, course, slug, url, now):
    conn.execute(
        """
        INSERT INTO canvas_links (uid, task_id, course, slug, url, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(uid) DO UPDATE SET
            task_id = excluded.task_id, course = excluded.course,
            slug = excluded.slug, url = excluded.url, updated_at = excluded.updated_at
        """,
        (uid, task_id, course, slug, url, now),
    )


@contextmanager
def sync_connection(path, *, dry_run):
    if dry_run:
        conn = _read_connection(path)
    else:
        conn = connect_writer(path, rows=True, foreign_keys=True)
    try:
        if conn is not None and not dry_run:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                ensure_todo_schema(conn)
        yield conn
    finally:
        if conn is not None:
            conn.close()


def sync_task(conn, event, now, *, skip_new, dry_run):
    if conn is None:
        return "skipped_past" if skip_new else "inserted"
    with conn:
        # Reserve the writer slot before looking up the UID or its fallback.
        if not dry_run:
            conn.execute("BEGIN IMMEDIATE")
        return _sync_task(conn, event, now, skip_new, dry_run)


def _sync_task(conn, event, now, skip_new, dry_run):
    course, title, uid = event["course"], event["title"], event["uid"]
    due, has_time = event["due_epoch"], event["has_time"]
    full_title = f"{course}: {title}"
    linked = _task_for_uid(conn, uid)
    task = linked if linked is not None else _task_for_title(conn, course, title)

    if task is None:
        if skip_new:
            return "skipped_past"
        if not dry_run:
            task_id = _insert_task(conn, course, full_title, due, has_time, now)
    else:
        task_id = task["id"]
        if int(task["completed"]) == 1:
            result = "skipped_done"
        elif (task["title"], task["due_epoch"], int(task["has_time"]), task["tag"]) != (
            full_title, due, int(has_time), course
        ):
            result = "updated"
            if not dry_run:
                conn.execute(
                    """
                    UPDATE tasks SET title = ?, due_epoch = ?, has_time = ?, tag = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (full_title, due, has_time, course, now, task_id),
                )
        else:
            result = "unchanged"
        if not dry_run and (result != "unchanged" or linked is None):
            _save_link(conn, uid, task_id, course, event["slug"], event["url"], now)
        return result

    if not dry_run:
        _save_link(conn, uid, task_id, course, event["slug"], event["url"], now)
    return "inserted"


def ensure_task(path, item):
    course, title, uid = item["course"], item["title"], item.get("uid")
    now = int(time.time())
    conn = connect_writer(path, rows=True, foreign_keys=True)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            ensure_todo_schema(conn)
            linked = _task_for_uid(conn, uid)
            if linked is not None:
                return int(linked["id"])
            existing = _task_for_title(conn, course, title)
            if existing is None:
                task_id = _insert_task(
                    conn, course, f"{course}: {title}", item.get("due_epoch"),
                    int(item.get("has_time") or 0), now,
                )
            else:
                task_id = int(existing["id"])
            if uid:
                slug = os.path.splitext(os.path.basename(item["path"]))[0]
                _save_link(conn, uid, task_id, course, slug, item.get("url", ""), now)
            return task_id
    finally:
        conn.close()


def _existing_writer(path):
    if not os.path.isfile(path):
        return None
    try:
        return connect_writer(path, create=False, rows=True, foreign_keys=True)
    except sqlite3.Error:
        if os.path.isfile(path):
            raise
        return None


def reopen_task(path, task_id):
    conn = _existing_writer(path)
    if conn is None:
        return
    try:
        with conn:
            if _has_table(conn, "tasks"):
                conn.execute(
                    "UPDATE tasks SET completed = 0, updated_at = ? WHERE id = ?",
                    (int(time.time()), task_id),
                )
    finally:
        conn.close()


def move_task(path, task_id, uid, old_course, target, slug):
    if task_id is None and not uid:
        return False
    conn = _existing_writer(path)
    if conn is None:
        return False
    now = int(time.time())
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if task_id is None:
                task = _task_for_uid(conn, uid)
            elif _has_table(conn, "tasks"):
                task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            else:
                task = None
            if task is not None:
                title = task["title"]
                prefix = f"{old_course}: "
                if old_course and title.lower().startswith(prefix.lower()):
                    title = f"{target}: {title[len(prefix):]}"
                conn.execute(
                    "UPDATE tasks SET title = ?, tag = ?, updated_at = ? WHERE id = ?",
                    (title, target, now, task["id"]),
                )
            if uid and _has_table(conn, "canvas_links"):
                conn.execute(
                    "UPDATE canvas_links SET course = ?, slug = ?, updated_at = ? WHERE uid = ?",
                    (target, slug, now, uid),
                )
    finally:
        conn.close()
    return True


def archive_course_tasks(path, course):
    """Purge one course and return its deleted task count, or None for an absent DB."""
    conn = _existing_writer(path)
    if conn is None:
        return None
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            count = 0
            has_links = _has_table(conn, "canvas_links")
            if _has_table(conn, "tasks"):
                if has_links:
                    cur = conn.execute(
                        """
                        DELETE FROM tasks WHERE LOWER(tag) = LOWER(?) OR id IN
                            (SELECT task_id FROM canvas_links WHERE LOWER(course) = LOWER(?))
                        """,
                        (course, course),
                    )
                else:
                    cur = conn.execute("DELETE FROM tasks WHERE LOWER(tag) = LOWER(?)", (course,))
                count = cur.rowcount
            if has_links:
                conn.execute("DELETE FROM canvas_links WHERE LOWER(course) = LOWER(?)", (course,))
            return count
    finally:
        conn.close()
