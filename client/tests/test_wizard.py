"""Task 8 wizard state machine and pywebview bridge tests."""

from __future__ import annotations

import pytest

from frontcraft.core.wizard import (
    ConfirmationPoint,
    SixStepWizard,
    WizardStateError,
    WizardStep,
)
from frontcraft.harness.factory import create_harness
from frontcraft.ui import WORKBENCH_HTML, WorkbenchApi


@pytest.fixture
def wizard():
    instance = SixStepWizard(create_harness(backend="fake"))
    yield instance
    instance.close()


def test_starts_at_input_with_fake_runtime(wizard):
    snapshot = wizard.snapshot()

    assert snapshot["current_step"] == int(WizardStep.INPUTS)
    assert snapshot["current_step_label"] == "输入与需求"
    assert snapshot["harness"]["running"] is True
    assert snapshot["harness"]["healthy"] is True
    assert snapshot["logs"]
    assert snapshot["thought_process_placeholder"]


def test_workbench_html_has_required_skeleton():
    assert 'id="wizard-steps"' in WORKBENCH_HTML
    assert 'id="status-log"' in WORKBENCH_HTML
    assert 'id="thought-process-placeholder"' in WORKBENCH_HTML
    assert "强制确认点" in WORKBENCH_HTML
    assert "输入与需求" in WORKBENCH_HTML
    assert "交付包" in WORKBENCH_HTML


def test_a_flow_pauses_input_confirmation(wizard):
    state = wizard.submit_inputs(api_doc="OPENAPI fixture")

    assert state.route.flow.value == "A"
    assert state.current_step == WizardStep.INPUT_CONFIRMATION
    assert state.pending_confirmation == ConfirmationPoint.INPUT_CONFIRMATION
    snapshot = wizard.snapshot()
    assert snapshot["steps"][0]["status"] == "complete"
    assert snapshot["steps"][1]["status"] == "current"


def test_non_a_flow_stays_on_input(wizard):
    state = wizard.submit_inputs(
        api_doc="doc",
        page_requirement="order list page",
    )

    assert state.route.flow.value == "B"
    assert state.current_step == WizardStep.INPUTS
    assert state.pending_confirmation is None


def test_invalid_confirmation_is_rejected(wizard):
    with pytest.raises(WizardStateError):
        wizard.confirm_input()


def test_full_a_flow_hits_all_three_confirmation_gates(wizard):
    wizard.submit_inputs(api_doc="OPENAPI fixture")
    wizard.confirm_input()
    wizard.complete_generation()
    wizard.complete_review()

    wizard.request_real_api_testing()
    assert wizard.state.pending_confirmation == ConfirmationPoint.REAL_API_TESTING
    with pytest.raises(WizardStateError):
        wizard.complete_basic_tests()

    wizard.confirm_real_api_testing()
    assert wizard.state.real_api_enabled is True
    wizard.complete_basic_tests()
    assert wizard.state.current_step == WizardStep.DELIVERY

    wizard.request_delivery_package()
    assert wizard.state.pending_confirmation == ConfirmationPoint.FINAL_PACKAGE
    wizard.confirm_delivery_package()

    assert wizard.state.completed is True
    assert wizard.state.delivery_confirmed is True
    assert wizard.state.current_step == WizardStep.DELIVERY


def test_cancelled_real_api_keeps_mock_mode(wizard):
    wizard.submit_inputs(api_doc="OPENAPI fixture")
    wizard.confirm_input()
    wizard.complete_generation()
    wizard.complete_review()
    wizard.request_real_api_testing()

    wizard.cancel_real_api_testing()

    assert wizard.state.real_api_enabled is False
    assert wizard.state.pending_confirmation is None
    wizard.complete_basic_tests()
    assert wizard.state.current_step == WizardStep.DELIVERY


def test_close_stops_harness(wizard):
    wizard.close()

    status = wizard.harness_status
    assert status.running is False


def test_workbench_api_commands_return_json_safe_state():
    api = WorkbenchApi()
    try:
        result = api.submit_inputs(api_doc="POSTMAN fixture")

        assert result["ok"] is True
        assert result["state"]["current_step"] == int(WizardStep.INPUT_CONFIRMATION)
        assert result["state"]["pending_confirmation"] == "input_confirmation"

        confirmed = api.confirm_input()
        assert confirmed["ok"] is True
        assert confirmed["state"]["current_step"] == int(WizardStep.GENERATE)

        invalid = api.complete_basic_tests()
        assert invalid["ok"] is False
        assert isinstance(invalid["error"], str)
    finally:
        api.close()
