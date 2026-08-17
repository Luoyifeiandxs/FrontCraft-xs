"""Harness protocol implemented by real and offline backends."""

from __future__ import annotations

from typing import Any, Callable, Protocol, runtime_checkable

from frontcraft.harness.models import HarnessEvent, HarnessStatus

EventCallback = Callable[[HarnessEvent], None]
Unsubscribe = Callable[[], None]


@runtime_checkable
class Harness(Protocol):
    """Product-facing contract used by ``client/core`` and UI code."""

    def start(self) -> HarnessStatus:
        ...

    def stop(self) -> None:
        ...

    def health(self) -> HarnessStatus:
        ...

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        ...

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        ...

    def subscribe(self, callback: EventCallback) -> Unsubscribe:
        ...


__all__ = ["EventCallback", "Harness", "Unsubscribe"]
