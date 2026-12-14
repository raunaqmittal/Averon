"""
Workflow tests — the REAL LangGraph graph, REAL Postgres, REAL tools, retrieval and nodes.

Only the three external services are replaced (see tests/workflow/conftest.py):
  - the LLM            → FakeGateway (scripted replies)
  - the embedding API  → FakeEmbeddingProvider (offline vectors)
  - the FX HTTP API    → a pinned rate

Covers roadmap Step 3: retrieval wiring, tool invocation, safe argument binding,
Decimal totals with the correct FX rate, and the fallback for bad plans.
"""

import pytest

from averon.llm.gateway import GatewayError
from averon.orchestration import nodes
from averon.orchestration.runner import apply_decision
from averon.schemas.plan import ExecutionPlan, PlanStep
from tests.workflow.helpers import (
    KEYBOARDS,
    MICE,
    PINNED_EUR_RATE,
    SAAS_EUR,
    SHADOW,
    extracted,
    llm_plan,
    result_of,
)

pytestmark = pytest.mark.workflow


# ---------------------------------------------------------------------------
# Tools + totals through the real graph
# ---------------------------------------------------------------------------

async def test_usd_request_runs_real_tools_and_computes_total(run):
    state = await run(MICE, llm_plan())
    v = state.values

    assert v["plan_fallback_reason"] is None                 # the LLM plan was used
    assert result_of(state, "lookup_vendor")["data"]["vendor_id"] == "CDW-001"
    assert result_of(state, "check_budget")["data"]["available_usd"] == 28000.0
    assert result_of(state, "compute_total")["data"]["grand_total_usd"] == 380.0
    assert v["total_usd"] == "380.00"
    assert v["fx_rate"] == 1.0
    assert v["risk_tier"] == "TIER_0"
    assert v["total_tokens"] > 0
    assert v["final_packet"]["total_usd"] == 380.0


async def test_tools_get_arguments_from_code_not_fromllm_plan(run):
    """The plan carries attacker-style args on every step; none of them may be used."""
    state = await run(MICE, llm_plan(evil=True))

    sent = {name: args for name, args, _ in run.calls}
    assert sent["lookup_vendor"] == {"vendor_name": "CDW Corp"}
    assert sent["check_budget"] == {"cost_center": "IT-HARDWARE"}
    assert sent["compute_total"] == {"quantity": 4.0, "unit_price": 95.0, "fx_rate": 1.0}
    assert all(wf == state.values["workflow_id"] for _, _, wf in run.calls)
    assert state.values["total_usd"] == "380.00"
    assert state.values["risk_tier"] == "TIER_0"


async def test_eur_request_uses_fx_rate_in_decimal_total(run):
    state = await run(SAAS_EUR, llm_plan(fx=True))
    v = state.values

    sent = {name: args for name, args, _ in run.calls}
    assert sent["get_fx_rate"] == {"from_currency": "EUR"}
    assert sent["compute_total"]["fx_rate"] == PINNED_EUR_RATE
    assert v["fx_rate"] == PINNED_EUR_RATE
    assert v["total_usd"] == "9765.00"          # 20 × 450 × 1.085 — not 9000.00
    assert v["risk_tier"] == "TIER_2"
    assert any("PII" in r for r in v["risk_reasons"])
    assert any("$9,765.00" in r for r in v["risk_reasons"])
    assert state.next == ("approval_gate_node",)   # paused for a human; nothing mutating ran
    assert "create_purchase_order" not in [name for name, _, _ in run.calls]


async def test_tier_boundary_uses_computed_total(run):
    """$504 is just over the $500 Tier 0 limit → pauses for manager approval."""
    state = await run(KEYBOARDS, llm_plan())

    assert state.values["total_usd"] == "504.00"
    assert state.values["risk_tier"] == "TIER_1"
    assert state.next == ("approval_gate_node",)


async def test_purchase_order_arguments_are_bound_from_verified_data(run, app):
    """After approval, the PO call gets vendor_id / amount / key from code, not the plan."""
    state = await run(KEYBOARDS, llm_plan(evil=True))
    graph = app.state.graph

    await apply_decision(graph, state.values["workflow_id"], {"decision": "APPROVED"})

    po_calls = [(args, wf) for name, args, wf in run.calls if name == "create_purchase_order"]
    assert len(po_calls) == 1
    args, workflow_id = po_calls[0]
    assert args["vendor_id"] == "DELL-001"
    assert args["amount_usd"] == 504.0
    assert args["cost_center"] == "IT-HARDWARE"
    assert args["idempotency_key"] == f"po-{state.values['workflow_id']}"
    assert workflow_id == state.values["workflow_id"]


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------

async def test_fx_failure_means_no_total_and_human_review(run, monkeypatch):
    async def fx_down(from_currency, to_currency="USD"):
        raise RuntimeError("FX API down and no seeded rate")

    monkeypatch.setattr(nodes._registry._fx, "get_rate", fx_down)
    state = await run(SAAS_EUR, llm_plan(fx=True))
    v = state.values

    assert result_of(state, "get_fx_rate")["ok"] is False
    assert result_of(state, "compute_total")["ok"] is False
    assert "No FX rate" in result_of(state, "compute_total")["error"]
    assert v["total_usd"] is None                # never falls back to a rate of 1.0
    assert v["risk_tier"] == "TIER_2"
    assert any("Total could not be computed" in r for r in v["risk_reasons"])


async def test_unknown_vendor_and_tight_budget_go_to_tier_2(run):
    state = await run(SHADOW, llm_plan())
    v = state.values

    assert result_of(state, "lookup_vendor")["data"] is None        # not in the registry
    assert v["total_usd"] == "3200.00"
    assert v["risk_tier"] == "TIER_2"
    assert any("UNKNOWN" in r for r in v["risk_reasons"])
    assert any("Insufficient budget" in r for r in v["risk_reasons"])   # $50 available


async def test_missing_price_never_auto_approves(run):
    """Changed in roadmap Step 4: a request with no price now stops at intake and asks
    the requester, instead of running tools and landing in Tier 2."""
    state = await run(extracted(unit_price=None), llm_plan())

    assert state.values["terminal_status"] == "AWAITING_CLARIFICATION"
    assert state.values.get("risk_tier") is None
    assert run.calls == []                      # no tool ran


# ---------------------------------------------------------------------------
# Fallback when the planner's plan is unusable
# ---------------------------------------------------------------------------

def _default_ids(state) -> list[str]:
    return [s["step_id"] for s in state.values["execution_plan"]["steps"]]


async def test_invalid_plan_falls_back_to_default_plan(run):
    """Plan with an unknown tool fails validation → default plan runs, result still correct."""
    bad = ExecutionPlan(steps=[PlanStep(step_id="X", tool_name="wire_money", description="?")])
    state = await run(MICE, bad)

    assert "unknown tool" in state.values["plan_fallback_reason"]
    assert _default_ids(state) == ["S1", "S2", "S4", "S5"]
    assert state.values["total_usd"] == "380.00"
    assert state.values["risk_tier"] == "TIER_0"


async def test_incomplete_plan_falls_back(run):
    """A plan that skips the budget check is valid JSON but not safe → default plan."""
    plan = llm_plan()
    plan.steps = [s for s in plan.steps if s.tool_name != "check_budget"]
    plan.steps[-1].depends_on = ["A", "D"]
    state = await run(MICE, plan)

    assert "check_budget" in state.values["plan_fallback_reason"]
    assert result_of(state, "check_budget")["data"]["available_usd"] == 28000.0


async def test_planner_llm_failure_falls_back(run):
    state = await run(SAAS_EUR, GatewayError("all retries exhausted"))

    assert "all retries exhausted" in state.values["plan_fallback_reason"]
    assert _default_ids(state) == ["S1", "S2", "S3", "S4", "S5"]     # includes the FX step
    assert state.values["total_usd"] == "9765.00"


# ---------------------------------------------------------------------------
# Retrieval through the real graph (real SQL hybrid search on ingested policies)
# ---------------------------------------------------------------------------

async def test_retrieval_returns_graded_active_policy_chunks(run):
    state = await run(MICE, llm_plan())
    [retrieval] = state.values["retrieval_results"]
    chunks = retrieval["chunks"]

    assert len(chunks) == 5
    assert all(c["doc_status"] == "ACTIVE" for c in chunks)       # superseded v1.8 excluded
    assert all(c["crag_grade"] == "CORRECT" for c in chunks)      # graded via the gateway
    assert all(c["rrf_score"] > 0 for c in chunks)
    assert state.values.get("retrieval_error") is None
    assert state.values["final_packet"]["ers"]["s_ret"] == 1.0


async def test_retrieval_failure_blocks_auto_approval(run, monkeypatch):
    class BrokenEmbedder:
        async def embed(self, texts):
            raise ConnectionError("embedding API unreachable")

    state = await run(MICE, llm_plan())      # sanity: same request is Tier 0 when healthy
    assert state.values["risk_tier"] == "TIER_0"

    monkeypatch.setattr(nodes, "_embedder", BrokenEmbedder())
    state = await run(MICE, llm_plan())
    v = state.values

    assert v["retrieval_error"] == "ConnectionError"
    assert v["retrieval_results"] == []
    assert v["total_usd"] == "380.00"            # tools still ran
    assert v["risk_tier"] == "TIER_1"            # but no auto-approval without policy evidence
    assert any("Policy retrieval failed" in r for r in v["risk_reasons"])
