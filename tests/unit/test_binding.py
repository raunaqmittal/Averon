"""
Unit tests for Step 3: safe argument binding, mutating-tool detection,
plan completeness check and the default fallback plan. Pure Python — no mocks needed.
"""

import pytest

from averon.planner.dag_planner import DAGPlanner, PlannerError
from averon.schemas.plan import ExecutionPlan, PlanStep, RiskTier
from averon.schemas.request import ComplexityLevel, ExtractedRequest, IntentType
from averon.tools.registry import ToolRegistry, bind_args, is_mutating

pytestmark = pytest.mark.unit

USD = {"vendor_name": "CDW Corp", "item_description": "mice", "quantity": 4, "unit_price": 95.0,
       "currency": "USD", "cost_center": "IT-HARDWARE"}
EUR = {**USD, "currency": "EUR"}
VENDOR = {"vendor_id": "CDW-001", "status": "PREFERRED"}


# --- bind_args ---------------------------------------------------------------

def test_bind_read_only_tools_from_extracted_request():
    assert bind_args("lookup_vendor", USD, {}, "wf") == {"vendor_name": "CDW Corp"}
    assert bind_args("check_budget", USD, {}, "wf") == {"cost_center": "IT-HARDWARE"}
    assert bind_args("get_fx_rate", EUR, {}, "wf") == {"from_currency": "EUR"}


def test_bind_compute_total_usd_uses_rate_1():
    args = bind_args("compute_total", USD, {}, "wf")
    assert args == {"quantity": 4, "unit_price": 95.0, "fx_rate": 1.0}


def test_bind_compute_total_non_usd_uses_fetched_rate():
    args = bind_args("compute_total", EUR, {"get_fx_rate": {"rate": 1.085}}, "wf")
    assert args["fx_rate"] == 1.085


def test_bind_compute_total_non_usd_without_rate_fails():
    """Never assume a rate of 1.0 for a foreign currency."""
    with pytest.raises(ValueError, match="No FX rate"):
        bind_args("compute_total", EUR, {}, "wf")


def test_bind_compute_total_unknown_currency_fails():
    with pytest.raises(ValueError, match="No FX rate"):
        bind_args("compute_total", {**USD, "currency": None}, {}, "wf")


@pytest.mark.parametrize("tool, missing", [
    ("lookup_vendor", "vendor_name"),
    ("check_budget", "cost_center"),
    ("get_fx_rate", "currency"),
    ("compute_total", "unit_price"),
])
def test_bind_fails_when_input_missing(tool, missing):
    """A missing vendor name must not become a match-everything lookup."""
    with pytest.raises(ValueError):
        bind_args(tool, {**USD, missing: None}, {}, "wf")


def test_bind_purchase_order_uses_verified_values():
    done = {"lookup_vendor": VENDOR, "compute_total": {"grand_total_usd": 380.0}}
    args = bind_args("create_purchase_order", USD, done, "abc-123")
    assert args["vendor_id"] == "CDW-001"
    assert args["amount_usd"] == 380.0
    assert args["cost_center"] == "IT-HARDWARE"
    assert args["idempotency_key"] == "po-abc-123"


def test_bind_purchase_order_needs_vendor_and_total():
    with pytest.raises(ValueError, match="Vendor is not in the registry"):
        bind_args("create_purchase_order", USD, {"compute_total": {"grand_total_usd": 1.0}}, "wf")
    with pytest.raises(ValueError, match="Total was not computed"):
        bind_args("create_purchase_order", USD, {"lookup_vendor": VENDOR}, "wf")


def test_bind_unknown_tool_fails():
    with pytest.raises(ValueError, match="Unknown tool"):
        bind_args("delete_everything", USD, {}, "wf")


def test_is_mutating_comes_from_catalog():
    assert is_mutating("create_purchase_order") is True
    assert is_mutating("lookup_vendor") is False
    assert is_mutating("no_such_tool") is False


# --- planner: completeness check + default plan -----------------------------

def _planner() -> DAGPlanner:
    return DAGPlanner(gateway=None, registry=ToolRegistry(), settings=None)


def _request(currency: str = "USD") -> ExtractedRequest:
    return ExtractedRequest(
        intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW, currency=currency
    )


def test_default_plan_usd_is_valid_and_complete():
    planner, request = _planner(), _request("USD")
    plan = planner.default_plan(request)

    assert [s.tool_name for s in plan.steps] == [
        "lookup_vendor", "check_budget", "compute_total", "create_purchase_order",
    ]
    assert plan.steps[-1].risk_tier == RiskTier.MUTATING
    planner._validate(plan, {t["name"] for t in ToolRegistry().catalog()})
    planner.check_complete(plan, request)


def test_default_plan_non_usd_fetches_fx_before_total():
    planner, request = _planner(), _request("EUR")
    plan = planner.default_plan(request)
    by_tool = {s.tool_name: s for s in plan.steps}

    assert by_tool["get_fx_rate"].step_id in by_tool["compute_total"].depends_on
    planner._validate(plan, {t["name"] for t in ToolRegistry().catalog()})
    planner.check_complete(plan, request)


def test_check_complete_rejects_plan_without_budget_check():
    plan = _planner().default_plan(_request())
    plan.steps = [s for s in plan.steps if s.tool_name != "check_budget"]
    with pytest.raises(PlannerError, match="missing required steps: check_budget"):
        _planner().check_complete(plan, _request())


def test_check_complete_rejects_non_usd_total_without_fx_dependency():
    plan = ExecutionPlan(steps=[
        PlanStep(step_id="S1", tool_name="lookup_vendor", description="v"),
        PlanStep(step_id="S2", tool_name="check_budget", description="b"),
        PlanStep(step_id="S3", tool_name="get_fx_rate", description="fx"),
        PlanStep(step_id="S4", tool_name="compute_total", description="t"),   # no depends_on
        PlanStep(step_id="S5", tool_name="create_purchase_order", description="po"),
    ])
    with pytest.raises(PlannerError, match="must depend on get_fx_rate"):
        _planner().check_complete(plan, _request("EUR"))
