#!/usr/bin/env python3
"""ProcureBench evaluation runner.

Runs the curated benchmark cases against the live Averon API, records
pass/fail, latency, ERS scores, and writes a JSON report to evals/reports/.

Usage:
    uv run python evals/run_eval.py --api-url http://localhost:8000 --suite procurebench

Requirements:
    - Averon API running locally (uvicorn averon.api.main:app --reload)
    - evals/procurebench/cases.json present
"""

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

import httpx

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
EVALS_DIR = Path(__file__).parent
CASES_DIR = EVALS_DIR / "procurebench"
REPORTS_DIR = EVALS_DIR / "reports"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("run_eval")

# How long to poll a workflow before giving up (seconds)
POLL_TIMEOUT = 120
POLL_INTERVAL = 2.5

# Terminal states from the API
TERMINAL_STATES = {"COMPLETED", "FAILED", "REJECTED"}
APPROVAL_STATE = "AWAITING_APPROVAL"


async def _load_cases(suite: str) -> list[dict]:
    path = CASES_DIR / "cases.json"
    with path.open() as f:
        all_cases: list[dict] = json.load(f)
    # Filter by suite tag if the case has one, otherwise include all
    return [c for c in all_cases if c.get("suite", suite) == suite]


async def _submit_workflow(client: httpx.AsyncClient, base_url: str, case: dict) -> str:
    """POST /api/v1/workflows — returns workflow_id."""
    payload = {
        "request_text": case["request_text"],
        "requester_id": case.get("requester_id", "eval-runner"),
        "idempotency_key": f"eval-{case['id']}-{int(time.time())}",
    }
    resp = await client.post(f"{base_url}/api/v1/workflows", json=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()["workflow_id"]


async def _poll_until_terminal(
    client: httpx.AsyncClient,
    base_url: str,
    workflow_id: str,
    auto_approve: bool = True,
) -> dict:
    """Poll /status until terminal; auto-approve AWAITING_APPROVAL if requested."""
    deadline = time.monotonic() + POLL_TIMEOUT
    while time.monotonic() < deadline:
        resp = await client.get(f"{base_url}/api/v1/workflows/{workflow_id}/status", timeout=10)
        resp.raise_for_status()
        status_data = resp.json()
        status = status_data.get("status", "")

        if status in TERMINAL_STATES:
            return status_data

        if status == APPROVAL_STATE and auto_approve:
            # Auto-approve for eval purposes
            approve_resp = await client.post(
                f"{base_url}/api/v1/approvals/{workflow_id}/approve",
                json={"approver_id": "eval-auto-approver", "notes": "Auto-approved by eval runner"},
                timeout=15,
            )
            if approve_resp.status_code not in (200, 204):
                logger.warning("Auto-approve returned %s", approve_resp.status_code)

        await asyncio.sleep(POLL_INTERVAL)

    # Timed out — treat as failure
    return {"status": "TIMEOUT", "risk_tier": None, "ers": {}}


async def _get_result(client: httpx.AsyncClient, base_url: str, workflow_id: str) -> dict:
    """GET /api/v1/workflows/{id}/result for final ERS and decision data."""
    try:
        resp = await client.get(f"{base_url}/api/v1/workflows/{workflow_id}/result", timeout=10)
        if resp.status_code == 200:
            return resp.json()
    except httpx.HTTPError:
        pass
    return {}


def _evaluate_case(case: dict, status_data: dict, result_data: dict) -> dict:
    """Compare actual outputs against expected values in the test case."""
    expected = case.get("expected", {})
    actual_status = status_data.get("status", "UNKNOWN")
    actual_tier = status_data.get("risk_tier")
    ers_data = result_data.get("ers", {})
    actual_composite = ers_data.get("composite", 0.0)
    actual_po = result_data.get("po_created", False)

    checks: dict[str, bool] = {}

    # Check status (COMPLETED / FAILED / REJECTED / AWAITING_APPROVAL etc.)
    if "status" in expected:
        checks["status"] = actual_status == expected["status"]

    # Check risk tier (Tier 0 / Tier 1 / Tier 2)
    if "risk_tier" in expected:
        checks["risk_tier"] = str(actual_tier) == str(expected["risk_tier"])

    # Check ERS composite >= minimum threshold
    if "ers_min" in expected:
        checks["ers_min"] = float(actual_composite) >= float(expected["ers_min"])

    # Check PO was (or was not) created
    if "po_created" in expected:
        checks["po_created"] = bool(actual_po) == bool(expected["po_created"])

    # Check clarification was requested (no plan generated)
    if "needs_clarification" in expected:
        checks["needs_clarification"] = result_data.get("needs_clarification", False) == expected[
            "needs_clarification"
        ]

    passed = all(checks.values())
    return {
        "id": case["id"],
        "description": case.get("description", ""),
        "passed": passed,
        "checks": checks,
        "actual": {
            "status": actual_status,
            "risk_tier": actual_tier,
            "ers_composite": actual_composite,
            "po_created": actual_po,
        },
        "expected": expected,
    }


async def run_suite(
    base_url: str,
    suite: str,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Run all cases in a suite and return the full report."""
    cases = await _load_cases(suite)
    logger.info("Loaded %d cases for suite '%s'", len(cases), suite)

    report_cases: list[dict] = []
    passed_count = 0
    start_time = time.time()

    async with httpx.AsyncClient() as client:
        for case in cases:
            case_start = time.monotonic()
            case_id = case["id"]
            logger.info("Running case %s — %s", case_id, case.get("description", "")[:60])

            try:
                workflow_id = await _submit_workflow(client, base_url, case)
                status_data = await _poll_until_terminal(client, base_url, workflow_id)
                result_data = await _get_result(client, base_url, workflow_id)
                eval_result = _evaluate_case(case, status_data, result_data)
            except Exception as exc:  # noqa: BLE001
                logger.error("Case %s errored: %s", case_id, exc)
                eval_result = {
                    "id": case_id,
                    "description": case.get("description", ""),
                    "passed": False,
                    "checks": {},
                    "actual": {"error": str(exc)},
                    "expected": case.get("expected", {}),
                }

            eval_result["latency_s"] = round(time.monotonic() - case_start, 2)
            report_cases.append(eval_result)

            if eval_result["passed"]:
                passed_count += 1
                logger.info("  ✅ PASS (%ss)", eval_result["latency_s"])
            else:
                logger.info(
                    "  ❌ FAIL (%ss) — checks: %s",
                    eval_result["latency_s"],
                    eval_result["checks"],
                )

    total = len(cases)
    duration = round(time.time() - start_time, 1)
    pass_rate = round(passed_count / total, 4) if total else 0.0

    report: dict[str, Any] = {
        "suite": suite,
        "api_url": base_url,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total": total,
        "passed": passed_count,
        "failed": total - passed_count,
        "pass_rate": pass_rate,
        "duration_s": duration,
        "cases": report_cases,
    }

    # Write report
    if output_path is None:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        output_path = REPORTS_DIR / f"{suite}_{ts}.json"

    output_path.write_text(json.dumps(report, indent=2))
    logger.info(
        "Report written to %s — %d/%d passed (%.1f%%)",
        output_path,
        passed_count,
        total,
        pass_rate * 100,
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Averon ProcureBench evaluation runner")
    parser.add_argument(
        "--api-url",
        default="http://localhost:8000",
        help="Base URL of the running Averon API (default: http://localhost:8000)",
    )
    parser.add_argument(
        "--suite",
        default="procurebench",
        help="Name of the eval suite to run (default: procurebench)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Path for the JSON report (default: evals/reports/<suite>_<timestamp>.json)",
    )
    args = parser.parse_args()

    output_path = Path(args.output) if args.output else None

    # Windows: psycopg3 and httpx both work fine with SelectorEventLoop
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    report = asyncio.run(run_suite(args.api_url, args.suite, output_path))
    sys.exit(0 if report["failed"] == 0 else 1)


if __name__ == "__main__":
    main()
