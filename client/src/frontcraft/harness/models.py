"""Shared data types for the FrontCraft-xs dsh bridge."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

JsonObject = dict[str, Any]


@dataclass(frozen=True, slots=True)
class HarnessEvent:
    """A runtime notification delivered to subscribers."""

    method: str
    payload: JsonObject
    session_id: str | None = None

    @classmethod
    def from_notification(cls, method: str, payload: JsonObject | None) -> "HarnessEvent":
        payload = payload or {}
        session_id = payload.get("sessionId")
        return cls(
            method=method,
            payload=payload,
            session_id=session_id if isinstance(session_id, str) else None,
        )


@dataclass(frozen=True, slots=True)
class HarnessStatus:
    """Snapshot of runtime availability and health."""

    running: bool
    healthy: bool | None = None
    pid: int | None = None
    version: str | None = None
    message: str = ""


class HarnessError(RuntimeError):
    """Base class for harness bridge failures."""


class HarnessUnavailableError(HarnessError):
    """Raised when no usable dsh runtime can be located."""


class TransportClosedError(HarnessError):
    """Raised when the stdio transport is closed or cannot be written."""


class RpcError(HarnessError):
    """A JSON-RPC error response from the runtime."""

    def __init__(
        self,
        method: str,
        code: int | None,
        message: str,
        data: Any = None,
    ) -> None:
        super().__init__(message)
        self.method = method
        self.message = message
        self.code = code
        self.data = data


__all__ = [
    "HarnessEvent",
    "HarnessError",
    "HarnessStatus",
    "HarnessUnavailableError",
    "JsonObject",
    "RpcError",
    "TransportClosedError",
]
