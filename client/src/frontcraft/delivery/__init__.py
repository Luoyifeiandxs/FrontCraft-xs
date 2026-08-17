"""FrontCraft-xs delivery package builder.

The module reads a task's persisted records from SQLite, reads the generated
files from their recorded absolute disk paths, and writes a verifiable zip
package containing the final code, interface guide, test report, and manifest.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from frontcraft.db.clock import now_utc_iso

PathLike = str | Path

STAGE = "delivery"
STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_SKIPPED = "SKIPPED"


class DeliveryBuildError(RuntimeError):
    """Raised when a task cannot produce a valid delivery zip."""


@dataclass(frozen=True, slots=True)
class DeliveryGeneratedFile:
    """One generated file included in the delivery archive."""

    db_id: int
    source_path: str
    zip_path: str
    agent: str
    version: str
    content_hash: str


@dataclass(frozen=True, slots=True)
class DeliveryTestRun:
    """Latest persisted test result for one test kind."""

    db_id: int
    kind: str
    status: str
    report_path: str | None
    browser: str | None
    details: dict[str, Any]
    created_at: str


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """Structured result returned by :func:`build_delivery_package`."""

    task_id: int
    project_id: int
    project_name: str
    project_directory: str
    task_flow: str
    task_status: str
    delivery_path: str
    created_at: str
    duration_ms: int
    endpoints: tuple[dict[str, Any], ...]
    generated_files: tuple[DeliveryGeneratedFile, ...]
    test_runs: tuple[DeliveryTestRun, ...]
    audit_id: int
    manifest: dict[str, Any]


def build_delivery_package(
    conn,
    task_id: int,
    output_path: PathLike | None = None,
    now: str | None = None,
) -> DeliveryResult:
    """Build the task's delivery zip and persist the delivery audit record.

    The call fails before writing anything when the task, project, generated
    files, or latest test runs are missing. Generated files are read from the
    absolute paths recorded in ``generated_files``; a missing file is fatal.
    """
    start = time.monotonic()
    created_at = now or now_utc_iso()

    task = _require_row(
        conn,
        "SELECT * FROM tasks WHERE id = ?",
        (task_id,),
        f"task {task_id} not found",
    )
    project_id = int(task["project_id"])
    project = _require_row(
        conn,
        "SELECT * FROM projects WHERE id = ?",
        (project_id,),
        f"project {project_id} not found for task {task_id}",
    )

    endpoints = tuple(
        _endpoint_manifest(row)
        for row in conn.execute(
            "SELECT * FROM api_endpoints WHERE task_id = ? "
            "ORDER BY id",
            (task_id,),
        ).fetchall()
    )

    generated_files = _select_latest_generated_files(conn, task_id)
    if not generated_files:
        raise DeliveryBuildError(
            f"task {task_id} has no generated file records"
        )
    for generated_file in generated_files:
        _require_disk_file(generated_file["file_path"])

    test_runs = _select_latest_test_runs(conn, task_id)
    if not test_runs:
        raise DeliveryBuildError(
            f"task {task_id} has no test run records"
        )

    resolved_output = _resolve_output_path(output_path, project["directory"], task_id)
    zip_paths = _zip_paths(generated_files, project["directory"])
    generated_files = tuple(
        DeliveryGeneratedFile(
            db_id=generated_file["id"],
            source_path=str(Path(generated_file["file_path"]).resolve()),
            zip_path=zip_paths[index],
            agent=generated_file["agent"],
            version=generated_file["version"],
            content_hash=generated_file["content_hash"],
        )
        for index, generated_file in enumerate(generated_files)
    )

    duration_ms = _elapsed_ms(start)
    input_summary = json.dumps(
        {
            "task_id": task_id,
            "project_id": project_id,
            "project_name": project["name"],
            "endpoint_count": len(endpoints),
            "generated_file_count": len(generated_files),
            "test_run_kinds": [run.kind for run in test_runs],
            "output_path": str(resolved_output),
        },
        ensure_ascii=True,
        sort_keys=True,
    )
    manifest = _build_manifest(
        task=task,
        project=project,
        endpoints=endpoints,
        generated_files=generated_files,
        test_runs=test_runs,
        delivery_path=str(resolved_output),
        created_at=created_at,
        duration_ms=duration_ms,
        input_summary=input_summary,
    )
    output_summary = json.dumps(
        {
            "delivery_path": str(resolved_output),
            "created_at": created_at,
            "zip_entries": list(manifest["delivery"]["archive_entries"]),
            "generated_files": [entry["zip_path"] for entry in manifest["delivery"]["generated_files"]],
            "test_run_kinds": [run.kind for run in test_runs],
        },
        ensure_ascii=True,
        sort_keys=True,
    )

    audit_id = _write_package_and_audit(
        conn,
        task_id=task_id,
        output_path=resolved_output,
        generated_files=generated_files,
        manifest=manifest,
        input_summary=input_summary,
        output_summary=output_summary,
        duration_ms=duration_ms,
        created_at=created_at,
    )

    return DeliveryResult(
        task_id=task_id,
        project_id=project_id,
        project_name=project["name"],
        project_directory=project["directory"],
        task_flow=task["flow"],
        task_status=task["status"],
        delivery_path=str(resolved_output),
        created_at=created_at,
        duration_ms=duration_ms,
        endpoints=endpoints,
        generated_files=generated_files,
        test_runs=test_runs,
        audit_id=audit_id,
        manifest=manifest,
    )


def _require_row(conn, sql: str, params: tuple[Any, ...], message: str):
    row = conn.execute(sql, params).fetchone()
    if row is None:
        raise DeliveryBuildError(message)
    return row


def _select_latest_generated_files(conn, task_id: int) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM generated_files WHERE task_id = ? "
        "ORDER BY file_path COLLATE NOCASE, created_at DESC, id DESC",
        (task_id,),
    ).fetchall()
    selected: list[sqlite3.Row] = []
    seen: set[str] = set()
    for row in rows:
        source = row["file_path"]
        if not os.path.isabs(source):
            raise DeliveryBuildError(
                "generated file path must be absolute: " + str(source)
            )
        key = os.path.normcase(os.path.abspath(source))
        if key in seen:
            continue
        seen.add(key)
        selected.append(row)
    return selected


def _select_latest_test_runs(conn, task_id: int) -> tuple[DeliveryTestRun, ...]:
    rows = conn.execute(
        "SELECT * FROM test_runs WHERE task_id = ? "
        "ORDER BY kind",
        (task_id,),
    ).fetchall()
    latest_by_kind: dict[str, sqlite3.Row] = {}
    for row in rows:
        kind = row["kind"]
        current = latest_by_kind.get(kind)
        if current is None or _is_newer(row, current):
            latest_by_kind[kind] = row
    return tuple(
        DeliveryTestRun(
            db_id=int(row["id"]),
            kind=row["kind"],
            status=row["status"],
            report_path=row["report_path"],
            browser=row["browser"],
            details=_json_object(row["details_json"]),
            created_at=row["created_at"],
        )
        for kind in sorted(latest_by_kind)
        for row in [latest_by_kind[kind]]
    )


def _is_newer(candidate: sqlite3.Row, current: sqlite3.Row) -> bool:
    candidate_key = (candidate["created_at"] or "", candidate["id"])
    current_key = (current["created_at"] or "", current["id"])
    return candidate_key > current_key


def _require_disk_file(source_path: str) -> None:
    path = Path(source_path)
    if not path.is_file():
        raise DeliveryBuildError(
            "generated file does not exist: " + str(path)
        )


def _resolve_output_path(
    output_path: PathLike | None,
    project_directory: str,
    task_id: int,
) -> Path:
    if output_path is None:
        candidate = (
            Path(project_directory)
            / "delivery"
            / f"task-{task_id}-delivery.zip"
        )
    else:
        candidate = Path(output_path)
    resolved = candidate.resolve()
    if resolved.exists() and resolved.is_dir():
        raise DeliveryBuildError("delivery output path is a directory")
    return resolved


def _zip_paths(
    generated_files: list[sqlite3.Row],
    project_directory: str,
) -> list[str]:
    sources = [
        str(Path(row["file_path"]).resolve())
        for row in generated_files
    ]
    project_root = Path(project_directory).resolve()
    if all(_is_within(Path(source), project_root) for source in sources):
        archive_root = project_root
    else:
        archive_root = _common_parent(sources)
    paths: list[str] = []
    for source in sources:
        try:
            relative = Path(source).relative_to(archive_root).as_posix()
        except ValueError as exc:
            raise DeliveryBuildError(
                "cannot map generated file into delivery zip: " + source
            ) from exc
        paths.append(str(PurePosixPath("code") / relative))
    if len(set(paths)) != len(paths):
        raise DeliveryBuildError(
            "generated file records produce duplicate zip paths"
        )
    return paths


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _common_parent(sources: list[str]) -> Path:
    try:
        common = os.path.commonpath(sources)
    except ValueError as exc:
        raise DeliveryBuildError(
            "generated files must share a common disk location"
        ) from exc
    common_path = Path(common).resolve()
    if common_path.is_file():
        return common_path.parent
    return common_path


def _endpoint_manifest(row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "method": row["method"],
        "path": row["path"],
        "params": _json_object(row["params_json"]),
        "request_schema": _json_object(row["request_schema_json"]),
        "response_schema": _json_object(row["response_schema_json"]),
        "source_type": row["source_type"],
        "source_path": row["source_path"],
        "warnings": row["warnings"],
        "created_at": row["created_at"],
    }


def _json_object(raw: Any) -> Any:
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


def _build_manifest(
    *,
    task,
    project,
    endpoints: tuple[dict[str, Any], ...],
    generated_files: tuple[DeliveryGeneratedFile, ...],
    test_runs: tuple[DeliveryTestRun, ...],
    delivery_path: str,
    created_at: str,
    duration_ms: int,
    input_summary: str,
) -> dict[str, Any]:
    code_entries = [
        {
            "db_id": generated.db_id,
            "source_path": generated.source_path,
            "zip_path": generated.zip_path,
            "agent": generated.agent,
            "version": generated.version,
            "content_hash": generated.content_hash,
        }
        for generated in generated_files
    ]
    test_entries = [
        {
            "db_id": run.db_id,
            "kind": run.kind,
            "status": run.status,
            "report_path": run.report_path,
            "browser": run.browser,
            "details": run.details,
            "created_at": run.created_at,
        }
        for run in test_runs
    ]
    archive_entries = [
        generated.zip_path for generated in generated_files
    ] + [
        "docs/interface-guide.md",
        "docs/test-report.md",
        "delivery-manifest.json",
    ]
    return {
        "format_version": 1,
        "delivery": {
            "task_id": int(task["id"]),
            "project_id": int(project["id"]),
            "project": {
                "name": project["name"],
                "directory": project["directory"],
                "stack": project["stack"],
            },
            "task": {
                "flow": task["flow"],
                "status": task["status"],
                "input_summary": task["input_summary"],
                "created_at": task["created_at"],
                "updated_at": task["updated_at"],
            },
            "created_at": created_at,
            "duration_ms": duration_ms,
            "delivery_path": delivery_path,
            "input_summary_json": input_summary,
            "endpoints": list(endpoints),
            "generated_files": code_entries,
            "test_runs": test_entries,
            "archive_entries": archive_entries,
        },
        "audit": {
            "stage": STAGE,
            "status": STATUS_PASS,
        },
    }


def _write_package_and_audit(
    conn,
    *,
    task_id: int,
    output_path: Path,
    generated_files: tuple[DeliveryGeneratedFile, ...],
    manifest: dict[str, Any],
    input_summary: str,
    output_summary: str,
    duration_ms: int,
    created_at: str,
) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    backup_path: Path | None = None
    in_transaction = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        in_transaction = True
        conn.execute(
            "UPDATE tasks SET delivery_path = ?, updated_at = ? WHERE id = ?",
            (str(output_path), created_at, task_id),
        )

        fd, temp_name = tempfile.mkstemp(
            prefix=output_path.name + ".",
            suffix=".tmp",
            dir=str(output_path.parent),
        )
        os.close(fd)
        temp_path = Path(temp_name)

        with zipfile.ZipFile(
            temp_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
        ) as archive:
            for generated in generated_files:
                archive.write(
                    generated.source_path,
                    arcname=generated.zip_path,
                )
            archive.writestr(
                "docs/interface-guide.md",
                _render_interface_guide(manifest),
            )
            archive.writestr(
                "docs/test-report.md",
                _render_test_report(manifest),
            )
            archive.writestr(
                "delivery-manifest.json",
                json.dumps(manifest, ensure_ascii=True, indent=2) + "\n",
            )

        if output_path.exists():
            backup_fd, backup_name = tempfile.mkstemp(
                prefix=output_path.name + ".",
                suffix=".bak",
                dir=str(output_path.parent),
            )
            os.close(backup_fd)
            backup_path = Path(backup_name)
            shutil.copy2(output_path, backup_path)
        os.replace(temp_path, output_path)
        temp_path = None

        cursor = conn.execute(
            "INSERT INTO audit_log ("
            "task_id, agent, stage, input_summary, output_summary, "
            "duration_ms, status, error, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                STAGE,
                STAGE,
                input_summary,
                output_summary,
                duration_ms,
                STATUS_PASS,
                None,
                created_at,
            ),
        )
        audit_id = int(cursor.lastrowid)
        conn.execute("COMMIT")
        in_transaction = False
        if backup_path is not None:
            backup_path.unlink(missing_ok=True)
            backup_path = None
        return audit_id
    except BaseException:
        if in_transaction:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        if backup_path is not None:
            if output_path.exists():
                shutil.copy2(backup_path, output_path)
            backup_path.unlink(missing_ok=True)
        elif output_path.exists():
            output_path.unlink(missing_ok=True)
        raise


def _render_interface_guide(manifest: dict[str, Any]) -> str:
    delivery = manifest["delivery"]
    lines = [
        "# Interface Integration Guide",
        "",
        f"- Task: {delivery['task_id']}",
        f"- Project: {delivery['project']['name']}",
        f"- Flow: {delivery['task']['flow']}",
        f"- Delivery time: {delivery['created_at']}",
        "",
        "## Endpoints",
        "",
        "| Method | Path | Name |",
        "| --- | --- | --- |",
    ]
    for endpoint in delivery["endpoints"]:
        name = endpoint.get("name") or "-"
        lines.append(f"| {endpoint['method']} | {endpoint['path']} | {name} |")
    lines.extend(
        [
            "",
            "## Generated Files",
            "",
            "The files under `code/` are the generated React + TypeScript API layer.",
            "",
        ]
    )
    lines.extend(f"- `{entry['zip_path']}`" for entry in delivery["generated_files"])
    lines.extend(
        [
            "",
            "## Integration Steps",
            "",
            "1. Copy the files under `code/` into the target frontend project.",
            "2. Keep `src/api/index.ts` as the public entry point.",
            "3. Check `src/mocks/` for mock handlers used by the generated tests.",
            "4. Refer to `test-report.md` and `delivery-manifest.json` for exact runs and hashes.",
            "",
        ]
    )
    return "\n".join(lines)


def _render_test_report(manifest: dict[str, Any]) -> str:
    delivery = manifest["delivery"]
    runs = delivery["test_runs"]
    statuses = {run["status"] for run in runs}
    if STATUS_FAIL in statuses:
        overall = "FAIL"
    elif STATUS_SKIPPED in statuses:
        overall = "PARTIAL"
    else:
        overall = "PASS"
    lines = [
        "# Basic Test Report",
        "",
        f"- Task: {delivery['task_id']}",
        f"- Project: {delivery['project']['name']}",
        f"- Overall: {overall}",
        f"- Created: {delivery['created_at']}",
        "",
        "## Latest Test Runs",
        "",
        "| Kind | Status | Browser | Report Path |",
        "| --- | --- | --- | --- |",
    ]
    for run in runs:
        lines.append(
            f"| {run['kind']} | {run['status']} | "
            f"{run['browser'] or '-'} | {run['report_path'] or '-'} |"
        )
    lines.extend(
        [
            "",
            "## Details",
            "",
        ]
    )
    for run in runs:
        lines.extend(
            [
                f"### {run['kind']} ({run['status']})",
                "",
                "```json",
                json.dumps(run["details"], ensure_ascii=True, indent=2),
                "```",
                "",
            ]
        )
    return "\n".join(lines)


def _elapsed_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


__all__ = [
    "DeliveryBuildError",
    "DeliveryGeneratedFile",
    "DeliveryResult",
    "DeliveryTestRun",
    "STAGE",
    "STATUS_FAIL",
    "STATUS_PASS",
    "STATUS_SKIPPED",
    "build_delivery_package",
]
