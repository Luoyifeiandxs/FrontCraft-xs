import json
from dataclasses import replace

import pytest

from frontcraft.core.api_parser import (
    ApiParseError,
    parse_api_document,
    parse_api_file,
    save_parsed_document,
)
from frontcraft.db import initialize, now_utc_iso


OPENAPI_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Demo API", "version": "1.0.0"},
  "paths": {
    "/users": {
      "get": {
        "operationId": "listUsers",
        "summary": "List users",
        "parameters": [
          {"name": "page", "in": "query", "schema": {"type": "integer"}}
        ],
        "responses": {
          "200": {
            "description": "ok",
            "content": {
              "application/json": {"schema": {"type": "array"}}
            }
          }
        }
      }
    },
    "/users/{id}": {
      "parameters": [
        {"name": "id", "in": "path", "required": true, "schema": {"type": "string"}}
      ],
      "put": {
        "operationId": "updateUser",
        "requestBody": {
          "content": {
            "application/json": {"schema": {"type": "object"}}
          }
        },
        "responses": {"200": {"description": "ok"}}
      }
    }
  }
}"""


OPENAPI_YAML = """
openapi: 3.0.0
info:
  title: Demo API
  version: 1.0.0
paths:
  /users:
    get:
      operationId: listUsers
      responses:
        '200':
          description: ok
  /orders:
    post:
      operationId: createOrder
      requestBody:
        content:
          application/json:
            schema:
              type: object
      responses:
        '201':
          description: created
"""


FLOW_STYLE_YAML = """{
  openapi: 3.0.0,
  info: {title: Flow API, version: 1.0.0},
  paths: {
    /flow: {
      get: {
        operationId: getFlow,
        responses: {
          '200': {description: ok}
        }
      }
    }
  }
}"""


DATE_VALUE_YAML = """
openapi: 3.0.0
info:
  title: Date API
  version: 1.0.0
paths:
  /events:
    get:
      operationId: listEvents
      parameters:
        - name: from
          in: query
          required: true
          schema:
            type: string
            format: date
            example: 2026-08-17
      responses:
        '200':
          description: ok
"""


POSTMAN_COLLECTION = {
    "info": {
        "name": "Demo",
        "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
    },
    "item": [
        {
            "name": "Users",
            "item": [
                {
                    "name": "List users",
                    "request": {
                        "method": "GET",
                        "url": {
                            "raw": "https://api.example.com/users",
                            "host": ["api", "example", "com"],
                            "path": ["users"],
                            "query": [{"key": "page", "value": "1"}],
                        },
                    },
                },
                {
                    "name": "Create user",
                    "request": {
                        "method": "POST",
                        "url": "https://api.example.com/users",
                        "body": {"mode": "raw", "raw": "{}"},
                    },
                },
                {
                    "name": "Delete user",
                    "request": {
                        "method": "DELETE",
                        "url": "https://api.example.com/users/{{id}}",
                    },
                },
            ],
        },
        {
            "name": "Health",
            "request": {
                "method": "GET",
                "url": {"raw": "https://api.example.com/health"},
            },
        },
    ],
}


MARKDOWN_DOC = """
# User API

## GET /api/users

```bash
GET /api/users?active=true
POST /api/users
```

### POST /api/orders
"""


def _create_task(conn):
    now = now_utc_iso()
    cur = conn.execute(
        "INSERT INTO projects (name, directory, created_at, updated_at) "
        "VALUES (?, ?, ?, ?)",
        ("demo", "C:/projects/demo", now, now),
    )
    project_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO tasks (project_id, flow, status, created_at, updated_at) "
        "VALUES (?, 'A', 'pending', ?, ?)",
        (project_id, now, now),
    )
    return cur.lastrowid


def test_parse_openapi_json():
    doc = parse_api_document(
        OPENAPI_JSON,
        source_type="openapi",
        source_path="specs/api.json",
    )

    assert doc.source_type == "openapi"
    assert doc.source_path == "specs/api.json"
    assert doc.raw_document == OPENAPI_JSON
    assert len(doc.endpoints) == 2

    first = doc.endpoints[0]
    assert first.method == "GET"
    assert first.path == "/users"
    assert first.name == "listUsers"
    assert first.params["parameters"][0]["name"] == "page"
    assert first.response_schema["200"]["content_type"] == "application/json"

    second = doc.endpoints[1]
    assert second.method == "PUT"
    assert second.path == "/users/{id}"
    assert second.params["parameters"][0]["in"] == "path"
    assert second.request_schema["content_type"] == "application/json"


def test_parse_openapi_yaml():
    doc = parse_api_document(
        OPENAPI_YAML,
        source_type="yaml",
        source_path="specs/api.yaml",
    )

    assert doc.source_type == "openapi"
    assert len(doc.endpoints) == 2
    assert [(ep.method, ep.path) for ep in doc.endpoints] == [
        ("GET", "/users"),
        ("POST", "/orders"),
    ]


def test_parse_flow_style_yaml_after_json_fails():
    doc = parse_api_document(
        FLOW_STYLE_YAML,
        source_type="yaml",
    )

    assert doc.source_type == "openapi"
    assert len(doc.endpoints) == 1
    assert doc.endpoints[0].path == "/flow"
    assert doc.endpoints[0].name == "getFlow"


def test_parse_postman_collection_v2_recursively():
    doc = parse_api_document(
        json.dumps(POSTMAN_COLLECTION),
        source_type="postman",
        source_path="collections/demo.postman_collection.json",
    )

    assert doc.source_type == "postman"
    assert len(doc.endpoints) == 4
    assert doc.endpoints[0].path == "/users"
    assert doc.endpoints[0].params["query"][0]["key"] == "page"
    assert doc.endpoints[1].request_schema["mode"] == "raw"
    assert doc.endpoints[2].path == "/users/{{id}}"
    assert doc.endpoints[3].path == "/health"


def test_parse_markdown_headings_and_code_blocks():
    doc = parse_api_document(MARKDOWN_DOC)

    assert doc.source_type == "markdown"
    parsed = {(ep.method, ep.path) for ep in doc.endpoints}
    assert parsed == {
        ("GET", "/api/users"),
        ("POST", "/api/users"),
        ("POST", "/api/orders"),
    }
    assert len(doc.endpoints) == 4


def test_parse_file_detects_source_type_from_path(tmp_path):
    path = tmp_path / "api.md"
    path.write_text(MARKDOWN_DOC, encoding="utf-8")

    doc = parse_api_file(path)

    assert doc.source_type == "markdown"
    assert doc.source_path == str(path)
    assert len(doc.endpoints) == 4


def test_bad_json_raises_structured_error():
    with pytest.raises(ApiParseError, match="JSON 解析失败"):
        parse_api_document("{bad json", source_type="openapi")


def test_bad_yaml_raises_structured_error():
    with pytest.raises(ApiParseError, match="YAML 解析失败"):
        parse_api_document("openapi: [", source_type="openapi")


def test_unknown_structured_document_raises():
    with pytest.raises(ApiParseError, match="未识别"):
        parse_api_document('{"hello": "world"}')


def test_save_parsed_document_keeps_source_metadata():
    conn = initialize()
    try:
        task_id = _create_task(conn)
        doc = parse_api_document(
            OPENAPI_JSON,
            source_type="openapi",
            source_path="specs/api.json",
        )
        doc = replace(doc, warnings=("warning-one",))

        ids = save_parsed_document(conn, doc, task_id)

        assert len(ids) == 2
        row = conn.execute(
            "SELECT * FROM api_endpoints WHERE id = ?", (ids[0],)
        ).fetchone()
        assert row["source_type"] == "openapi"
        assert row["source_path"] == "specs/api.json"
        assert row["raw_document"] == OPENAPI_JSON
        assert json.loads(row["warnings"]) == ["warning-one"]
        assert json.loads(row["params_json"])["parameters"][0]["name"] == "page"
        assert (
            json.loads(row["response_schema_json"])["200"]["content_type"]
            == "application/json"
        )
    finally:
        conn.close()


def test_save_yaml_with_unquoted_date_value():
    conn = initialize()
    try:
        task_id = _create_task(conn)
        doc = parse_api_document(DATE_VALUE_YAML, source_type="yaml")

        ids = save_parsed_document(conn, doc, task_id)

        assert len(ids) == 1
        row = conn.execute(
            "SELECT params_json FROM api_endpoints WHERE id = ?", (ids[0],)
        ).fetchone()
        params = json.loads(row["params_json"])
        assert params["parameters"][0]["schema"]["example"] == "2026-08-17"
    finally:
        conn.close()
