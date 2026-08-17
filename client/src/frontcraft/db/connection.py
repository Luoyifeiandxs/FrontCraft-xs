"""SQLite connection factory and initialization helpers."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Union

from frontcraft.db.clock import now_utc_iso
from frontcraft.db.migrations import migrate

PathLike = Union[str, Path]


def connect(db_path: PathLike) -> sqlite3.Connection:
    """Open a file-backed SQLite connection with FrontCraft defaults."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    _configure(conn)
    return conn


def connect_memory() -> sqlite3.Connection:
    """Open an in-memory SQLite connection with FrontCraft defaults."""
    conn = sqlite3.connect(":memory:")
    _configure(conn)
    return conn


def initialize(db_path: PathLike | None = None) -> sqlite3.Connection:
    """Open a connection and apply all migrations idempotently.

    ``db_path=None`` creates an in-memory database for tests and one-off use.
    The returned connection must be closed by the caller.
    """
    conn = connect_memory() if db_path is None else connect(db_path)
    migrate(conn)
    return conn


def _configure(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    # Run in autocommit so migrations can own transactions explicitly across
    # Python 3.10-3.12 without legacy sqlite3 transaction-mode surprises.
    if hasattr(conn, "autocommit"):
        conn.autocommit = True
    else:
        conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL is persistent but not supported everywhere; never fail a connection.
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass


__all__ = [
    "PathLike",
    "connect",
    "connect_memory",
    "initialize",
    "now_utc_iso",
]
