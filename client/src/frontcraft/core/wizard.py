"""Task 8 six-step wizard state machine.

This module owns product-facing wizard state.  It deliberately models the
A-flow as an offline mock only; parsing, generation, tests, and packaging stay
outside this Task 8 skeleton.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum, IntEnum
from typing import Any

from frontcraft.core.router import Flow, Route, route_input
from frontcraft.harness.base import Harness, Unsubscribe
from frontcraft.harness.models import HarnessEvent, HarnessStatus


class WizardStep(IntEnum):
    """The ordered steps displayed by the workbench."""

    INPUTS = 1
    INPUT_CONFIRMATION = 2
    GENERATE = 3
    REVIEW = 4
    BASIC_TESTS = 5
    DELIVERY = 6


STEP_LABELS: dict[WizardStep, str] = {
    WizardStep.INPUTS: "输入与需求",
    WizardStep.INPUT_CONFIRMATION: "输入确认",
    WizardStep.GENERATE: "生成代码",
    WizardStep.REVIEW: "评审",
    WizardStep.BASIC_TESTS: "基础测试",
    WizardStep.DELIVERY: "交付包",
}


class ConfirmationPoint(str, Enum):
    """Mandatory manual gates required by the product design."""

    INPUT_CONFIRMATION = "input_confirmation"
    REAL_API_TESTING = "real_api_testing"
    FINAL_PACKAGE = "final_package"


class WizardStateError(ValueError):
    """Raised when a UI command violates the wizard state contract."""


@dataclass(frozen=True, slots=True)
class StatusLog:
    """A small, display-safe state log record."""

    category: str
    message: str
    at: str


@dataclass(slots=True)
class WizardState:
    """Serializable state consumed by the pywebview workbench."""

    current_step: WizardStep = WizardStep.INPUTS
    completed_steps: set[WizardStep] = field(default_factory=set)
    pending_confirmation: ConfirmationPoint | None = None
    route: Route | None = None
    real_api_enabled: bool = False
    delivery_confirmed: bool = False
    completed: bool = False
    input_summary: dict[str, bool] = field(default_factory=dict)
    logs: list[StatusLog] = field(default_factory=list)
    thought_process_placeholder: str = (
        "过程摘要占位：Task 8 只展示可追溯的阶段摘要，不执行或展示模型推理。"
    )


class SixStepWizard:
    """A UI-facing A-flow mock controller backed by a product harness contract."""

    def __init__(self, harness: Harness) -> None:
        self._harness = harness
        self._unsubscribe: Unsubscribe | None = self._harness.subscribe(
            self._on_harness_event
        )
        self.state = WizardState()
        self._harness_status = self._harness.start()
        self._add_log(
            "runtime",
            f"Mock Harness 已就绪：{self._harness_status.message or 'running'}。",
        )
        self._add_log("wizard", "六步向导已创建，等待输入接口文档。")

    @property
    def harness_status(self) -> HarnessStatus:
        return self._harness.health()

    def close(self) -> None:
        """Detach event listeners and stop the owned harness."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._harness.stop()

    def submit_inputs(
        self,
        *,
        api_doc: Any = "",
        page_requirement: Any = "",
        existing_code: Any = "",
        modification_request: Any = "",
    ) -> WizardState:
        """Apply hard-coded routing and pause at the input confirmation gate."""
        self._require_step(WizardStep.INPUTS)
        route = route_input(
            api_doc=api_doc,
            page_requirement=page_requirement,
            existing_code=existing_code,
            modification_request=modification_request,
        )
        self.state.route = route
        self.state.input_summary = {
            "api_doc": bool(str(api_doc).strip()),
            "page_requirement": bool(str(page_requirement).strip()),
            "existing_code": bool(str(existing_code).strip()),
            "modification_request": bool(str(modification_request).strip()),
        }

        if route.flow is not Flow.A:
            self._add_log("route", f"当前输入路由为 {route.flow.value}：{route.notes}")
            self._add_log("route", "Task 8 仅提供 A 流程 mock；请提交仅包含接口文档的输入。")
            return self.state

        self.state.completed_steps.add(WizardStep.INPUTS)
        self.state.current_step = WizardStep.INPUT_CONFIRMATION
        self.state.pending_confirmation = ConfirmationPoint.INPUT_CONFIRMATION
        self._add_log("route", "硬编码路由已识别 A 流程：接口解析 → 代码生成 → 基础测试。")
        self._add_log("confirmation", "已暂停：请人工确认接口输入后继续。")
        self._notify_mock_stage("input-ready")
        return self.state

    def confirm_input(self) -> WizardState:
        self._require_confirmation(ConfirmationPoint.INPUT_CONFIRMATION)
        self.state.pending_confirmation = None
        self.state.completed_steps.add(WizardStep.INPUT_CONFIRMATION)
        self.state.current_step = WizardStep.GENERATE
        self._add_log("confirmation", "输入确认已完成；可进入生成代码 mock 步骤。")
        return self.state

    def complete_generation(self) -> WizardState:
        self._require_step(WizardStep.GENERATE)
        self._complete_current_step(WizardStep.REVIEW, "生成代码 mock 已完成，等待评审。")
        self._notify_mock_stage("generation-complete")
        return self.state

    def complete_review(self) -> WizardState:
        self._require_step(WizardStep.REVIEW)
        self._complete_current_step(WizardStep.BASIC_TESTS, "评审 mock 已完成，等待基础测试。")
        self._notify_mock_stage("review-complete")
        return self.state

    def request_real_api_testing(self) -> WizardState:
        self._require_step(WizardStep.BASIC_TESTS)
        if self.state.real_api_enabled:
            return self.state
        self.state.pending_confirmation = ConfirmationPoint.REAL_API_TESTING
        self._add_log("confirmation", "已暂停：开启真实 API 测试需要人工确认。")
        return self.state

    def confirm_real_api_testing(self) -> WizardState:
        self._require_confirmation(ConfirmationPoint.REAL_API_TESTING)
        self.state.pending_confirmation = None
        self.state.real_api_enabled = True
        self._add_log("confirmation", "真实 API 测试已确认。Task 8 仅记录开关，不执行真实请求。")
        return self.state

    def cancel_real_api_testing(self) -> WizardState:
        self._require_confirmation(ConfirmationPoint.REAL_API_TESTING)
        self.state.pending_confirmation = None
        self.state.real_api_enabled = False
        self._add_log("confirmation", "保留默认 mock 测试模式。")
        return self.state

    def complete_basic_tests(self) -> WizardState:
        if (
            self.state.pending_confirmation
            is ConfirmationPoint.REAL_API_TESTING
        ):
            raise WizardStateError("请先确认或取消真实 API 测试开关。")
        self._require_step(WizardStep.BASIC_TESTS)
        mode = "真实 API（仅状态记录）" if self.state.real_api_enabled else "mock"
        self._complete_current_step(WizardStep.DELIVERY, f"基础测试 mock 已完成（模式：{mode}）。")
        self._notify_mock_stage("tests-complete")
        return self.state

    def request_delivery_package(self) -> WizardState:
        self._require_step(WizardStep.DELIVERY)
        if self.state.pending_confirmation is None:
            self.state.pending_confirmation = ConfirmationPoint.FINAL_PACKAGE
            self._add_log("confirmation", "已暂停：最终打包交付需要人工确认。")
        return self.state

    def confirm_delivery_package(self) -> WizardState:
        self._require_confirmation(ConfirmationPoint.FINAL_PACKAGE)
        self.state.pending_confirmation = None
        self.state.delivery_confirmed = True
        self.state.completed_steps.add(WizardStep.DELIVERY)
        self.state.completed = True
        self._add_log("confirmation", "最终打包已确认。Task 8 未创建 zip，实际交付留给 Task 9 联调。")
        self._notify_mock_stage("delivery-confirmed")
        return self.state

    def snapshot(self) -> dict[str, Any]:
        """Return JSON-safe workbench data without exposing model reasoning."""
        status = self.harness_status
        return {
            "current_step": int(self.state.current_step),
            "current_step_label": STEP_LABELS[self.state.current_step],
            "steps": [
                {
                    "id": int(step),
                    "label": STEP_LABELS[step],
                    "status": self._step_status(step),
                }
                for step in WizardStep
            ],
            "route": self._route_snapshot(),
            "pending_confirmation": (
                self.state.pending_confirmation.value
                if self.state.pending_confirmation is not None
                else None
            ),
            "real_api_enabled": self.state.real_api_enabled,
            "delivery_confirmed": self.state.delivery_confirmed,
            "completed": self.state.completed,
            "input_summary": dict(self.state.input_summary),
            "harness": {
                "running": status.running,
                "healthy": status.healthy,
                "version": status.version,
                "message": status.message,
            },
            "logs": [asdict(record) for record in self.state.logs],
            "thought_process_placeholder": self.state.thought_process_placeholder,
        }

    def _route_snapshot(self) -> dict[str, Any] | None:
        route = self.state.route
        if route is None:
            return None
        return {
            "flow": route.flow.value,
            "phase": route.phase.value,
            "missing": list(route.missing),
            "notes": route.notes,
        }

    def _step_status(self, step: WizardStep) -> str:
        if step in self.state.completed_steps:
            return "complete"
        if step is self.state.current_step:
            return "current"
        return "pending"

    def _complete_current_step(self, next_step: WizardStep, message: str) -> None:
        self.state.completed_steps.add(self.state.current_step)
        self.state.current_step = next_step
        self._add_log("wizard", message)

    def _require_step(self, step: WizardStep) -> None:
        if self.state.current_step is not step:
            raise WizardStateError(
                f"当前步骤是“{STEP_LABELS[self.state.current_step]}”，不能执行“{STEP_LABELS[step]}”操作。"
            )
        if self.state.pending_confirmation is not None:
            raise WizardStateError("当前存在待确认操作，必须先由用户处理。")

    def _require_confirmation(self, confirmation: ConfirmationPoint) -> None:
        if self.state.pending_confirmation is not confirmation:
            raise WizardStateError("当前操作不是待确认的人工确认点。")

    def _notify_mock_stage(self, stage: str) -> None:
        try:
            self._harness.notify("frontcraft/mock-stage", {"stage": stage})
        except Exception as exc:  # pragma: no cover - defensive UI observability
            self._add_log("runtime", f"Mock Harness 状态通知失败：{exc}")

    def _on_harness_event(self, event: HarnessEvent) -> None:
        stage = event.payload.get("stage")
        suffix = f"（{stage}）" if isinstance(stage, str) else ""
        self._add_log("runtime", f"Harness 事件：{event.method}{suffix}")

    def _add_log(self, category: str, message: str) -> None:
        self.state.logs.append(
            StatusLog(
                category=category,
                message=message,
                at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        )


__all__ = [
    "ConfirmationPoint",
    "SixStepWizard",
    "STEP_LABELS",
    "StatusLog",
    "WizardState",
    "WizardStateError",
    "WizardStep",
]
