"""
Roadmap Step 6 — budget reservation, reviewer edits, blacklisted vendors.

REAL graph, REAL Postgres, REAL tools; only the LLM, embedding API and FX HTTP call are
faked. Every test checks the actual rows in the database.
"""

import asyncio
import uuid
from decimal import Decimal

import psycopg
import pytest

from averon.approval.approval_service import ApprovalService, NotAwaitingApprovalError
from averon.orchestration.runner import apply_decision, recover_runs
from averon.tools.erp_db import ERPDatabaseTools
from tests.workflow.helpers import (
    KEYBOARDS,
    MICE,
    PINNED_EUR_RATE,
    READ_PATH,
    SAAS_EUR,
    executed_nodes,
    extracted,
    llm_plan,
    rows,
    start,
)

pytestmark = pytest.mark.workflow

GATE = "approval_gate_node"
RECHECK = ["apply_edit_node", "executor_node", "verification_node", "risk_node"]
PO_TAIL = ["post_approval_node", "finalize_node"]

LAPTOPS = extracted(vendor_name="Dell Technologies", item_description="laptops",
                    quantity=5, unit_price=1200.0)                       # $6,000 → Tier 2
LEGAL_BOOKS = extracted(item_description="law books", quantity=1, unit_price=2500.0,
                        cost_center="LEGAL")                             # $2,500 → Tier 1
BLACKLISTED = extracted(vendor_name="ShadowTech Industries", item_description="servers",
                        quantity=1, unit_price=300.0)


def _budget(db, cost_center) -> tuple[Decimal, Decimal]:
    [row] = rows(db, "SELECT reserved_usd, allocated_usd - spent_usd - reserved_usd AS available "
                     "FROM enterprise_budgets WHERE cost_center = %s", (cost_center,))
    return row["reserved_usd"], row["available"]


def _pos(db) -> list[dict]:
    return rows(db, "SELECT * FROM purchase_orders ORDER BY created_at")


def _run_row(db, wf) -> dict:
    [row] = rows(db, "SELECT * FROM workflow_runs WHERE id = %s", (wf,))
    return row


def _approval(db, wf) -> dict | None:
    found = rows(db, "SELECT * FROM approval_requests WHERE workflow_id = %s", (wf,))
    return found[0] if found else None


def _audit(db, wf, event: str) -> list[dict]:
    found = rows(db, "SELECT payload_json FROM audit_logs WHERE workflow_id = %s "
                     "AND event_type = %s ORDER BY id", (wf, event))
    return [r["payload_json"] for r in found]


def _edit(quantity, note=None) -> dict:
    return {"decision": "EDITED", "edited_args": {"quantity": quantity}, "reviewer_note": note}


# ---------------------------------------------------------------------------
# Budget reservation through the graph
# ---------------------------------------------------------------------------

async def test_tier_0_po_reserves_its_amount_once(run, app, clean_db):
    state = await run(MICE, llm_plan())
    wf = state.values["workflow_id"]

    assert _budget(clean_db, "IT-HARDWARE") == (Decimal("380.00"), Decimal("27620.00"))
    [reserved] = _audit(clean_db, wf, "BUDGET_RESERVED")
    assert reserved["available_after_usd"] == "27620.00"

    # Retries: startup recovery and a repeated PO call must not reserve again
    await recover_runs(app.state.graph)
    await ERPDatabaseTools().create_purchase_order(
        vendor_id="CDW-001", cost_center="IT-HARDWARE", amount_usd=380.0,
        idempotency_key=f"po-{wf}", workflow_id=wf,
    )
    assert _budget(clean_db, "IT-HARDWARE")[0] == Decimal("380.00")
    assert len(_pos(clean_db)) == 1 and len(_audit(clean_db, wf, "BUDGET_RESERVED")) == 1


async def test_nothing_is_reserved_while_waiting_or_after_rejection(run, app, clean_db):
    state = await run(KEYBOARDS, llm_plan())
    wf = state.values["workflow_id"]
    assert _budget(clean_db, "IT-HARDWARE")[0] == Decimal("0.00")        # paused: no hold

    await apply_decision(app.state.graph, wf, {"decision": "REJECTED", "reviewer_note": "no"})

    assert _budget(clean_db, "IT-HARDWARE") == (Decimal("0.00"), Decimal("28000.00"))
    assert _pos(clean_db) == [] and _audit(clean_db, wf, "BUDGET_RESERVED") == []


async def test_concurrent_approvals_cannot_overspend_a_budget(run, app, clean_db):
    """LEGAL has $6,000. Three $2,500 requests each pass the budget check on their own and
    are approved at the same moment. Only two may get a PO."""
    graph = app.state.graph
    ids = [(await run(LEGAL_BOOKS, llm_plan())).values["workflow_id"] for _ in range(3)]
    assert _budget(clean_db, "LEGAL") == (Decimal("2000.00"), Decimal("6000.00"))

    await asyncio.gather(*[apply_decision(graph, wf, {"decision": "APPROVED"}) for wf in ids])

    statuses = sorted(_run_row(clean_db, wf)["status"] for wf in ids)
    assert statuses == ["COMPLETED", "COMPLETED", "FAILED"]
    assert len(_pos(clean_db)) == 2
    assert _budget(clean_db, "LEGAL") == (Decimal("7000.00"), Decimal("1000.00"))

    [failed] = [wf for wf in ids if _run_row(clean_db, wf)["status"] == "FAILED"]
    assert "Insufficient budget in LEGAL" in _run_row(clean_db, failed)["error"]
    assert _run_row(clean_db, failed)["final_packet_json"]["po_number"] is None
    assert _audit(clean_db, failed, "BUDGET_RESERVED") == []
    assert _approval(clean_db, failed)["status"] == "APPROVED"           # reviewer did approve


# ---------------------------------------------------------------------------
# Reviewer quantity edits
# ---------------------------------------------------------------------------

async def test_edit_decrease_recalculates_with_recorded_fx_rate(run, app, clean_db):
    """Demo Scenario 2: 20 seats × €450 → Finance edits to 15 → $7,323.75."""
    graph = app.state.graph
    paused = await run(SAAS_EUR, llm_plan(fx=True))
    wf = paused.values["workflow_id"]
    assert paused.values["total_usd"] == "9765.00"

    values = await apply_decision(graph, wf, _edit(15, "only 15 seats needed"))

    assert values["total_usd"] == "7323.75"                               # 15 × 450 × 1.085
    assert values["fx_rate"] == PINNED_EUR_RATE
    assert len(run.fakes.tool_calls("get_fx_rate")) == 1                  # rate not re-fetched
    assert values["risk_tier"] == "TIER_2"                                # PII: still Tier 2
    assert await executed_nodes(graph, wf) == [*READ_PATH, GATE, *RECHECK, *PO_TAIL]

    # vendor, budget and total were all checked again with the new quantity
    for tool in ("lookup_vendor", "check_budget", "compute_total"):
        assert len(run.fakes.tool_calls(tool)) == 2, tool
    assert run.fakes.tool_calls("compute_total")[-1] == {
        "quantity": 15, "unit_price": 450.0, "fx_rate": PINNED_EUR_RATE,
    }

    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal("7323.75")
    assert _budget(clean_db, "SAAS-EU") == (Decimal("7323.75"), Decimal("7676.25"))

    packet = _run_row(clean_db, wf)["final_packet_json"]
    assert packet["status"] == "COMPLETED" and packet["approval_mode"] == "HUMAN_EDITED"
    assert packet["human_edited"] is True
    assert (packet["quantity"], packet["original_quantity"]) == (15, 20)
    assert (packet["total_usd"], packet["original_total_usd"]) == (7323.75, 9765.0)
    assert _run_row(clean_db, wf)["extracted_json"]["quantity"] == 15

    # Audit: original values, edited values, recalculated amount, decision, reservation
    assert _audit(clean_db, wf, "REQUEST_EDITED") == [{
        "from_quantity": 20.0, "to_quantity": 15, "old_total_usd": "9765.00",
        "new_total_usd": "7323.75", "approved_tier": "TIER_2", "new_tier": "TIER_2",
        "reapproval_required": False,
    }]
    [decided] = _audit(clean_db, wf, "APPROVAL_DECIDED")
    assert decided == {"decision": "EDITED", "reviewer_note": "only 15 seats needed",
                       "edited_args": {"quantity": 15}}
    assert _audit(clean_db, wf, "BUDGET_RESERVED")[0]["amount_usd"] == "7323.75"
    assert _approval(clean_db, wf)["edited_args"] == {"quantity": 15}

    [total_row] = rows(clean_db, "SELECT args_json, attempt_num FROM tool_invocations "
                                 "WHERE workflow_id = %s AND tool_name = 'compute_total'", (wf,))
    assert total_row["args_json"]["quantity"] == 15 and total_row["attempt_num"] == 2


@pytest.mark.parametrize("request_, new_qty, new_total, new_tier", [
    (KEYBOARDS, 10, "840.00", "TIER_1"),      # increase, same tier
    (KEYBOARDS, 5, "420.00", "TIER_0"),       # decrease across the $500 line
    (LAPTOPS, 4, "4800.00", "TIER_1"),        # decrease across the $5,000 line
])
async def test_edit_to_same_or_lower_tier_proceeds_with_new_amount(
    run, app, clean_db, request_, new_qty, new_total, new_tier
):
    graph = app.state.graph
    paused = await run(request_, llm_plan())
    wf = paused.values["workflow_id"]

    values = await apply_decision(graph, wf, _edit(new_qty))

    assert (values["total_usd"], values["risk_tier"]) == (new_total, new_tier)
    assert await executed_nodes(graph, wf) == [*READ_PATH, GATE, *RECHECK, *PO_TAIL]
    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal(new_total)
    assert _budget(clean_db, "IT-HARDWARE")[0] == Decimal(new_total)
    [edit] = _audit(clean_db, wf, "REQUEST_EDITED")
    assert edit["new_tier"] == new_tier and edit["reapproval_required"] is False


async def test_edit_that_raises_the_tier_needs_a_new_approval(run, app, clean_db):
    """6 keyboards ($504, Tier 1, manager) edited to 60 ($5,040) crosses the $5,000 line:
    the manager's approval no longer covers it — Finance must approve before any PO."""
    graph = app.state.graph
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]
    assert _approval(clean_db, wf)["required_role"] == "MANAGER"

    values = await apply_decision(graph, wf, _edit(60))
    state = await graph.aget_state({"configurable": {"thread_id": wf}})

    # Paused again — no PO, nothing reserved
    assert state.next == (GATE,)
    assert await executed_nodes(graph, wf) == [*READ_PATH, GATE, *RECHECK]
    assert (values["total_usd"], values["risk_tier"]) == ("5040.00", "TIER_2")
    assert values["approval_decision"] is None
    assert _pos(clean_db) == [] and _budget(clean_db, "IT-HARDWARE")[0] == Decimal("0.00")
    assert run.fakes.tool_calls("create_purchase_order") == []

    approval = _approval(clean_db, wf)
    assert (approval["status"], approval["required_role"]) == ("PENDING", "FINANCE")
    assert approval["proposed_args"]["amount_usd"] == "5040.00"
    assert approval["decided_at"] is None
    assert _run_row(clean_db, wf)["status"] == "AWAITING_APPROVAL"
    [edit] = _audit(clean_db, wf, "REQUEST_EDITED")
    assert edit["reapproval_required"] is True and edit["new_tier"] == "TIER_2"
    assert [a["required_role"] for a in _audit(clean_db, wf, "APPROVAL_REQUESTED")] == [
        "MANAGER", "FINANCE",
    ]

    # Second approval → exactly one PO for the edited amount
    await apply_decision(graph, wf, {"decision": "APPROVED", "reviewer_note": "finance ok"})

    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal("5040.00")
    assert _budget(clean_db, "IT-HARDWARE")[0] == Decimal("5040.00")
    packet = _run_row(clean_db, wf)["final_packet_json"]
    assert packet["approval_mode"] == "HUMAN_EDITED" and packet["original_quantity"] == 6
    assert [d["decision"] for d in _audit(clean_db, wf, "APPROVAL_DECIDED")] == [
        "EDITED", "APPROVED",
    ]


async def test_escalated_edit_can_still_be_rejected(run, app, clean_db):
    graph = app.state.graph
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]

    await apply_decision(graph, wf, _edit(60))
    await apply_decision(graph, wf, {"decision": "REJECTED", "reviewer_note": "too many"})

    assert _run_row(clean_db, wf)["status"] == "REJECTED"
    assert _pos(clean_db) == [] and _budget(clean_db, "IT-HARDWARE")[0] == Decimal("0.00")


async def test_repeated_edits_keep_the_first_original_values(run, app, clean_db):
    graph = app.state.graph
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]

    await apply_decision(graph, wf, _edit(60))        # → Tier 2, paused again
    await apply_decision(graph, wf, _edit(7))         # → $588, Tier 1 (lower) → PO

    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal("588.00")
    packet = _run_row(clean_db, wf)["final_packet_json"]
    assert (packet["original_quantity"], packet["original_total_usd"]) == (6, 504.0)
    assert [(e["from_quantity"], e["to_quantity"]) for e in
            _audit(clean_db, wf, "REQUEST_EDITED")] == [(6.0, 60), (60, 7)]


async def test_edit_beyond_the_budget_never_produces_a_po(run, app, clean_db):
    """1,000 keyboards = $84,000 against a $28,000 budget."""
    graph = app.state.graph
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]

    values = await apply_decision(graph, wf, _edit(1000))
    assert values["risk_tier"] == "TIER_2"
    assert any("Insufficient budget" in r for r in values["risk_reasons"])   # risk engine re-ran

    # Finance approves anyway — the reservation in the PO transaction still refuses it
    final = await apply_decision(graph, wf, {"decision": "APPROVED"})

    assert final["final_packet"]["po_number"] is None
    assert final["final_packet"]["status"] == "FAILED"
    assert _pos(clean_db) == []
    assert _budget(clean_db, "IT-HARDWARE") == (Decimal("0.00"), Decimal("28000.00"))
    assert _run_row(clean_db, wf)["status"] == "FAILED"
    assert "Insufficient budget in IT-HARDWARE" in _run_row(clean_db, wf)["error"]


@pytest.mark.parametrize("edited_args", [
    {"quantity": 0}, {"quantity": -5}, {"quantity": "15"}, {"quantity": True},
    {"quantity": float("nan")}, {"quantity": 2_000_000},
    {"quantity": 15, "amount_usd": 1.0}, {"quantity": 15, "unit_price": 0.01},
    {"vendor_id": "CDW-001"}, {"idempotency_key": "x"}, {},
])
async def test_invalid_edit_is_refused_and_changes_nothing(run, app, clean_db, edited_args):
    graph = app.state.graph
    paused = await run(SAAS_EUR, llm_plan(fx=True))
    wf = paused.values["workflow_id"]

    with pytest.raises(ValueError):
        await apply_decision(graph, wf, {"decision": "EDITED", "edited_args": edited_args})

    state = await graph.aget_state({"configurable": {"thread_id": wf}})
    assert state.next == (GATE,) and state.values == paused.values
    assert _approval(clean_db, wf)["status"] == "PENDING"
    assert _audit(clean_db, wf, "APPROVAL_DECIDED") == [] and _pos(clean_db) == []


async def test_plain_approval_cannot_smuggle_an_edit(run, app, clean_db):
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]
    with pytest.raises(ValueError, match="only allowed with an EDITED decision"):
        await apply_decision(app.state.graph, wf,
                             {"decision": "APPROVED", "edited_args": {"quantity": 1}})
    assert _approval(clean_db, wf)["status"] == "PENDING"


async def test_edit_over_http_validates_and_recalculates(run, client, clean_db):
    wf = (await run(SAAS_EUR, llm_plan(fx=True))).values["workflow_id"]
    url = f"/api/v1/approvals/{wf}/approve"

    for bad in ({"quantity": 15, "amount_usd": 1.0}, {"vendor_id": "X"}, {"quantity": 0},
                {"quantity": -1}):
        assert (await client.post(url, json={"edited_args": bad})).status_code == 422
    assert _approval(clean_db, wf)["status"] == "PENDING"

    resp = await client.post(url, json={"edited_args": {"quantity": 15}})
    assert resp.status_code == 200
    assert resp.json()["final_packet"]["total_usd"] == 7323.75
    assert _pos(clean_db)[0]["amount_usd"] == Decimal("7323.75")


# ---------------------------------------------------------------------------
# Blacklisted vendors
# ---------------------------------------------------------------------------

async def test_blacklisted_vendor_is_blocked_without_asking_a_human(run, app, clean_db):
    graph = app.state.graph
    state = await run(BLACKLISTED, llm_plan())
    wf = state.values["workflow_id"]

    assert await executed_nodes(graph, wf) == [*READ_PATH, "finalize_node"]   # no gate, no PO node
    assert state.next == ()
    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "REJECTED"
    assert run_row["final_packet_json"]["approval_mode"] == "POLICY_BLOCKED"
    assert any("blacklisted" in r for r in run_row["final_packet_json"]["risk_reasons"])
    assert _approval(clean_db, wf) is None
    assert _pos(clean_db) == [] and run.fakes.tool_calls("create_purchase_order") == []

    # Attempted manual approval of the blocked workflow is refused
    for decision in ({"decision": "APPROVED"}, _edit(1)):
        with pytest.raises(NotAwaitingApprovalError):
            await apply_decision(graph, wf, decision)
    assert _pos(clean_db) == []


def _blacklist(db, vendor_id) -> None:
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("UPDATE enterprise_vendors SET status = 'BLACKLISTED' WHERE vendor_id = %s",
                     (vendor_id,))


async def test_vendor_blacklisted_while_waiting_gets_no_po_even_if_approved(run, app, clean_db):
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]    # Dell was fine at submit
    _blacklist(clean_db, "DELL-001")

    await apply_decision(app.state.graph, wf, {"decision": "APPROVED", "reviewer_note": "ok"})

    assert _pos(clean_db) == []
    assert _budget(clean_db, "IT-HARDWARE")[0] == Decimal("0.00")
    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "FAILED" and "blacklisted" in run_row["error"]
    assert _audit(clean_db, wf, "PO_CREATED") == []


async def test_vendor_blacklisted_while_waiting_is_blocked_on_edit(run, app, clean_db):
    graph = app.state.graph
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]
    _blacklist(clean_db, "DELL-001")

    await apply_decision(graph, wf, _edit(5))                        # the re-check sees it

    assert await executed_nodes(graph, wf) == [*READ_PATH, GATE, *RECHECK, "finalize_node"]
    assert _run_row(clean_db, wf)["status"] == "REJECTED"
    assert _run_row(clean_db, wf)["final_packet_json"]["approval_mode"] == "POLICY_BLOCKED"
    assert _pos(clean_db) == []


# ---------------------------------------------------------------------------
# Restart recovery with an edit
# ---------------------------------------------------------------------------

async def test_edit_saved_then_crash_is_finished_once_at_startup(run, app, clean_db):
    """The reviewer's edit was recorded, then the process died before the graph resumed."""
    graph = app.state.graph
    wf = (await run(SAAS_EUR, llm_plan(fx=True))).values["workflow_id"]
    await ApprovalService().decide(wf, _edit(15))

    await recover_runs(graph)
    await recover_runs(graph)                                        # a second restart

    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal("7323.75")
    assert _budget(clean_db, "SAAS-EU")[0] == Decimal("7323.75")     # reserved exactly once
    assert _run_row(clean_db, wf)["status"] == "COMPLETED"
    assert len(_audit(clean_db, wf, "REQUEST_EDITED")) == 1


async def test_escalated_edit_survives_restart_still_waiting(clean_db, fakes):
    from averon.api.main import create_app
    from tests.conftest import ingest_policies

    fakes.set_llm(KEYBOARDS, llm_plan())
    wf = str(uuid.uuid4())

    first = create_app()
    async with first.router.lifespan_context(first):
        await ingest_policies()
        await start(first.state.graph, wf)
        await apply_decision(first.state.graph, wf, _edit(60))       # paused for Finance

    second = create_app()
    async with second.router.lifespan_context(second):
        state = await second.state.graph.aget_state({"configurable": {"thread_id": wf}})
        assert state.next == (GATE,) and state.values["total_usd"] == "5040.00"
        assert _approval(clean_db, wf)["required_role"] == "FINANCE"
        assert _pos(clean_db) == []

        await apply_decision(second.state.graph, wf, {"decision": "APPROVED"})

    assert _pos(clean_db)[0]["amount_usd"] == Decimal("5040.00")
    assert _budget(clean_db, "IT-HARDWARE")[0] == Decimal("5040.00")
