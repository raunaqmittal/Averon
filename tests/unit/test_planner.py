"""
Unit tests for Phase 4: IntentExtractor and DAGPlanner.

These use a REAL LLMGateway. Only the network call (litellm acompletion) is faked,
so the planner → gateway call path (arguments, JSON parsing, return values) is exercised.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from averon.llm.gateway import LLMGateway
from averon.planner.dag_planner import DAGPlanner, PlannerError
from averon.planner.extractor import IntentExtractor
from averon.schemas.plan import ExecutionPlan, PlanStep, RiskTier, StepStatus
from averon.schemas.request import (
    ComplexityLevel,
    ExtractedRequest,
    IntentType,
    WorkflowRequest,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# The fake network call. Every test gets a fresh one via the fixture below.
_fake_llm = AsyncMock()


@pytest.fixture(autouse=True)
def _patch_network():
    """Replace only litellm's acompletion — everything else is real code."""
    _fake_llm.reset_mock()
    with patch("averon.llm.gateway.acompletion", new=_fake_llm):
        yield


def _make_gateway(answer):
    """Return a real LLMGateway whose LLM 'replies' with `answer` as JSON text."""
    message = SimpleNamespace(content=answer.model_dump_json())
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=20)
    _fake_llm.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=message)], usage=usage, model="fake"
    )
    return LLMGateway()


def _sent(role: str) -> str:
    """Text of all messages with this role that were sent to the LLM."""
    messages = _fake_llm.call_args.kwargs["messages"]
    return "\n".join(m["content"] for m in messages if m["role"] == role)


def _make_settings():
    """Return a minimal settings-like object."""
    s = MagicMock()
    s.llm_tier_fast = "groq/llama-3.1-8b-instant"
    s.llm_tier_reasoning = "groq/llama-3.3-70b-versatile"
    s.llm_tier_verifier = "gemini/gemini-2.0-flash-lite"
    return s


def _make_registry(tools=None):
    """Return a mock ToolRegistry with a fixed catalog."""
    if tools is None:
        tools = [
            {"name": "lookup_vendor", "description": "Look up a vendor by name."},
            {"name": "check_budget", "description": "Check available budget."},
            {"name": "fetch_fx_rate", "description": "Fetch FX exchange rate."},
            {"name": "compute_total", "description": "Compute totals and apply FX."},
            {"name": "create_purchase_order", "description": "Create a PO (mutating)."},
        ]
    reg = MagicMock()
    reg.catalog = MagicMock(return_value=tools)
    reg.is_mutating = MagicMock(
        side_effect=lambda name: name == "create_purchase_order"
    )
    return reg


# ---------------------------------------------------------------------------
# IntentExtractor tests
# ---------------------------------------------------------------------------

pytestmark = pytest.mark.unit


class TestIntentExtractor:
    @pytest.mark.asyncio
    async def test_extract_happy_path(self):
        """Full extraction with all mandatory fields present."""
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST,
            complexity=ComplexityLevel.LOW,
            vendor_name="CDW Corp",
            item_description="Logitech mice",
            quantity=4.0,
            unit_price=95.0,
            currency="USD",
            cost_center="IT-HARDWARE",
            extraction_confidence=0.98,
        )
        gw = _make_gateway(extracted)
        settings = _make_settings()
        extractor = IntentExtractor(gw, settings)

        req = WorkflowRequest(
            request_text="Buy 4 Logitech mice at $95 each from CDW Corp, charge IT-HARDWARE"
        )
        result, _ = await extractor.extract(req)

        assert result.vendor_name == "CDW Corp"
        assert result.quantity == 4.0
        assert result.cost_center == "IT-HARDWARE"
        assert result.missing_fields == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("from_llm", "cleaned"), [
        ("CDW Corp.", "CDW Corp"), (" Adobe Inc., ", "Adobe Inc"), ("CDW Corp", "CDW Corp"),
    ])
    async def test_extract_drops_trailing_punctuation_from_the_vendor_name(self, from_llm, cleaned):
        """Seen in the first live run: "CDW Corp." matched no vendor, so a preferred
        vendor was treated as unregistered."""
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW,
            vendor_name=from_llm, quantity=4.0, unit_price=95.0, cost_center="IT-HARDWARE",
        )
        extractor = IntentExtractor(_make_gateway(extracted), _make_settings())

        request = WorkflowRequest(request_text="Buy 4 mice from CDW Corp.")
        result, _ = await extractor.extract(request)

        assert result.vendor_name == cleaned and "vendor_name" not in result.missing_fields

    @pytest.mark.asyncio
    async def test_extract_missing_fields_auto_populated(self):
        """When LLM omits mandatory fields, extractor adds them to missing_fields."""
        # LLM only returns intent + complexity, no procurement fields
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST,
            complexity=ComplexityLevel.LOW,
            # No vendor_name, quantity, unit_price, cost_center
        )
        gw = _make_gateway(extracted)
        extractor = IntentExtractor(gw, _make_settings())

        req = WorkflowRequest(request_text="I need some stuff from somewhere please")
        result, _ = await extractor.extract(req)

        assert "vendor_name" in result.missing_fields
        assert "quantity" in result.missing_fields
        assert "unit_price" in result.missing_fields
        assert "cost_center" in result.missing_fields
        # One clarification question per missing field
        assert len(result.clarification_questions) == 4

    @pytest.mark.asyncio
    async def test_extract_partial_fields_no_double_add(self):
        """Fields already in missing_fields from LLM are not duplicated."""
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST,
            complexity=ComplexityLevel.LOW,
            vendor_name="CDW Corp",
            quantity=5.0,
            unit_price=100.0,
            # cost_center missing; LLM already flagged it
            missing_fields=["cost_center"],
            clarification_questions=["Which cost center?"],
        )
        gw = _make_gateway(extracted)
        extractor = IntentExtractor(gw, _make_settings())

        req = WorkflowRequest(request_text="Buy 5 items from CDW Corp at $100 each")
        result, _ = await extractor.extract(req)

        assert result.missing_fields.count("cost_center") == 1  # not doubled
        assert len(result.clarification_questions) == 1

    @pytest.mark.asyncio
    async def test_an_optional_field_never_holds_up_a_complete_request(self):
        """Seen with a real model: it asked for the exact delivery date and the run stopped."""
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW,
            vendor_name="EuroMetric", quantity=20.0, unit_price=450.0, cost_center="SAAS-EU",
            missing_fields=["needed_by_date"],
            clarification_questions=["What is the exact needed by date?"],
        )
        extractor = IntentExtractor(_make_gateway(extracted), _make_settings())
        result, _ = await extractor.extract(WorkflowRequest(request_text="20 seats this month"))
        assert result.missing_fields == [] and result.clarification_questions == []

    @pytest.mark.asyncio
    async def test_extract_includes_department_in_message(self):
        """Department is prepended to the user message sent to LLM."""
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST,
            complexity=ComplexityLevel.LOW,
            vendor_name="Dell Technologies",
            quantity=1.0,
            unit_price=1200.0,
            cost_center="IT-HARDWARE",
        )
        gw = _make_gateway(extracted)
        extractor = IntentExtractor(gw, _make_settings())

        req = WorkflowRequest(
            request_text="Order a Dell laptop for $1200",
            department="IT",
        )
        await extractor.extract(req)

        # Check the user message sent to the LLM contains the dept prefix
        assert "Department: IT" in _sent("user")

    @pytest.mark.asyncio
    async def test_extract_uses_tier_fast(self):
        """IntentExtractor always calls tier_fast model."""
        extracted = ExtractedRequest(
            intent=IntentType.POLICY_QA,
            complexity=ComplexityLevel.LOW,
        )
        gw = _make_gateway(extracted)
        settings = _make_settings()
        extractor = IntentExtractor(gw, settings)

        req = WorkflowRequest(request_text="What is the auto-approval threshold?")
        await extractor.extract(req)

        assert _fake_llm.call_args.kwargs["model"] == settings.llm_tier_fast

    @pytest.mark.asyncio
    async def test_extract_returns_tokens_and_sends_system_prompt(self):
        """extract() returns the token count and sends the intake prompt + JSON schema."""
        extracted = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW
        )
        extractor = IntentExtractor(_make_gateway(extracted), _make_settings())

        req = WorkflowRequest(request_text="Buy 4 mice from CDW Corp at $95 each")
        _, tokens = await extractor.extract(req)

        assert tokens == 30  # 10 prompt + 20 completion from the fake reply
        assert "procurement intake specialist" in _sent("system")
        assert "vendor_name" in _sent("system")  # JSON schema was included


# ---------------------------------------------------------------------------
# DAGPlanner tests
# ---------------------------------------------------------------------------


class TestDAGPlanner:
    def _simple_plan(self) -> ExecutionPlan:
        """Return a valid 2-step plan: lookup_vendor (READ) → create_purchase_order (MUTATING)."""
        return ExecutionPlan(
            steps=[
                PlanStep(
                    step_id="S1",
                    tool_name="lookup_vendor",
                    description="Look up CDW Corp",
                    risk_tier=RiskTier.READ_ONLY,
                    depends_on=[],
                ),
                PlanStep(
                    step_id="S2",
                    tool_name="create_purchase_order",
                    description="Create PO after approval",
                    risk_tier=RiskTier.MUTATING,
                    depends_on=["S1"],
                ),
            ]
        )

    @pytest.mark.asyncio
    async def test_plan_happy_path(self):
        """Valid plan is returned with total_steps set and statuses reset to PENDING."""
        plan = self._simple_plan()
        # Mark one step as COMPLETED to verify planner resets it
        plan.steps[0].status = StepStatus.COMPLETED

        gw = _make_gateway(plan)
        planner = DAGPlanner(gw, _make_registry(), _make_settings())

        req = ExtractedRequest(
            intent=IntentType.PURCHASE_REQUEST,
            complexity=ComplexityLevel.LOW,
            vendor_name="CDW Corp",
            quantity=4.0,
            unit_price=95.0,
            cost_center="IT-HARDWARE",
        )
        result, _ = await planner.plan(req)

        assert result.total_steps == 2
        assert all(s.status == StepStatus.PENDING for s in result.steps)

    @pytest.mark.asyncio
    async def test_plan_uses_tier_reasoning(self):
        """DAGPlanner always calls tier_reasoning model."""
        gw = _make_gateway(self._simple_plan())
        settings = _make_settings()
        planner = DAGPlanner(gw, _make_registry(), settings)

        req = ExtractedRequest(intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW)
        await planner.plan(req)

        assert _fake_llm.call_args.kwargs["model"] == settings.llm_tier_reasoning

    @pytest.mark.asyncio
    async def test_plan_tool_catalog_in_user_message(self):
        """Tool catalog is included in the user message sent to the LLM."""
        gw = _make_gateway(self._simple_plan())
        planner = DAGPlanner(gw, _make_registry(), _make_settings())

        req = ExtractedRequest(intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW)
        await planner.plan(req)

        user_msg = _sent("user")
        assert "TOOL CATALOG" in user_msg
        assert "lookup_vendor" in user_msg
        assert "create_purchase_order" in user_msg

    @pytest.mark.asyncio
    async def test_plan_rejects_unknown_tool(self):
        """Plan referencing a tool not in the registry raises PlannerError."""
        bad_plan = ExecutionPlan(
            steps=[
                PlanStep(
                    step_id="S1",
                    tool_name="nonexistent_tool",
                    description="This tool does not exist",
                    risk_tier=RiskTier.READ_ONLY,
                )
            ]
        )
        gw = _make_gateway(bad_plan)
        planner = DAGPlanner(gw, _make_registry(), _make_settings())

        req = ExtractedRequest(intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW)
        with pytest.raises(PlannerError, match="unknown tool"):
            await planner.plan(req)

    @pytest.mark.asyncio
    async def test_plan_rejects_bad_dependency(self):
        """Plan referencing a non-existent step ID in depends_on raises PlannerError."""
        bad_plan = ExecutionPlan(
            steps=[
                PlanStep(
                    step_id="S1",
                    tool_name="lookup_vendor",
                    description="Lookup",
                    risk_tier=RiskTier.READ_ONLY,
                    depends_on=["S99"],  # S99 does not exist
                )
            ]
        )
        gw = _make_gateway(bad_plan)
        planner = DAGPlanner(gw, _make_registry(), _make_settings())

        req = ExtractedRequest(intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW)
        with pytest.raises(PlannerError, match="does not exist"):
            await planner.plan(req)

    @pytest.mark.asyncio
    async def test_plan_rejects_too_many_steps(self):
        """Plans with more than 8 steps raise PlannerError."""
        too_many = ExecutionPlan(
            steps=[
                PlanStep(
                    step_id=f"S{i}",
                    tool_name="lookup_vendor",
                    description=f"Step {i}",
                    risk_tier=RiskTier.READ_ONLY,
                )
                for i in range(1, 10)  # 9 steps
            ]
        )
        gw = _make_gateway(too_many)
        planner = DAGPlanner(gw, _make_registry(), _make_settings())

        req = ExtractedRequest(intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW)
        with pytest.raises(PlannerError, match="max is 8"):
            await planner.plan(req)

    @pytest.mark.asyncio
    async def test_plan_rejects_readonly_after_mutating(self):
        """READ_ONLY step after a MUTATING step violates ordering constraint."""
        bad_order = ExecutionPlan(
            steps=[
                PlanStep(
                    step_id="S1",
                    tool_name="create_purchase_order",
                    description="Mutating first (wrong)",
                    risk_tier=RiskTier.MUTATING,
                ),
                PlanStep(
                    step_id="S2",
                    tool_name="lookup_vendor",
                    description="Read-only after mutating (wrong)",
                    risk_tier=RiskTier.READ_ONLY,
                    depends_on=["S1"],
                ),
            ]
        )
        gw = _make_gateway(bad_order)
        planner = DAGPlanner(gw, _make_registry(), _make_settings())

        req = ExtractedRequest(intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW)
        with pytest.raises(PlannerError, match="READ_ONLY step.*after a MUTATING"):
            await planner.plan(req)
