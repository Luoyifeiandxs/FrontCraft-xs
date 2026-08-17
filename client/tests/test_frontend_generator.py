import hashlib
import shutil
import subprocess

import pytest

from frontcraft.core.api_parser import ParsedApiDocument, parse_api_document
from frontcraft.core.frontend_generator import (
    FrontendGenerationError,
    FrontendGenerationSession,
    GeneratedFile,
    build_generated_files,
    create_frontend_generation_session,
    generate_frontend,
    hash_file_content,
    save_generated_files,
)
from frontcraft.db import initialize, now_utc_iso
from frontcraft.harness import FakeHarness, RpcError


OPENAPI_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Demo API", "version": "1.0.0"},
  "paths": {
    "/users": {
      "get": {
        "operationId": "listUsers",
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
      "put": {
        "operationId": "updateUser",
        "parameters": [
          {"name": "id", "in": "path", "required": true, "schema": {"type": "string"}}
        ],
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


OPENAPI_REF_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Ref Demo API", "version": "1.0.0"},
  "components": {
    "schemas": {
      "ThingInput": {
        "type": "object",
        "required": ["name"],
        "properties": {
          "name": {"type": "string"},
          "tags": {"type": "array", "items": {"type": "string"}}
        }
      },
      "Thing": {
        "type": "object",
        "required": ["id"],
        "properties": {
          "id": {"type": "string"},
          "payload": {"$ref": "#/components/schemas/ThingInput"}
        }
      },
      "ThingData": {
        "type": "object",
        "properties": {
          "items": {
            "type": "array",
            "items": {"$ref": "#/components/schemas/Thing"}
          }
        }
      }
    }
  },
  "paths": {
    "/things": {
      "post": {
        "operationId": "createThing",
        "requestBody": {
          "content": {
            "application/json": {
              "schema": {"$ref": "#/components/schemas/ThingInput"}
            }
          }
        },
        "responses": {
          "201": {
            "description": "created",
            "content": {
              "application/json": {
                "schema": {"$ref": "#/components/schemas/Thing"}
              }
            }
          }
        }
      }
    },
    "/things/list": {
      "get": {
        "operationId": "getThingData",
        "responses": {
          "200": {
            "description": "ok",
            "content": {
              "application/json": {
                "schema": {"$ref": "#/components/schemas/ThingData"}
              }
            }
          }
        }
      }
    }
  }
}"""


OPENAPI_COLLISION_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Collision Demo API", "version": "1.0.0"},
  "components": {
    "schemas": {
      "CreateThingRequest": {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}}
      },
      "Thing": {
        "type": "object",
        "required": ["id"],
        "properties": {"id": {"type": "string"}}
      }
    }
  },
  "paths": {
    "/things": {
      "post": {
        "operationId": "createThing",
        "requestBody": {
          "content": {
            "application/json": {
              "schema": {"$ref": "#/components/schemas/CreateThingRequest"}
            }
          }
        },
        "responses": {
          "201": {
            "description": "created",
            "content": {
              "application/json": {
                "schema": {"$ref": "#/components/schemas/Thing"}
              }
            }
          }
        }
      }
    }
  }
}"""


OPENAPI_UNRESOLVED_REF_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Broken Demo API", "version": "1.0.0"},
  "paths": {
    "/things": {
      "post": {
        "operationId": "createBrokenThing",
        "requestBody": {
          "content": {
            "application/json": {
              "schema": {"$ref": "#/components/schemas/MissingThing"}
            }
          }
        },
        "responses": {
          "200": {
            "description": "ok",
            "content": {
              "application/json": {
                "schema": {"$ref": "#/components/schemas/NotDefined"}
              }
            }
          }
        }
      }
    }
  }
}"""


OPENAPI_RESERVED_AND_NUMERIC_JSON = """{
  "openapi": "3.0.0",
  "info": {"title": "Reserved Numeric Demo API", "version": "1.0.0"},
  "components": {
    "schemas": {
      "Payload": {
        "type": "object",
        "required": [
          "requestOptions",
          "httpMethod",
          "headersInit",
          "abortSignal",
          "record",
          "profile"
        ],
        "properties": {
          "requestOptions": {"$ref": "#/components/schemas/RequestOptions"},
          "httpMethod": {"$ref": "#/components/schemas/HttpMethod"},
          "headersInit": {"$ref": "#/components/schemas/HeadersInit"},
          "abortSignal": {"$ref": "#/components/schemas/AbortSignal"},
          "record": {"$ref": "#/components/schemas/Record"},
          "profile": {"$ref": "#/components/schemas/123Profile"}
        }
      },
      "RequestOptions": {
        "type": "object",
        "properties": {"source": {"type": "string"}}
      },
      "HttpMethod": {"type": "string"},
      "HeadersInit": {"type": "array", "items": {"type": "string"}},
      "AbortSignal": {
        "type": "object",
        "properties": {"aborted": {"type": "boolean"}}
      },
      "Record": {
        "type": "object",
        "properties": {"label": {"type": "string"}}
      },
      "123Profile": {
        "type": "object",
        "properties": {"name": {"type": "string"}}
      }
    }
  },
  "paths": {
    "/reserved-numeric": {
      "get": {
        "operationId": "getReservedAndNumeric",
        "responses": {
          "200": {
            "description": "ok",
            "content": {
              "application/json": {
                "schema": {"$ref": "#/components/schemas/Payload"}
              }
            }
          }
        }
      }
    }
  }
}"""


def _parsed_document() -> ParsedApiDocument:
    return parse_api_document(
        OPENAPI_JSON,
        source_type="openapi",
        source_path="specs/api.json",
    )


def _parsed_ref_document():
    return parse_api_document(
        OPENAPI_REF_JSON,
        source_type="openapi",
        source_path="specs/ref-api.json",
    )


def _parsed_collision_document():
    return parse_api_document(
        OPENAPI_COLLISION_JSON,
        source_type="openapi",
        source_path="specs/collision-api.json",
    )


def _parsed_unresolved_ref_document():
    return parse_api_document(
        OPENAPI_UNRESOLVED_REF_JSON,
        source_type="openapi",
        source_path="specs/broken-api.json",
    )


def _parsed_reserved_and_numeric_document():
    return parse_api_document(
        OPENAPI_RESERVED_AND_NUMERIC_JSON,
        source_type="openapi",
        source_path="specs/reserved-numeric-api.json",
    )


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


def test_generate_frontend_writes_types_api_client_and_mocks(tmp_path):
    result = generate_frontend(_parsed_document(), tmp_path / "generated")

    output = tmp_path / "generated"
    for relative in (
        "src/types/api.ts",
        "src/api/errors.ts",
        "src/api/client.ts",
        "src/api/index.ts",
        "src/mocks/handlers.ts",
        "src/mocks/index.ts",
    ):
        assert (output / relative).is_file()

    types_content = (output / "src/types/api.ts").read_text(encoding="utf-8")
    client_content = (output / "src/api/client.ts").read_text(encoding="utf-8")
    errors_content = (output / "src/api/errors.ts").read_text(encoding="utf-8")
    mocks_content = (output / "src/mocks/handlers.ts").read_text(encoding="utf-8")

    assert "export interface ListUsersParams" in types_content
    assert "export type ListUsersResponse" in types_content
    assert "export function listUsers(" in client_content
    assert "export function updateUser(" in client_content
    assert "export class ApiClientError extends Error" in errors_content
    assert "export const mockEndpoints" in mocks_content
    assert "handleMockRequest" in mocks_content
    assert result.version == "0.1.0"


def test_generated_request_options_supports_body_and_client_passes_it(tmp_path):
    document = _parsed_document()
    result = generate_frontend(document, tmp_path / "generated")

    types_content = next(
        file.content for file in result.files if file.path == "src/types/api.ts"
    )
    client_content = next(
        file.content for file in result.files if file.path == "src/api/client.ts"
    )

    assert "body?: unknown;" in types_content
    assert "if (options.body !== undefined)" in client_content
    assert "body: params.body," in client_content


def test_ref_schemas_are_rendered_as_declared_types(tmp_path):
    result = generate_frontend(_parsed_ref_document(), tmp_path / "generated")

    types_content = next(
        file.content for file in result.files if file.path == "src/types/api.ts"
    )
    client_content = next(
        file.content for file in result.files if file.path == "src/api/client.ts"
    )

    assert "export type ThingInput = {" in types_content
    assert "export type Thing = {" in types_content
    assert "export type ThingData = {" in types_content
    assert "export type CreateThingRequest = ThingInput;" in types_content
    assert "export type CreateThingResponse = Thing;" in types_content
    assert "export type GetThingDataResponse = ThingData;" in types_content
    assert "  name: string;" in types_content
    assert "  payload?: ThingInput;" in types_content
    assert "  items?: Thing[];" in types_content
    assert "body: params.body," in client_content


def test_unresolved_ref_raises_frontend_generation_error():
    with pytest.raises(
        FrontendGenerationError,
        match=r"unresolved \$ref schema",
    ):
        build_generated_files(_parsed_unresolved_ref_document())


def test_generated_types_avoid_component_endpoint_name_collision(tmp_path):
    result = generate_frontend(
        _parsed_collision_document(),
        tmp_path / "generated",
    )

    types_content = next(
        file.content for file in result.files if file.path == "src/types/api.ts"
    )
    client_content = next(
        file.content for file in result.files if file.path == "src/api/client.ts"
    )

    assert "export type CreateThingRequest2 = {" in types_content
    assert "export type CreateThingRequest = CreateThingRequest2;" in types_content
    assert "export type Thing = {" in types_content
    assert "body: params.body," in client_content


def test_generated_component_names_avoid_helper_types_and_are_valid_identifiers(tmp_path):
    result = generate_frontend(
        _parsed_reserved_and_numeric_document(),
        tmp_path / "generated",
    )

    types_content = next(
        file.content for file in result.files if file.path == "src/types/api.ts"
    )

    assert "export interface RequestOptions {" in types_content
    assert "export type RequestOptions2 = {" in types_content
    assert "export type HttpMethod2 = string;" in types_content
    assert "export type HeadersInit2 = string[];" in types_content
    assert "export type AbortSignal2 = {" in types_content
    assert "export type Record2 = {" in types_content
    assert "export type Api123Profile = {" in types_content
    assert "requestOptions: RequestOptions2;" in types_content
    assert "httpMethod: HttpMethod2;" in types_content
    assert "headersInit: HeadersInit2;" in types_content
    assert "abortSignal: AbortSignal2;" in types_content
    assert "record: Record2;" in types_content
    assert "profile: Api123Profile;" in types_content
    assert "export type 123Profile" not in types_content


def test_generated_typescript_passes_type_check_when_tsc_available(tmp_path):
    npx = shutil.which("npx")
    if npx is None:
        pytest.skip("npx is not available; no npm dependency is added")

    ref_dir = tmp_path / "ref-generated"
    generate_frontend(_parsed_ref_document(), ref_dir)
    collision_dir = tmp_path / "collision-generated"
    generate_frontend(_parsed_collision_document(), collision_dir)
    reserved_dir = tmp_path / "reserved-numeric-generated"
    generate_frontend(_parsed_reserved_and_numeric_document(), reserved_dir)
    relative_files = (
        "src/types/api.ts",
        "src/api/errors.ts",
        "src/api/client.ts",
        "src/api/index.ts",
        "src/mocks/handlers.ts",
        "src/mocks/index.ts",
    )
    files = [
        path
        for directory in (ref_dir, collision_dir, reserved_dir)
        for path in (directory / relative for relative in relative_files)
    ]
    command = [
        npx,
        "--yes",
        "--package",
        "typescript@5.9.2",
        "tsc",
        "--noEmit",
        "--strict",
        "--target",
        "es2020",
        "--module",
        "esnext",
        "--moduleResolution",
        "node",
        "--lib",
        "es2020,dom",
        "--skipLibCheck",
    ] + [str(path) for path in files]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stderr


def test_build_generated_files_uses_deterministic_content():
    first = build_generated_files(_parsed_document())
    second = build_generated_files(_parsed_document())

    assert first == second
    assert first[1].path == "src/api/errors.ts"
    assert "ApiClientError" in first[1].content


def test_empty_interface_raises_generation_error(tmp_path):
    document = ParsedApiDocument(
        source_type="openapi",
        source_path=None,
        raw_document="{}",
        endpoints=(),
    )

    with pytest.raises(FrontendGenerationError, match="empty"):
        generate_frontend(document, tmp_path / "generated")


def test_save_generated_files_persists_version_and_hash(tmp_path):
    conn = initialize()
    try:
        task_id = _create_task(conn)
        result = generate_frontend(_parsed_document(), tmp_path / "generated")

        saved_ids = save_generated_files(
            conn,
            result,
            task_id,
            agent="frontend_generator",
        )

        assert len(saved_ids) == len(result.files)
        row = conn.execute(
            "SELECT * FROM generated_files WHERE id = ?", (saved_ids[0],)
        ).fetchone()
        assert row["agent"] == "frontend_generator"
        assert row["version"] == "0.1.0"
        expected_hash = hash_file_content(result.files[0].content)
        assert row["content_hash"] == expected_hash
        assert row["file_path"] == str(
            (tmp_path / "generated" / result.files[0].path).resolve()
        )

        second_ids = save_generated_files(conn, result, task_id)
        assert len(second_ids) == len(result.files)
        assert conn.execute(
            "SELECT COUNT(*) FROM generated_files WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0] == len(result.files)
    finally:
        conn.close()


def test_fake_harness_generation_session_default_entry(tmp_path):
    conn = initialize()
    session = create_frontend_generation_session()
    assert isinstance(session.harness, FakeHarness)
    try:
        task_id = _create_task(conn)
        result = session.run(
            _parsed_document(),
            tmp_path / "generated",
            conn=conn,
            task_id=task_id,
        )

        assert result.files
        assert (tmp_path / "generated" / "src/api/client.ts").is_file()
        rows = conn.execute(
            "SELECT file_path, version FROM generated_files WHERE task_id = ?",
            (task_id,),
        ).fetchall()
        assert len(rows) == len(result.files)
        assert {row["version"] for row in rows} == {"0.1.0"}
    finally:
        session.harness.stop()
        conn.close()


def test_fake_harness_can_supply_generated_files(tmp_path):
    provided = [
        {
            "path": "src/api/dsh-generated.ts",
            "content": "export const source = 'dsh';",
        }
    ]
    harness = FakeHarness(
        responses={
            "frontend/generate": {
                "status": "ok",
                "version": "0.2.0",
                "files": provided,
            }
        }
    )
    with harness:
        result = FrontendGenerationSession(harness).run(
            _parsed_document(),
            tmp_path / "generated",
        )

    assert len(result.files) == 1
    assert result.version == "0.2.0"
    assert (
        tmp_path / "generated" / "src/api/dsh-generated.ts"
    ).read_text(encoding="utf-8") == "export const source = 'dsh';"


def test_harness_error_is_wrapped():
    harness = FakeHarness(
        errors={
            "frontend/generate": {
                "code": -32000,
                "message": "demo failure",
            }
        }
    )
    with harness:
        with pytest.raises(FrontendGenerationError) as exc_info:
            FrontendGenerationSession(harness).run(
                _parsed_document(),
                "generated",
            )

    assert isinstance(exc_info.value.__cause__, RpcError)
    assert "demo failure" in str(exc_info.value)


def test_unsafe_harness_file_path_is_rejected(tmp_path):
    harness = FakeHarness(
        responses={
            "frontend/generate": {
                "status": "ok",
                "files": [
                    {
                        "path": "../escape.ts",
                        "content": "export {};",
                    }
                ],
            }
        }
    )
    with harness:
        with pytest.raises(FrontendGenerationError, match="unsafe"):
            FrontendGenerationSession(harness).run(
                _parsed_document(),
                tmp_path / "generated",
            )


def test_generated_file_hash_matches_sha256():
    content = "export const answer = 42;"
    assert hash_file_content(content) == hashlib.sha256(
        content.encode("utf-8")
    ).hexdigest()


def test_generated_file_dataclass_is_hashable():
    file_a = GeneratedFile("src/api/client.ts", "export {};")
    file_b = GeneratedFile("src/api/client.ts", "export {};")
    assert file_a == file_b
    assert len({file_a, file_b}) == 1
