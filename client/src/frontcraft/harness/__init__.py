"""FrontCraft-xs dsh bridge package."""

from frontcraft.harness.base import EventCallback, Harness, Unsubscribe
from frontcraft.harness.dsh import DshConfig, DshHarness
from frontcraft.harness.factory import create_harness
from frontcraft.harness.fake import FakeHarness, FakeHarnessConfig
from frontcraft.harness.models import (
    HarnessEvent,
    HarnessError,
    HarnessStatus,
    HarnessUnavailableError,
    JsonObject,
    RpcError,
    TransportClosedError,
)
from frontcraft.harness.stdio import IncomingRequest, StdioJsonRpcSession

__all__ = [
    "DshConfig",
    "DshHarness",
    "EventCallback",
    "FakeHarness",
    "FakeHarnessConfig",
    "Harness",
    "HarnessEvent",
    "HarnessError",
    "HarnessStatus",
    "HarnessUnavailableError",
    "IncomingRequest",
    "JsonObject",
    "RpcError",
    "StdioJsonRpcSession",
    "TransportClosedError",
    "Unsubscribe",
    "create_harness",
]
