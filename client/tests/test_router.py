import pytest

from frontcraft.core import Flow, Phase, Route, route_input


def test_api_doc_only_routes_to_a():
    result = route_input(api_doc={"openapi": "3.0.0"})
    assert result.flow == Flow.A
    assert result.phase == Phase.DEFAULT
    assert result.missing == ()


def test_api_doc_and_page_routes_to_b():
    result = route_input(
        api_doc="openapi.yaml",
        page_requirement="登录页，含表单与校验",
    )
    assert result.flow == Flow.B
    assert result.phase == Phase.DEFAULT
    assert result.missing == ()


def test_page_only_routes_to_b_pending_interface():
    result = route_input(page_requirement="商品列表页")
    assert result.flow == Flow.B
    assert result.phase == Phase.PENDING_INTERFACE
    assert result.missing == ("api_doc",)


def test_existing_code_with_modification_request_routes_to_c():
    result = route_input(
        existing_code="D:/repo",
        modification_request="把表格改为卡片布局",
    )
    assert result.flow == Flow.C
    assert result.phase == Phase.DEFAULT
    assert result.missing == ()


def test_c_takes_precedence_over_api_doc_only():
    result = route_input(
        api_doc="openapi.yaml",
        existing_code="D:/repo",
        modification_request="把表格改为卡片布局",
    )
    assert result.flow == Flow.C
    assert result.phase == Phase.DEFAULT
    assert result.missing == ()


def test_c_takes_precedence_over_full_b_inputs():
    result = route_input(
        api_doc="openapi.yaml",
        page_requirement="列表页",
        existing_code="D:/repo",
        modification_request="改用卡片布局",
    )
    assert result.flow == Flow.C
    assert result.phase == Phase.DEFAULT
    assert result.missing == ()


def test_c_takes_precedence_over_pending_b_inputs():
    result = route_input(
        page_requirement="列表页",
        existing_code="D:/repo",
        modification_request="改用卡片布局",
    )
    assert result.flow == Flow.C
    assert result.phase == Phase.DEFAULT
    assert result.missing == ()


def test_no_input_clarifies():
    result = route_input()
    assert result.flow == Flow.CLARIFY
    assert result.missing == ("api_doc", "page_requirement", "modification_request")


def test_existing_code_without_modification_request_clarifies():
    result = route_input(existing_code="D:/repo")
    assert result.flow == Flow.CLARIFY
    assert result.missing == ("modification_request",)


def test_api_doc_with_code_but_no_modification_request_clarifies():
    result = route_input(api_doc="openapi.yaml", existing_code="D:/repo")
    assert result.flow == Flow.CLARIFY
    assert result.missing == ("modification_request",)


@pytest.mark.parametrize(
    "value",
    [None, "", "   ", [], (), {}, set(), frozenset(), False, 0, 0.0],
)
def test_empty_inputs_are_treated_as_absent(value):
    assert route_input(api_doc=value).flow == Flow.CLARIFY
    assert route_input(page_requirement=value).flow == Flow.CLARIFY
    assert route_input(existing_code=value).flow == Flow.CLARIFY
    assert route_input(modification_request=value, existing_code="D:/repo").flow == Flow.CLARIFY


@pytest.mark.parametrize("value", [True, "text", ["item"], {"k": 1}])
def test_non_booleans_preserve_orientation_of_combinations(value):
    result = route_input(api_doc=value)
    assert result.flow == Flow.A

    result = route_input(
        api_doc=value,
        page_requirement=value,
    )
    assert result.flow == Flow.B
    assert result.phase == Phase.DEFAULT

    result = route_input(page_requirement=value)
    assert result.flow == Flow.B
    assert result.phase == Phase.PENDING_INTERFACE

    result = route_input(
        existing_code=value,
        modification_request=value,
    )
    assert result.flow == Flow.C


def test_mixed_empty_inputs_route_correctly():
    assert route_input(
        api_doc={"openapi": "3.0"},
        page_requirement="",
        existing_code=[],
    ).flow == Flow.A

    assert route_input(
        api_doc=None,
        page_requirement="看板页",
        existing_code=[],
    ).flow == Flow.B

    missing = route_input(
        api_doc="openapi.yaml",
        page_requirement="",
        existing_code="D:/repo",
        modification_request=None,
    )
    assert missing.flow == Flow.CLARIFY
    assert missing.missing == ("modification_request",)


def test_route_is_a_frozen_dataclass():
    route = route_input(api_doc="api.json")
    assert isinstance(route, Route)
    with pytest.raises(AttributeError):
        route.flow = Flow.B
