"""
Roadmap Step 11 — the ProcureBench runner and the ablations.

Scoring is tested as plain functions. The runner is tested through the real app,
graph and Postgres with the LLM scripted (FakeGateway) — it must reuse an
Idempotency-Key for a duplicate case and must never approve a paused workflow.
"""

import pytest
from evals import ablations
from evals.run_eval import build_report, has_failed, load, run_suite, score

from tests.workflow.helpers import KEYBOARDS, MICE, extracted, llm_plan, rows

pytestmark = pytest.mark.workflow

CASE = {"id": "T-1", "description": "tier 0", "expected_status": "COMPLETED",
        "expected_risk_tier": "TIER_0", "expected_po_created": True, "expected_ers_min": 0.85}
COMPLETED = {"status": "COMPLETED", "risk_tier": "TIER_0"}
PACKET = {"po_number": "PO-2026-0001", "ers": {"composite": 0.9}}


# ---------------------------------------------------------------------------
# Scoring (no database)
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_matching_outcome_passes():
    result = score(CASE, COMPLETED, PACKET)

    assert result["result"] == "PASS" and result["failed_checks"] == []
    assert {name: check["result"] for name, check in result["checks"].items()} == {
        "status": "PASS", "risk_tier": "PASS", "po_created": "PASS", "ers": "PASS",
    }


@pytest.mark.unit
def test_wrong_tier_and_missing_po_fail_and_are_named():
    result = score(CASE, {"status": "COMPLETED", "risk_tier": "TIER_1"}, {"po_number": None})

    assert result["result"] == "FAIL"
    assert result["failed_checks"] == ["risk_tier", "po_created"]
    assert result["checks"]["risk_tier"] == {"result": "FAIL", "expected": "TIER_0",
                                             "actual": "TIER_1"}


@pytest.mark.unit
def test_ers_is_not_checked_at_the_pause_and_fails_below_the_minimum():
    paused_case = {**CASE, "expected_status": "AWAITING_APPROVAL", "expected_risk_tier": "TIER_1",
                   "expected_po_created": False}
    paused = score(paused_case, {"status": "AWAITING_APPROVAL", "risk_tier": "TIER_1"}, None)
    assert paused["result"] == "PASS"                       # not checked is not a failure...
    assert paused["checks"]["ers"]["result"] == "NOT_CHECKED"   # ...and not a pass either
    assert "final packet" in paused["checks"]["ers"]["reason"]

    low = score(CASE, COMPLETED, {**PACKET, "ers": {"composite": 0.5}})
    assert low["failed_checks"] == ["ers"]


@pytest.mark.unit
def test_report_separates_known_from_unexplained_failures_and_fails_on_network_use():
    known_id = next(iter(load("known_mismatches.json")))
    failing = {"status": "FAILED", "risk_tier": None}
    results = [score({**CASE, "id": known_id}, failing, None), score(CASE, failing, None)]

    report = build_report(results, "offline", [])
    assert [f["id"] for f in report["known_failures"]] == [known_id]
    assert [f["id"] for f in report["unexplained_failures"]] == ["T-1"]
    assert report["measured"]["passed"] == 0 and len(report["not_checked"]) == 2
    assert has_failed(report)

    clean = build_report([score(CASE, COMPLETED, PACKET)], "offline", [])
    assert not has_failed(clean)
    assert has_failed({**clean, "network_attempts_blocked": ["name lookup of 'api.groq.com'"]})


@pytest.mark.unit
def test_benchmark_data_files_agree_with_each_other():
    cases = load("cases.json")
    ids = [case["id"] for case in cases]

    assert len(ids) == len(set(ids)) == 35
    assert set(load("offline_extractions.json")) - {"_about"} == set(ids)
    assert set(load("known_mismatches.json")) <= set(ids)
    for case in cases:   # a duplicate must come after the case it repeats, with the same text
        if "duplicate_of" in case:
            original = cases[ids.index(case["duplicate_of"])]
            assert ids.index(original["id"]) < ids.index(case["id"])
            assert original["input"] == case["input"]


# ---------------------------------------------------------------------------
# The runner, through the real app
# ---------------------------------------------------------------------------

async def test_duplicate_case_gets_the_original_workflow_and_only_one_po(
        fakes, policies, client, clean_db):
    fakes.set_llm(MICE, llm_plan())
    pair = [case for case in load("cases.json") if case["id"] in ("PB-01", "PB-21")]

    first, duplicate = await run_suite(client, pair)

    assert first["result"] == duplicate["result"] == "PASS"
    assert duplicate["checks"]["same_workflow_as_original"]["result"] == "PASS"
    assert len(rows(clean_db, "SELECT 1 FROM workflow_runs")) == 1
    assert len(rows(clean_db, "SELECT 1 FROM purchase_orders")) == 1


async def test_small_run_scores_each_outcome_and_never_approves(
        fakes, policies, client, clean_db):
    cases = {case["id"]: case for case in load("cases.json")}
    scripted = {
        "PB-01": MICE,                                             # Tier 0 → PO
        "PB-03": KEYBOARDS,                                        # Tier 1 → pauses
        "PB-13": extracted(item_description="Logitech webcams", quantity=3, unit_price=89.0,
                           cost_center=None),                      # no cost center → clarification
    }

    results = []
    for case_id, extraction in scripted.items():
        fakes.set_llm(extraction, llm_plan())
        results += await run_suite(client, [cases[case_id]])

    assert [r["result"] for r in results] == ["PASS", "PASS", "PASS"]
    assert [r["checks"]["status"]["actual"] for r in results] == [
        "COMPLETED", "AWAITING_APPROVAL", "AWAITING_CLARIFICATION",
    ]
    assert [r["checks"]["ers"]["result"] for r in results] == ["PASS", "NOT_CHECKED", "NOT_CHECKED"]
    # The paused request is still waiting: the runner did not approve it
    assert [a["status"] for a in rows(clean_db, "SELECT status FROM approval_requests")] == [
        "PENDING"
    ]
    assert len(rows(clean_db, "SELECT 1 FROM purchase_orders")) == 1


# ---------------------------------------------------------------------------
# Verification ablation
# ---------------------------------------------------------------------------

async def test_wrong_tool_total_is_paid_without_verification_and_blocked_with_it(clean_db):
    """Each call is its own workflow on a freshly reset database."""
    unverified = await ablations.run_fault("wrong_tool_total", "none")
    assert unverified["auto_approved"] and unverified["po_total_usd"] == 38.0

    verified = await ablations.run_fault("wrong_tool_total", "deterministic")
    assert not verified["auto_approved"] and verified["status"] == "REJECTED"
    assert rows(clean_db, "SELECT 1 FROM purchase_orders") == []
