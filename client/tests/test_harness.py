import sys
import time
from pathlib import Path

import pytest

from frontcraft.harness import (
    DshConfig,
    DshHarness,
    FakeHarness,
    RpcError,
    StdioJsonRpcSession,
    create_harness,
)


def _mini_runtime_script() -> str:
    return "\n".join(
        [
            "import json",
            "import sys",
            "for line in sys.stdin:",
            "    line = line.strip()",
            "    if not line:",
            "        continue",
            "    message = json.loads(line)",
            "    request_id = message.get('id')",
            "    method = message.get('method')",
            "    if request_id is not None:",
            "        if method == 'shutdown':",
            "            result = {'ok': True}",
            "        elif method == 'initialize':",
            "            result = {'serverInfo': {'name': 'mini-dsh', 'version': 'test'}}",
            "        elif method == 'health':",
            "            result = {'status': 'ok'}",
            "        else:",
            "            result = {'echo': method, 'params': message.get('params')}",
            "        response = {'jsonrpc': '2.0', 'id': request_id, 'result': result}",
            "        sys.stdout.write(json.dumps(response) + chr(10))",
            "        sys.stdout.flush()",
            "        if method == 'shutdown':",
            "            break",
            "    elif method is not None:",
            "        notification = {'jsonrpc': '2.0', 'method': method}",
            "        if 'params' in message:",
            "            notification['params'] = message['params']",
            "        sys.stdout.write(json.dumps(notification) + chr(10))",
            "        sys.stdout.flush()",
        ]
    )


def _wait_until(predicate, timeout_seconds=2.0):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not met before timeout")


def test_stdio_session_request_event_and_close():
    session = StdioJsonRpcSession(
        [sys.executable, "-c", _mini_runtime_script()],
        request_timeout_seconds=2.0,
        shutdown_timeout_seconds=2.0,
    )
    session.start()
    try:
        assert session.pid is not None
        result = session.request("ping", {"value": 1})
        assert result["echo"] == "ping"

        events = []
        unsubscribe = session.subscribe(events.append)
        session.notify("runtime/event", {"kind": "ready"})
        _wait_until(lambda: bool(events))
        assert events[0].method == "runtime/event"
        unsubscribe()
    finally:
        session.close()


def test_dsh_harness_start_health_request_stop(tmp_path: Path):
    config = DshConfig(
        launch_args=(sys.executable, "-c", _mini_runtime_script()),
        cwd=tmp_path,
        session_root=tmp_path / "sessions",
        request_timeout_seconds=2.0,
        shutdown_timeout_seconds=2.0,
    )
    harness = DshHarness(config)
    try:
        status = harness.start()
        assert status.running is True
        assert status.healthy is True
        assert status.version == "test"

        health = harness.health()
        assert health.healthy is True

        result = harness.request("session/prompt", {"sessionId": "demo"})
        assert result["echo"] == "session/prompt"
    finally:
        harness.stop()

    assert harness.health().running is False


def test_fake_harness_core_lifecycle_and_events():
    with FakeHarness() as harness:
        assert harness.health().healthy is True
        result = harness.request("session/prompt", {"sessionId": "demo"})
        assert result["ok"] is True

        events = []
        unsubscribe = harness.subscribe(events.append)
        harness.emit_event(
            {
                "method": "session.event",
                "params": {"sessionId": "demo", "kind": "agent/started"},
            }
        )
        unsubscribe()

        assert len(events) == 1
        assert events[0].session_id == "demo"
        assert events[0].payload["kind"] == "agent/started"

    assert harness.health().running is False


def test_fake_harness_error_response():
    with FakeHarness(
        errors={"session/prompt": {"code": -32000, "message": "boom"}}
    ) as harness:
        with pytest.raises(RpcError) as exc_info:
            harness.request("session/prompt")
        assert exc_info.value.code == -32000
        assert exc_info.value.message == "boom"


def test_create_harness_fake_backend():
    assert isinstance(create_harness(backend="fake"), FakeHarness)


def test_create_harness_auto_falls_back_to_fake(monkeypatch):
    monkeypatch.setattr(
        DshHarness,
        "is_available",
        staticmethod(lambda **kwargs: False),
    )
    assert isinstance(create_harness(), FakeHarness)
