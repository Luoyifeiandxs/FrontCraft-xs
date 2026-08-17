"""Versioned SQLite migration runner."""

from __future__ import annotations

from dataclasses import dataclass

from frontcraft.db.clock import now_utc_iso
from frontcraft.db.schema import SCHEMA_DDL

MIGRATION_TABLE = "schema_migrations"


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial schema", tuple(SCHEMA_DDL)),
    Migration(
        2,
        "api endpoint source metadata",
        (
            "ALTER TABLE api_endpoints ADD COLUMN source_path TEXT",
            "ALTER TABLE api_endpoints ADD COLUMN raw_document TEXT",
        ),
    ),
)


def ensure_migration_table(conn) -> None:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {MIGRATION_TABLE} ("
        "version INTEGER PRIMARY KEY, "
        "name TEXT NOT NULL, "
        "applied_at TEXT NOT NULL)"
    )


def applied_versions(conn) -> set[int]:
    """Return the set of migration versions already recorded for the database."""
    ensure_migration_table(conn)
    rows = conn.execute(
        f"SELECT version FROM {MIGRATION_TABLE} ORDER BY version"
    ).fetchall()
    return {int(row[0]) for row in rows}


def migrate(
    conn,
    *,
    migrations: tuple[Migration, ...] = MIGRATIONS,
) -> list[int]:
    """Apply pending migrations in ascending version order, idempotently."""
    applied = applied_versions(conn)
    new_versions: list[int] = []
    for migration in sorted(migrations, key=lambda item: item.version):
        if migration.version in applied:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                f"INSERT INTO {MIGRATION_TABLE} (version, name, applied_at) "
                "VALUES (?, ?, ?)",
                (migration.version, migration.name, now_utc_iso()),
            )
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        new_versions.append(migration.version)
    return new_versions
