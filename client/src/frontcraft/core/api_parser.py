"""Pure-Python API document parsing for FrontCraft-xs.

Supports OpenAPI JSON/YAML, Postman Collection v2 and Markdown. Parsing never
invokes a model or external service. Persistence writes the parsed endpoints
and document metadata into the ``api_endpoints`` table.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from frontcraft.db.clock import now_utc_iso

SUPPORTED_METHODS = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
)
STRUCTURED_SOURCE_TYPES = frozenset({"openapi", "swagger", "json", "yaml", "yml"})

PathLike = str | os.PathLike[str]


class ApiParseError(ValueError):
    """Raised when an input cannot be parsed as the declared source type."""


@dataclass(frozen=True)
class ApiEndpoint:
    """A single parsed HTTP operation."""

    name: str | None = None
    method: str = "GET"
    path: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    request_schema: dict[str, Any] | None = None
    response_schema: dict[str, Any] | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedApiDocument:
    """Structured result for one source document."""

    source_type: str
    source_path: str | None
    raw_document: str
    endpoints: tuple[ApiEndpoint, ...] = ()
    warnings: tuple[str, ...] = ()


_CODE_FENCE_RE = re.compile(r"^\s*```")
_HEADING_METHOD_RE = re.compile(r"^#{1,6}\s+([A-Z]+)\s+(\S+)", re.IGNORECASE)
_METHOD_LINE_RE = re.compile(r"^([A-Z]+)\s+(\S+)", re.IGNORECASE)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        default=str,
    )


def _compact_json(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _content_to_text(content: str | bytes | dict[str, Any]) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, bytes):
        return content.decode("utf-8-sig")
    if isinstance(content, dict):
        return _canonical_json(content)
    raise ApiParseError("content 必须是 str、bytes 或 dict")


def _is_openapi(data: Any) -> bool:
    return isinstance(data, dict) and any(
        key in data for key in ("openapi", "swagger", "paths")
    )


def _is_postman_collection(data: Any) -> bool:
    return isinstance(data, dict) and "item" in data


def _detect_structured_type(data: Any) -> str:
    if _is_openapi(data):
        return "openapi"
    if _is_postman_collection(data):
        return "postman"
    raise ApiParseError("未识别到 OpenAPI/Swagger 或 Postman Collection 结构")


def _looks_like_markdown(raw_document: str) -> bool:
    return bool(re.search(r"^#{1,6}\s", raw_document, re.MULTILINE)) or (
        "```" in raw_document
    )


def _resolve_source_type(
    content: str | bytes | dict[str, Any],
    raw_document: str,
    source_type: str | None,
    source_path: str | None,
) -> str:
    if source_type:
        normalized = source_type.strip().lower()
        if normalized in {"json", "yaml", "yml", "swagger"}:
            return "openapi"
        return normalized

    if isinstance(content, dict):
        return _detect_structured_type(content)

    if source_path:
        suffix = Path(source_path).suffix.lower()
        if suffix in {".json", ".yaml", ".yml"}:
            return "openapi"
        if suffix == ".md":
            return "markdown"

    stripped = raw_document.lstrip("\ufeff \t\r\n")
    if stripped.startswith(("{", "[")):
        data = _parse_structured(raw_document)
        return _detect_structured_type(data)

    if _looks_like_markdown(raw_document):
        return "markdown"

    data = _parse_structured(raw_document)
    return _detect_structured_type(data)


def _parse_structured(raw_document: str) -> Any:
    stripped = raw_document.lstrip("\ufeff \t\r\n")
    if not stripped:
        raise ApiParseError("文档内容为空")

    if stripped.startswith(("{", "[")):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError as json_error:
            # Flow-style YAML starts with { or [ but is not valid JSON.
            try:
                data = yaml.safe_load(stripped)
            except yaml.YAMLError as yaml_error:
                raise ApiParseError(
                    f"JSON 解析失败: {json_error}"
                ) from yaml_error
            if data is None:
                raise ApiParseError("文档内容为空")
            return data

    try:
        data = yaml.safe_load(raw_document)
    except yaml.YAMLError as exc:
        raise ApiParseError(f"YAML 解析失败: {exc}") from exc

    if data is None:
        raise ApiParseError("文档内容为空")
    return data


def _merge_parameters(
    path_parameters: Any,
    operation_parameters: Any,
) -> list[Any]:
    merged: list[Any] = []
    if isinstance(path_parameters, list):
        merged.extend(path_parameters)
    if isinstance(operation_parameters, list):
        merged.extend(operation_parameters)
    return merged


def _extract_request_schema(request_body: Any) -> dict[str, Any] | None:
    if not isinstance(request_body, dict):
        return None
    content = request_body.get("content")
    if isinstance(content, dict) and content:
        media_type, media = next(iter(content.items()))
        if isinstance(media, dict):
            return {
                "content_type": media_type,
                "schema": media.get("schema"),
            }
    return request_body


def _extract_response_schema(responses: Any) -> dict[str, Any] | None:
    if not isinstance(responses, dict):
        return None

    normalized: dict[str, Any] = {}
    for code, response in responses.items():
        if not isinstance(response, dict):
            continue
        content = response.get("content")
        if isinstance(content, dict) and content:
            media_type, media = next(iter(content.items()))
            normalized[str(code)] = {
                "content_type": media_type,
                "schema": media.get("schema") if isinstance(media, dict) else None,
            }
        else:
            normalized[str(code)] = response
    return normalized or None


def _parse_openapi(
    data: dict[str, Any],
    raw_document: str,
    source_path: str | None,
) -> ParsedApiDocument:
    warnings: list[str] = []
    endpoints: list[ApiEndpoint] = []

    if data.get("openapi") is None and data.get("swagger") is None:
        warnings.append("未识别到 openapi/swagger 版本字段")

    paths = data.get("paths")
    if not isinstance(paths, dict):
        warnings.append("未找到 paths 对象，已返回空接口清单")
        return ParsedApiDocument(
            "openapi", source_path, raw_document, (), tuple(warnings)
        )

    for raw_path, path_item in paths.items():
        if not isinstance(raw_path, str):
            warnings.append("跳过非字符串路径")
            continue
        if not isinstance(path_item, dict):
            warnings.append(f"跳过非对象 path item: {raw_path}")
            continue

        path_parameters = path_item.get("parameters")
        for method, operation in path_item.items():
            normalized_method = str(method).upper()
            if normalized_method not in SUPPORTED_METHODS:
                continue
            if not isinstance(operation, dict):
                warnings.append(
                    f"跳过非对象 operation: {normalized_method} {raw_path}"
                )
                continue

            parameters = _merge_parameters(
                path_parameters, operation.get("parameters")
            )
            name = operation.get("operationId") or operation.get("summary")
            endpoints.append(
                ApiEndpoint(
                    name=str(name) if name else None,
                    method=normalized_method,
                    path=raw_path,
                    params={"parameters": parameters} if parameters else {},
                    request_schema=_extract_request_schema(
                        operation.get("requestBody")
                    ),
                    response_schema=_extract_response_schema(
                        operation.get("responses")
                    ),
                )
            )

    if not endpoints:
        warnings.append("未解析到任何接口")
    return ParsedApiDocument(
        "openapi",
        source_path,
        raw_document,
        tuple(endpoints),
        tuple(warnings),
    )


def _clean_url_path(value: str) -> str:
    value = value.strip()
    if "://" in value:
        parsed = urlsplit(value)
        path = parsed.path or "/"
    else:
        path = value.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        path = "/" + path
    return path or "/"


def _postman_path(url: Any) -> str:
    if isinstance(url, str):
        return _clean_url_path(url)
    if not isinstance(url, dict):
        return ""

    raw = url.get("raw")
    if isinstance(raw, str) and raw.strip():
        return _clean_url_path(raw)

    path = url.get("path")
    if isinstance(path, list):
        path = "/" + "/".join(str(segment) for segment in path)
    elif isinstance(path, str):
        path = path
    else:
        path = ""

    if not path.startswith("/"):
        path = "/" + path
    return path or "/"


def _postman_params(request: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    url = request.get("url")
    if isinstance(url, dict):
        query = url.get("query")
        if isinstance(query, list) and query:
            params["query"] = query
        variables = url.get("variable")
        if isinstance(variables, list) and variables:
            params["variables"] = variables

    headers = request.get("header")
    if isinstance(headers, list) and headers:
        params["headers"] = headers
    return params


def _postman_request_schema(request: dict[str, Any]) -> dict[str, Any] | None:
    body = request.get("body")
    if isinstance(body, dict):
        return body
    if body is not None:
        return {"raw": str(body)}
    return None


def _postman_response_schema(request: dict[str, Any]) -> dict[str, Any] | None:
    responses = request.get("response")
    if isinstance(responses, list) and responses:
        return {"responses": responses}
    return None


def _walk_postman_items(
    items: list[Any],
    endpoints: list[ApiEndpoint],
    warnings: list[str],
) -> None:
    for item in items:
        if not isinstance(item, dict):
            warnings.append("跳过非对象 Postman item")
            continue

        nested = item.get("item")
        if isinstance(nested, list):
            _walk_postman_items(nested, endpoints, warnings)

        request = item.get("request")
        if not isinstance(request, dict):
            if nested is None:
                warnings.append("跳过既无 request 也无 item 的 Postman item")
            continue

        method = str(request.get("method", "GET")).strip().upper()
        if method not in SUPPORTED_METHODS:
            warnings.append(f"跳过不支持的方法: {method}")
            continue

        path = _postman_path(request.get("url"))
        if not path:
            warnings.append(f"跳过缺少 URL 的请求: {item.get('name')}")
            continue

        name = item.get("name")
        endpoints.append(
            ApiEndpoint(
                name=str(name) if name else None,
                method=method,
                path=path,
                params=_postman_params(request),
                request_schema=_postman_request_schema(request),
                response_schema=_postman_response_schema(request),
            )
        )


def _parse_postman(
    data: dict[str, Any],
    raw_document: str,
    source_path: str | None,
) -> ParsedApiDocument:
    warnings: list[str] = []
    endpoints: list[ApiEndpoint] = []
    items = data.get("item")

    if not isinstance(items, list):
        warnings.append("未找到 item 列表，已返回空接口清单")
        return ParsedApiDocument(
            "postman", source_path, raw_document, (), tuple(warnings)
        )

    _walk_postman_items(items, endpoints, warnings)
    if not endpoints:
        warnings.append("未解析到任何接口")
    return ParsedApiDocument(
        "postman",
        source_path,
        raw_document,
        tuple(endpoints),
        tuple(warnings),
    )


def _parse_markdown(
    raw_document: str,
    source_path: str | None,
) -> ParsedApiDocument:
    warnings: list[str] = []
    endpoints: list[ApiEndpoint] = []
    in_code_block = False

    for line in raw_document.splitlines():
        if _CODE_FENCE_RE.match(line):
            in_code_block = not in_code_block
            continue

        if in_code_block:
            match = _METHOD_LINE_RE.match(line.strip())
        else:
            match = _HEADING_METHOD_RE.match(line)

        if not match:
            continue

        method = match.group(1).upper()
        if method not in SUPPORTED_METHODS:
            warnings.append(f"跳过不支持的方法: {method}")
            continue

        path = _clean_url_path(match.group(2))
        endpoints.append(
            ApiEndpoint(
                name=None,
                method=method,
                path=path,
            )
        )

    if not endpoints:
        warnings.append("未解析到任何接口")
    return ParsedApiDocument(
        "markdown",
        source_path,
        raw_document,
        tuple(endpoints),
        tuple(warnings),
    )


def parse_api_document(
    content: str | bytes | dict[str, Any],
    *,
    source_type: str | None = None,
    source_path: str | None = None,
) -> ParsedApiDocument:
    """Parse an API document into a structured ``ParsedApiDocument``."""

    raw_document = _content_to_text(content)
    resolved_type = _resolve_source_type(
        content, raw_document, source_type, source_path
    )

    if resolved_type == "markdown":
        return _parse_markdown(raw_document, source_path)

    structured = content if isinstance(content, dict) else _parse_structured(
        raw_document
    )
    if not isinstance(structured, dict):
        raise ApiParseError("结构化接口文档必须是对象")

    if resolved_type == "postman":
        if not _is_postman_collection(structured):
            raise ApiParseError("Postman Collection 必须是包含 item 的对象")
        return _parse_postman(structured, raw_document, source_path)

    if resolved_type in STRUCTURED_SOURCE_TYPES:
        if _is_openapi(structured):
            return _parse_openapi(structured, raw_document, source_path)
        if _is_postman_collection(structured):
            return _parse_postman(structured, raw_document, source_path)
        raise ApiParseError("未识别到 OpenAPI/Swagger 结构")

    raise ApiParseError(f"不支持的 source_type: {resolved_type}")


def parse_api_file(
    path: PathLike,
    *,
    source_type: str | None = None,
) -> ParsedApiDocument:
    """Read and parse an API document file."""

    path_obj = Path(path)
    raw_document = path_obj.read_text(encoding="utf-8-sig")
    return parse_api_document(
        raw_document,
        source_type=source_type,
        source_path=str(path_obj),
    )


def save_parsed_document(
    conn,
    document: ParsedApiDocument,
    task_id: int,
    *,
    now: str | None = None,
) -> list[int]:
    """Persist parsed endpoints and document metadata into SQLite."""

    if not isinstance(document, ParsedApiDocument):
        raise TypeError("document 必须是 ParsedApiDocument")
    if not document.endpoints:
        return []

    created_at = now or now_utc_iso()
    saved_ids: list[int] = []
    document_warnings = list(document.warnings)

    for endpoint in document.endpoints:
        method = endpoint.method.upper()
        if method not in SUPPORTED_METHODS:
            raise ValueError(f"不支持的方法: {method}")

        cur = conn.execute(
            "INSERT INTO api_endpoints ("
            "task_id, name, method, path, params_json, request_schema_json, "
            "response_schema_json, source_type, source_path, raw_document, "
            "warnings, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                endpoint.name,
                method,
                endpoint.path,
                _compact_json(endpoint.params or {}),
                _compact_json(endpoint.request_schema),
                _compact_json(endpoint.response_schema),
                document.source_type,
                document.source_path,
                document.raw_document,
                _compact_json(document_warnings + list(endpoint.warnings)),
                created_at,
            ),
        )
        saved_ids.append(int(cur.lastrowid))
    return saved_ids


def parse_and_save(
    conn,
    content: str | bytes | dict[str, Any],
    task_id: int,
    *,
    source_type: str | None = None,
    source_path: str | None = None,
) -> ParsedApiDocument:
    """Parse an API document and persist it in one step."""

    document = parse_api_document(
        content,
        source_type=source_type,
        source_path=source_path,
    )
    save_parsed_document(conn, document, task_id)
    return document


__all__ = [
    "ApiEndpoint",
    "ApiParseError",
    "ParsedApiDocument",
    "SUPPORTED_METHODS",
    "parse_and_save",
    "parse_api_document",
    "parse_api_file",
    "save_parsed_document",
]
