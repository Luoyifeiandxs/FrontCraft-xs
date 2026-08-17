"""Dependency-free JSON-RPC 2.0 client for a stdio child process."""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frontcraft.harness.models import HarnessEvent, RpcError, TransportClosedError

logger = logging.getLogger(__name__)

JsonValue = Any
JsonObject = dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class _Response:
    ok: bool
    value: JsonValue


@dataclass(frozen=True, slots=True)
class IncomingRequest:
    id: str | int
    method: str
    params: JsonObject


def _put_nowait(target: queue.Queue, item: Any) -> None:
    try:
        target.put_nowait(item)
    except queue.Full:
        pass


class StdioJsonRpcSession:
    """Synchronous JSON-RPC 2.0 transport over a child process's stdin/stdout."""

    def __init__(
        self,
        argv: tuple[str, ...] | list[str],
        *,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        request_timeout_seconds: float = 30.0,
        shutdown_timeout_seconds: float = 3.0,
    ) -> None:
        if not argv:
            raise ValueError("argv must contain at least one executable")
        self.argv = [str(item) for item in argv]
        self.cwd = str(Path(cwd).resolve()) if cwd is not None else None
        self.env = dict(env) if env is not None else None
        self.request_timeout_seconds = request_timeout_seconds
        self.shutdown_timeout_seconds = shutdown_timeout_seconds

        self._process: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pending: dict[str, tuple[queue.Queue, str]] = {}
        self._subscribers: set[Any] = set()
        self._requests: queue.Queue[IncomingRequest] = queue.Queue()
        self._stderr_lines: deque[str] = deque(maxlen=200)
        self._next_request_id = 1
        self._closed = False

    @property
    def running(self) -> bool:
        proc = self._process
        return proc is not None and proc.poll() is None

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    def start(self) -> None:
        if self.running:
            return
        if self._closed:
            raise TransportClosedError("stdio JSON-RPC session was already closed")
        self._process = subprocess.Popen(
            self.argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=self.cwd,
            env=self.env,
            bufsize=1,
        )
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name="frontcraft-dsh-stdio-reader",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop,
            name="frontcraft-dsh-stderr",
            daemon=True,
        )
        self._reader_thread.start()
        self._stderr_thread.start()

    def request(
        self,
        method: str,
        params: JsonObject | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> JsonValue:
        if not self.running:
            raise TransportClosedError("dsh runtime is not running")
        request_id = str(self._next_request_id)
        self._next_request_id += 1
        waiter: queue.Queue = queue.Queue(maxsize=1)
        with self._lock:
            self._pending[request_id] = (waiter, method)

        message: JsonObject = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            message["params"] = params
        self._write_message(message)

        timeout = self.request_timeout_seconds if timeout_seconds is None else timeout_seconds
        try:
            item = waiter.get(timeout=timeout)
        except queue.Empty:
            with self._lock:
                self._pending.pop(request_id, None)
            suffix = self.stderr_tail()
            detail = f"\n{suffix}" if suffix else ""
            raise TimeoutError(
                f"{method} timed out after {timeout} seconds{detail}"
            ) from None
        if isinstance(item, BaseException):
            raise item
        if not item.ok:
            raise item.value
        return item.value

    def notify(self, method: str, params: JsonObject | None = None) -> None:
        message: JsonObject = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write_message(message)

    def subscribe(self, callback) -> Any:
        with self._lock:
            self._subscribers.add(callback)

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers.discard(callback)

        return unsubscribe

    def next_request(self, timeout_seconds: float | None = None) -> IncomingRequest:
        return self._requests.get(timeout=timeout_seconds)

    def respond(self, request_id: str | int, result: JsonValue) -> None:
        self._write_message({"jsonrpc": "2.0", "id": request_id, "result": result})

    def respond_error(
        self,
        request_id: str | int,
        *,
        code: int,
        message: str,
        data: JsonValue = None,
    ) -> None:
        error: JsonObject = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self._write_message({"jsonrpc": "2.0", "id": request_id, "error": error})

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._process
        if proc is not None:
            if proc.poll() is None:
                try:
                    self.request(
                        "shutdown",
                        timeout_seconds=self.shutdown_timeout_seconds,
                    )
                except Exception as exc:
                    logger.debug("dsh shutdown request failed: %s", exc)
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
            try:
                proc.wait(timeout=self.shutdown_timeout_seconds)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            self._process = None
            self._fail_pending(
                TransportClosedError("dsh runtime closed by local client")
            )
            if self._reader_thread is not None and self._reader_thread.is_alive():
                self._reader_thread.join(timeout=0.5)
            if self._stderr_thread is not None and self._stderr_thread.is_alive():
                self._stderr_thread.join(timeout=0.5)
        with self._lock:
            self._subscribers.clear()

    def stderr_tail(self) -> str:
        with self._lock:
            return "\n".join(self._stderr_lines)

    def _write_message(self, message: JsonObject) -> None:
        proc = self._process
        if proc is None or proc.stdin is None:
            raise TransportClosedError("dsh runtime is not running")
        try:
            payload = json.dumps(message, separators=(",", ":")) + "\n"
            with self._write_lock:
                proc.stdin.write(payload)
                proc.stdin.flush()
        except Exception as exc:
            raise TransportClosedError(
                "failed to write to dsh runtime"
            ) from exc

    def _reader_loop(self) -> None:
        proc = self._process
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("ignoring non-JSON dsh stdout line")
                    continue
                self._handle_message(message)
        finally:
            self._fail_pending(
                TransportClosedError("dsh runtime stdout closed")
            )

    def _stderr_loop(self) -> None:
        proc = self._process
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            with self._lock:
                self._stderr_lines.append(line.rstrip())

    def _handle_message(self, message: Any) -> None:
        if not isinstance(message, dict):
            return
        msg_id = message.get("id")
        method = message.get("method")

        if "id" in message and isinstance(method, str):
            params = message.get("params")
            self._requests.put(
                IncomingRequest(
                    id=msg_id,
                    method=method,
                    params=params if isinstance(params, dict) else {},
                )
            )
            return

        if "id" in message:
            with self._lock:
                entry = self._pending.pop(str(msg_id), None)
            if entry is None:
                return
            waiter, requested_method = entry
            error = message.get("error")
            if isinstance(error, dict):
                _put_nowait(
                    waiter,
                    _Response(
                        ok=False,
                        value=RpcError(
                            method=requested_method,
                            code=error.get("code"),
                            message=str(error.get("message", "JSON-RPC error")),
                            data=error.get("data"),
                        ),
                    ),
                )
            else:
                _put_nowait(waiter, _Response(ok=True, value=message.get("result")))
            return

        if isinstance(method, str):
            params = message.get("params")
            event = HarnessEvent.from_notification(
                method=method,
                payload=params if isinstance(params, dict) else None,
            )
            with self._lock:
                callbacks = list(self._subscribers)
            for callback in callbacks:
                try:
                    callback(event)
                except Exception:
                    logger.exception("dsh event callback failed for %s", method)

    def _fail_pending(self, exc: BaseException) -> None:
        with self._lock:
            entries = list(self._pending.values())
            self._pending.clear()
        for waiter, _method in entries:
            _put_nowait(waiter, exc)


__all__ = [
    "IncomingRequest",
    "StdioJsonRpcSession",
]
