#!/usr/bin/env python3
"""
ProcureBench runner — submits every case in evals/procurebench/cases.json through the
API and compares the outcome with the case's expectations.

    uv run python evals/run_eval.py                 # OFFLINE (default)
    uv run python evals/run_eval.py --api-url URL   # a running server — real LLM calls
    ... --api-url URL --cases PB-01,PB-08           # only these; merged into the last report

OFFLINE runs the real app in-process against the local test Postgres, with the LLM,
embeddings and FX call replaced (evals/offline.py) and the network guard installed.
It measures everything AFTER extraction: tools, arithmetic, risk rules, routing, PO
creation and idempotency. It does NOT measure LLM extraction, planning, grading or
grounding quality — those answers are scripted.

--api-url is a separate, explicit mode for a running server. It needs EVAL_API_KEY (a staff
requester on that server). Use a server on a local database: cases create real orders there.
Each result keeps what the models extracted and claimed, so a failure can be explained.

The runner never approves a paused workflow: a case that expects AWAITING_APPROVAL
is scored as it stands at the pause.
"""

import argparse
import asyncio
import json
import logging
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))   # so `evals.…` imports work when this file is run as a script

BENCH_DIR = ROOT / "evals" / "procurebench"
REPORTS_DIR = ROOT / "evals" / "reports"

NOT_MEASURED = [
    "LLM intent extraction (offline extractions are hand-written)",
    "LLM planning (the built-in default plan is used)",
    "CRAG relevance grading (every chunk is scripted as CORRECT)",
    "Grounding verifier judgment (every claim is scripted as SUPPORTED)",
    "Prompt-injection guard (scripted as BENIGN)",
    "Semantic retrieval quality (word-hash embeddings, not a real embedding model)",
    "Live FX rates (the seeded rate table is used)",
    "Latency, token use and provider rate limits",
    "ERS at the approval pause (the API returns ERS only in the final packet)",
]


def load(name: str):  # noqa: ANN201
    return json.loads((BENCH_DIR / name).read_text(encoding="utf-8"))


def _check(expected, actual) -> dict:  # noqa: ANN001
    return {"result": "PASS" if expected == actual else "FAIL",
            "expected": expected, "actual": actual}


def score(case: dict, status: dict, packet: dict | None, same_workflow: bool | None = None) -> dict:
    """
    Compare one stopped workflow with its case.
      status   body of GET /workflows/{id}/status
      packet   body of GET /workflows/{id}, or None while there is no final packet
      same_workflow   for a duplicate_of case: did the API return the original workflow?
    """
    checks = {
        "status": _check(case["expected_status"], status.get("status")),
        "risk_tier": _check(case["expected_risk_tier"], status.get("risk_tier")),
        "po_created": _check(case["expected_po_created"], bool(packet and packet.get("po_number"))),
    }
    if same_workflow is not None:
        checks["same_workflow_as_original"] = _check(True, same_workflow)

    ers = (packet or {}).get("ers")
    if ers:
        ok = ers["composite"] >= case["expected_ers_min"]
        checks["ers"] = {"result": "PASS" if ok else "FAIL",
                         "expected": f">= {case['expected_ers_min']}", "actual": ers["composite"]}
    elif status.get("status") == "AWAITING_APPROVAL":
        checks["ers"] = {"result": "NOT_CHECKED",
                         "reason": "Paused for approval: ERS exists only in the final packet"}
    else:
        checks["ers"] = {"result": "NOT_CHECKED", "reason": "No ERS is computed for this outcome"}

    failed = [name for name, check in checks.items() if check["result"] == "FAIL"]
    return {"id": case["id"], "description": case["description"],
            "result": "FAIL" if failed else "PASS", "failed_checks": failed, "checks": checks}


async def submit_and_wait(client, text: str, department: str | None, key: str):  # noqa: ANN001, ANN201
    """
    Submit a request and wait until the workflow stops (finished, paused or rejected).
    Returns (workflow_id, status body, final packet or None). Never approves anything.
    """
    resp = await client.post("/api/v1/workflows", headers={"Idempotency-Key": key},
                             json={"request_text": text, "department": department})
    resp.raise_for_status()
    workflow_id = resp.json()["workflow_id"]   # the ORIGINAL workflow when the key is reused

    for _ in range(120):
        status = (await client.get(f"/api/v1/workflows/{workflow_id}/status")).json()
        if status.get("status") != "RUNNING":
            break
        await asyncio.sleep(1)

    resp = await client.get(f"/api/v1/workflows/{workflow_id}")
    return workflow_id, status, resp.json() if resp.status_code == 200 else None


async def run_suite(client, cases: list[dict], run_tag: str = "offline",  # noqa: ANN001
                    details: bool = False) -> list[dict]:
    """Run the cases in order. A duplicate_of case reuses the original's Idempotency-Key."""
    results, workflow_ids = [], {}
    for case in cases:
        original = case.get("duplicate_of")
        key = f"procurebench-{run_tag}-{original or case['id']}"
        workflow_id, status, packet = await submit_and_wait(
            client, case["input"], case["department"], key
        )
        workflow_ids[case["id"]] = workflow_id
        same = workflow_id == workflow_ids[original] if original else None
        result = score(case, status, packet, same)
        if details:
            evidence = (await client.get(f"/api/v1/workflows/{workflow_id}/evidence")).json()
            result["observed"] = {"summary": status.get("summary"),
                                  "risk_reasons": status.get("risk_reasons"),
                                  "claims": evidence.get("claims"),
                                  "verification": evidence.get("verification")}
        results.append(result)
    return results


def build_report(results: list[dict], mode: str, blocked_network_calls: list[str]) -> dict:
    """Group the results: measured, wiring-only, known failures, not checked, not measured."""
    known = load("known_mismatches.json")
    failed = [r for r in results if r["result"] == "FAIL"]
    ers = [r["checks"]["ers"] for r in results]

    def failure(result: dict) -> dict:
        return {
            "id": result["id"],
            "description": result["description"],
            "failed_checks": {name: result["checks"][name] for name in result["failed_checks"]},
            "reason": known.get(result["id"], "UNEXPLAINED — not a documented mismatch"),
        }

    def tally(name: str) -> dict:
        found = [r["checks"][name]["result"] for r in results if name in r["checks"]]
        return {"pass": found.count("PASS"), "fail": found.count("FAIL")}

    real = mode == "remote"
    return {
        "suite": "ProcureBench-35",
        "mode": mode,
        "network_attempts_blocked": blocked_network_calls,
        "measured": {
            "what": "Outcome of each case with real models, embeddings and FX rate." if real else
                    "Outcome of the real app, graph, tools, risk rules and SQL for each case, "
                    "given a scripted extraction. Not a measure of any LLM.",
            "cases": len(results),
            "passed": len(results) - len(failed),
            "failed": len(failed),
            "status": tally("status"),
            "risk_tier": tally("risk_tier"),
            "po_created": tally("po_created"),
            "same_workflow_as_original": tally("same_workflow_as_original"),
        },
        "ers" if real else "wiring_only": {
            "what": "Execution score of the cases that ended with a final packet." if real else
                    "ERS is computed by real code, but its retrieval and grounding inputs are "
                    "scripted (every chunk CORRECT, every claim SUPPORTED). These numbers show "
                    "the score is wired up — they are not a reliability measurement.",
            "ers_checked": sum(1 for e in ers if e["result"] != "NOT_CHECKED"),
            "ers_at_or_above_minimum": sum(1 for e in ers if e["result"] == "PASS"),
            "ers_below_minimum": sum(1 for e in ers if e["result"] == "FAIL"),
        },
        "known_failures": [failure(r) for r in failed if r["id"] in known],
        "unexplained_failures": [failure(r) for r in failed if r["id"] not in known],
        "known_mismatches_that_passed": sorted(
            r["id"] for r in results if r["id"] in known and r["result"] == "PASS"
        ),
        "not_checked": [
            {"id": r["id"], "metric": "ers", "reason": r["checks"]["ers"]["reason"]}
            for r in results if r["checks"]["ers"]["result"] == "NOT_CHECKED"
        ],
        "not_measured": [] if real else NOT_MEASURED,
        "cases": results,
    }


def has_failed(report: dict) -> bool:
    """A run fails on any blocked network attempt or any failure that is not documented."""
    return bool(report["network_attempts_blocked"] or report["unexplained_failures"])


async def run_offline() -> dict:
    from evals.network_guard import blocked_network_calls
    from evals.offline import ScriptedLLM, offline_app

    cases, extractions = load("cases.json"), load("offline_extractions.json")
    llm = ScriptedLLM({case["input"]: extractions[case["id"]] for case in cases})
    api_key = os.environ.get("EVAL_API_KEY") or secrets.token_urlsafe(32)   # never printed

    async with offline_app(llm, api_key) as client:
        results = await run_suite(client, cases)
    return build_report(results, "offline", blocked_network_calls)


async def run_remote(api_url: str, only: list[str]) -> dict:
    import httpx

    cases = [c for c in load("cases.json") if not only or c["id"] in only]

    headers = {"Authorization": f"Bearer {os.environ['EVAL_API_KEY']}"}
    async with httpx.AsyncClient(base_url=api_url, headers=headers, timeout=60) as client:
        results = await run_suite(client, cases, secrets.token_hex(4), details=True)

    previous = REPORTS_DIR / "procurebench_remote.json"
    if only and previous.exists():          # free AI limits can spread a full run over days
        done = {r["id"] for r in results}
        old = json.loads(previous.read_text(encoding="utf-8"))["cases"]
        results = sorted(results + [r for r in old if r["id"] not in done], key=lambda r: r["id"])
    return build_report(results, "remote", [])


def main() -> None:
    parser = argparse.ArgumentParser(description="ProcureBench runner (offline by default)")
    parser.add_argument("--api-url", help="Run against this server instead (real LLM calls; "
                                          "needs EVAL_API_KEY)")
    parser.add_argument("--cases", default="", help="With --api-url: only these, e.g. PB-01,PB-08")
    args = parser.parse_args()

    if args.api_url:
        only = [c for c in args.cases.split(",") if c]
        run, name = run_remote(args.api_url, only), "procurebench_remote.json"
    else:
        from evals.offline import prepare_offline

        prepare_offline()                   # local DB, placeholder keys, network guard
        run, name = run_offline(), "procurebench_offline.json"

    logging.disable(logging.WARNING)        # the app logs every step; keep the console readable
    # psycopg's async driver needs the selector loop on Windows
    report = asyncio.run(run, loop_factory=asyncio.SelectorEventLoop)

    REPORTS_DIR.mkdir(exist_ok=True)
    (REPORTS_DIR / name).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    measured = report["measured"]
    print(f"{measured['passed']}/{measured['cases']} cases passed ({report['mode']})")
    for item in report["known_failures"] + report["unexplained_failures"]:
        print(f"  FAIL {item['id']}: {', '.join(item['failed_checks'])} - {item['reason']}")
    print(f"Report: evals/reports/{name}")

    if report["network_attempts_blocked"]:
        print(f"FAILED: network attempts were blocked: {report['network_attempts_blocked']}")
    if has_failed(report):
        sys.exit(1)


if __name__ == "__main__":
    main()
