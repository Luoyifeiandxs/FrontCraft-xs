"""Subprocess-backed mock test runner for generated frontends.

The runner always starts from the deterministic ``generate_frontend`` output,
creates an ephemeral Node project outside the caller's repository, and runs a
real TypeScript type check, Vitest unit tests, and a Playwright Edge smoke
test. The Node tests stub ``fetch`` and route generated API client calls to the
generated mock handlers, so no real API or dsh runtime is started.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frontcraft.core.api_parser import ApiEndpoint, ParsedApiDocument
from frontcraft.core.frontend_generator import (
    CLIENT_FILE,
    FrontendGenerationResult,
    GeneratedFile,
    generate_frontend,
    save_generated_files,
)
from frontcraft.db.clock import now_utc_iso

PathLike = str | Path

KIND_TSC = "tsc"
KIND_UNIT = "unit"
KIND_SMOKE = "smoke"

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_SKIPPED = "SKIPPED"
OVERALL_PASS = "PASS"
OVERALL_PARTIAL = "PARTIAL"
OVERALL_FAIL = "FAIL"

BROWSER_EDGE = "msedge"

_FN_RE = re.compile(
    r"^export function ([A-Za-z_$][A-Za-z0-9_$]*)\(.*$",
    re.MULTILINE,
)
_PARAMS_INTERFACE_RE = re.compile(
    r"export interface ([A-Za-z_$][A-Za-z0-9_$]*)Params \{(.*?)\n\}",
    re.DOTALL,
)
_PATH_PARAM_RE = re.compile(r"\{\{([^}]+)\}\}|\{([^}]+)\}")


@dataclass(frozen=True, slots=True)
class TestRunResult:
    """One persisted test-run record and its details."""

    kind: str
    status: str
    report_path: str
    browser: str | None
    details: dict[str, Any]
    created_at: str
    row_id: int | None = None


@dataclass(frozen=True, slots=True)
class BasicTestResult:
    """Structured result returned by :func:`run_basic_tests`."""

    output_dir: str
    report_path: str
    overall_status: str
    runs: tuple[TestRunResult, ...]
    created_at: str
    node_version: str | None = None
    npm_version: str | None = None
    edge_path: str | None = None


def run_basic_tests(
    document: ParsedApiDocument,
    output_dir: PathLike,
    conn=None,
    task_id: int | None = None,
    *,
    report_path: PathLike | None = None,
    now: str | None = None,
    timeout_seconds: float = 120.0,
    install_timeout_seconds: float = 600.0,
    smoke: bool = True,
    keep_work_dir: bool = False,
) -> BasicTestResult:
    """Generate the frontend, run the mock Node test suite, and persist results.

    ``conn`` and ``task_id`` must be supplied together. When they are supplied,
    generated files are saved through the existing generation persistence API
    and each test class is written to ``test_runs``.
    """
    if (conn is None) != (task_id is None):
        raise ValueError("conn and task_id must be provided together")
    if not isinstance(document, ParsedApiDocument):
        raise TypeError("document must be a ParsedApiDocument")

    created_at = now or now_utc_iso()
    result = generate_frontend(document, output_dir)
    if conn is not None and task_id is not None:
        save_generated_files(conn, result, task_id)

    tools = _discover_tools()
    resolved_report = Path(
        report_path or Path(output_dir).resolve() / "test-report.md"
    ).resolve()
    resolved_report.parent.mkdir(parents=True, exist_ok=True)

    node_version = _tool_version(tools.get("node"))
    npm_version = _tool_version(tools.get("npm"))
    edge_path = _find_edge_browser() if smoke else None

    work_dir = tempfile.TemporaryDirectory(prefix="frontcraft-task6-")
    try:
        project_dir = Path(work_dir.name)
        _write_generated_files(project_dir, result.files)
        _write_support_files(project_dir, document, result)

        setup = _run_install(
            project_dir,
            tools,
            timeout_seconds=install_timeout_seconds,
        )
        runs = _run_test_steps(
            project_dir,
            tools,
            resolved_report,
            created_at,
            timeout_seconds=timeout_seconds,
            edge_path=edge_path,
        )

        persisted_runs = _persist_runs(conn, task_id, runs, created_at)
        overall = _overall_status(persisted_runs)
        basic_result = BasicTestResult(
            output_dir=str(Path(output_dir).resolve()),
            report_path=str(resolved_report),
            overall_status=overall,
            runs=tuple(persisted_runs),
            created_at=created_at,
            node_version=node_version,
            npm_version=npm_version,
            edge_path=str(edge_path) if edge_path is not None else None,
        )
        resolved_report.write_text(
            _render_report(
                basic_result,
                setup,
                tools,
            ),
            encoding="utf-8",
        )
        return basic_result
    finally:
        if not keep_work_dir:
            work_dir.cleanup()


def find_edge_browser() -> Path | None:
    """Return a local Edge executable path without downloading a browser."""
    return _find_edge_browser()


def _find_edge_browser() -> Path | None:
    candidates: list[Path] = []
    program_files = os.environ.get("ProgramFiles")
    program_files_x86 = os.environ.get("ProgramFiles(x86)")
    local_app_data = os.environ.get("LOCALAPPDATA")

    for base in (program_files_x86, program_files):
        if base:
            candidates.append(
                Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            )
    if local_app_data:
        candidates.append(
            Path(local_app_data) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        )
    candidates.extend(
        [
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    resolved = shutil.which("msedge")
    return Path(resolved).resolve() if resolved else None


def _discover_tools() -> dict[str, str | None]:
    def first(*names: str) -> str | None:
        for name in names:
            found = shutil.which(name)
            if found:
                return found
        return None

    return {
        "node": first("node", "node.exe"),
        "npm": first("npm", "npm.cmd"),
        "npx": first("npx", "npx.cmd"),
    }


def _tool_version(tool: str | None) -> str | None:
    if not tool:
        return None
    completed, _ = _run_step([tool, "--version"], Path.cwd(), timeout_seconds=15.0)
    if completed.returncode != 0:
        return None
    first_line = completed.stdout.strip().splitlines()
    return first_line[0].strip() if first_line else None


def _write_generated_files(
    project_dir: Path,
    files: tuple[GeneratedFile, ...],
) -> None:
    for generated_file in files:
        target = project_dir / generated_file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(generated_file.content, encoding="utf-8")


def _write_support_files(
    project_dir: Path,
    document: ParsedApiDocument,
    result: FrontendGenerationResult,
) -> None:
    _write_text(project_dir, "package.json", _render_package_json())
    _write_text(project_dir, "tsconfig.json", _render_tsconfig())
    _write_text(project_dir, "vitest.config.mjs", _render_vitest_config())
    _write_text(
        project_dir,
        "playwright.config.mjs",
        _render_playwright_config(),
    )
    _write_text(project_dir, "index.html", _render_index_html())
    _write_text(
        project_dir,
        "src/smoke/main.ts",
        _render_smoke_main(document),
    )
    _write_text(
        project_dir,
        "tests/api.spec.ts",
        _render_vitest_spec(document, result),
    )
    _write_text(
        project_dir,
        "smoke/edge.spec.ts",
        _render_playwright_spec(),
    )


def _write_text(root: Path, relative: str, content: str) -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _render_package_json() -> str:
    package = {
        "name": "frontcraft-task6-test-project",
        "private": True,
        "version": "0.1.0",
        "type": "module",
        "scripts": {
            "typecheck": "tsc --noEmit --strict -p tsconfig.json",
            "unit": "vitest run --config vitest.config.mjs",
            "bundle:smoke": (
                "esbuild src/smoke/main.ts --bundle --format=esm "
                "--outfile=build/smoke.js"
            ),
            "smoke": "playwright test --config playwright.config.mjs",
        },
        "devDependencies": {
            "@playwright/test": "^1.54.1",
            "esbuild": "^0.25.0",
            "typescript": "^5.9.2",
            "vitest": "^3.2.4",
        },
    }
    return json.dumps(package, indent=2, ensure_ascii=True) + "\n"


def _render_tsconfig() -> str:
    return """{
  "compilerOptions": {
    "target": "ES2020",
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "lib": ["ES2020", "DOM", "DOM.Iterable"],
    "strict": true,
    "noEmit": true,
    "skipLibCheck": true,
    "esModuleInterop": true,
    "forceConsistentCasingInFileNames": true,
    "useUnknownInCatchVariables": true
  },
  "include": ["src/**/*.ts", "tests/**/*.ts"],
  "exclude": ["node_modules", "build"]
}
"""


def _render_vitest_config() -> str:
    return """import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    environment: 'node',
    include: ['tests/**/*.spec.ts'],
  },
});
"""


def _render_playwright_config() -> str:
    return """import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './smoke',
  timeout: 30_000,
  fullyParallel: false,
  use: {
    browserName: 'chromium',
    channel: 'msedge',
    headless: true,
  },
});
"""


def _render_index_html() -> str:
    return """<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>FrontCraft mock smoke</title>
  </head>
  <body>
    <pre id="output">loading</pre>
    <script type="module" src="/build/smoke.js"></script>
  </body>
</html>
"""


def _render_smoke_main(document: ParsedApiDocument) -> str:
    checks = [
        {
            "method": endpoint.method,
            "path": endpoint.path,
            "params": _path_params_literal(endpoint),
        }
        for endpoint in _ordered_endpoints(document)
    ]
    checks_json = json.dumps(checks, indent=2, ensure_ascii=True)
    return f"""import {{handleMockRequest}} from "../mocks/handlers";
import type {{ HttpMethod }} from "../types/api";

type SmokeCheck = {{
  method: HttpMethod;
  path: string;
  params: Record<string, unknown>;
}};

const checks: SmokeCheck[] = {checks_json};

const output = document.getElementById("output");
if (!output) {{
  throw new Error("smoke output element is missing");
}}

output.textContent = "";
let failed = false;

for (const check of checks) {{
  try {{
    await handleMockRequest(check.method, check.path, check.params);
    output.textContent += `OK ${{check.method}} ${{check.path}}\\n`;
  }} catch (error) {{
    failed = true;
    const message = error instanceof Error ? error.message : String(error);
    output.textContent += `FAIL ${{check.method}} ${{check.path}}: ${{message}}\\n`;
  }}
}}

output.textContent += failed ? "FAILED\\n" : "ALL OK\\n";
"""


def _path_params_literal(endpoint: ApiEndpoint) -> dict[str, str]:
    params: dict[str, str] = {}
    for match in _PATH_PARAM_RE.finditer(endpoint.path):
        raw = match.group(1) or match.group(2)
        if raw:
            params[_ts_identifier(raw)] = "1"
    return params


def _render_vitest_spec(
    document: ParsedApiDocument,
    result: FrontendGenerationResult,
) -> str:
    client_content = next(
        item.content for item in result.files if item.path == CLIENT_FILE
    )
    function_names = _FN_RE.findall(client_content)
    endpoints = _ordered_endpoints(document)
    imports = "".join(f"  {name},\n" for name in function_names)
    tests: list[str] = []
    for name, endpoint in zip(function_names, endpoints):
        params = _params_for_function(result, name, endpoint)
        tests.append(
            f"""  it("routes {name} through mock fetch", async () => {{
    const result = await {name}({params} as any);
    expect(result).toBeDefined();
  }});"""
        )
    test_body = "\n\n".join(tests)
    return f"""import {{ beforeEach, describe, expect, it }} from "vitest";
import {{
{imports}}} from "../src/api/index";
import {{ handleMockRequest }} from "../src/mocks/handlers";
import type {{ HttpMethod }} from "../src/types/api";

const API_BASE_URL = "/api";

beforeEach(() => {{
  globalThis.fetch = async (
    input: RequestInfo | URL,
    init?: RequestInit,
  ) => {{
    const rawUrl =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
    const requestUrl = new URL(rawUrl, "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase() as HttpMethod;
    const path = requestUrl.pathname.startsWith(API_BASE_URL)
      ? requestUrl.pathname.slice(API_BASE_URL.length)
      : requestUrl.pathname;
    const params = Object.fromEntries(requestUrl.searchParams.entries());
    const data = await handleMockRequest(method, path, params);
    return new Response(JSON.stringify(data), {{
      status: 200,
      headers: {{ "Content-Type": "application/json" }},
    }});
  }};
}});

describe("generated api client through mock fetch", () => {{
{test_body}
}});
"""


def _params_for_function(
    result: FrontendGenerationResult,
    function_name: str,
    endpoint: ApiEndpoint,
) -> str:
    type_name = _type_name(function_name)
    types_content = next(
        item.content for item in result.files if item.path == "src/types/api.ts"
    )
    match = _PARAMS_INTERFACE_RE.search(types_content)
    required_keys = _required_interface_keys(
        types_content,
        f"{type_name}Params",
    )
    values: dict[str, str] = {}
    for path_name in _path_parameter_names(endpoint.path):
        values[_ts_identifier(path_name)] = '"1"'

    for entry in _parameter_entries(endpoint):
        name = str(entry.get("name") or "").strip()
        ident = _ts_identifier(name)
        is_required = entry.get("in") == "path" or bool(entry.get("required"))
        if ident in required_keys and is_required:
            values[ident] = _sample_ts_value(entry.get("schema"))

    if not values:
        return "{}"
    rendered = ", ".join(f"{key}: {value}" for key, value in values.items())
    return f"{{ {rendered} }}"


def _required_interface_keys(content: str, interface_name: str) -> set[str]:
    for match in _PARAMS_INTERFACE_RE.finditer(content):
        if match.group(1) != interface_name:
            continue
        keys: set[str] = set()
        for line in match.group(2).splitlines():
            stripped = line.strip().rstrip(";")
            if ":" not in stripped:
                continue
            raw_name = stripped.split(":", 1)[0].strip()
            if raw_name.endswith("?"):
                continue
            key = raw_name.rstrip("?")
            if key and key != "body":
                keys.add(key)
        return keys
    return set()


def _type_name(function_name: str) -> str:
    return f"{function_name[:1].upper()}{function_name[1:]}"


def _sample_ts_value(schema: Any) -> str:
    if not isinstance(schema, dict):
        return '"sample"'
    schema_type = schema.get("type")
    if schema_type in {"integer", "number"}:
        return "1"
    if schema_type == "boolean":
        return "true"
    if schema_type == "array":
        return '["sample"]'
    if schema_type == "object":
        return "{}"
    return '"sample"'


def _parameter_entries(endpoint: ApiEndpoint) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    raw_params = endpoint.params.get("parameters")
    if isinstance(raw_params, list):
        for item in raw_params:
            if isinstance(item, dict):
                entries.append(item)
    raw_query = endpoint.params.get("query")
    if isinstance(raw_query, list):
        for item in raw_query:
            if isinstance(item, dict):
                entries.append(item)
    return entries


def _path_parameter_names(path: str) -> list[str]:
    names: list[str] = []
    for match in _PATH_PARAM_RE.finditer(path):
        name = match.group(1) or match.group(2)
        if name:
            names.append(name.strip())
    return names


def _ordered_endpoints(document: ParsedApiDocument) -> list[ApiEndpoint]:
    return list(document.endpoints)


def _render_playwright_spec() -> str:
    return """import { expect, test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';

const ROOT = path.resolve(process.cwd());
const MIME_TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
};

test('generated mock smoke renders in Edge', async ({ page }) => {
  const server = http.createServer(async (request, response) => {
    try {
      const url = new URL(request.url ?? '/', 'http://127.0.0.1');
      const relative = url.pathname === '/' ? '/index.html' : url.pathname;
      const filePath = path.join(ROOT, relative);
      if (filePath !== ROOT && !filePath.startsWith(ROOT + path.sep)) {
        response.writeHead(403);
        response.end('forbidden');
        return;
      }
      const data = await readFile(filePath);
      response.writeHead(200, {
        'Content-Type': MIME_TYPES[path.extname(filePath).toLowerCase()] ?? 'application/octet-stream',
      });
      response.end(data);
    } catch {
      response.writeHead(404);
      response.end('not found');
    }
  });

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  if (!address || typeof address === 'string') {
    throw new Error('test server did not bind to a TCP port');
  }

  try {
    await page.goto(`http://127.0.0.1:${address.port}/`);
    await expect(page.locator('#output')).toContainText('ALL OK', { timeout: 10_000 });
    await expect(page.locator('#output')).not.toContainText('FAIL');
  } finally {
    await new Promise<void>((resolve, reject) =>
      server.close((error) => (error ? reject(error) : resolve())),
    );
  }
});
"""


def _run_install(
    project_dir: Path,
    tools: dict[str, str | None],
    *,
    timeout_seconds: float,
) -> dict[str, Any]:
    if not tools.get("npm") or not tools.get("node"):
        return {
            "command": ["npm", "install", "--no-audit", "--no-fund"],
            "status": STATUS_FAIL,
            "exit_code": 127,
            "stdout": "",
            "stderr": "node or npm executable was not found",
            "duration_ms": 0,
        }
    command = [str(tools["npm"]), "install", "--no-audit", "--no-fund"]
    completed, duration_ms = _run_step(command, project_dir, timeout_seconds)
    return {
        "command": [part if part is not None else None for part in command],
        "status": STATUS_PASS if completed.returncode == 0 else STATUS_FAIL,
        "exit_code": completed.returncode,
        "stdout": _clip(completed.stdout),
        "stderr": _clip(completed.stderr),
        "duration_ms": duration_ms,
    }


def _run_test_steps(
    project_dir: Path,
    tools: dict[str, str | None],
    report_path: Path,
    created_at: str,
    *,
    timeout_seconds: float,
    edge_path: Path | None,
) -> list[TestRunResult]:
    npx = tools.get("npx")
    runs: list[TestRunResult] = []

    runs.append(
        _run_test(
            KIND_TSC,
            [npx, "tsc", "--noEmit", "--strict", "-p", "tsconfig.json"],
            project_dir,
            report_path,
            created_at,
            timeout_seconds=timeout_seconds,
        )
    )
    runs.append(
        _run_test(
            KIND_UNIT,
            [npx, "vitest", "run", "--config", "vitest.config.mjs"],
            project_dir,
            report_path,
            created_at,
            timeout_seconds=timeout_seconds,
        )
    )

    if edge_path is None:
        runs.append(
            TestRunResult(
                KIND_SMOKE,
                STATUS_SKIPPED,
                str(report_path),
                BROWSER_EDGE,
                {
                    "reason": "Edge executable not found; no browser download was performed",
                    "command": [npx, "playwright", "test", "--config", "playwright.config.mjs"],
                    "exit_code": None,
                    "stdout": "",
                    "stderr": "",
                    "duration_ms": 0,
                },
                created_at,
            )
        )
        return runs

    bundle_command = [
        npx,
        "esbuild",
        "src/smoke/main.ts",
        "--bundle",
        "--format=esm",
        "--outfile=build/smoke.js",
    ]
    bundle, bundle_duration = _run_step(
        bundle_command,
        project_dir,
        timeout_seconds,
    )
    bundle_details = {
        "command": bundle_command,
        "exit_code": bundle.returncode,
        "stdout": _clip(bundle.stdout),
        "stderr": _clip(bundle.stderr),
        "duration_ms": bundle_duration,
    }
    if bundle.returncode != 0:
        runs.append(
            TestRunResult(
                KIND_SMOKE,
                STATUS_FAIL,
                str(report_path),
                BROWSER_EDGE,
                {
                    **bundle_details,
                    "reason": "smoke bundle build failed",
                },
                created_at,
            )
        )
        return runs

    smoke_command = [
        npx,
        "playwright",
        "test",
        "--config",
        "playwright.config.mjs",
    ]
    smoke_run = _run_test(
        KIND_SMOKE,
        smoke_command,
        project_dir,
        report_path,
        created_at,
        timeout_seconds=timeout_seconds,
        browser=BROWSER_EDGE,
    )
    if smoke_run.status == STATUS_FAIL and _looks_like_missing_edge(smoke_run.details):
        smoke_run = TestRunResult(
            KIND_SMOKE,
            STATUS_SKIPPED,
            str(report_path),
            BROWSER_EDGE,
            {
                **smoke_run.details,
                "reason": "Playwright could not launch the msedge channel; no browser download was performed",
            },
            created_at,
        )
    else:
        smoke_run = TestRunResult(
            KIND_SMOKE,
            smoke_run.status,
            str(report_path),
            BROWSER_EDGE,
            {**smoke_run.details, "bundle": bundle_details},
            created_at,
        )
    runs.append(smoke_run)
    return runs


def _run_test(
    kind: str,
    command: list[str | None],
    project_dir: Path,
    report_path: Path,
    created_at: str,
    *,
    timeout_seconds: float,
    browser: str | None = None,
) -> TestRunResult:
    completed, duration_ms = _run_step(command, project_dir, timeout_seconds)
    status = STATUS_PASS if completed.returncode == 0 else STATUS_FAIL
    return TestRunResult(
        kind,
        status,
        str(report_path),
        browser,
        {
            "command": [part if part is not None else None for part in command],
            "exit_code": completed.returncode,
            "stdout": _clip(completed.stdout),
            "stderr": _clip(completed.stderr),
            "duration_ms": duration_ms,
        },
        created_at,
    )


def _run_step(
    command: list[str | None],
    cwd: Path,
    timeout_seconds: float,
) -> tuple[subprocess.CompletedProcess[str], int]:
    start = time.monotonic()
    if not command or command[0] is None:
        return (
            subprocess.CompletedProcess(
                command,
                127,
                "",
                "required command executable was not found",
            ),
            _elapsed_ms(start),
        )

    env = os.environ.copy()
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"
    env["NPM_CONFIG_UPDATE_NOTIFIER"] = "false"
    env["npm_config_fund"] = "false"
    env["npm_config_audit"] = "false"
    try:
        completed = subprocess.run(
            [str(part) for part in command],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return (
            subprocess.CompletedProcess(
                command,
                124,
                _decode_bytes(exc.stdout),
                _decode_bytes(exc.stderr),
            ),
            _elapsed_ms(start),
        )
    except OSError as exc:
        return (
            subprocess.CompletedProcess(
                command,
                127,
                "",
                str(exc),
            ),
            _elapsed_ms(start),
        )
    return completed, _elapsed_ms(start)


def _decode_bytes(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.decode("utf-8", errors="replace")


def _elapsed_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def _clip(value: str, limit: int = 8000) -> str:
    value = value or ""
    if len(value) <= limit:
        return value
    return value[:limit] + "\n... [output truncated]"


def _looks_like_missing_edge(details: dict[str, Any]) -> bool:
    text = f"{details.get('stdout', '')}\n{details.get('stderr', '')}".lower()
    if "msedge" not in text:
        return False
    return any(
        marker in text
        for marker in (
            "executable doesn't exist",
            "cannot find executable",
            "executable doesn",
            "channel",
        )
    )


def _persist_runs(
    conn,
    task_id: int | None,
    runs: list[TestRunResult],
    created_at: str,
) -> list[TestRunResult]:
    if conn is None or task_id is None:
        return list(runs)
    persisted: list[TestRunResult] = []
    for run in runs:
        cur = conn.execute(
            "INSERT INTO test_runs ("
            "task_id, kind, status, report_path, browser, details_json, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                run.kind,
                run.status,
                run.report_path,
                run.browser,
                json.dumps(run.details, ensure_ascii=False),
                run.created_at or created_at,
            ),
        )
        persisted.append(
            TestRunResult(
                run.kind,
                run.status,
                run.report_path,
                run.browser,
                run.details,
                run.created_at or created_at,
                row_id=int(cur.lastrowid),
            )
        )
    return persisted


def _overall_status(runs: list[TestRunResult]) -> str:
    if any(run.status == STATUS_FAIL for run in runs):
        return OVERALL_FAIL
    if any(run.status == STATUS_SKIPPED for run in runs):
        return OVERALL_PARTIAL
    return OVERALL_PASS


def _render_report(
    result: BasicTestResult,
    setup: dict[str, Any],
    tools: dict[str, str | None],
) -> str:
    lines = [
        "# Task 6 Basic Test Report",
        "",
        f"- Status: {result.overall_status}",
        f"- Created: {result.created_at}",
        f"- Output dir: {result.output_dir}",
        f"- Report: {result.report_path}",
        f"- Node: {result.node_version or 'not found'}",
        f"- npm: {result.npm_version or 'not found'}",
        f"- Edge: {result.edge_path or 'not found'}",
        "",
        "## Commands",
        "",
        "1. `npm install --no-audit --no-fund` -> "
        + str(setup.get("status", STATUS_FAIL)),
        "2. `npx tsc --noEmit --strict -p tsconfig.json` -> "
        + _status_for_kind(result, KIND_TSC),
        "3. `npx vitest run --config vitest.config.mjs` -> "
        + _status_for_kind(result, KIND_UNIT),
        "4. `npx esbuild src/smoke/main.ts --bundle --format=esm "
        "--outfile=build/smoke.js` / `npx playwright test "
        "--config playwright.config.mjs` -> "
        + _status_for_kind(result, KIND_SMOKE),
        "",
        "## Test Runs",
        "",
        "| kind | status | browser | report_path |",
        "| --- | --- | --- | --- |",
    ]
    for run in result.runs:
        lines.append(
            f"| {run.kind} | {run.status} | {run.browser or '-'} | {run.report_path} |"
        )
    lines.extend(
        [
            "",
            "## Details",
            "",
            "### setup",
            "",
            _details_block(setup),
            "",
        ]
    )
    for run in result.runs:
        lines.extend(
            [
                f"### {run.kind} ({run.status})",
                "",
                _details_block(run.details),
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _status_for_kind(result: BasicTestResult, kind: str) -> str:
    for run in result.runs:
        if run.kind == kind:
            return run.status
    return STATUS_FAIL


def _details_block(details: dict[str, Any]) -> str:
    def fmt(value: Any) -> str:
        if isinstance(value, list):
            return f"`{' '.join(str(part) if part is not None else '<missing>' for part in value)}`"
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False, indent=2)
        return str(value)

    return "\n".join(f"- {key}: {fmt(value)}" for key, value in details.items())


def _ts_identifier(value: str) -> str:
    words = [word for word in re.split(r"[^A-Za-z0-9_$]+", value) if word]
    if not words:
        return "param"
    first = words[0][0].lower() + words[0][1:]
    result = first + "".join(word[:1].upper() + word[1:] for word in words[1:])
    if not re.match(r"[A-Za-z_$]", result):
        result = "endpoint" + result
    return result


__all__ = [
    "BasicTestResult",
    "BROWSER_EDGE",
    "KIND_SMOKE",
    "KIND_TSC",
    "KIND_UNIT",
    "OVERALL_FAIL",
    "OVERALL_PARTIAL",
    "OVERALL_PASS",
    "STATUS_FAIL",
    "STATUS_PASS",
    "STATUS_SKIPPED",
    "TestRunResult",
    "find_edge_browser",
    "run_basic_tests",
]
