"""A-flow integration coverage from documented input to delivery zip."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import zipfile

import pytest

from frontcraft.core.api_parser import parse_and_save
from frontcraft.core.test_runner import STATUS_PASS, run_basic_tests
from frontcraft.db import initialize
from frontcraft.delivery import build_delivery_package


OPENAPI = {
    "openapi": "3.0.0",
    "info": {"title": "Inventory", "version": "1.0.0"},
    "paths": {
        "/items": {
            "get": {
                "operationId": "listItems",
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {"type": "array", "items": {"type": "object"}}
                            }
                        },
                    }
                },
            }
        }
    },
}

POSTMAN = {
    "info": {"name": "Inventory", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
    "item": [
        {
            "name": "list items",
            "request": {
                "method": "GET",
                "url": {"raw": "https://example.test/items", "path": ["items"]},
            },
        }
    ],
}

MARKDOWN = """# Inventory API\n\n## GET /items\n\nReturns all items.\n"""


def _patch_node_tools(monkeypatch, tmp_path):
    tools = {
        "node": str(tmp_path / "node.exe"),
        "npm": str(tmp_path / "npm.cmd"),
        "npx": str(tmp_path / "npx.cmd"),
    }
    monkeypatch.setattr(
        "frontcraft.core.test_runner._discover_tools", lambda: dict(tools)
    )
    monkeypatch.setattr(
        "frontcraft.core.test_runner._find_edge_browser",
        lambda: tmp_path / "msedge.exe",
    )

    def fake_run(command, **_kwargs):
        if command and command[-1] == "--version":
            text = "v24.0.0" if command[0] == tools["node"] else "11.0.0"
            return subprocess.CompletedProcess(command, 0, text, "")
        return subprocess.CompletedProcess(command, 0, "ok", "")

    monkeypatch.setattr("frontcraft.core.test_runner.subprocess.run", fake_run)


@pytest.mark.parametrize(
    ("content", "source_type"),
    [(OPENAPI, "openapi"), (POSTMAN, "postman"), (MARKDOWN, "markdown")],
    ids=["openapi", "postman", "markdown"],
)
def test_a_flow_parses_generates_tests_and_delivers_zip(
    tmp_path, monkeypatch, content, source_type
):
    _patch_node_tools(monkeypatch, tmp_path)
    conn = initialize()
    try:
        project_dir = tmp_path / "project"
        project_id = conn.execute(
            "INSERT INTO projects (name, directory, stack, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("inventory", str(project_dir), "react-ts", "2026-08-17T00:00:00Z", "2026-08-17T00:00:00Z"),
        ).lastrowid
        task_id = conn.execute(
            "INSERT INTO tasks (project_id, flow, status, current_step, input_summary, created_at, updated_at) "
            "VALUES (?, 'A', 'in_progress', 'input', ?, ?, ?)",
            (project_id, f"{source_type} fixture", "2026-08-17T00:00:00Z", "2026-08-17T00:00:00Z"),
        ).lastrowid

        document = parse_and_save(conn, content, task_id, source_type=source_type)
        result = run_basic_tests(
            document,
            project_dir / "generated",
            conn=conn,
            task_id=task_id,
            report_path=project_dir / "reports" / "basic-test-report.md",
            now="2026-08-17T00:01:00Z",
            timeout_seconds=30.0,
            install_timeout_seconds=30.0,
        )
        delivery = build_delivery_package(
            conn,
            task_id,
            output_path=project_dir / "delivery" / f"{source_type}.zip",
            now="2026-08-17T00:02:00Z",
        )

        assert document.endpoints
        assert result.overall_status == "PASS"
        assert {run.status for run in result.runs} == {STATUS_PASS}
        assert Path(delivery.delivery_path).is_file()
        with zipfile.ZipFile(delivery.delivery_path) as archive:
            names = set(archive.namelist())
            assert "docs/interface-guide.md" in names
            assert "docs/test-report.md" in names
            assert "delivery-manifest.json" in names
            assert any(name.startswith("code/") for name in names)
            manifest = json.loads(archive.read("delivery-manifest.json"))
            assert manifest["delivery"]["task_id"] == task_id
            assert manifest["delivery"]["endpoints"]

        audit = conn.execute(
            "SELECT status FROM audit_log WHERE task_id = ? AND stage = 'delivery'",
            (task_id,),
        ).fetchone()
        assert audit["status"] == "PASS"
    finally:
        conn.close()
