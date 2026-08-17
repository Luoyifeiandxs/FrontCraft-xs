import sqlite3

import pytest

from frontcraft.db import (
    TABLES,
    applied_versions,
    connect,
    connect_memory,
    create_all,
    initialize,
    migrate,
    now_utc_iso,
)


def _table_names(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row["name"] for row in rows}


def _index_names(conn, table):
    rows = conn.execute(f"PRAGMA index_list('{table}')").fetchall()
    return {row["name"] for row in rows}


def _insert_project(conn):
    now = now_utc_iso()
    cur = conn.execute(
        "INSERT INTO projects (name, directory, created_at, updated_at) "
        "VALUES (?, ?, ?, ?)",
        ("demo", "C:/projects/demo", now, now),
    )
    return cur.lastrowid


def _insert_task(conn, project_id):
    now = now_utc_iso()
    cur = conn.execute(
        "INSERT INTO tasks (project_id, flow, status, created_at, updated_at) "
        "VALUES (?, 'A', 'pending', ?, ?)",
        (project_id, now, now),
    )
    return cur.lastrowid


def test_required_tables_defined():
    assert set(TABLES) == {
        "projects",
        "tasks",
        "api_endpoints",
        "generated_files",
        "review_scores",
        "snapshots",
        "test_runs",
        "audit_log",
        "compatibility_reports",
    }


def test_initialize_creates_tables_indexes_and_links(tmp_path):
    db_path = tmp_path / "app.db"
    conn = initialize(db_path)
    try:
        assert set(TABLES) <= _table_names(conn)
        assert "schema_migrations" in _table_names(conn)

        expected_indexes = {
            "tasks": {"idx_tasks_project_id", "idx_tasks_flow"},
            "api_endpoints": {"idx_api_endpoints_task_id"},
            "generated_files": {"idx_generated_files_task_id"},
            "review_scores": {"idx_review_scores_task_id"},
            "snapshots": {"idx_snapshots_task_id"},
            "test_runs": {"idx_test_runs_task_id"},
            "audit_log": {"idx_audit_log_task_id"},
            "compatibility_reports": {"idx_compat_reports_project_id"},
        }
        for table, indexes in expected_indexes.items():
            assert indexes <= _index_names(conn, table)
    finally:
        conn.close()


def test_initialize_is_idempotent(tmp_path):
    db_path = tmp_path / "app.db"

    conn = initialize(db_path)
    first = applied_versions(conn)
    conn.close()

    conn = initialize(db_path)
    try:
        second = applied_versions(conn)
        assert first == {1, 2}
        assert second == {1, 2}
        assert migrate(conn) == []
    finally:
        conn.close()


def test_api_endpoints_have_source_metadata_columns(tmp_path):
    conn = initialize(tmp_path / "app.db")
    try:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(api_endpoints)").fetchall()
        }
        assert {"source_path", "raw_document"} <= columns
    finally:
        conn.close()


def test_default_initialize_is_in_memory():
    conn = initialize()
    try:
        assert set(TABLES) <= _table_names(conn)
    finally:
        conn.close()


def test_connect_configures_row_factory_and_foreign_keys(tmp_path):
    conn = connect(tmp_path / "app.db")
    try:
        assert conn.row_factory is sqlite3.Row
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


def test_create_all_is_idempotent_and_complete():
    conn = connect_memory()
    try:
        create_all(conn)
        create_all(conn)
        assert set(TABLES) <= _table_names(conn)
    finally:
        conn.close()


def test_foreign_keys_are_enforced():
    conn = initialize()
    now = now_utc_iso()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO tasks (project_id, flow, status, created_at, updated_at) "
                "VALUES (999, 'A', 'pending', ?, ?)",
                (now, now),
            )
    finally:
        conn.close()


def test_delete_project_cascades_to_tasks():
    conn = initialize()
    try:
        project_id = _insert_project(conn)
        task_id = _insert_task(conn, project_id)
        assert conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()[0] == 1

        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        assert conn.execute(
            "SELECT COUNT(*) FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_review_score_range_and_total_checks():
    conn = initialize()
    now = now_utc_iso()
    try:
        project_id = _insert_project(conn)
        task_id = _insert_task(conn, project_id)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO review_scores ("
                "task_id, round, agent, interface_accuracy, syntax_quality, "
                "requirement_match, total_score, passed, created_at"
                ") VALUES (?, 1, 'reviewer', 11, 0, 0, 11, 0, ?)",
                (task_id, now),
            )
    finally:
        conn.close()
