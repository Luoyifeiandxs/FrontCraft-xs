"""Harness backend selection for product code."""

from __future__ import annotations

from typing import Any, Literal

from frontcraft.harness.base import Harness
from frontcraft.harness.dsh import DshHarness
from frontcraft.harness.fake import FakeHarness, FakeHarnessConfig


def create_harness(
    backend: Literal["auto", "fake", "dsh"] = "auto",
    **kwargs: Any,
) -> Harness:
    """Return a real or fake harness.

    ``auto`` uses the real dsh bridge only when a runtime can be located;
    otherwise it returns FakeHarness so the client remains usable offline.
    """
    if backend == "fake":
        return FakeHarness(**kwargs)
    if backend == "dsh":
        return DshHarness(**kwargs)
    if backend != "auto":
        raise ValueError(f"unknown harness backend: {backend}")
    if isinstance(kwargs.get("config"), FakeHarnessConfig):
        return FakeHarness(**kwargs)
    if DshHarness.is_available(**kwargs):
        return DshHarness(**kwargs)
    return FakeHarness(**kwargs)


__all__ = ["create_harness"]
