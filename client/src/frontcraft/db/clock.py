"""Small time helpers shared by the SQLite layer."""

from __future__ import annotations

from datetime import datetime, timezone


def now_utc_iso() -> str:
    """Return the current time in UTC ISO-8601 (second precision, Z suffix)."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
