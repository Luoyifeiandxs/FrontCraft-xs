import json
import subprocess

from frontcraft.core.api_parser import parse_api_document
from frontcraft.core.frontend_generator import generate_frontend
from frontcraft.core.test_runner import (
    KIND_SMOKE,
    KIND_TSC,
    KIND_UNIT,
    STATUS_FAIL,
    STATUS_PASS,
    STATUS_SKIPPED,
    _render_vitest_spec,
    run_basic_tests,
)
from frontcraft.db import initialize, now_utc_iso


OPENAPI_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Test API", "version": "1.0.0"},
  "paths": {
    "/items": {
      "get": {
        "operationId": "listItems",
        "responses": {
          "200": {
            "description": "ok",
            "content": {
              "application/json": {
                "schema": {"type": "object"}
              }
            }
          }
        }
      }
    },
    "/items/{id}": {
      "delete": {
        "operationId": "deleteItem",
        "parameters": [
          {"name": "id", "in": "path", "required": true, "schema": {"type": "string"}}
        ],
        "responses": {"200": {"description": "deleted"}}
      }
    }
  }
}"""


def _parsed_document():
    return parse_api_document(OPENAPI_JSON, source_type="openapi")


def _create_task(conn):
    now = now_utc_iso()
    cur = conn.execute(
        "INSERT INTO projects (name, directory, created_at, updated_at) "
        "VALUES (?, ?, ?, ?)",
        ("test-runner", "C:/projects/test-runner", now, now),
    )
    project_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO tasks (project_id, flow, status, created_at, updated_at) "
        "VALUES (?, 'A', 'pending', ?, ?)",
        (project_id, now, now),
    )
    return cur.lastrowid


def _fake_tools(monkeypatch):
    tools = {
        "node": "C:/node/node.exe",
        "npm": "C:/node/npm.cmd",
        "npx": "C:/node/npx.cmd",
    }
    monkeypatch.setattr(
        "frontcraft.core.test_runner._discover_tools",
        lambda: dict(tools),
    )
    return tools


def _fake_subprocess(monkeypatch, calls=None):
    captured = calls if calls is not None else []

    def fake_run(command, **kwargs):
        captured.append(list(command))
        if command and command[-1] == "--version":
            return subprocess.CompletedProcess(
                command,
                0,
                "v24.0.0" if "node" in command[0] else "11.0.0",
                "",
            )
        return subprocess.CompletedProcess(command, 0, "ok", "")

    monkeypatch.setattr(
        "frontcraft.core.test_runner.subprocess.run",
        fake_run,
    )
    return captured


def _run_rows(result):
    return {run.kind: run for run in result.runs}


def test_run_basic_tests_writes_report_and_test_runs(tmp_path, monkeypatch):
    _fake_tools(monkeypatch)
    calls = _fake_subprocess(monkeypatch)
    monkeypatch.setattr(
        "frontcraft.core.test_runner._find_edge_browser",
        lambda: tmp_path / "fake-msedge.exe",
    )

    conn = initialize()
    try:
        task_id = _create_task(conn)
        result = run_basic_tests(
            _parsed_document(),
            tmp_path / "generated",
            conn=conn,
            task_id=task_id,
            report_path=tmp_path / "reports" / "task6-report.md",
            install_timeout_seconds=30.0,
            timeout_seconds=30.0,
        )

        rows = _run_rows(result)
        assert result.overall_status == "PASS"
        assert {rows[KIND_TSC].status, rows[KIND_UNIT].status, rows[KIND_SMOKE].status} == {
            STATUS_PASS
        }
        assert result.report_path.endswith("task6-report.md")
        assert (tmp_path / "reports" / "task6-report.md").is_file()
        assert not (tmp_path / "generated" / "package.json").exists()
        assert not (tmp_path / "generated" / "node_modules").exists()

        db_runs = conn.execute(
            "SELECT kind, status, details_json FROM test_runs WHERE task_id = ? "
            "ORDER BY kind",
            (task_id,),
        ).fetchall()
        assert [row["kind"] for row in db_runs] == sorted(
            [KIND_TSC, KIND_UNIT, KIND_SMOKE]
        )
        assert all(row["status"] == STATUS_PASS for row in db_runs)
        tsc_row = next(row for row in db_runs if row["kind"] == KIND_TSC)
        details = json.loads(tsc_row["details_json"])
        assert "tsc --noEmit --strict" in " ".join(details["command"])
        assert any("playwright test" in " ".join(command) for command in calls)
    finally:
        conn.close()


def test_smoke_is_skipped_honestly_without_edge(tmp_path, monkeypatch):
    _fake_tools(monkeypatch)
    calls = _fake_subprocess(monkeypatch)
    monkeypatch.setattr(
        "frontcraft.core.test_runner._find_edge_browser",
        lambda: None,
    )

    result = run_basic_tests(
        _parsed_document(),
        tmp_path / "generated",
        report_path=tmp_path / "reports" / "task6-report.md",
        install_timeout_seconds=30.0,
        timeout_seconds=30.0,
    )

    rows = _run_rows(result)
    assert result.overall_status == "PARTIAL"
    assert rows[KIND_TSC].status == STATUS_PASS
    assert rows[KIND_UNIT].status == STATUS_PASS
    assert rows[KIND_SMOKE].status == STATUS_SKIPPED
    assert "Edge executable not found" in rows[KIND_SMOKE].details["reason"]
    assert not any("playwright test" in " ".join(command) for command in calls)


def test_failing_vitest_marks_overall_and_persisted_run_as_fail(
    tmp_path,
    monkeypatch,
):
    _fake_tools(monkeypatch)
    calls = _fake_subprocess(monkeypatch)

    def fake_run(command, **kwargs):
        calls.append(list(command))
        if command and "vitest" in command:
            return subprocess.CompletedProcess(command, 2, "unit failed", "boom")
        if command and command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, "v24.0.0", "")
        return subprocess.CompletedProcess(command, 0, "ok", "")

    monkeypatch.setattr(
        "frontcraft.core.test_runner.subprocess.run",
        fake_run,
    )
    monkeypatch.setattr(
        "frontcraft.core.test_runner._find_edge_browser",
        lambda: tmp_path / "fake-msedge.exe",
    )

    conn = initialize()
    try:
        task_id = _create_task(conn)
        result = run_basic_tests(
            _parsed_document(),
            tmp_path / "generated",
            conn=conn,
            task_id=task_id,
            report_path=tmp_path / "task6-report.md",
            install_timeout_seconds=30.0,
            timeout_seconds=30.0,
        )

        rows = _run_rows(result)
        assert result.overall_status == "FAIL"
        assert rows[KIND_UNIT].status == STATUS_FAIL
        assert "boom" in rows[KIND_UNIT].details["stderr"]
        row = conn.execute(
            "SELECT status, details_json FROM test_runs "
            "WHERE task_id = ? AND kind = ?",
            (task_id, KIND_UNIT),
        ).fetchone()
        assert row["status"] == STATUS_FAIL
        assert json.loads(row["details_json"])["stderr"] == "boom"
    finally:
        conn.close()


def test_conn_and_task_id_must_be_paired(tmp_path, monkeypatch):
    _fake_tools(monkeypatch)
    _fake_subprocess(monkeypatch)

    try:
        run_basic_tests(
            _parsed_document(),
            tmp_path / "generated",
            conn=object(),
            task_id=None,
        )
    except ValueError as exc:
        assert "conn and task_id" in str(exc)
    else:
        raise AssertionError("expected conn/task_id pairing error")


def test_vitest_spec_imports_generated_client_and_mock_handler(tmp_path):
    document = _parsed_document()
    result = generate_frontend(document, tmp_path / "generated")

    content = _render_vitest_spec(document, result)

    assert "listItems," in content
    assert "deleteItem," in content
    assert "handleMockRequest" in content
    assert "routes listItems through mock fetch" in content
    assert "routes deleteItem through mock fetch" in content
