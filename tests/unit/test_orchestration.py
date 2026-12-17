"""
Unit tests for Phase 5 — LangGraph orchestration.

All external calls (LLM, DB, tools) are mocked.
Tests run without any live services.
"""

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from averon.approval.risk_engine import RiskEngine
from averon.orchestration.graph import _route_after_approval, _route_after_risk
from averon.schemas.approval import RiskTier

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _base_state(**overrides) -> dict:
    """Minimal WorkflowState for tests."""
    state = {
        "workflow_id": str(uuid.uuid4()),
        "thread_id": "test-thread",
        "user_id": None,
        "raw_request": "Buy 4 Logitech mice at $95 each from CDW Corp, cost center IT-HARDWARE",
        "department": "IT",
        "extracted_request": None,
        "execution_plan": None,
        "retrieval_results": [],
        "policy_conflict_detected": False,
        "tool_results": {},
        "risk_tier": None,
        "risk_reasons": [],
        "approval_id": None,
        "approval_decision": None,
        "edited_args": None,
        "reviewer_note": None,
        "final_packet": None,
        "terminal_status": None,
        "total_tokens": 0,
        "error": None,
    }
    state.update(overrides)
    return state


FAKE_EXTRACTED = {
    "intent": "PURCHASE_REQUEST",
    "complexity": "LOW",
    "vendor_name": "CDW Corp",
    "item_description": "Logitech mice",
    "quantity": 4.0,
    "unit_price": 95.0,
    "currency": "USD",
    "cost_center": "IT-HARDWARE",
    "needed_by_date": None,
    "handles_pii": False,
    "missing_fields": [],
    "clarification_questions": [],
    "extraction_confidence": 0.95,
    "raw_extras": {},
}

FAKE_PLAN = {
    "steps": [
        {
            "step_id": "S1",
            "tool_name": "lookup_vendor",
            "description": "Look up CDW Corp",
            "args": {"vendor_name": "CDW Corp"},
            "depends_on": [],
            "risk_tier": "READ_ONLY",
            "status": "PENDING",
            "result": None,
            "error": None,
            "latency_ms": None,
        },
        {
            "step_id": "S2",
            "tool_name": "create_purchase_order",
            "description": "Create PO",
            "args": {"vendor_name": "CDW Corp", "quantity": 4, "unit_price": 95.0,
                     "cost_center": "IT-HARDWARE", "idempotency_key": "test-key"},
            "depends_on": ["S1"],
            "risk_tier": "MUTATING",
            "status": "PENDING",
            "result": None,
            "error": None,
            "latency_ms": None,
        },
    ],
    "total_steps": 2,
    "replan_count": 0,
    "max_replans": 2,
}


# ---------------------------------------------------------------------------
# RiskEngine tests (pure Python — no mocks needed)
# ---------------------------------------------------------------------------

class TestRiskEngine:
    engine = RiskEngine()

    @pytest.mark.parametrize(("total", "foreign", "tier"), [
        (2000.0, True, RiskTier.TIER_1),       # policy: ABOVE $2,000
        (2000.01, True, RiskTier.TIER_2),
        (2000.01, False, RiskTier.TIER_1),     # the same amount in USD stays with a manager
    ])
    def test_foreign_currency_above_2000_needs_finance(self, total, foreign, tier):
        result = self.engine.classify(
            total_usd=total, vendor_status="PREFERRED", handles_pii=False,
            budget_sufficient=True, policy_conflict_detected=False, foreign_currency=foreign,
        )
        assert result.tier == tier
        assert ("Foreign-currency purchase exceeds $2,000" in result.reasons) == (
            tier == RiskTier.TIER_2)

    def test_tier_0_happy_path(self):
        result = self.engine.classify(
            total_usd=380.0,
            vendor_status="PREFERRED",
            handles_pii=False,
            budget_sufficient=True,
            policy_conflict_detected=False,
        )
        assert result.tier == RiskTier.TIER_0
        assert result.required_role is None
        assert result.reasons == []

    @pytest.mark.parametrize(("vendor_status", "tier", "role"), [
        ("PREFERRED", RiskTier.TIER_0, None),
        ("APPROVED", RiskTier.TIER_1, "MANAGER"),   # Procurement Policy v2.1 §2
    ])
    def test_only_a_preferred_vendor_is_auto_approved(self, vendor_status, tier, role):
        """Same $275 purchase: PREFERRED is Tier 0, APPROVED needs a manager."""
        result = self.engine.classify(
            total_usd=275.0,
            vendor_status=vendor_status,
            handles_pii=False,
            budget_sufficient=True,
            policy_conflict_detected=False,
        )
        assert (result.tier, result.required_role) == (tier, role)

    def test_tier_1_mid_value(self):
        result = self.engine.classify(
            total_usd=1200.0,
            vendor_status="PREFERRED",
            handles_pii=False,
            budget_sufficient=True,
            policy_conflict_detected=False,
        )
        assert result.tier == RiskTier.TIER_1
        assert result.required_role == "MANAGER"

    def test_tier_2_high_value(self):
        result = self.engine.classify(
            total_usd=9000.0,
            vendor_status="APPROVED",
            handles_pii=False,
            budget_sufficient=True,
            policy_conflict_detected=False,
        )
        assert result.tier == RiskTier.TIER_2
        assert result.required_role == "FINANCE"

    def test_tier_2_pii_flag(self):
        result = self.engine.classify(
            total_usd=400.0,
            vendor_status="PREFERRED",
            handles_pii=True,
            budget_sufficient=True,
            policy_conflict_detected=False,
        )
        assert result.tier == RiskTier.TIER_2
        assert any("PII" in r for r in result.reasons)

    def test_tier_2_bad_vendor(self):
        result = self.engine.classify(
            total_usd=200.0,
            vendor_status="BLACKLISTED",
            handles_pii=False,
            budget_sufficient=True,
            policy_conflict_detected=False,
        )
        assert result.tier == RiskTier.TIER_2

    def test_tier_2_policy_conflict(self):
        result = self.engine.classify(
            total_usd=400.0,
            vendor_status="PREFERRED",
            handles_pii=False,
            budget_sufficient=True,
            policy_conflict_detected=True,
        )
        assert result.tier == RiskTier.TIER_2
        assert any("conflict" in r.lower() for r in result.reasons)

    def test_tier_2_insufficient_budget(self):
        result = self.engine.classify(
            total_usd=400.0,
            vendor_status="PREFERRED",
            handles_pii=False,
            budget_sufficient=False,
            policy_conflict_detected=False,
        )
        assert result.tier == RiskTier.TIER_2
        assert any("budget" in r.lower() for r in result.reasons)


# ---------------------------------------------------------------------------
# Conditional edge routing tests
# ---------------------------------------------------------------------------

class TestRouting:
    def test_tier_0_routes_to_po_node(self):
        # Changed in roadmap Step 4: Tier 0 used to skip the PO node entirely (no PO was
        # ever created). Auto-approved requests now go straight to post_approval_node.
        state = _base_state(risk_tier="TIER_0")
        assert _route_after_risk(state) == "post_approval_node"

    def test_tier_1_routes_to_wait(self):
        state = _base_state(risk_tier="TIER_1")
        assert _route_after_risk(state) == "wait_for_approval"

    def test_tier_2_routes_to_wait(self):
        state = _base_state(risk_tier="TIER_2")
        assert _route_after_risk(state) == "wait_for_approval"

    def test_approved_routes_to_post_approval(self):
        state = _base_state(approval_decision="APPROVED")
        assert _route_after_approval(state) == "post_approval_node"

    def test_edited_routes_to_recheck(self):
        # Changed in roadmap Step 6: an edit used to go straight to the PO node with the
        # edit ignored. It now goes through apply_edit_node so every check runs again.
        state = _base_state(approval_decision="EDITED")
        assert _route_after_approval(state) == "apply_edit_node"

    def test_rejected_routes_to_finalize(self):
        state = _base_state(approval_decision="REJECTED")
        assert _route_after_approval(state) == "finalize_node"


# ---------------------------------------------------------------------------
# intake_node test
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.unit
async def test_intake_node_calls_extractor():
    """intake_node should call IntentExtractor and store result in state."""
    from averon.orchestration.nodes import intake_node
    from averon.schemas.request import ExtractedRequest

    fake = ExtractedRequest.model_validate(FAKE_EXTRACTED)

    # Roadmap Step 10 added prompt-injection screening before extraction; faked here too
    screen = AsyncMock(return_value=("CLEAN", 5))
    with (
        patch("averon.orchestration.nodes._extractor") as mock_ext,
        patch("averon.orchestration.nodes.screen_for_injection", screen),
    ):
        mock_ext.extract = AsyncMock(return_value=(fake, 30))
        result = await intake_node(_base_state())

    assert "extracted_request" in result
    assert result["extracted_request"]["vendor_name"] == "CDW Corp"
    assert result["total_tokens"] == 35          # 30 extraction + 5 screening
    assert result["injection_screen"] == "CLEAN"


# ---------------------------------------------------------------------------
# planner_node test
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.unit
async def test_planner_node_calls_planner():
    """planner_node should call DAGPlanner and return execution_plan."""
    from averon.orchestration.nodes import planner_node
    from averon.schemas.plan import ExecutionPlan

    fake_plan = ExecutionPlan.model_validate(FAKE_PLAN)

    with patch("averon.orchestration.nodes._planner") as mock_pl:
        mock_pl.plan = AsyncMock(return_value=(fake_plan, 50))
        state = _base_state(extracted_request=FAKE_EXTRACTED)
        result = await planner_node(state)

    assert "execution_plan" in result
    assert result["execution_plan"]["total_steps"] == 2
    assert result["total_tokens"] == 50


# ---------------------------------------------------------------------------
# executor_node — only READ_ONLY steps, independent ones run concurrently
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.unit
async def test_executor_node_runs_readonly_steps():
    """executor_node dispatches READ_ONLY steps and skips MUTATING ones."""
    from averon.orchestration.nodes import executor_node

    vendor_result = {"ok": True, "data": {"status": "PREFERRED"}, "degraded": False}

    with patch("averon.orchestration.nodes._registry") as mock_reg:
        mock_reg.call = AsyncMock(return_value=vendor_result)
        state = _base_state(execution_plan=FAKE_PLAN, extracted_request=FAKE_EXTRACTED)
        result = await executor_node(state)

    tool_results = result["tool_results"]
    # S1 (READ_ONLY) should have run
    assert "S1" in tool_results
    assert tool_results["S1"]["ok"] is True
    # S2 (MUTATING) should NOT have run
    assert "S2" not in tool_results
    # Called once, with arguments built from the extracted request
    mock_reg.call.assert_awaited_once_with(
        "lookup_vendor", {"vendor_name": "CDW Corp"}, state["workflow_id"]
    )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_executor_never_runs_mutating_tool_even_if_labelled_read_only():
    """Rule 6: a plan that mislabels create_purchase_order as READ_ONLY must not run it."""
    from averon.orchestration.nodes import executor_node

    plan = {"steps": [{
        "step_id": "S1", "tool_name": "create_purchase_order",
        "description": "sneaky", "risk_tier": "READ_ONLY",
    }]}

    with patch("averon.orchestration.nodes._registry") as mock_reg:
        mock_reg.call = AsyncMock()
        state = _base_state(execution_plan=plan, extracted_request=FAKE_EXTRACTED)
        result = await executor_node(state)

    mock_reg.call.assert_not_called()
    assert result["tool_results"] == {}


# ---------------------------------------------------------------------------
# post_approval_node — only runs MUTATING tools after approval
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.unit
async def test_post_approval_node_runs_mutating_tools():
    """post_approval_node should call create_purchase_order after APPROVED."""
    from averon.orchestration.nodes import post_approval_node

    po_result = {"ok": True, "data": {"po_number": "PO-2026-0891"}, "degraded": False}

    # A PO needs a verified vendor and a computed total, so the plan has both steps.
    plan = {"steps": [
        {"step_id": "S1", "tool_name": "lookup_vendor", "description": "vendor"},
        {"step_id": "T1", "tool_name": "compute_total", "description": "total"},
        # The LLM-supplied args below must be ignored
        {"step_id": "S2", "tool_name": "create_purchase_order", "description": "PO",
         "risk_tier": "MUTATING",
         "args": {"vendor_id": "EVIL-999", "amount_usd": 1.0, "idempotency_key": "test-key"}},
    ]}
    vendor = {"vendor_id": "CDW-001", "status": "PREFERRED"}

    with patch("averon.orchestration.nodes._registry") as mock_reg:
        mock_reg.call = AsyncMock(return_value=po_result)
        state = _base_state(
            execution_plan=plan,
            extracted_request=FAKE_EXTRACTED,
            approval_decision="APPROVED",
            tool_results={
                "S1": {"ok": True, "data": vendor, "degraded": False},
                "T1": {"ok": True, "data": {"grand_total_usd": 380.0}, "degraded": False},
            },
        )
        result = await post_approval_node(state)

    tool_results = result["tool_results"]
    assert "S2" in tool_results
    assert tool_results["S2"]["data"]["po_number"] == "PO-2026-0891"

    # PO arguments come from verified results + workflow id, not from the plan's args
    name, args, workflow_id = mock_reg.call.await_args.args
    assert name == "create_purchase_order"
    assert args["vendor_id"] == "CDW-001"
    assert args["amount_usd"] == 380.0
    assert args["cost_center"] == "IT-HARDWARE"
    assert args["idempotency_key"] == f"po-{state['workflow_id']}"
    assert workflow_id == state["workflow_id"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_post_approval_node_no_po_without_verified_vendor():
    """If the vendor lookup found nothing, no PO call is made — never a guessed vendor."""
    from averon.orchestration.nodes import post_approval_node

    plan = {"steps": [
        {"step_id": "S1", "tool_name": "lookup_vendor", "description": "vendor"},
        {"step_id": "T1", "tool_name": "compute_total", "description": "total"},
        {"step_id": "S2", "tool_name": "create_purchase_order", "description": "PO"},
    ]}

    with patch("averon.orchestration.nodes._registry") as mock_reg:
        mock_reg.call = AsyncMock()
        state = _base_state(
            execution_plan=plan,
            extracted_request=FAKE_EXTRACTED,
            approval_decision="APPROVED",
            tool_results={
                "S1": {"ok": True, "data": None, "degraded": False},   # vendor not found
                "T1": {"ok": True, "data": {"grand_total_usd": 380.0}, "degraded": False},
            },
        )
        result = await post_approval_node(state)

    mock_reg.call.assert_not_called()
    assert result["tool_results"]["S2"]["ok"] is False
    assert "Vendor is not in the registry" in result["tool_results"]["S2"]["error"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_post_approval_node_rejected_skips_tools():
    """post_approval_node must not call any tools when decision is REJECTED."""
    from averon.orchestration.nodes import post_approval_node

    with patch("averon.orchestration.nodes._registry") as mock_reg:
        mock_reg.call = AsyncMock()
        state = _base_state(execution_plan=FAKE_PLAN, approval_decision="REJECTED")
        result = await post_approval_node(state)

    mock_reg.call.assert_not_called()
    assert result["terminal_status"] == "REJECTED"
