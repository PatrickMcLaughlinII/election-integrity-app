"""SQLite helpers using only the standard library (sqlite3)."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open the database (creating its folder), in autocommit mode.

    We use autocommit + explicit transaction() blocks so that every multi-step
    write is atomic and nothing is half-saved after an error.
    """
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE ... COMMIT, or ROLLBACK if anything raises.

    IMMEDIATE takes the write lock up front, which is what makes the custody
    hash chain safe when two people add entries at the same moment.
    Do not nest transaction() blocks.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables, indexes and append-only triggers if they do not exist."""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def reset_db(db_path: Path | str) -> None:
    """Delete the database file (and its WAL side files) so we start fresh."""
    base = Path(db_path)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(base) + suffix)
        if candidate.exists():
            candidate.unlink()
