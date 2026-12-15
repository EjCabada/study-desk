"""Connection policies for local SQLite stores."""

import sqlite3
from pathlib import Path

WRITER_TIMEOUT = 5.0
PROGRESS_TIMEOUT = 3.0


def _file_uri(path, mode):
    return f"{Path(path).absolute().as_uri()}?mode={mode}"


def connect_writer(path, *, create=True, rows=False, foreign_keys=False):
    if create:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=WRITER_TIMEOUT)
    else:
        conn = sqlite3.connect(_file_uri(path, "rw"), uri=True, timeout=WRITER_TIMEOUT)
    try:
        if rows:
            conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        if foreign_keys:
            conn.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        conn.close()
        raise
    return conn


def connect_reader(path, *, timeout=WRITER_TIMEOUT, rows=True):
    """Open an existing database, including WAL databases with older SQLite."""
    try:
        conn = sqlite3.connect(_file_uri(path, "ro"), uri=True, timeout=timeout)
    except sqlite3.Error:
        # The fallback also requires an existing file and prohibits SQL writes.
        conn = sqlite3.connect(_file_uri(path, "rw"), uri=True, timeout=timeout)
        try:
            conn.execute("PRAGMA query_only=ON")
        except BaseException:
            conn.close()
            raise
    if rows:
        conn.row_factory = sqlite3.Row
    return conn
