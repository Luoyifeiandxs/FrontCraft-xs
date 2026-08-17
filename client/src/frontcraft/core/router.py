"""Hard-coded input routing for FrontCraft-xs tasks.

Routing is product logic and must never depend on a model. The rules mirror
``doc/requirements.md``:

- interface doc only -> flow A
- interface doc + page requirement -> flow B
- page requirement only -> flow B (pending interface)
- existing code + modification request -> flow C
- anything incomplete -> clarify
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Flow(str, Enum):
    """Routing targets for a task."""

    A = "A"
    B = "B"
    C = "C"
    CLARIFY = "CLARIFY"


class Phase(str, Enum):
    """Fine-grained phase within a routed flow."""

    DEFAULT = "DEFAULT"
    PENDING_INTERFACE = "PENDING_INTERFACE"


@dataclass(frozen=True)
class Route:
    """Result of routing an input combination."""

    flow: Flow
    phase: Phase = Phase.DEFAULT
    missing: tuple[str, ...] = ()
    notes: str = ""


def _present(value: Any) -> bool:
    """Return whether a user-supplied input is non-empty."""

    if value is None:
        return False
    if value is False:
        return False
    if isinstance(value, (int, float)) and value == 0:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        return len(value) > 0
    return True


def route_input(
    api_doc: Any = False,
    page_requirement: Any = False,
    existing_code: Any = False,
    modification_request: Any = False,
) -> Route:
    """Route an input combination to A, B, C or clarify.

    Precedence: existing code + modification request (C), then interface doc +
    page requirement (B), then interface doc only (A), then page requirement
    only (B, pending interface). Unsupported or incomplete combinations are
    returned as ``Flow.CLARIFY`` with the missing inputs spelled out.
    """

    has_doc = _present(api_doc)
    has_page = _present(page_requirement)
    has_code = _present(existing_code)
    has_mod = _present(modification_request)

    if not (has_doc or has_page or has_code):
        return Route(
            Flow.CLARIFY,
            missing=("api_doc", "page_requirement", "modification_request"),
            notes="尚未提供任何输入，请补传接口文档、页面需求或已有代码。",
        )

    if has_code and not has_mod:
        return Route(
            Flow.CLARIFY,
            missing=("modification_request",),
            notes="已有代码需要配合修改需求才能进入 C 流程。",
        )

    if has_code and has_mod:
        return Route(
            Flow.C,
            notes="代码分析 -> 增量修订 -> 兼容性再测试。",
        )

    if has_doc and has_page:
        return Route(
            Flow.B,
            notes="接口解析 -> 完整页面生成 -> 对接代码 -> 基础测试。",
        )

    if has_doc:
        return Route(
            Flow.A,
            notes="接口解析 -> 前端代码生成 -> 基础测试。",
        )

    if has_page:
        return Route(
            Flow.B,
            Phase.PENDING_INTERFACE,
            missing=("api_doc",),
            notes="未识别到接口文档，需补传接口文档或选择先用 mock 接口出页面。",
        )

    return Route(
        Flow.C,
        notes="代码分析 -> 增量修订 -> 兼容性再测试。",
    )