"""Offline FakeHarness with the same product-facing contract as DshHarness."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from frontcraft.harness.models import (
    HarnessEvent,
    HarnessStatus,
    RpcError,
    TransportClosedError,
)


@dataclass(slots=True)
class FakeHarnessConfig:
    version: str = "fake-0.1.0"
    responses: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, dict[str, Any]] = field(default_factory=dict)


class FakeHarness:
    """Deterministic harness for tests, demos, and offline development."""

    def __init__(
        self,
        config: FakeHarnessConfig | None = None,
        **kwargs: Any,
    ) -> None:
        if config is not None and kwargs:
            raise TypeError("pass either FakeHarnessConfig or keyword options, not both")
        self.config = config or FakeHarnessConfig(**kwargs)
        self._responses = dict(self.config.responses)
        self._responses.setdefault("health", {"status": "ok"})
        self._responses.setdefault(
            "initialize",
            {
                "serverInfo": {
                    "name": "frontcraft-fake",
                    "version": self.config.version,
                }
            },
        )
        self._callbacks: set[Callable[[HarnessEvent], None]] = set()
        self._emitted: list[HarnessEvent] = []
        self._lock = threading.Lock()
        self._status = HarnessStatus(running=False, message="stopped")

    def start(self) -> HarnessStatus:
        if self._status.running:
            return self._status
        self._status = HarnessStatus(
            running=True,
            healthy=True,
            pid=os.getpid(),
            version=self.config.version,
            message="fake runtime started",
        )
        return self._status

    def stop(self) -> None:
        self._status = HarnessStatus(running=False, message="stopped")

    def health(self) -> HarnessStatus:
        if not self._status.running:
            return HarnessStatus(
                running=False,
                healthy=False,
                version=self.config.version,
                message="fake runtime is not running",
            )
        result = self.request("health")
        healthy = bool(result.get("ok", result.get("status") == "ok"))
        return HarnessStatus(
            running=True,
            healthy=healthy,
            pid=os.getpid(),
            version=self.config.version,
            message=str(result),
        )

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if not self._status.running:
            raise TransportClosedError("fake runtime is not running")
        error = self.config.errors.get(method)
        if error is not None:
            raise RpcError(
                method=method,
                code=error.get("code", -32000),
                message=str(error.get("message", "fake JSON-RPC error")),
                data=error.get("data"),
            )
        result = self._responses.get(method, {"ok": True, "method": method})
        if not isinstance(result, dict):
            raise TypeError(f"{method} response must be a JSON object")
        return dict(result)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self._status.running:
            raise TransportClosedError("fake runtime is not running")
        self.emit_event(HarnessEvent.from_notification(method, params))

    def subscribe(self, callback: Callable[[HarnessEvent], None]) -> Any:
        with self._lock:
            self._callbacks.add(callback)

        def unsubscribe() -> None:
            with self._lock:
                self._callbacks.discard(callback)

        return unsubscribe

    def emit_event(self, event: HarnessEvent | dict[str, Any]) -> None:
        if isinstance(event, dict):
            event = HarnessEvent.from_notification(
                method=str(event.get("method", "event")),
                payload=event.get("params"),
            )
        self._emitted.append(event)
        with self._lock:
            callbacks = list(self._callbacks)
        for callback in callbacks:
            callback(event)

    @property
    def emitted_events(self) -> list[HarnessEvent]:
        return list(self._emitted)

    def __enter__(self) -> "FakeHarness":
        self.start()
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.stop()


__all__ = ["FakeHarness", "FakeHarnessConfig"]
