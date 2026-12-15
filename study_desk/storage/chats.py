"""SQLite persistence for chat sessions and messages."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional

from study_desk.config.paths import DEFAULT_CHATS_DB
from study_desk.vault.exports import write_chat_markdown
from .sqlite import connect_writer


class ChatStore:
    def __init__(self, db_path: str = DEFAULT_CHATS_DB) -> None:
        self.db_path = os.path.expanduser(db_path)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return connect_writer(self.db_path, rows=True, foreign_keys=True)

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        course TEXT NOT NULL DEFAULT '',
                        focus_file TEXT NOT NULL DEFAULT '',
                        model TEXT NOT NULL DEFAULT '',
                        pinned INTEGER NOT NULL DEFAULT 0,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        sources_json TEXT NOT NULL DEFAULT '[]',
                        web_json TEXT NOT NULL DEFAULT '[]',
                        model TEXT NOT NULL DEFAULT '',
                        created_at INTEGER NOT NULL
                    );
                    """
                )
        finally:
            conn.close()

    def create_session(
        self,
        title: str = "New Chat",
        course: str = "",
        focus_file: str = "",
        model: str = "",
    ) -> int:
        now = int(time.time())
        conn = self._connect()
        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO sessions (title, course, focus_file, model, pinned, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 0, ?, ?)
                    """,
                    (title.strip() or "New Chat", course or "", focus_file or "", model or "", now, now),
                )
                return int(cur.lastrowid)
        finally:
            conn.close()

    def list_sessions(self, query: str = "") -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS msg_count
                FROM sessions s
                ORDER BY s.pinned DESC, s.updated_at DESC, s.id DESC
                """
            ).fetchall()
            items = [dict(r) for r in rows]
            q = (query or "").strip().lower()
            if not q:
                return items
            return [
                it for it in items
                if q in it["title"].lower()
                or q in it["course"].lower()
                or q in os.path.basename(it["focus_file"]).lower()
            ]
        finally:
            conn.close()

    def get_session(self, session_id: int) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_messages(self, session_id: int) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["sources"] = json.loads(d.get("sources_json") or "[]")
                except ValueError:
                    d["sources"] = []
                try:
                    d["web"] = json.loads(d.get("web_json") or "[]")
                except ValueError:
                    d["web"] = []
                out.append(d)
            return out
        finally:
            conn.close()

    def add_message(
        self,
        session_id: int,
        role: str,
        content: str,
        sources: Optional[List[Dict[str, Any]]] = None,
        web: Optional[List[Dict[str, str]]] = None,
        model: str = "",
    ) -> int:
        now = int(time.time())
        src_json = json.dumps(sources or [])
        web_json = json.dumps(web or [])
        conn = self._connect()
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                srow = conn.execute("SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchone()
                if not srow:
                    return -1
                cur = conn.execute(
                    """
                    INSERT INTO messages (session_id, role, content, sources_json, web_json, model, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, role, content, src_json, web_json, model or "", now),
                )
                # Auto-title from first user message if still default
                if (
                    role == "user"
                    and (
                        srow["title"] in ("New Chat", "")
                        or srow["title"].endswith(" Study")
                    )
                ):
                    clean_t = re.sub(r"\s+", " ", content).strip()[:48]
                    if len(content.strip()) > 48:
                        clean_t = clean_t.rstrip() + "…"
                    conn.execute(
                        "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                        (clean_t or "Chat", now, session_id),
                    )
                else:
                    conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
                return int(cur.lastrowid)
        finally:
            conn.close()

    def rename_session(self, session_id: int, new_title: str) -> None:
        t = (new_title or "").strip()
        if not t:
            return
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                    (t, int(time.time()), session_id),
                )
        finally:
            conn.close()

    def toggle_pin(self, session_id: int) -> bool:
        conn = self._connect()
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT pinned FROM sessions WHERE id = ?", (session_id,)).fetchone()
                if not row:
                    return False
                new_val = 0 if row["pinned"] else 1
                conn.execute("UPDATE sessions SET pinned = ? WHERE id = ?", (new_val, session_id))
                return bool(new_val)
        finally:
            conn.close()

    def update_session_context(
        self,
        session_id: int,
        course: Optional[str] = None,
        focus_file: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        conn = self._connect()
        try:
            with conn:
                if course is not None:
                    conn.execute("UPDATE sessions SET course = ? WHERE id = ?", (course, session_id))
                if focus_file is not None:
                    conn.execute("UPDATE sessions SET focus_file = ? WHERE id = ?", (focus_file, session_id))
                if model is not None:
                    conn.execute("UPDATE sessions SET model = ? WHERE id = ?", (model, session_id))
        finally:
            conn.close()

    def clear_messages(self, session_id: int) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
                conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (int(time.time()), session_id))
        finally:
            conn.close()

    def delete_session(self, session_id: int) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        finally:
            conn.close()

    def export_session_markdown(
        self,
        session_id: int,
        vault_classes_dir: str,
        concepts_dir: str,
        title_override: str = "",
        source_doc_link: str = "",
        only_last_turn: bool = False,
    ) -> str:
        sess = self.get_session(session_id)
        if not sess:
            raise ValueError("Session not found")
        msgs = self.get_messages(session_id)
        return write_chat_markdown(
            sess, msgs, vault_classes_dir, concepts_dir, title_override,
            source_doc_link, only_last_turn,
        )
