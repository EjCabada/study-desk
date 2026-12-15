"""Persistent model-keyed embeddings."""

from __future__ import annotations

import array
import hashlib
import os
import time
from typing import List, Optional, Sequence

from study_desk.config.paths import DEFAULT_EMBED_CACHE
from .sqlite import connect_writer
from study_desk.vault.files import file_sha256


class EmbeddingCache:
    """SQLite cache for chunk embeddings keyed by file path + SHA-256 hash."""

    def __init__(self, db_path: str = DEFAULT_EMBED_CACHE) -> None:
        self.db_path = os.path.expanduser(db_path)
        self.conn = connect_writer(self.db_path)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS file_hashes (
                file_path TEXT NOT NULL,
                model TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (file_path, model)
            );
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chunk_embeddings (
                file_path TEXT NOT NULL,
                model TEXT NOT NULL,
                chunk_idx INTEGER NOT NULL,
                text_hash TEXT NOT NULL,
                dim INTEGER NOT NULL,
                vec BLOB NOT NULL,
                PRIMARY KEY (file_path, model, chunk_idx)
            );
            """
        )

    file_sha256 = staticmethod(file_sha256)

    def get_file_embeddings(
        self,
        fpath: str,
        model: str,
        sha256: str,
        expected_chunks: int,
    ) -> Optional[List[List[float]]]:
        row = self.conn.execute(
            "SELECT sha256 FROM file_hashes WHERE file_path = ? AND model = ?",
            (fpath, model),
        ).fetchone()
        if not row or row[0] != sha256:
            return None
        rows = self.conn.execute(
            "SELECT chunk_idx, vec FROM chunk_embeddings WHERE file_path = ? AND model = ? ORDER BY chunk_idx ASC",
            (fpath, model),
        ).fetchall()
        if len(rows) != expected_chunks:
            return None
        out: List[List[float]] = []
        for idx, (_cidx, blob) in enumerate(rows):
            if _cidx != idx:
                return None
            arr = array.array("f")
            arr.frombytes(blob)
            out.append(list(arr))
        return out

    def store_file_embeddings(
        self,
        fpath: str,
        model: str,
        sha256: str,
        texts: Sequence[str],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        now = int(time.time())
        with self.conn:
            self.conn.execute(
                "DELETE FROM chunk_embeddings WHERE file_path = ? AND model = ?",
                (fpath, model),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO file_hashes (file_path, model, sha256, updated_at) VALUES (?, ?, ?, ?)",
                (fpath, model, sha256, now),
            )
            for idx, (txt, vec) in enumerate(zip(texts, vectors)):
                arr = array.array("f", (float(x) for x in vec))
                th = hashlib.sha256(txt.encode("utf-8", errors="replace")).hexdigest()[:16]
                self.conn.execute(
                    "INSERT INTO chunk_embeddings (file_path, model, chunk_idx, text_hash, dim, vec) VALUES (?, ?, ?, ?, ?, ?)",
                    (fpath, model, idx, th, len(arr), arr.tobytes()),
                )

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass
