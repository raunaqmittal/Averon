"""
Roadmap Step 8 — verification and grounding through the REAL graph and REAL Postgres.

Planted errors: a wrong computed total, a wrong stated total, an unsupported claim,
a rationale that contradicts the tools, and verifier / synthesis failures.
In every case: no auto-approval, and where the money itself is wrong, no PO at all.
"""

from decimal import Decimal

import pytest

from averon.approval.approval_service import NotAwaitingApprovalError
from averon.llm.gateway import GatewayError
from averon.orchestration import nodes
from averon.verification.synthesis import Synthesis
from tests.workflow.helpers import (
    KEYBOARDS,
    MICE,
    READ_PATH,
    SAAS_EUR,
    apply_decision,
    executed_nodes,
    extracted,
    llm_plan,
    rows,
)

pytestmark = pytest.mark.workflow

GATE = "approval_gate_node"
PO_TOOL = "create_purchase_order"


def _pos(db) -> list[dict]:
    return rows(db, "SELECT * FROM purchase_orders")


def _run_row(db, wf) -> dict:
    [row] = rows(db, "SELECT * FROM workflow_runs WHERE id = %s", (wf,))
    return row


def _approval(db, wf) -> dict | None:
    found = rows(db, "SELECT * FROM approval_requests WHERE workflow_id = %s", (wf,))
    return found[0] if found else None


def _budget_reserved(db, cost_center="IT-HARDWARE") -> Decimal:
    [row] = rows(db, "SELECT reserved_usd FROM enterprise_budgets WHERE cost_center = %s",
                 (cost_center,))
    return row["reserved_usd"]


# ---------------------------------------------------------------------------
# Valid decision — everything verified
# ---------------------------------------------------------------------------

async def test_valid_request_is_verified_and_auto_approved(run, clean_db):
    state = await run(MICE, llm_plan())
    report = state.values["verification_report"]

    assert report["math_ok"] and report["det_all_pass"] and report["grounding_ok"]
    assert report["supported_claim_ratio"] == 1.0 and report["unsupported_claims"] == []
    assert state.values["risk_tier"] == "TIER_0"
    assert len(_pos(clean_db)) == 1

    packet = _run_row(clean_db, state.values["workflow_id"])["final_packet_json"]
    assert packet["status"] == "COMPLETED"
    assert packet["verification"] == {
        "math_verified": True, "budget_sufficient": True, "all_citations_valid": True,
        "schema_valid": True, "total_claims": 3, "supported_claims": 3,
        "supported_claim_ratio": 1.0, "unsupported_claims": [], "flags": [],
    }
    assert packet["rationale"].startswith("The vendor was looked up in the vendor registry.")
    # ERS formula unchanged: 0.25·1 + 0.25·1 + 0.20·1 + 0.20·1 + 0.10·1
    assert packet["ers"] == {"composite": 1.0, "s_ret": 1.0, "s_tool": 1.0, "s_det": 1.0,
                             "s_ground": 1.0, "s_schema": 1.0}


async def test_grounding_sees_tool_results_and_policy_evidence(run):
    """The verifier model is given what the tools returned and the retrieved policy text."""
    await run(SAAS_EUR, llm_plan(fx=True))
    calls = run.fakes.llm.calls

    [verifier_call] = [c for c in calls if c["model"] == nodes._settings.llm_tier_verifier]
    evidence = verifier_call["messages"][-1]["content"]
    assert 'Vendor "EuroMetric Software GmbH": status APPROVED' in evidence
    assert "Budget for SAAS-EU: $15000.0 available" in evidence
    assert "FX rate to USD: 1.085" in evidence
    assert "Total: 9765.00 USD" in evidence
    assert "POLICY EXCERPTS:" in evidence and "[procurement_policy v2.1]" in evidence
    assert "[procurement_policy v1.8]" not in evidence            # superseded policy excluded
    assert "1. The vendor was looked up in the vendor registry" in evidence

    [synthesis_call] = [c for c in calls if c["response_model"] is Synthesis]
    assert synthesis_call["model"] == nodes._settings.llm_tier_reasoning   # different family
    assert "Total: 9765.00 USD" in synthesis_call["messages"][-1]["content"]


# ---------------------------------------------------------------------------
# Planted math errors
# ---------------------------------------------------------------------------

def _corrupt_total(monkeypatch, wrong_total: float) -> None:
    """Plant a fault: the compute_total tool returns a wrong number."""
    real_call = nodes._registry.call

    async def faulty(tool_name, args, workflow_id=""):
        result = await real_call(tool_name, args, workflow_id)
        if tool_name == "compute_total":
            result["data"] = {"line_total_usd": wrong_total, "grand_total_usd": wrong_total}
        return result

    monkeypatch.setattr(nodes._registry, "call", faulty)


async def test_wrong_computed_total_blocks_the_po_entirely(run, app, clean_db, monkeypatch):
    """4 × $95 but the tool says $38.00 — small enough for Tier 0 if it were believed."""
    _corrupt_total(monkeypatch, 38.0)
    state = await run(MICE, llm_plan())
    wf = state.values["workflow_id"]

    assert state.values["verification_report"]["math_ok"] is False
    assert await executed_nodes(app.state.graph, wf) == [*READ_PATH, "finalize_node"]
    assert _pos(clean_db) == [] and _budget_reserved(clean_db) == Decimal("0.00")
    assert run.fakes.tool_calls(PO_TOOL) == []

    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "REJECTED"
    packet = run_row["final_packet_json"]
    assert packet["approval_mode"] == "VERIFICATION_BLOCKED" and packet["po_number"] is None
    assert packet["verification"]["math_verified"] is False
    assert any("independent check gives 380.00" in f for f in packet["verification"]["flags"])
    assert any("failed deterministic verification" in r for r in packet["risk_reasons"])
    assert packet["ers"]["s_det"] == 0.0

    # No human can push it through either
    assert _approval(clean_db, wf) is None
    with pytest.raises(NotAwaitingApprovalError):
        await apply_decision(app.state.graph, wf, {"decision": "APPROVED"})
    assert _pos(clean_db) == []


async def test_total_missing_fx_conversion_is_blocked(run, clean_db, monkeypatch):
    """€9,000 reported as $9,000 — the FX rate was not applied."""
    _corrupt_total(monkeypatch, 9000.0)
    state = await run(SAAS_EUR, llm_plan(fx=True))

    assert state.values["verification_report"]["math_ok"] is False
    assert state.next == ()                                       # not even offered for approval
    assert _run_row(clean_db, state.values["workflow_id"])["status"] == "REJECTED"
    assert _pos(clean_db) == []


async def test_wrong_stated_total_goes_to_a_human_and_po_uses_the_computed_total(run, app,
                                                                                clean_db):
    """'4 mice at $95, $300 total' — would be Tier 0, but the requester's sum is wrong."""
    state = await run(extracted(stated_total=300.0), llm_plan())
    wf = state.values["workflow_id"]
    report = state.values["verification_report"]

    assert report["math_ok"] is True and report["stated_total_ok"] is False
    assert report["det_all_pass"] is False
    assert state.values["risk_tier"] == "TIER_1" and state.next == (GATE,)   # no auto-approval
    assert any("Deterministic" in r for r in state.values["risk_reasons"])
    assert _pos(clean_db) == []

    await apply_decision(app.state.graph, wf, {"decision": "APPROVED"})

    [po] = _pos(clean_db)
    assert po["amount_usd"] == Decimal("380.00")                  # computed, never the stated 300
    packet = _run_row(clean_db, wf)["final_packet_json"]
    assert packet["ers"]["s_det"] == 0.0
    assert any("Stated total 300.0" in f for f in packet["verification"]["flags"])


async def test_correct_stated_total_still_auto_approves(run, clean_db):
    state = await run(extracted(stated_total=380.0), llm_plan())
    assert state.values["risk_tier"] == "TIER_0" and len(_pos(clean_db)) == 1


# ---------------------------------------------------------------------------
# Unsupported claims, conflicting evidence, verifier failures — all fail closed
# ---------------------------------------------------------------------------

async def _assert_not_auto_approved(run, clean_db, *, expected_flag=None, **llm):
    """Run the $380 Tier-0-sized request and check it was NOT auto-approved."""
    state = await run(MICE, llm_plan(), **llm)
    report = state.values["verification_report"]

    assert report["grounding_ok"] is False
    assert state.values["risk_tier"] == "TIER_1" and state.next == (GATE,)
    assert any("Grounding verification failed" in r for r in state.values["risk_reasons"])
    assert _pos(clean_db) == [] and run.fakes.tool_calls(PO_TOOL) == []
    assert _run_row(clean_db, state.values["workflow_id"])["status"] == "AWAITING_APPROVAL"
    if expected_flag:
        assert any(expected_flag in f for f in report["grounding_flags"])
    return state


async def test_unsupported_claim_blocks_auto_approval(run, app, clean_db):
    state = await _assert_not_auto_approved(
        run, clean_db, verdicts="1: SUPPORTED\n2: UNSUPPORTED\n3: SUPPORTED")
    wf = state.values["workflow_id"]
    report = state.values["verification_report"]
    assert report["supported_claim_ratio"] == 0.667
    assert report["unsupported_claims"] == ["The cost center budget was checked"]

    # A human may still approve; the packet records what was not supported
    await apply_decision(app.state.graph, wf, {"decision": "APPROVED"})
    packet = _run_row(clean_db, wf)["final_packet_json"]
    assert packet["status"] == "COMPLETED" and packet["approval_mode"] == "HUMAN_APPROVED"
    assert packet["verification"]["unsupported_claims"] == ["The cost center budget was checked"]
    assert packet["verification"]["supported_claims"] == 2
    assert packet["ers"]["s_ground"] == 0.667


async def test_rationale_contradicting_tool_results_blocks_auto_approval(run, clean_db):
    """Conflicting evidence: the rationale's facts disagree with what the tools returned,
    and the verifier model (wrongly) says every claim is supported. Code still catches it."""
    lying = Synthesis(
        claims=["CDW Corp is a blacklisted vendor", "The total is 99.00 USD"],
        vendor_status="BLACKLISTED", total_usd=99.0, available_budget_usd=5.0,
    )
    state = await _assert_not_auto_approved(
        run, clean_db, rationale=lying, verdicts="1: SUPPORTED\n2: SUPPORTED",
        expected_flag="vendor registry says PREFERRED")
    flags = state.values["verification_report"]["grounding_flags"]

    assert len(flags) == 3
    assert any("computed total is 380.00" in f for f in flags)
    assert any("budget system says 28000.0" in f for f in flags)
    assert state.values["verification_report"]["supported_claim_ratio"] == 0.0
    # The rationale never changes the facts or the tier inputs
    assert state.values["total_usd"] == "380.00"
    assert "BLACKLISTED" not in str(state.values["risk_reasons"])


@pytest.mark.parametrize("failure", [
    GatewayError("All retries exhausted for model"),      # verifier unreachable / timed out
    TimeoutError("verifier timed out"),
])
async def test_verifier_failure_blocks_auto_approval(run, clean_db, failure):
    state = await _assert_not_auto_approved(run, clean_db, verdicts=failure)
    assert state.values["verification_report"]["supported_claim_ratio"] == 0.0


@pytest.mark.parametrize("reply", ["", "Looks fine.", "1: SUPPORTED\n2: SUPPORTED"])
async def test_invalid_verifier_output_blocks_auto_approval(run, clean_db, reply):
    await _assert_not_auto_approved(run, clean_db, verdicts=reply)


@pytest.mark.parametrize("rationale", [
    GatewayError("reasoning model unavailable"),          # synthesis failed
    Synthesis(claims=[]),                                 # synthesis returned nothing
    Synthesis(claims=["   ", ""]),
])
async def test_missing_rationale_blocks_auto_approval(run, clean_db, rationale):
    state = await _assert_not_auto_approved(run, clean_db, rationale=rationale)
    assert state.values["verification_report"]["claims"] == []


async def test_missing_evidence_does_not_mean_verified(run, clean_db, monkeypatch):
    """Retrieval is down AND the verifier skips a claim: still no auto-approval."""
    class BrokenEmbedder:
        async def embed(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            raise ConnectionError("embedding API unreachable")

    monkeypatch.setattr(nodes, "_embedder", BrokenEmbedder())
    state = await run(MICE, llm_plan(), verdicts="1: SUPPORTED")

    assert state.values["risk_tier"] == "TIER_1"
    assert {"Policy retrieval failed — Tier 0 blocked",
            "Grounding verification failed — Tier 0 blocked"} <= set(state.values["risk_reasons"])
    assert _pos(clean_db) == []


# ---------------------------------------------------------------------------
# Verification is re-run after a reviewer edit, and cannot be skipped
# ---------------------------------------------------------------------------

async def test_verification_runs_again_after_an_edit(run, app, clean_db):
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]
    before = len([c for c in run.fakes.llm.calls if c["response_model"] is Synthesis])

    await apply_decision(app.state.graph, wf,
                         {"decision": "EDITED", "edited_args": {"quantity": 7}})

    after = len([c for c in run.fakes.llm.calls if c["response_model"] is Synthesis])
    assert (before, after) == (1, 2)
    packet = _run_row(clean_db, wf)["final_packet_json"]
    assert packet["verification"]["math_verified"] is True and packet["total_usd"] == 588.0


async def test_edit_whose_recomputed_total_fails_the_check_creates_no_po(run, app, clean_db,
                                                                         monkeypatch):
    paused = await run(KEYBOARDS, llm_plan())
    wf = paused.values["workflow_id"]
    _corrupt_total(monkeypatch, 1.0)                               # fault appears before the edit

    await apply_decision(app.state.graph, wf,
                         {"decision": "EDITED", "edited_args": {"quantity": 7}})

    assert _pos(clean_db) == [] and _budget_reserved(clean_db) == Decimal("0.00")
    run_row = _run_row(clean_db, wf)
    assert run_row["status"] == "REJECTED"
    assert run_row["final_packet_json"]["approval_mode"] == "VERIFICATION_BLOCKED"


async def test_po_node_refuses_when_math_check_failed():
    """Defence in depth: called directly with an approval and a failed math check."""
    state = {"workflow_id": "wf", "risk_tier": "TIER_1", "approval_decision": "APPROVED",
             "verification_report": {"math_ok": False},
             "execution_plan": llm_plan().model_dump(mode="json"),
             "extracted_request": MICE.model_dump(mode="json"), "tool_results": {}}
    assert await nodes.post_approval_node(state) == {}
