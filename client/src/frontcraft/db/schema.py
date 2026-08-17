"""Idempotent SQLite schema definition for FrontCraft-xs."""

from __future__ import annotations

from collections.abc import Sequence

TABLES: tuple[str, ...] = (
    "projects",
    "tasks",
    "api_endpoints",
    "generated_files",
    "review_scores",
    "snapshots",
    "test_runs",
    "audit_log",
    "compatibility_reports",
)


def _create_table(name: str, ddl: str) -> str:
    return f"CREATE TABLE IF NOT EXISTS {name} ({ddl})"


SCHEMA_TABLES: tuple[str, ...] = (
    _create_table(
        "projects",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        directory TEXT NOT NULL UNIQUE,
        stack TEXT NOT NULL DEFAULT 'react-ts',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "tasks",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        flow TEXT NOT NULL CHECK(flow IN ('A', 'B', 'C')),
        status TEXT NOT NULL DEFAULT 'pending',
        current_step TEXT,
        input_summary TEXT,
        delivery_path TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "api_endpoints",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        name TEXT,
        method TEXT NOT NULL
            CHECK(method IN ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'HEAD')),
        path TEXT NOT NULL,
        params_json TEXT,
        request_schema_json TEXT,
        response_schema_json TEXT,
        source_type TEXT NOT NULL DEFAULT 'openapi',
        warnings TEXT,
        created_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "generated_files",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        agent TEXT NOT NULL,
        file_path TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        version TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(task_id, file_path, version)
        """,
    ),
    _create_table(
        "review_scores",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        round INTEGER NOT NULL DEFAULT 1,
        agent TEXT NOT NULL,
        interface_accuracy INTEGER NOT NULL
            CHECK(interface_accuracy BETWEEN 0 AND 10),
        syntax_quality INTEGER NOT NULL
            CHECK(syntax_quality BETWEEN 0 AND 10),
        requirement_match INTEGER NOT NULL
            CHECK(requirement_match BETWEEN 0 AND 10),
        total_score INTEGER NOT NULL CHECK(total_score BETWEEN 0 AND 30),
        passed INTEGER NOT NULL DEFAULT 0 CHECK(passed IN (0, 1)),
        reason TEXT,
        created_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "snapshots",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        path TEXT NOT NULL,
        restore_command TEXT,
        created_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "test_runs",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        report_path TEXT,
        browser TEXT,
        details_json TEXT,
        created_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "audit_log",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        agent TEXT,
        stage TEXT,
        input_summary TEXT,
        output_summary TEXT,
        duration_ms INTEGER,
        status TEXT,
        error TEXT,
        created_at TEXT NOT NULL
        """,
    ),
    _create_table(
        "compatibility_reports",
        """
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        check_date TEXT NOT NULL,
        risk_level TEXT NOT NULL
            CHECK(risk_level IN ('low', 'medium', 'high')),
        findings TEXT,
        status TEXT NOT NULL DEFAULT 'open'
            CHECK(status IN ('open', 'resolved', 'ignored')),
        created_at TEXT NOT NULL
        """,
    ),
)


SCHEMA_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_tasks_project_id ON tasks(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_flow ON tasks(flow)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_api_endpoints_task_id ON api_endpoints(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_api_endpoints_path ON api_endpoints(path)",
    "CREATE INDEX IF NOT EXISTS idx_api_endpoints_method ON api_endpoints(method)",
    "CREATE INDEX IF NOT EXISTS idx_generated_files_task_id ON generated_files(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_generated_files_version ON generated_files(version)",
    "CREATE INDEX IF NOT EXISTS idx_review_scores_task_id ON review_scores(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_snapshots_task_id ON snapshots(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_test_runs_task_id ON test_runs(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_log_task_id ON audit_log(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_audit_log_created_at ON audit_log(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_compat_reports_project_id "
    "ON compatibility_reports(project_id)",
)


SCHEMA_DDL: tuple[str, ...] = SCHEMA_TABLES + SCHEMA_INDEXES


def create_all(conn) -> None:
    """Create every table and index. Safe to call repeatedly."""
    for statement in SCHEMA_DDL:
        conn.execute(statement)
