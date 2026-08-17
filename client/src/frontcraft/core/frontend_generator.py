"""Deterministic React + TypeScript frontend generation for FrontCraft-xs.

The generator converts a parsed API document into TypeScript API types, an API
client, shared error handling, and a mock data layer. It never invokes an LLM.
The harness session wrapper lets a real dsh runtime supply generated files in
the future while defaulting to FakeHarness for tests and offline use.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

from frontcraft.core.api_parser import ApiEndpoint, ParsedApiDocument
from frontcraft.db.clock import now_utc_iso
from frontcraft.harness.base import Harness
from frontcraft.harness.factory import create_harness

PathLike = str | Path

GENERATOR_AGENT = "frontend_generator"
DEFAULT_VERSION = "0.1.0"
DEFAULT_STACK = "react-ts"
SUPPORTED_STACKS = frozenset({"react-ts"})

TYPE_FILE = "src/types/api.ts"
ERRORS_FILE = "src/api/errors.ts"
CLIENT_FILE = "src/api/client.ts"
API_INDEX_FILE = "src/api/index.ts"
MOCKS_FILE = "src/mocks/handlers.ts"
MOCKS_INDEX_FILE = "src/mocks/index.ts"

_METHOD_ACTION = {
    "GET": "list",
    "POST": "create",
    "PUT": "update",
    "PATCH": "patch",
    "DELETE": "delete",
    "OPTIONS": "options",
    "HEAD": "head",
}
_METHODS_TS = (
    "GET",
    "POST",
    "PUT",
    "PATCH",
    "DELETE",
    "OPTIONS",
    "HEAD",
)
_RESERVED_TS_TYPE_NAMES = frozenset(
    {
        "AbortSignal",
        "HeadersInit",
        "HttpMethod",
        "Record",
        "RequestOptions",
    }
)


class FrontendGenerationError(RuntimeError):
    """Raised when generated files are invalid or cannot be persisted."""


class SchemaResolver:
    """Resolve OpenAPI component references while rendering TypeScript."""

    def __init__(self, document: ParsedApiDocument) -> None:
        self.document = document
        self._component_map = _component_schemas(document)
        self._refs: set[str] = set()
        self._type_names: dict[str, str] = {}
        for schema in self._component_map.values():
            _register_schema_refs(schema, self)

    def register_ref(self, ref: str) -> None:
        _ref_component_name(ref)
        self._refs.add(ref)

    def allocate_type_names(self, reserved: set[str]) -> None:
        if self._type_names:
            return
        used = set(reserved)
        for ref in sorted(self._refs):
            base = _component_type_name(_ref_component_name(ref))
            candidate = base
            suffix = 2
            while candidate in used:
                candidate = f"{base}{suffix}"
                suffix += 1
            self._type_names[ref] = candidate
            used.add(candidate)

    def resolved_refs(self) -> set[str]:
        return set(self._refs)

    def type_name(self, ref: str) -> str:
        name = _ref_component_name(ref)
        if ref not in self._refs:
            raise FrontendGenerationError(
                f"unresolved $ref schema: {ref}"
            )
        return self._type_names.get(ref, _component_type_name(name))

    def schema_for_ref(self, ref: str) -> dict[str, Any] | None:
        """Return the resolved raw schema for a components/schemas ref."""
        prefix = "#/components/schemas/"
        name = ref[len(prefix):] if ref.startswith(prefix) else ref
        return self._component_map.get(name)


@dataclass(frozen=True, slots=True)
class GeneratedFile:
    path: str
    content: str


@dataclass(frozen=True, slots=True)
class FrontendGenerationResult:
    version: str
    stack: str
    output_dir: str
    files: tuple[GeneratedFile, ...]
    warnings: tuple[str, ...] = ()

@dataclass(frozen=True, slots=True)
class FrontendGenerationSession:
    """Harness-backed frontend generation session."""

    harness: Harness
    version: str = DEFAULT_VERSION
    stack: str = DEFAULT_STACK
    agent: str = GENERATOR_AGENT

    def run(
        self,
        document: ParsedApiDocument,
        output_dir: PathLike,
        *,
        conn=None,
        task_id: int | None = None,
    ) -> FrontendGenerationResult:
        if (conn is None) != (task_id is None):
            raise ValueError("conn and task_id must be provided together")

        params = self._session_params(document, output_dir)
        try:
            self.harness.start()
            response = self.harness.request(
                "frontend/generate",
                params,
            )
        except Exception as exc:
            raise FrontendGenerationError(
                f"frontend generation session failed: {exc}"
            ) from exc

        result = self._result_from_response(document, output_dir, response)
        if conn is not None and task_id is not None:
            save_generated_files(
                conn,
                result,
                task_id,
                agent=self.agent,
            )
        return result

    def _session_params(
        self,
        document: ParsedApiDocument,
        output_dir: PathLike,
    ) -> dict[str, Any]:
        endpoints = [
            {
                "name": endpoint.name,
                "method": endpoint.method,
                "path": endpoint.path,
                "params": endpoint.params,
                "requestSchema": endpoint.request_schema,
                "responseSchema": endpoint.response_schema,
            }
            for endpoint in document.endpoints
        ]
        return {
            "task": "frontend_generate",
            "stack": self.stack,
            "version": self.version,
            "outputDir": str(output_dir),
            "endpoints": endpoints,
        }

    def _result_from_response(
        self,
        document: ParsedApiDocument,
        output_dir: PathLike,
        response: dict[str, Any],
    ) -> FrontendGenerationResult:
        payload = response.get("result")
        if isinstance(payload, dict):
            response = payload

        if not isinstance(response, dict):
            raise FrontendGenerationError(
                "frontend generation session response must be an object"
            )

        if response.get("status") == "error" or response.get("error"):
            message = response.get("message") or response.get("error")
            raise FrontendGenerationError(
                f"frontend generation session returned an error: {message}"
            )

        files = response.get("files")
        if files is None:
            return generate_frontend(
                document,
                output_dir,
                version=response.get("version") or self.version,
                stack=self.stack,
            )

        if not isinstance(files, list):
            raise FrontendGenerationError("harness response files must be a list")

        validated = tuple(
            GeneratedFile(
                path=_safe_relative_path(str(item.get("path"))),
                content=str(item.get("content", "")),
            )
            for item in files
            if isinstance(item, dict)
        )
        if len(validated) != len(files):
            raise FrontendGenerationError("harness response contains invalid files")

        result = FrontendGenerationResult(
            version=str(response.get("version") or self.version),
            stack=self.stack,
            output_dir=str(Path(output_dir).resolve()),
            files=validated,
            warnings=_string_tuple(response.get("warnings")),
        )
        _write_files(result.output_dir, result.files)
        return result


def create_frontend_generation_session(
    backend: Literal["auto", "fake", "dsh"] = "fake",
    **kwargs: Any,
) -> FrontendGenerationSession:
    """Create a session whose default backend is FakeHarness."""
    return FrontendGenerationSession(harness=create_harness(backend=backend, **kwargs))


def build_generated_files(
    document: ParsedApiDocument,
    *,
    version: str = DEFAULT_VERSION,
    stack: str = DEFAULT_STACK,
) -> tuple[GeneratedFile, ...]:
    """Return the generated files without writing them to disk."""
    if not isinstance(document, ParsedApiDocument):
        raise TypeError("document must be a ParsedApiDocument")
    if stack not in SUPPORTED_STACKS:
        raise FrontendGenerationError(f"unsupported stack: {stack}")
    if not document.endpoints:
        raise FrontendGenerationError("interface list is empty")

    endpoints = list(document.endpoints)
    unique_names: list[str] = []
    used_names: set[str] = set()
    for endpoint in endpoints:
        base_name = _unique_function_name(endpoint)
        name = base_name
        counter = 2
        while name in used_names:
            name = f"{base_name}{counter}"
            counter += 1
        used_names.add(name)
        unique_names.append(name)
    if len(set(unique_names)) != len(unique_names):
        raise FrontendGenerationError("generated endpoint names are not unique")

    resolver = SchemaResolver(document)
    for endpoint in endpoints:
        for schema in _endpoint_schemas(endpoint):
            _register_schema_refs(schema, resolver)

    types_content = _render_types(unique_names, endpoints, version, stack, resolver)
    errors_content = _render_errors(version, stack)
    client_content = _render_client(unique_names, endpoints, version, stack, resolver)
    mocks_content = _render_mocks(unique_names, endpoints, version, stack, resolver)

    return (
        GeneratedFile(TYPE_FILE, types_content),
        GeneratedFile(ERRORS_FILE, errors_content),
        GeneratedFile(CLIENT_FILE, client_content),
            GeneratedFile(
                API_INDEX_FILE,
                _index_content(
                    "client",
                    "errors",
                    version=version,
                    stack=stack,
                ),
            ),
        GeneratedFile(MOCKS_FILE, mocks_content),
        GeneratedFile(MOCKS_INDEX_FILE, _index_content("handlers", version=version, stack=stack)),
    )


def generate_frontend(
    document: ParsedApiDocument,
    output_dir: PathLike,
    *,
    version: str = DEFAULT_VERSION,
    stack: str = DEFAULT_STACK,
) -> FrontendGenerationResult:
    """Generate, write, and return a React + TypeScript frontend API layer."""
    files = build_generated_files(document, version=version, stack=stack)
    resolved = Path(output_dir).resolve()
    try:
        resolved.mkdir(parents=True, exist_ok=True)
        _write_files(resolved, files)
    except OSError as exc:
        raise FrontendGenerationError(
            f"failed to write generated files: {exc}"
        ) from exc
    return FrontendGenerationResult(
        version=version,
        stack=stack,
        output_dir=str(resolved),
        files=files,
    )


def hash_file_content(content: str) -> str:
    """Return the SHA-256 hash used for generated_files persistence."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def save_generated_files(
    conn,
    result: FrontendGenerationResult,
    task_id: int,
    *,
    agent: str = GENERATOR_AGENT,
    now: str | None = None,
) -> list[int]:
    """Persist generated file paths, content hashes, and versions."""
    if not isinstance(result, FrontendGenerationResult):
        raise TypeError("result must be a FrontendGenerationResult")

    created_at = now or now_utc_iso()
    saved_ids: list[int] = []
    for generated_file in result.files:
        file_path = str((Path(result.output_dir) / generated_file.path).resolve())
        content_hash = hash_file_content(generated_file.content)
        conn.execute(
            "INSERT OR REPLACE INTO generated_files ("
            "task_id, agent, file_path, content_hash, version, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?)",
            (
                task_id,
                agent,
                file_path,
                content_hash,
                result.version,
                created_at,
            ),
        )
        saved_ids.append(int(conn.execute(
            "SELECT id FROM generated_files "
            "WHERE task_id = ? AND file_path = ? AND version = ?",
            (task_id, file_path, result.version),
        ).fetchone()[0]))
    return saved_ids


def _write_files(output_dir: PathLike, files: tuple[GeneratedFile, ...]) -> None:
    root = Path(output_dir)
    for generated_file in files:
        relative = _safe_relative_path(generated_file.path)
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(generated_file.content.encode("utf-8"))


def _safe_relative_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise FrontendGenerationError("generated file path must be a non-empty string")
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        raise FrontendGenerationError(f"unsafe generated file path: {raw}")
    normalized = path.as_posix()
    if normalized in {"", "."}:
        raise FrontendGenerationError(f"invalid generated file path: {raw}")
    return normalized


def _string_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value)


def _unique_function_name(endpoint: ApiEndpoint) -> str:
    base = _camel_identifier(endpoint.name) if endpoint.name else ""
    if not base:
        method = endpoint.method.upper()
        action = _METHOD_ACTION.get(method, "call")
        segments = [
            segment
            for segment in endpoint.path.split("/")
            if segment and not segment.startswith("{")
        ]
        suffix = "".join(_capitalize(segment) for segment in segments)
        base = action + suffix
    return base


def _camel_identifier(value: str | None) -> str:
    if not value:
        return ""
    words = [
        word
        for word in re.split(r"[^A-Za-z0-9_$]+", value)
        if word
    ]
    if not words:
        return ""
    first = words[0][0].lower() + words[0][1:]
    result = first + "".join(_capitalize(word) for word in words[1:])
    if not re.match(r"[A-Za-z_$]", result):
        result = "endpoint" + result
    return result


def _capitalize(value: str) -> str:
    if not value:
        return ""
    return value[0].upper() + value[1:]


def _header(version: str, stack: str) -> str:
    return (
        "// Generated by FrontCraft-xs frontend_generator "
        f"{version} ({stack}). Do not edit manually.\n\n"
    )


def _render_types(
    names: list[str],
    endpoints: list[ApiEndpoint],
    version: str,
    stack: str,
    resolver: SchemaResolver,
) -> str:
    reserved: set[str] = set(_RESERVED_TS_TYPE_NAMES)
    for name in names:
        endpoint_type = _type_name(name, "")
        reserved.update(
            {
                endpoint_type,
                f"{endpoint_type}Params",
                f"{endpoint_type}Request",
                f"{endpoint_type}Response",
            }
        )
    resolver.allocate_type_names(reserved)

    lines = [_header(version, stack)]
    lines.extend(
        [
            "export type HttpMethod = "
            + " | ".join(f'"{method}"' for method in _METHODS_TS)
            + ";",
            "",
            "export interface RequestOptions {",
            "  headers?: HeadersInit;",
            "  signal?: AbortSignal;",
            "  timeoutMs?: number;",
            "  body?: unknown;",
            "}",
            "",
        ]
    )
    for ref in sorted(resolver.resolved_refs()):
        component_name = resolver.type_name(ref)
        lines.append(
            f"export type {component_name} = {_component_ts(ref, resolver)};"
        )
        lines.append("")
    for name, endpoint in zip(names, endpoints):
        type_name = _type_name(name, "")
        params_props = _params_props(endpoint, f"{type_name}Request", resolver)
        if params_props:
            lines.append(f"export interface {type_name}Params {{")
            lines.extend(params_props)
            lines.append("}")
        else:
            lines.append(f"export interface {type_name}Params {{}}")
        lines.append(
            f"export type {type_name}Request = {_request_type(endpoint, resolver)};"
        )
        lines.append(
            f"export type {type_name}Response = {_response_type(endpoint, resolver)};"
        )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _params_props(
    endpoint: ApiEndpoint,
    request_type: str | None = None,
    resolver: SchemaResolver | None = None,
) -> list[str]:
    props: list[str] = []
    seen: set[str] = set()
    for param in _parameter_entries(endpoint):
        name = param["name"]
        if name in seen:
            continue
        seen.add(name)
        required = param["in"] == "path" or param.get("required") is True
        schema = param.get("schema")
        ts_type = (
            _schema_to_ts(schema, resolver)
            if resolver is not None and isinstance(schema, dict)
            else "unknown"
        )
        props.append(f"  {name}{'' if required else '?'}: {ts_type};")

    for path_name in _path_parameter_names(endpoint.path):
        name = _ts_identifier(path_name)
        if name in seen:
            continue
        seen.add(name)
        props.append(f"  {name}: string;")

    if _request_schema(endpoint.request_schema) is not None:
        props.append(
            f"  body?: {request_type or _name(endpoint, 'Request')};"
        )
    return props


def _parameter_entries(endpoint: ApiEndpoint) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    raw_params = endpoint.params.get("parameters")
    if isinstance(raw_params, list):
        for item in raw_params:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            entries.append(
                {
                    "name": _ts_identifier(name),
                    "in": str(item.get("in", "query")),
                    "required": bool(item.get("required")),
                    "schema": item.get("schema"),
                }
            )

    raw_query = endpoint.params.get("query")
    if isinstance(raw_query, list):
        for item in raw_query:
            if not isinstance(item, dict):
                continue
            name = str(item.get("key") or "").strip()
            if not name:
                continue
            entries.append(
                {
                    "name": _ts_identifier(name),
                    "in": "query",
                    "required": False,
                    "schema": item.get("schema"),
                }
            )
    return entries


def _path_parameter_names(path: str) -> list[str]:
    names: list[str] = []
    for match in re.finditer(r"\{\{([^}]+)\}\}|\{([^}]+)\}", path):
        name = match.group(1) or match.group(2)
        if name:
            names.append(name.strip())
    return names


def _request_schema(request_schema: Any) -> dict[str, Any] | None:
    if not isinstance(request_schema, dict):
        return None
    schema = request_schema.get("schema")
    return schema if isinstance(schema, dict) else None


def _response_schema(response_schema: Any) -> dict[str, Any] | None:
    if not isinstance(response_schema, dict):
        return None
    for status in ("200", "201", "202", "203", "204", "2XX"):
        value = response_schema.get(status)
        if isinstance(value, dict):
            schema = value.get("schema")
            if isinstance(schema, dict):
                return schema
    if isinstance(response_schema.get("schema"), dict):
        return response_schema["schema"]
    return None


def _request_type(endpoint: ApiEndpoint, resolver: SchemaResolver) -> str:
    schema = _request_schema(endpoint.request_schema)
    return _schema_to_ts(schema, resolver) if schema is not None else "undefined"


def _response_type(endpoint: ApiEndpoint, resolver: SchemaResolver) -> str:
    schema = _response_schema(endpoint.response_schema)
    return _schema_to_ts(schema, resolver) if schema is not None else "unknown"


def _schema_to_ts(
    schema: Any,
    resolver: SchemaResolver | None = None,
    *,
    _in_progress: frozenset[str] = frozenset(),
) -> str:
    if not isinstance(schema, dict):
        return "unknown"
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref:
        if resolver is None:
            raise FrontendGenerationError(f"unresolved $ref schema: {ref}")
        return resolver.type_name(ref)
    schema_type = schema.get("type")
    if schema_type == "string":
        return "string"
    if schema_type in {"integer", "number"}:
        return "number"
    if schema_type == "boolean":
        return "boolean"
    if schema_type == "null":
        return "null"
    if schema_type == "array":
        return f"{_schema_to_ts(schema.get('items'), resolver, _in_progress=_in_progress)}[]"
    if schema_type == "object":
        return _object_type_ts(
            schema,
            resolver,
            _in_progress=_in_progress,
        )
    union_key = "anyOf" if isinstance(schema.get("anyOf"), list) else None
    if union_key is None and isinstance(schema.get("oneOf"), list):
        union_key = "oneOf"
    if union_key is not None:
        return " | ".join(
            _schema_to_ts(item, resolver, _in_progress=_in_progress)
            for item in schema[union_key]
            if isinstance(item, dict)
        )
    return "unknown"


def _object_type_ts(
    schema: dict[str, Any],
    resolver: SchemaResolver | None,
    *,
    _in_progress: frozenset[str],
) -> str:
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return "Record<string, unknown>"
    required = schema.get("required")
    required_names = (
        {str(item) for item in required}
        if isinstance(required, list)
        else set()
    )
    entries: list[str] = []
    for prop_name, prop_schema in properties.items():
        if not isinstance(prop_name, str) or not isinstance(prop_schema, dict):
            continue
        optional = "" if prop_name in required_names else "?"
        ts_prop_name = (
            prop_name
            if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", prop_name)
            else json.dumps(prop_name)
        )
        entries.append(
            f"  {ts_prop_name}{optional}: "
            f"{_schema_to_ts(prop_schema, resolver, _in_progress=_in_progress)};"
        )
    if not entries:
        return "Record<string, unknown>"
    return "{\n" + "\n".join(entries) + "\n}"


def _component_ts(ref: str, resolver: SchemaResolver) -> str:
    schema = resolver.schema_for_ref(ref)
    if schema is None:
        raise FrontendGenerationError(f"unresolved $ref schema: {ref}")
    return _schema_to_ts(
        schema,
        resolver,
        _in_progress=frozenset({ref}),
    ).replace("\n", "\n  ")


def _ref_component_name(ref: str) -> str:
    prefix = "#/components/schemas/"
    if not ref.startswith(prefix):
        raise FrontendGenerationError(
            f"unsupported $ref outside components/schemas: {ref}"
        )
    name = ref[len(prefix):]
    if not name:
        raise FrontendGenerationError(f"invalid $ref schema: {ref}")
    return name


def _component_type_name(component_name: str) -> str:
    words = [
        word
        for word in re.split(r"[^A-Za-z0-9_$]+", component_name)
        if word
    ]
    if not words:
        return "ApiComponent"
    result = "".join(_capitalize(word) for word in words)
    if re.match(r"[A-Za-z_$]", result):
        return result
    return "Api" + result


def _component_schemas(document: ParsedApiDocument) -> dict[str, dict[str, Any]]:
    source = _parse_source_document(document)
    components = source.get("components")
    schemas = components.get("schemas") if isinstance(components, dict) else None
    if not isinstance(schemas, dict):
        return {}
    return {
        str(name): schema
        for name, schema in schemas.items()
        if isinstance(schema, dict)
    }


def _parse_source_document(document: ParsedApiDocument) -> dict[str, Any]:
    """Return schema metadata when the source format carries structured schemas.

    Markdown endpoint documents are intentionally supported by the parser but do
    not define an OpenAPI component namespace. Their endpoint-level schemas can
    still be rendered, so schema resolution must proceed without a component map
    instead of rejecting the document as a malformed structured payload.
    """
    if document.source_type.lower() == "markdown":
        return {}

    try:
        data = json.loads(document.raw_document)
    except json.JSONDecodeError:
        try:
            data = yaml.safe_load(document.raw_document)
        except Exception as exc:
            raise FrontendGenerationError(
                f"cannot parse source document for schema resolution: {exc}"
            ) from exc
    if not isinstance(data, dict):
        raise FrontendGenerationError(
            "source document is not an object"
        )
    return data


def _endpoint_schemas(endpoint: ApiEndpoint) -> list[Any]:
    schemas: list[Any] = []
    for param in _parameter_entries(endpoint):
        schema = param.get("schema")
        if isinstance(schema, dict):
            schemas.append(schema)
    request_schema = _request_schema(endpoint.request_schema)
    if isinstance(request_schema, dict):
        schemas.append(request_schema)
    response_schema = _response_schema(endpoint.response_schema)
    if isinstance(response_schema, dict):
        schemas.append(response_schema)
    return schemas


def _register_schema_refs(
    schema: Any,
    resolver: SchemaResolver,
    *,
    _seen: frozenset[int] = frozenset(),
) -> None:
    if not isinstance(schema, dict) or id(schema) in _seen:
        return
    seen = _seen | {id(schema)}
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref:
        try:
            resolver.register_ref(ref)
        except FrontendGenerationError:
            pass
    for value in schema.values():
        _register_schema_refs(value, resolver, _seen=seen)


def _name(endpoint: ApiEndpoint, suffix: str) -> str:
    return _type_name(_unique_function_name(endpoint), suffix)


def _type_name(function_name: str, suffix: str) -> str:
    return f"{function_name[:1].upper()}{function_name[1:]}{suffix}"


def _ts_identifier(value: str) -> str:
    result = _camel_identifier(value)
    return result or "param"


def _render_errors(version: str, stack: str) -> str:
    return (
        _header(version, stack)
        + """export interface ApiClientErrorOptions {
  method?: string;
  path?: string;
  status?: number;
  details?: unknown;
  cause?: unknown;
}

export class ApiClientError extends Error {
  readonly method?: string;
  readonly path?: string;
  readonly status?: number;
  readonly details?: unknown;
  readonly cause?: unknown;

  constructor(message: string, options: ApiClientErrorOptions = {}) {
    super(message);
    this.name = "ApiClientError";
    this.method = options.method;
    this.path = options.path;
    this.status = options.status;
    this.details = options.details;
    this.cause = options.cause;
  }
}

export function toApiClientError(
  error: unknown,
  method: string,
  path: string,
): ApiClientError {
  if (error instanceof ApiClientError) {
    return error;
  }
  if (error instanceof DOMException && error.name === "AbortError") {
    return new ApiClientError("Request aborted", { method, path, cause: error });
  }
  const message = error instanceof Error ? error.message : String(error);
  return new ApiClientError(message, { method, path, cause: error });
}
"""
    )


def _render_client(
    names: list[str],
    endpoints: list[ApiEndpoint],
    version: str,
    stack: str,
    resolver: SchemaResolver,
) -> str:
    lines = [
        _header(version, stack).rstrip(),
        'import { ApiClientError, toApiClientError } from "./errors";',
        "import type {",
    ]
    imported_types = {"HttpMethod", "RequestOptions"}
    for name, endpoint in zip(names, endpoints):
        imported_types.update(
            {
                _type_name(name, "Params"),
                _type_name(name, "Response"),
            }
        )
    lines.append("  " + ",\n  ".join(sorted(imported_types)) + ",")
    lines.extend(
        [
            '} from "../types/api";',
            "",
            'export const API_BASE_URL: string = "/api";',
            "",
        ]
    )
    lines.append(_api_request_ts().rstrip())
    lines.append("")
    for name, endpoint in zip(names, endpoints):
        lines.append(_endpoint_function_ts(name, endpoint, resolver))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _api_request_ts() -> str:
    return """export async function apiRequest<T>(
  method: HttpMethod,
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  const requestInit: RequestInit = {
    method,
    headers,
    signal: options.signal,
  };

  if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
    requestInit.body =
      typeof options.body === "string"
        ? options.body
        : JSON.stringify(options.body);
  }

  const controller = new AbortController();
  const timeoutMs = options.timeoutMs;
  let timer: ReturnType<typeof setTimeout> | undefined;
  if (timeoutMs !== undefined && timeoutMs > 0) {
    timer = setTimeout(() => controller.abort(), timeoutMs);
  }

  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      ...requestInit,
      signal: options.signal ?? controller.signal,
    });
    const text = await response.text();
    const data: unknown = text ? JSON.parse(text) : undefined;
    if (!response.ok) {
      throw new ApiClientError(`Request failed with status ${response.status}`, {
        method,
        path,
        status: response.status,
        details: data,
      });
    }
    return data as T;
  } catch (error) {
    if (error instanceof ApiClientError) {
      throw error;
    }
    throw toApiClientError(error, method, path);
  } finally {
    if (timer !== undefined) {
      clearTimeout(timer);
    }
  }
}
"""


def _endpoint_function_ts(
    name: str,
    endpoint: ApiEndpoint,
    resolver: SchemaResolver,
) -> str:
    path_template = _path_template_ts(endpoint.path)
    query_assignments = _query_assignments_ts(endpoint)
    has_query = bool(query_assignments)
    has_body = _request_schema(endpoint.request_schema) is not None
    default_params = ""
    if not _has_required_params(endpoint):
        default_params = " = {}"
    lines = [
        f"export function {name}(",
        f"  params: {_type_name(name, 'Params')}{default_params},",
        "  options: RequestOptions = {},",
        f"): Promise<{_type_name(name, 'Response')}> {{",
    ]
    if has_query:
        lines.append("  const query = new URLSearchParams();")
        lines.extend(f"  {line}" for line in query_assignments)
        lines.append('  const queryString = query.toString();')
        query_suffix = '${queryString ? `?${queryString}` : ""}'
        lines.append("  const path = `" + path_template + query_suffix + "`;")
    else:
        lines.append(f"  const path = `{path_template}`;")
    if has_body:
        lines.extend(
            [
                "  return apiRequest<"
                + f"{_type_name(name, 'Response')}>(\"{endpoint.method}\", path, {{",
                "    ...options,",
                "    body: params.body,",
                "  });",
            ]
        )
    else:
        lines.extend(
            [
                "  return apiRequest<"
                + f"{_type_name(name, 'Response')}>(\"{endpoint.method}\", path, options);",
            ]
        )
    lines.append("}")
    return "\n".join(lines)


def _has_required_params(endpoint: ApiEndpoint) -> bool:
    if _path_parameter_names(endpoint.path):
        return True
    return any(
        param["in"] == "path" or param.get("required") is True
        for param in _parameter_entries(endpoint)
    )


def _path_template_ts(path: str) -> str:
    segments: list[str] = []
    for segment in path.split("/"):
        if not segment:
            continue
        if segment.startswith("{{") and segment.endswith("}}"):
            name = _ts_identifier(segment[2:-2])
            segments.append(f"${{params.{name}}}")
        elif segment.startswith("{") and segment.endswith("}"):
            name = _ts_identifier(segment[1:-1])
            segments.append(f"${{params.{name}}}")
        else:
            segments.append(segment)
    if not segments:
        return "/"
    return "/" + "/".join(segments)


def _query_assignments_ts(endpoint: ApiEndpoint) -> list[str]:
    assignments: list[str] = []
    for param in _parameter_entries(endpoint):
        if param["in"] != "query":
            continue
        name = param["name"]
        assignments.append(
            f"if (params.{name} !== undefined) "
            f'query.set("{name}", String(params.{name}));'
        )
    return assignments


def _render_mocks(
    names: list[str],
    endpoints: list[ApiEndpoint],
    version: str,
    stack: str,
    resolver: SchemaResolver,
) -> str:
    lines = [
        _header(version, stack).rstrip(),
        "import type {",
    ]
    imported = {"HttpMethod"}
    for name, endpoint in zip(names, endpoints):
        response_type = _response_type(endpoint, resolver)
        if response_type != "unknown":
            imported.add(_type_name(name, "Response"))
    lines.append("  " + ",\n  ".join(sorted(imported)) + ",")
    lines.extend(
        [
            '} from "../types/api";',
            "",
            "export interface MockHandlerContext {",
            "  method: HttpMethod;",
            "  path: string;",
            "  params: Record<string, unknown>;",
            "}",
            "",
            "export interface MockEndpoint {",
            "  method: HttpMethod;",
            "  path: string;",
            "  handler: (context: MockHandlerContext) => Promise<unknown>;",
            "}",
            "",
            "export const mockEndpoints: readonly MockEndpoint[] = [",
        ]
    )
    for name, endpoint in zip(names, endpoints):
        lines.append("  {")
        lines.append(f'    method: "{endpoint.method}",')
        lines.append(f'    path: "{endpoint.path}",')
        lines.append(
            "    handler: async () => "
            + _mock_literal(name, endpoint, resolver)
            + ",",
        )
        lines.append("  },")
    lines.extend(
        [
            "];",
            "",
            _mock_matcher_ts().rstrip(),
            "",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _mock_literal(
    name: str,
    endpoint: ApiEndpoint,
    resolver: SchemaResolver,
) -> str:
    schema = _response_schema(endpoint.response_schema)
    ref = schema.get("$ref") if isinstance(schema, dict) else None
    if isinstance(ref, str) and ref:
        resolved = resolver.schema_for_ref(ref)
        if isinstance(resolved, dict):
            schema = resolved
    response_type = _response_type(endpoint, resolver)
    response_alias = _type_name(name, "Response")
    if not isinstance(schema, dict):
        return "null as unknown"
    schema_type = schema.get("type")
    if schema_type == "array":
        literal = "[]"
    elif schema_type == "object":
        literal = "{}"
    elif schema_type == "string":
        literal = '"mock-data"'
    elif schema_type in {"integer", "number"}:
        literal = "0"
    elif schema_type == "boolean":
        literal = "true"
    else:
        literal = "null"
    if response_type != "unknown":
        if literal == "{}":
            literal = "({})"
        return f"{literal} as {response_alias}"
    return literal


def _mock_matcher_ts() -> str:
    return """export function findMockEndpoint(
  method: HttpMethod,
  path: string,
): MockEndpoint | undefined {
  return mockEndpoints.find((endpoint) => {
    if (endpoint.method !== method) {
      return false;
    }
    const templateSegments = endpoint.path.split("/");
    const actualSegments = path.split("/");
    if (templateSegments.length !== actualSegments.length) {
      return false;
    }
    return templateSegments.every((templateSegment, index) => {
      if (templateSegment.startsWith("{{") && templateSegment.endsWith("}}")) {
        return true;
      }
      if (templateSegment.startsWith("{") && templateSegment.endsWith("}")) {
        return true;
      }
      return templateSegment === actualSegments[index];
    });
  });
}

export async function handleMockRequest(
  method: HttpMethod,
  path: string,
  params: Record<string, unknown> = {},
): Promise<unknown> {
  const endpoint = findMockEndpoint(method, path);
  if (!endpoint) {
    throw new Error(`No mock handler for ${method} ${path}`);
  }
  return endpoint.handler({ method, path, params });
}
"""


def _index_content(
    *modules: str,
    version: str,
    stack: str,
) -> str:
    lines = [_header(version, stack).rstrip()]
    lines.extend(f'export * from "./{module}";' for module in modules)
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "CLIENT_FILE",
    "DEFAULT_STACK",
    "DEFAULT_VERSION",
    "ERRORS_FILE",
    "FrontendGenerationError",
    "FrontendGenerationResult",
    "FrontendGenerationSession",
    "GENERATOR_AGENT",
    "GeneratedFile",
    "MOCKS_FILE",
    "TYPE_FILE",
    "build_generated_files",
    "create_frontend_generation_session",
    "generate_frontend",
    "hash_file_content",
    "save_generated_files",
]
