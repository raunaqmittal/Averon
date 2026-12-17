"""
Roadmap Step 5 — persistence and auditability.

REAL graph, REAL Postgres, REAL tools. Every test reads the actual rows in
workflow_runs, tool_invocations, approval_requests, audit_logs and purchase_orders.
Only the LLM, embedding API and FX HTTP call are faked.
"""

import asyncio
import datetime
import re
import uuid
from decimal import Decimal

import pytest

from averon.approval.approval_service import ApprovalService, NotAwaitingApprovalError
from averon.db import workflow_store as store
from averon.llm.gateway import GatewayError
from averon.orchestration import nodes, runner
from averon.orchestration.runner import recover_runs
from averon.tools import erp_db
from tests.conftest import ingest_policies
from tests.workflow.helpers import (
    KEYBOARDS,
    MICE,
    SAAS_EUR,
    SHADOW,
    apply_decision,
    extracted,
    llm_plan,
    reviewer,
    rows,
    start,
)

pytestmark = pytest.mark.workflow

PO_FORMAT = re.compile(rf"^PO-{datetime.date.today().year}-\d{{4,}}$")


def _run_row(db, wf) -> dict:
    [row] = rows(db, "SELECT * FROM workflow_runs WHERE id = %s", (wf,))
    return row


def _pos(db, wf=None) -> list[dict]:
    if wf:
        return rows(db, "SELECT * FROM purchase_orders WHERE workflow_id = %s", (wf,))
    return rows(db, "SELECT * FROM purchase_orders")


def _events(db, wf) -> list[str]:
    found = rows(db, "SELECT event_type FROM audit_logs WHERE workflow_id = %s ORDER BY id", (wf,))
    return [r["event_type"] for r in found]


def _tools(db, wf) -> dict:
    found = rows(db, "SELECT * FROM tool_invocations WHERE workflow_id = %s", (wf,))
    return {r["tool_name"]: r for r in found}


def _approval(db, wf) -> dict | None:
    found = rows(db, "SELECT * FROM approval_requests WHERE workflow_id = %s", (wf,))
    return found[0] if found else None


# ---------------------------------------------------------------------------
# Successful workflow → exactly one persisted PO with the correct values
# ---------------------------------------------------------------------------

async def test_tier_0_persists_one_po_and_a_complete_record(run, clean_db):
    state = await run(MICE, llm_plan())
    wf = state.values["workflow_id"]

    [po] = _pos(clean_db)                                    # exactly one PO in the table
    assert PO_FORMAT.match(po["po_number"])
    assert str(po["workflow_id"]) == wf                      # foreign key to workflow_runs
    assert po["vendor_id"] == "CDW-001"
    assert po["cost_center"] == "IT-HARDWARE"
    assert po["amount_usd"] == Decimal("380.00")
    assert po["idempotency_key"] == f"po-{wf}"
    assert po["status"] == "APPROVED"

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "COMPLETED"
    assert run_row["risk_tier"] == "TIER_0"
    assert run_row["error"] is None
    assert run_row["extracted_json"]["vendor_name"] == "CDW Corp"
    assert len(run_row["plan_json"]["steps"]) == 4
    assert run_row["final_packet_json"]["po_number"] == po["po_number"]
    assert run_row["final_packet_json"]["status"] == "COMPLETED"
    assert run_row["final_packet_json"]["approval_mode"] == "AUTO_TIER_0"
    assert run_row["ers_score"] is not None
    assert run_row["total_tokens"] > 0
    assert run_row["latency_ms"] is not None

    tools = _tools(clean_db, wf)
    assert set(tools) == {"lookup_vendor", "check_budget", "compute_total", "create_purchase_order"}
    assert all(t["status"] == "SUCCESS" for t in tools.values())
    assert tools["lookup_vendor"]["args_json"] == {"vendor_name": "CDW Corp"}
    assert tools["create_purchase_order"]["args_json"]["amount_usd"] == 380.0
    assert tools["create_purchase_order"]["result_json"]["data"]["po_number"] == po["po_number"]

    assert _events(clean_db, wf) == [
        "WORKFLOW_SUBMITTED", "BUDGET_RESERVED", "PO_CREATED",
        "TOOL_EXECUTED", "TOOL_EXECUTED", "TOOL_EXECUTED", "TOOL_EXECUTED",
        "WORKFLOW_COMPLETED",
    ]
    assert _approval(clean_db, wf) is None                   # Tier 0 needs no approval


async def test_submit_status_and_result_over_http(app, policies, fakes, client, clean_db):
    """The full API path: POST → background run → durable status → packet with a real PO."""
    fakes.set_llm(MICE, llm_plan())

    resp = await client.post("/api/v1/workflows", json={
        "request_text": "Please order 4 Logitech mice at $95 each from CDW Corp.",
    })
    assert resp.status_code == 202
    wf = resp.json()["workflow_id"]

    status = (await client.get(f"/api/v1/workflows/{wf}/status")).json()
    assert status["status"] == "COMPLETED" and status["risk_tier"] == "TIER_0"

    packet = (await client.get(f"/api/v1/workflows/{wf}")).json()
    [po] = _pos(clean_db, wf)
    assert packet["po_number"] == po["po_number"]
    assert packet["total_usd"] == 380.0
    assert _run_row(clean_db, wf)["raw_request"].startswith("Please order 4 Logitech mice")


async def test_duplicate_submit_with_same_idempotency_key_runs_once(app, policies, fakes, client,
                                                                    clean_db):
    fakes.set_llm(MICE, llm_plan())
    body = {"request_text": "Please order 4 Logitech mice at $95 each from CDW Corp."}
    headers = {"Idempotency-Key": "client-retry-1"}

    first = await client.post("/api/v1/workflows", json=body, headers=headers)
    second = await client.post("/api/v1/workflows", json=body, headers=headers)

    assert second.json()["workflow_id"] == first.json()["workflow_id"]
    assert second.json()["status"] == "DUPLICATE"
    assert len(rows(clean_db, "SELECT id FROM workflow_runs")) == 1
    assert len(_pos(clean_db)) == 1


# ---------------------------------------------------------------------------
# Approval records
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("request_, fx, role", [(KEYBOARDS, False, "MANAGER"),
                                                 (SAAS_EUR, True, "FINANCE")])
async def test_pause_persists_pending_approval_and_no_po(run, clean_db, request_, fx, role):
    state = await run(request_, llm_plan(fx=fx))
    wf = state.values["workflow_id"]

    assert _run_row(clean_db, wf)["status"] == "AWAITING_APPROVAL"
    assert _run_row(clean_db, wf)["final_packet_json"] is None
    assert _pos(clean_db) == []                                   # nothing before approval

    approval = _approval(clean_db, wf)
    assert approval["status"] == "PENDING"
    assert approval["required_role"] == role
    assert approval["action_name"] == "create_purchase_order"
    assert approval["proposed_args"]["amount_usd"] == state.values["total_usd"]
    assert approval["risk_reasons"] == state.values["risk_reasons"]
    assert approval["decided_at"] is None
    assert approval["expires_at"] > approval["created_at"]

    assert "create_purchase_order" not in _tools(clean_db, wf)    # read-only tools only
    events = _events(clean_db, wf)
    assert events[0] == "WORKFLOW_SUBMITTED"
    assert events[-2:] == ["APPROVAL_REQUESTED", "WORKFLOW_AWAITING_APPROVAL"]
    assert "PO_CREATED" not in events


async def test_approve_persists_decision_then_exactly_one_po(run, app, clean_db):
    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]

    await apply_decision(app.state.graph, wf,
                         {"decision": "APPROVED", "reviewer_note": "ok for Q1"})

    approval = _approval(clean_db, wf)
    assert approval["status"] == "APPROVED"
    assert approval["reviewer_note"] == "ok for Q1"
    assert approval["decided_at"] is not None

    [po] = _pos(clean_db)
    assert po["vendor_id"] == "DELL-001"
    assert po["amount_usd"] == Decimal("504.00")
    assert po["idempotency_key"] == f"po-{wf}"
    assert po["created_at"] > approval["decided_at"]              # PO strictly after approval

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "COMPLETED"
    assert run_row["final_packet_json"]["po_number"] == po["po_number"]
    assert run_row["final_packet_json"]["approval_mode"] == "HUMAN_APPROVED"

    events = _events(clean_db, wf)
    assert events.index("APPROVAL_DECIDED") < events.index("PO_CREATED")
    assert events[-1] == "WORKFLOW_COMPLETED"
    assert events.count("TOOL_EXECUTED") == 4                     # 3 at the pause + the PO
    [decided] = rows(clean_db, "SELECT * FROM audit_logs WHERE workflow_id = %s "
                               "AND event_type = 'APPROVAL_DECIDED'", (wf,))
    assert decided["actor_type"] == "REVIEWER"
    assert decided["payload_json"]["decision"] == "APPROVED"


async def test_reject_persists_decision_and_never_creates_a_po(run, app, clean_db):
    state = await run(SHADOW, llm_plan())
    wf = state.values["workflow_id"]

    await apply_decision(app.state.graph, wf,
                         {"decision": "REJECTED", "reviewer_note": "unregistered vendor"})

    assert _pos(clean_db) == []
    assert _approval(clean_db, wf)["status"] == "REJECTED"
    assert _approval(clean_db, wf)["reviewer_note"] == "unregistered vendor"
    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "REJECTED"
    assert run_row["final_packet_json"]["po_number"] is None
    events = _events(clean_db, wf)
    assert events[-2:] == ["APPROVAL_DECIDED", "WORKFLOW_REJECTED"]
    assert "PO_CREATED" not in events


async def test_clarification_is_persisted_without_tools_or_approval(run, clean_db):
    state = await run(extracted(cost_center=None), llm_plan())
    wf = state.values["workflow_id"]

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "AWAITING_CLARIFICATION"
    assert run_row["final_packet_json"]["missing_fields"] == ["cost_center"]
    assert _tools(clean_db, wf) == {}
    assert _approval(clean_db, wf) is None
    assert _pos(clean_db) == []
    assert _events(clean_db, wf) == ["WORKFLOW_SUBMITTED", "WORKFLOW_AWAITING_CLARIFICATION"]


# ---------------------------------------------------------------------------
# Concurrent approvals
# ---------------------------------------------------------------------------

async def test_simultaneous_approvals_create_exactly_one_po(run, app, clean_db):
    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]
    graph = app.state.graph

    outcomes = await asyncio.gather(
        *[apply_decision(graph, wf, {"decision": "APPROVED", "reviewer_note": f"reviewer {i}"})
          for i in range(5)],
        return_exceptions=True,
    )

    winners = [o for o in outcomes if not isinstance(o, Exception)]
    refused = [o for o in outcomes if isinstance(o, NotAwaitingApprovalError)]
    assert len(winners) == 1 and len(refused) == 4

    assert len(_pos(clean_db)) == 1
    events = _events(clean_db, wf)
    assert events.count("APPROVAL_DECIDED") == 1
    assert events.count("PO_CREATED") == 1
    assert _run_row(clean_db, wf)["status"] == "COMPLETED"
    assert len(run.fakes.tool_calls("create_purchase_order")) == 1


async def test_simultaneous_approve_and_reject_only_one_wins(run, app, clean_db):
    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]
    graph = app.state.graph

    outcomes = await asyncio.gather(
        apply_decision(graph, wf, {"decision": "APPROVED"}),
        apply_decision(graph, wf, {"decision": "REJECTED", "reviewer_note": "no"}),
        return_exceptions=True,
    )
    assert sum(isinstance(o, NotAwaitingApprovalError) for o in outcomes) == 1

    decision = _approval(clean_db, wf)["status"]
    status = _run_row(clean_db, wf)["status"]
    assert (decision, status, len(_pos(clean_db))) in [
        ("APPROVED", "COMPLETED", 1), ("REJECTED", "REJECTED", 0),
    ]
    assert _events(clean_db, wf).count("APPROVAL_DECIDED") == 1


async def test_second_approval_changes_no_records(run, app, clean_db):
    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]
    await apply_decision(app.state.graph, wf, {"decision": "APPROVED", "reviewer_note": "first"})
    before = (_approval(clean_db, wf), _events(clean_db, wf), _pos(clean_db))

    with pytest.raises(NotAwaitingApprovalError):
        await apply_decision(app.state.graph, wf, {"decision": "REJECTED", "reviewer_note": "2nd"})

    assert (_approval(clean_db, wf), _events(clean_db, wf), _pos(clean_db)) == before


# ---------------------------------------------------------------------------
# Failures are recorded truthfully
# ---------------------------------------------------------------------------

async def test_graph_crash_is_recorded_as_failed_with_reason(run, clean_db):
    state = await run(GatewayError("all LLM providers are down"), llm_plan())   # intake raises
    wf = state.config["configurable"]["thread_id"]

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "FAILED"
    assert "all LLM providers are down" in run_row["error"]
    assert _events(clean_db, wf) == ["WORKFLOW_SUBMITTED", "WORKFLOW_FAILED"]
    assert _pos(clean_db) == [] and _approval(clean_db, wf) is None


async def test_failed_po_transaction_leaves_no_po_and_run_is_failed(run, clean_db, monkeypatch):
    """The PO insert and its audit row share a transaction. Break the audit write:
    the PO must roll back, and the workflow must say FAILED — not COMPLETED."""
    async def broken_audit(*args, **kwargs):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(erp_db, "write_audit", broken_audit)
    state = await run(MICE, llm_plan())
    wf = state.values["workflow_id"]

    assert _pos(clean_db) == []
    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "FAILED"
    assert "audit write failed" in run_row["error"]
    assert run_row["final_packet_json"]["po_number"] is None
    assert _tools(clean_db, wf)["create_purchase_order"]["status"] == "FAILED"
    assert "PO_CREATED" not in _events(clean_db, wf)
    assert _events(clean_db, wf)[-1] == "WORKFLOW_FAILED"


async def test_record_keeping_is_all_or_nothing(app, policies, fakes, clean_db, monkeypatch):
    """If any write in sync_run fails, none of them are kept and the error is raised."""
    async def broken_open_request(self, cur, workflow_id, state):
        raise RuntimeError("approval insert failed")

    monkeypatch.setattr(ApprovalService, "open_request", broken_open_request)
    fakes.set_llm(KEYBOARDS, llm_plan())
    wf = str(uuid.uuid4())

    with pytest.raises(RuntimeError, match="approval insert failed"):       # not swallowed
        await start(app.state.graph, wf)

    assert _run_row(clean_db, wf)["status"] == "RUNNING"     # not a misleading AWAITING_APPROVAL
    assert _run_row(clean_db, wf)["risk_tier"] is None
    assert _tools(clean_db, wf) == {}                        # tool rows rolled back too
    assert _approval(clean_db, wf) is None
    assert _events(clean_db, wf) == ["WORKFLOW_SUBMITTED"]


# ---------------------------------------------------------------------------
# Restart / crash recovery
# ---------------------------------------------------------------------------

async def test_lost_record_is_repaired_from_checkpoint_without_a_second_po(
    app, policies, fakes, clean_db, monkeypatch
):
    """The graph finished and created the PO, but recording the outcome failed.
    At next startup the record is rebuilt from the checkpoint — still exactly one PO."""
    real_sync = store.sync_run

    async def broken_sync(*args, **kwargs):
        raise ConnectionError("database connection lost")

    monkeypatch.setattr(store, "sync_run", broken_sync)
    fakes.set_llm(MICE, llm_plan())
    wf = str(uuid.uuid4())
    with pytest.raises(ConnectionError):
        await start(app.state.graph, wf)

    assert _run_row(clean_db, wf)["status"] == "RUNNING"
    [po] = _pos(clean_db)

    monkeypatch.setattr(store, "sync_run", real_sync)        # database is back
    await recover_runs(app.state.graph)

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "COMPLETED"
    assert run_row["final_packet_json"]["po_number"] == po["po_number"]
    assert len(_pos(clean_db)) == 1
    assert len(fakes.tool_calls("create_purchase_order")) == 1


async def test_run_interrupted_mid_flight_is_marked_failed_at_startup(app, clean_db):
    wf = str(uuid.uuid4())
    await store.create_run(wf, "request that never finished", idempotency_key=wf)

    await recover_runs(app.state.graph)

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "FAILED"
    assert "Interrupted by a restart" in run_row["error"]
    assert _events(clean_db, wf)[-1] == "WORKFLOW_FAILED"


async def test_approved_then_crashed_before_resume_is_finished_at_startup(run, app, clean_db):
    """Reviewer's approval was saved, then the process died before the graph resumed."""
    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]
    await ApprovalService().decide(
        wf, {"decision": "APPROVED", "reviewer_note": "ok"}, await reviewer()
    )
    assert _run_row(clean_db, wf)["status"] == "RUNNING" and _pos(clean_db) == []

    await recover_runs(app.state.graph)

    assert _run_row(clean_db, wf)["status"] == "COMPLETED"
    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal("504.00")
    assert _run_row(clean_db, wf)["final_packet_json"]["reviewer_note"] == "ok"


async def test_paused_workflow_and_its_records_survive_restart(clean_db, fakes):
    from averon.api.main import create_app

    fakes.set_llm(SAAS_EUR, llm_plan(fx=True))

    first = create_app()
    async with first.router.lifespan_context(first):
        await ingest_policies()
        paused = await start(first.state.graph)
    wf = paused.values["workflow_id"]

    second = create_app()                                    # startup runs recover_runs()
    async with second.router.lifespan_context(second):
        assert _run_row(clean_db, wf)["status"] == "AWAITING_APPROVAL"   # untouched by recovery
        assert _approval(clean_db, wf)["status"] == "PENDING"
        assert _pos(clean_db) == []

        await apply_decision(second.state.graph, wf, {"decision": "APPROVED"})

    [po] = _pos(clean_db)
    assert po["vendor_id"] == "EURO-001" and po["amount_usd"] == Decimal("9765.00")
    assert _run_row(clean_db, wf)["status"] == "COMPLETED"
    assert _approval(clean_db, wf)["status"] == "APPROVED"


async def test_runner_does_not_hide_a_failed_resume(run, app, clean_db, monkeypatch):
    """If resuming the graph fails after the decision was saved, the error is raised
    and the run is FAILED — while the approval record still truthfully says APPROVED."""
    async def broken_resume(*args, **kwargs):
        raise RuntimeError("checkpointer unavailable")

    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]
    monkeypatch.setattr(runner, "resume_with_decision", broken_resume)

    with pytest.raises(RuntimeError, match="checkpointer unavailable"):
        await apply_decision(app.state.graph, wf, {"decision": "APPROVED"})

    assert _run_row(clean_db, wf)["status"] == "FAILED"
    assert "checkpointer unavailable" in _run_row(clean_db, wf)["error"]
    assert _approval(clean_db, wf)["status"] == "APPROVED"
    assert _pos(clean_db) == []


async def test_an_error_after_the_order_still_ends_completed(run, clean_db, monkeypatch):
    """The order is committed before the packet is built. One failure there must not
    report FAILED for a purchase that exists."""
    real, calls = nodes.calculate_ers, []

    def fails_once(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic failure while building the packet")
        return real(**kwargs)

    monkeypatch.setattr(nodes, "calculate_ers", fails_once)
    wf = (await run(MICE, llm_plan())).values["workflow_id"]

    [order] = rows(clean_db, "SELECT po_number FROM purchase_orders")
    saved = _run_row(clean_db, wf)
    assert saved["status"] == "COMPLETED"
    assert saved["final_packet_json"]["po_number"] == order["po_number"]


async def test_a_crash_after_the_order_is_finished_at_startup(run, app, clean_db, monkeypatch):
    real = nodes.calculate_ers

    def always_fails(**kwargs):
        raise RuntimeError("synthetic crash")

    async def process_died(*args):     # a killed process records nothing
        pass

    monkeypatch.setattr(nodes, "calculate_ers", always_fails)
    monkeypatch.setattr(runner.store, "mark_failed", process_died)
    wf = (await run(MICE, llm_plan())).values["workflow_id"]
    assert _run_row(clean_db, wf)["status"] == "RUNNING"

    monkeypatch.setattr(nodes, "calculate_ers", real)
    await recover_runs(app.state.graph)
    assert _run_row(clean_db, wf)["status"] == "COMPLETED"
    [order] = rows(clean_db, "SELECT amount_usd FROM purchase_orders")     # still exactly one
    assert order["amount_usd"] == 380


async def test_restart_does_not_replay_an_edit_that_needs_finance(run, app, clean_db, monkeypatch):
    """A manager's edit crossed $5,000 and the graph paused for Finance, then the process
    died before the database was updated. The old decision must not approve the new amount."""
    graph, real_sync = app.state.graph, runner._sync
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]

    async def process_died(*args):
        raise ConnectionError("synthetic crash before recording")

    monkeypatch.setattr(runner, "_sync", process_died)
    with pytest.raises(ConnectionError):
        await apply_decision(graph, wf, {"decision": "EDITED", "edited_args": {"quantity": 60}},
                             role="MANAGER")
    monkeypatch.setattr(runner, "_sync", real_sync)

    await recover_runs(graph)
    assert rows(clean_db, "SELECT * FROM purchase_orders") == []
    [approval] = rows(clean_db, "SELECT status, required_role FROM approval_requests")
    assert (approval["status"], approval["required_role"]) == ("PENDING", "FINANCE")
