import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from frontcraft.db import initialize
from frontcraft.delivery import DeliveryBuildError, build_delivery_package


CREATED_AT = "2026-08-17T00:00:00Z"


def _seed_delivery_data(
    conn,
    tmp_path: Path,
    *,
    with_generated_files: bool = True,
    file_exists: bool = True,
    with_test_runs: bool = True,
) -> int:
    cur = conn.execute(
        "INSERT INTO projects (name, directory, stack, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            "demo",
            str(tmp_path / "project" / "generated"),
            "react-ts",
            CREATED_AT,
            CREATED_AT,
        ),
    )
    project_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO tasks ("
        "project_id, flow, status, current_step, input_summary, created_at, updated_at"
        ") VALUES (?, 'A', 'in_progress', 'delivery', ?, ?, ?)",
        (project_id, "demo input", CREATED_AT, CREATED_AT),
    )
    task_id = cur.lastrowid

    if with_generated_files:
        generated_dir = tmp_path / "project" / "generated"
        files = {
            "src/api/client.ts": b"export const client = 1;\n",
            "src/types/api.ts": b"export type Api = unknown;\n",
        }
        for relative_path, content in files.items():
            path = generated_dir / relative_path
            if file_exists:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            conn.execute(
                "INSERT INTO generated_files ("
                "task_id, agent, file_path, content_hash, version, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    "frontend_generator",
                    str(path),
                    hashlib.sha256(content).hexdigest(),
                    "0.1.0",
                    CREATED_AT,
                ),
            )

    conn.execute(
        "INSERT INTO api_endpoints ("
        "task_id, name, method, path, params_json, request_schema_json, "
        "response_schema_json, source_type, warnings, created_at"
        ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            task_id,
            "listItems",
            "GET",
            "/items",
            json.dumps({"parameters": []}),
            None,
            json.dumps({"200": {"schema": {"type": "array"}}}),
            "openapi",
            None,
            CREATED_AT,
        ),
    )

    if with_test_runs:
        test_rows = (
            (
                "tsc",
                "FAIL",
                tmp_path / "old-tsc.md",
                None,
                {"old": True},
                "2026-08-17T00:00:00Z",
            ),
            (
                "tsc",
                "PASS",
                tmp_path / "new-tsc.md",
                None,
                {"new": True},
                "2026-08-17T00:01:00Z",
            ),
            (
                "unit",
                "PASS",
                tmp_path / "unit.md",
                None,
                {"unit": True},
                "2026-08-17T00:02:00Z",
            ),
        )
        for kind, status, report_path, browser, details, created_at in test_rows:
            conn.execute(
                "INSERT INTO test_runs ("
                "task_id, kind, status, report_path, browser, details_json, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    kind,
                    status,
                    str(report_path),
                    browser,
                    json.dumps(details),
                    created_at,
                ),
            )
    return task_id


def test_build_delivery_package_writes_zip_manifest_and_audit(tmp_path):
    conn = initialize()
    try:
        task_id = _seed_delivery_data(conn, tmp_path)
        output_path = tmp_path / "delivery" / "task-delivery.zip"

        result = build_delivery_package(
            conn,
            task_id,
            output_path=output_path,
            now="2026-08-17T02:00:00Z",
        )

        assert result.delivery_path == str(output_path.resolve())
        assert output_path.is_file()
        with zipfile.ZipFile(output_path) as archive:
            assert set(archive.namelist()) == {
                "code/src/api/client.ts",
                "code/src/types/api.ts",
                "docs/interface-guide.md",
                "docs/test-report.md",
                "delivery-manifest.json",
            }
            assert (
                archive.read("code/src/api/client.ts")
                == b"export const client = 1;\n"
            )
            manifest = json.loads(archive.read("delivery-manifest.json"))
            assert manifest["delivery"]["task_id"] == task_id
            assert manifest["delivery"]["project"]["name"] == "demo"
            assert manifest["delivery"]["endpoints"][0]["path"] == "/items"
            assert manifest["delivery"]["delivery_path"] == str(output_path.resolve())

            run_kinds = {
                run["kind"] for run in manifest["delivery"]["test_runs"]
            }
            assert run_kinds == {"tsc", "unit"}
            tsc_run = next(
                run for run in manifest["delivery"]["test_runs"] if run["kind"] == "tsc"
            )
            assert tsc_run["status"] == "PASS"
            assert tsc_run["details"] == {"new": True}
            assert "code/src/api/client.ts" in manifest["delivery"]["archive_entries"]

        task_row = conn.execute(
            "SELECT delivery_path FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        assert task_row["delivery_path"] == str(output_path.resolve())

        audit = conn.execute(
            "SELECT * FROM audit_log WHERE task_id = ? AND stage = 'delivery'",
            (task_id,),
        ).fetchone()
        assert audit is not None
        assert audit["status"] == "PASS"
        assert audit["created_at"] == "2026-08-17T02:00:00Z"
        assert audit["id"] == result.audit_id
        input_summary = json.loads(audit["input_summary"])
        assert input_summary["task_id"] == task_id
        assert input_summary["project_name"] == "demo"
        output_summary = json.loads(audit["output_summary"])
        assert output_summary["delivery_path"] == str(output_path.resolve())
    finally:
        conn.close()


def test_missing_generated_disk_file_fails_without_pollution(tmp_path):
    conn = initialize()
    try:
        task_id = _seed_delivery_data(conn, tmp_path, file_exists=False)
        output_path = tmp_path / "delivery" / "bad.zip"

        with pytest.raises(DeliveryBuildError, match="does not exist"):
            build_delivery_package(conn, task_id, output_path=output_path)

        assert not output_path.exists()
        task_row = conn.execute(
            "SELECT status, delivery_path FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        assert task_row["status"] == "in_progress"
        assert task_row["delivery_path"] is None
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_missing_generated_records_fail_before_writing_zip(tmp_path):
    conn = initialize()
    try:
        task_id = _seed_delivery_data(
            conn,
            tmp_path,
            with_generated_files=False,
        )
        output_path = tmp_path / "delivery" / "bad.zip"

        with pytest.raises(DeliveryBuildError, match="no generated file"):
            build_delivery_package(conn, task_id, output_path=output_path)

        assert not output_path.exists()
        assert conn.execute(
            "SELECT delivery_path FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()["delivery_path"] is None
    finally:
        conn.close()


def test_missing_test_records_fail_without_zip_or_audit(tmp_path):
    conn = initialize()
    try:
        task_id = _seed_delivery_data(
            conn,
            tmp_path,
            with_test_runs=False,
        )
        output_path = tmp_path / "delivery" / "bad.zip"

        with pytest.raises(DeliveryBuildError, match="no test run"):
            build_delivery_package(conn, task_id, output_path=output_path)

        assert not output_path.exists()
        task_row = conn.execute(
            "SELECT status, delivery_path FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        assert task_row["status"] == "in_progress"
        assert task_row["delivery_path"] is None
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_external_single_generated_file_keeps_its_filename_in_zip(tmp_path):
    conn = initialize()
    try:
        task_id = _seed_delivery_data(conn, tmp_path)
        generated = conn.execute(
            "SELECT id FROM generated_files WHERE task_id = ? ORDER BY id",
            (task_id,),
        ).fetchall()
        conn.execute("DELETE FROM generated_files WHERE id = ?", (generated[1]["id"],))

        external_file = tmp_path / "external" / "client.ts"
        external_file.parent.mkdir(parents=True)
        external_file.write_text("export const external = true;\n", encoding="utf-8")
        conn.execute(
            "UPDATE generated_files SET file_path = ? WHERE id = ?",
            (str(external_file), generated[0]["id"]),
        )
        conn.execute(
            "UPDATE projects SET directory = ? WHERE id = ("
            "SELECT project_id FROM tasks WHERE id = ?)",
            (str(tmp_path / "project-root"), task_id),
        )

        output_path = tmp_path / "delivery" / "external.zip"
        build_delivery_package(conn, task_id, output_path=output_path)

        with zipfile.ZipFile(output_path) as archive:
            assert "code/client.ts" in archive.namelist()
            assert archive.read("code/client.ts") == external_file.read_bytes()
    finally:
        conn.close()


def test_audit_write_failure_removes_new_zip_and_rolls_back_task(tmp_path):
    conn = initialize()
    try:
        task_id = _seed_delivery_data(conn, tmp_path)
        conn.execute(
            "CREATE TRIGGER reject_delivery_audit BEFORE INSERT ON audit_log "
            "WHEN NEW.stage = 'delivery' BEGIN "
            "SELECT RAISE(ABORT, 'audit rejected'); END"
        )
        output_path = tmp_path / "delivery" / "failed.zip"

        with pytest.raises(Exception, match="audit rejected"):
            build_delivery_package(conn, task_id, output_path=output_path)

        assert not output_path.exists()
        assert conn.execute(
            "SELECT delivery_path FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()["delivery_path"] is None
        assert conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE task_id = ?", (task_id,)
        ).fetchone()[0] == 0
    finally:
        conn.close()
