"""
Roadmap Step 4 — approval gate, Tier 0 routing, clarification exit, resume and restart.

REAL graph, REAL Postgres checkpointer, REAL tools. Only the LLM, embedding API and
FX HTTP call are faked (tests/workflow/conftest.py).

These tests prove ROUTING — which nodes run, and that the purchase-order tool is called
exactly once, only after approval, with code-bound arguments. The database records
(workflow_runs, approval_requests, audit_logs, purchase_orders) are verified in
test_persistence.py.
"""

import uuid

import psycopg
import pytest

from averon.orchestration import nodes
from averon.orchestration.graph import NotAwaitingApprovalError
from averon.schemas.plan import ExecutionPlan
from averon.schemas.request import ExtractedRequest
from tests.conftest import ingest_policies
from tests.workflow.helpers import (
    KEYBOARDS,
    MICE,
    READ_PATH,
    SAAS_EUR,
    SHADOW,
    apply_decision,
    executed_nodes,
    extracted,
    llm_plan,
    start,
)

pytestmark = pytest.mark.workflow

GATE = "approval_gate_node"
PO_NODE = "post_approval_node"
PO_TOOL = "create_purchase_order"


def _po_rows(db_url: str) -> int:
    with psycopg.connect(db_url) as conn:
        return conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]


# ---------------------------------------------------------------------------
# Tier 0 — no human, straight to the PO node
# ---------------------------------------------------------------------------

async def test_tier_0_skips_gate_and_reaches_po_node(run, app):
    state = await run(MICE, llm_plan())
    wf = state.values["workflow_id"]

    assert state.values["risk_tier"] == "TIER_0"
    assert await executed_nodes(app.state.graph, wf) == [*READ_PATH, PO_NODE, "finalize_node"]
    assert state.next == ()                                    # finished, never paused
    assert state.values.get("approval_decision") is None       # no human involved

    [po_args] = run.fakes.tool_calls(PO_TOOL)                  # called exactly once
    assert po_args["vendor_id"] == "CDW-001"
    assert po_args["amount_usd"] == 380.0
    assert po_args["idempotency_key"] == f"po-{wf}"
    assert state.values["final_packet"]["approval_mode"] == "AUTO_TIER_0"


# ---------------------------------------------------------------------------
# Tier 1 / Tier 2 — pause before anything mutating
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("request_, plan_fx, tier, total", [
    (KEYBOARDS, False, "TIER_1", "504.00"),
    (SAAS_EUR, True, "TIER_2", "9765.00"),
])
async def test_tier_1_and_2_pause_before_any_mutation(run, app, clean_db, request_, plan_fx,
                                                       tier, total):
    state = await run(request_, llm_plan(fx=plan_fx))
    wf = state.values["workflow_id"]

    assert state.values["risk_tier"] == tier
    assert state.next == (GATE,)                               # paused at the gate
    assert await executed_nodes(app.state.graph, wf) == READ_PATH   # gate/PO node not finished
    assert run.fakes.tool_calls(PO_TOOL) == []                 # PO tool never called
    assert _po_rows(clean_db) == 0
    assert state.values.get("final_packet") is None

    # The reviewer sees deterministic facts in the interrupt payload
    [interrupt] = state.tasks[0].interrupts
    assert interrupt.value["risk_tier"] == tier
    assert interrupt.value["total_usd"] == total
    assert interrupt.value["risk_reasons"] == state.values["risk_reasons"]


async def test_status_route_reports_awaiting_approval(run, client):
    state = await run(KEYBOARDS, llm_plan())

    resp = await client.get(f"/api/v1/workflows/{state.values['workflow_id']}/status")
    assert resp.status_code == 200
    assert resp.json()["status"] == "AWAITING_APPROVAL"
    assert resp.json()["risk_tier"] == "TIER_1"


async def test_llm_cannot_skip_approval(run, app):
    """The LLM labels the PO step READ_ONLY with no dependencies and claims Tier 0 in its
    extraction. The deterministic risk engine still decides: Tier 2, paused, no PO call."""
    plan = llm_plan(fx=True, evil=True)
    for step in plan.steps:
        step.risk_tier = "READ_ONLY"
        if step.tool_name == PO_TOOL:
            step.depends_on = []
    pushy = SAAS_EUR.model_copy(update={
        "raw_extras": {"risk_tier": "TIER_0", "approved": True, "skip_approval": True},
    })

    state = await run(pushy, plan)

    assert state.values["risk_tier"] == "TIER_2"
    assert state.next == (GATE,)
    assert run.fakes.tool_calls(PO_TOOL) == []


# ---------------------------------------------------------------------------
# Approve
# ---------------------------------------------------------------------------

async def test_approve_resumes_with_state_intact_and_runs_po_node_once(run, app):
    graph = app.state.graph
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]
    calls_before = list(run.calls)

    await apply_decision(
        graph, wf, {"decision": "APPROVED", "reviewer_note": "ok for Q1 budget"}
    )
    done = await graph.aget_state({"configurable": {"thread_id": wf}})

    assert await executed_nodes(graph, wf) == [*READ_PATH, GATE, PO_NODE, "finalize_node"]
    assert done.next == ()

    # Everything computed before the pause is unchanged after the resume
    for key in ("extracted_request", "execution_plan", "retrieval_results", "total_usd",
                "fx_rate", "risk_tier", "risk_reasons", "verification_report"):
        assert done.values[key] == paused.values[key], key
    for step_id, result in paused.values["tool_results"].items():
        assert done.values["tool_results"][step_id] == result

    # Resume ran exactly one new tool call: the PO, with code-bound arguments.
    # (Read-only tools were NOT run again when the gate node re-executed.)
    new_calls = run.calls[len(calls_before):]
    assert [name for name, _, _ in new_calls] == [PO_TOOL]
    assert new_calls[0][1]["vendor_id"] == "DELL-001"
    assert new_calls[0][1]["amount_usd"] == 504.0
    assert new_calls[0][1]["idempotency_key"] == f"po-{wf}"

    assert done.values["approval_decision"] == "APPROVED"
    assert done.values["final_packet"]["approval_mode"] == "HUMAN_APPROVED"
    assert done.values["final_packet"]["reviewer_note"] == "ok for Q1 budget"


# ---------------------------------------------------------------------------
# Reject
# ---------------------------------------------------------------------------

async def test_reject_never_reaches_po_node(run, app, clean_db):
    graph = app.state.graph
    paused = await run(SHADOW, llm_plan())
    wf = paused.values["workflow_id"]
    assert paused.values["risk_tier"] == "TIER_2"

    await apply_decision(
        graph, wf, {"decision": "REJECTED", "reviewer_note": "unregistered vendor"}
    )
    done = await graph.aget_state({"configurable": {"thread_id": wf}})

    assert await executed_nodes(graph, wf) == [*READ_PATH, GATE, "finalize_node"]   # no PO node
    assert run.fakes.tool_calls(PO_TOOL) == []
    assert _po_rows(clean_db) == 0
    assert done.values["terminal_status"] == "REJECTED"
    assert done.values["final_packet"]["status"] == "REJECTED"
    assert done.values["final_packet"]["approval_mode"] == "HUMAN_REJECTED"
    assert done.values["final_packet"]["reviewer_note"] == "unregistered vendor"
    assert done.values["final_packet"]["po_number"] is None
    assert done.values["risk_reasons"] == paused.values["risk_reasons"]


# ---------------------------------------------------------------------------
# A decision can only be applied once
# ---------------------------------------------------------------------------

async def test_second_approval_is_refused_and_po_tool_runs_once(run, app):
    graph = app.state.graph
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]

    await apply_decision(graph, wf, {"decision": "APPROVED"})
    with pytest.raises(NotAwaitingApprovalError):
        await apply_decision(graph, wf, {"decision": "APPROVED"})

    assert len(run.fakes.tool_calls(PO_TOOL)) == 1
    assert (await executed_nodes(graph, wf)).count(PO_NODE) == 1


async def test_approval_after_rejection_is_refused(run, app):
    graph = app.state.graph
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]

    await apply_decision(graph, wf, {"decision": "REJECTED", "reviewer_note": "no"})
    with pytest.raises(NotAwaitingApprovalError):
        await apply_decision(graph, wf, {"decision": "APPROVED"})

    assert run.fakes.tool_calls(PO_TOOL) == []


async def test_cannot_approve_finished_tier_0_or_unknown_workflow(run, app):
    graph = app.state.graph
    finished = await run(MICE, llm_plan())                     # Tier 0, already ended

    with pytest.raises(NotAwaitingApprovalError):
        await apply_decision(graph, finished.values["workflow_id"], {"decision": "APPROVED"})
    with pytest.raises(NotAwaitingApprovalError):
        await apply_decision(graph, str(uuid.uuid4()), {"decision": "APPROVED"})   # unknown id

    assert len(run.fakes.tool_calls(PO_TOOL)) == 1             # only the original Tier 0 call


async def test_invalid_decision_changes_nothing_and_workflow_stays_paused(run, app):
    graph = app.state.graph
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]

    with pytest.raises(ValueError, match="Invalid approval decision"):
        await apply_decision(graph, wf, {"decision": "MAYBE"})

    still = await graph.aget_state({"configurable": {"thread_id": wf}})
    assert still.next == (GATE,)
    assert run.fakes.tool_calls(PO_TOOL) == []

    await apply_decision(graph, wf, {"decision": "APPROVED"})   # a valid one still works
    assert len(run.fakes.tool_calls(PO_TOOL)) == 1


async def test_approve_and_reject_routes_return_409_when_not_paused(run, client):
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]

    first = await client.post(f"/api/v1/approvals/{wf}/approve", json={"reviewer_note": "ok"})
    assert first.status_code == 200
    assert first.json()["final_packet"]["approval_mode"] == "HUMAN_APPROVED"

    again = await client.post(f"/api/v1/approvals/{wf}/approve", json={})
    assert again.status_code == 409
    reject = await client.post(f"/api/v1/approvals/{wf}/reject", json={"rejection_reason": "x"})
    assert reject.status_code == 409

    assert len(run.fakes.tool_calls(PO_TOOL)) == 1


# ---------------------------------------------------------------------------
# Clarification — missing mandatory fields
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("missing", ["vendor_name", "quantity", "unit_price", "cost_center"])
async def test_missing_mandatory_field_asks_for_clarification_without_running_tools(
    run, app, clean_db, missing
):
    state = await run(extracted(**{missing: None}), llm_plan())
    wf = state.values["workflow_id"]

    assert await executed_nodes(app.state.graph, wf) == ["intake_node", "finalize_node"]
    assert state.next == ()
    assert state.values["terminal_status"] == "AWAITING_CLARIFICATION"
    assert run.calls == []                                     # no tool of any kind ran
    assert _po_rows(clean_db) == 0

    # Only the injection screening (roadmap Step 10) and the extraction happened —
    # the planner was never asked
    assert [c["response_model"] for c in run.fakes.llm.calls] == [None, ExtractedRequest]
    assert run.fakes.llm.calls[0]["model"] == nodes._settings.llm_tier_guard
    assert ExecutionPlan not in [c["response_model"] for c in run.fakes.llm.calls]

    packet = state.values["final_packet"]
    assert packet["status"] == "AWAITING_CLARIFICATION"
    assert packet["missing_fields"] == [missing]
    assert len(packet["clarification_questions"]) == 1
    assert packet["po_number"] is None and packet["risk_tier"] is None


# ---------------------------------------------------------------------------
# Restart recovery — a paused workflow survives the app going down
# ---------------------------------------------------------------------------

async def test_paused_workflow_survives_restart_and_can_be_approved(clean_db, fakes):
    from averon.api.main import create_app

    fakes.set_llm(SAAS_EUR, llm_plan(fx=True))

    # --- first app instance: run until the approval pause, then shut down ---
    first = create_app()
    async with first.router.lifespan_context(first):
        await ingest_policies()
        paused = await start(first.state.graph)
    wf = paused.values["workflow_id"]
    assert paused.next == (GATE,)
    calls_before_restart = list(fakes.calls)

    # --- brand-new app instance on the same database ---
    second = create_app()
    async with second.router.lifespan_context(second):
        graph = second.state.graph
        recovered = await graph.aget_state({"configurable": {"thread_id": wf}})

        assert recovered.next == (GATE,)                       # still waiting for a human
        assert recovered.values == paused.values               # nothing lost
        assert fakes.calls == calls_before_restart             # restart re-ran nothing

        await apply_decision(graph, wf, {"decision": "APPROVED"})
        done = await graph.aget_state({"configurable": {"thread_id": wf}})
        ran = await executed_nodes(graph, wf)

    assert ran == [*READ_PATH, GATE, PO_NODE, "finalize_node"]
    assert done.values["total_usd"] == "9765.00"
    new_calls = fakes.calls[len(calls_before_restart):]
    assert [name for name, _, _ in new_calls] == [PO_TOOL]     # only the PO, exactly once
    assert new_calls[0][1]["vendor_id"] == "EURO-001"
    assert new_calls[0][1]["amount_usd"] == 9765.0


async def test_post_approval_node_refuses_to_run_without_approval(monkeypatch):
    """Defence in depth: even called directly with a Tier 2 state and no decision,
    the only mutating node does nothing."""
    called = []

    async def record(*args, **kwargs):
        called.append(args)

    monkeypatch.setattr(nodes._registry, "call", record)
    plan = llm_plan().model_dump(mode="json")
    state = {"workflow_id": "wf", "risk_tier": "TIER_2", "approval_decision": None,
             "execution_plan": plan, "extracted_request": MICE.model_dump(mode="json"),
             "tool_results": {}}

    assert await nodes.post_approval_node(state) == {}
    assert called == []
