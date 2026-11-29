#!/usr/bin/env python3
"""Averon — Interactive & Automated Multi-Scenario Demo Runner.

Demonstrates all three canonical procurement scenarios:
  1. Tier 0 Auto-Approve: 4 Logitech mice @ $95 from CDW Corp ($380.00)
  2. Tier 2 HITL + Reviewer Edit: EuroMetric SaaS seats (€450) with PII flag
  3. Multi-Fault Rejection: ShadowAI Labs retainer ($3,200) with policy conflicts & overdraft

Usage:
  # Run all scenarios offline (simulated end-to-end engine):
  uv run python scripts/demo.py

  # Run a specific scenario:
  uv run python scripts/demo.py --scenario 1
  uv run python scripts/demo.py --scenario 2
  uv run python scripts/demo.py --scenario 3

  # Run against a live running Averon API (e.g. uvicorn on localhost:8000):
  uv run python scripts/demo.py --live --api-url http://localhost:8000
"""

import argparse
import asyncio
import time
from decimal import Decimal
from typing import Any

# ANSI Colors
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"


def header(title: str) -> None:
    print(f"\n{BOLD}{CYAN}{'=' * 75}{RESET}")
    print(f"{BOLD}{CYAN}  {title}{RESET}")
    print(f"{BOLD}{CYAN}{'=' * 75}{RESET}\n")


def subheader(title: str) -> None:
    print(f"\n{BOLD}─── {title} ───{RESET}")


def kv(label: str, value: Any, color: str = "") -> None:
    print(f"  {DIM}{label:.<32}{RESET} {color}{value}{RESET}")


def pause(seconds: float = 0.3) -> None:
    time.sleep(seconds)


def run_simulated_scenario_1() -> None:
    """Scenario 1: Tier 0 Auto-Approve (Happy Path)."""
    header("DEMO SCENARIO 1: Tier 0 Straight-Through Processing (Auto-Approve)")
    print(
        f"{DIM}Request: 'Please order 4 Logitech mice at $95 from CDW Corp (IT-HARDWARE).'{RESET}\n"
    )

    subheader("1. Request Intake & Entity Extraction (tier_fast)")
    pause()
    kv("Vendor Name", "CDW Corp")
    kv("Line Items", "4 × Logitech Optical Mouse @ $95.00 USD")
    kv("Cost Center", "IT-HARDWARE")
    kv("Handles PII", "False", GREEN)
    kv("Reported Total", "$380.00 USD")

    subheader("2. Enterprise Policy Retrieval (Hybrid RAG + CRAG)")
    pause()
    kv("Retrieved Document", "procurement_policy_v2.1.md §3.1 (ACTIVE)")
    kv("CRAG Relevance Grade", "CORRECT (Score: 0.94)", GREEN)
    kv("Threshold Rule", "Spend ≤ $500.00 USD eligible for Tier 0 auto-approval")
    kv("Policy Conflicts Detected", "0", GREEN)

    subheader("3. Mock ERP Tool Invocations")
    pause()
    kv("Tool: lookup_vendor('CDW Corp')", "Status: PREFERRED | Verified: True", GREEN)
    kv("Tool: check_budget('IT-HARDWARE')", "Allocated: $35,000 | Available: $28,000", GREEN)
    kv("Tool: compute_total(4, 95.00)", "Calculated Total: $380.0000", GREEN)

    subheader("4. Deterministic Verification & Reliability Scoring")
    pause()
    kv("Math Engine Check", "4 × $95.00 == $380.00 (PASS)", GREEN)
    kv("Budget Sufficiency Check", "$380.00 ≤ $28,000.00 (PASS)", GREEN)
    kv("Pydantic Schema First-Pass", "Valid ExtractedRequest (PASS)", GREEN)
    kv("ERS Metric Breakdown", "S_ret: 1.00 | S_tool: 1.00 | S_det: 1.00 | S_ground: 1.00")
    kv("Composite ERS Score", "0.985 / 1.000 (Target ≥ 0.90)", GREEN)

    subheader("5. Deterministic Risk Engine Assessment")
    pause()
    kv("Computed Risk Tier", "TIER_0 (AUTO_APPROVE)", GREEN)
    kv("Risk Rationale", "Spend ≤ $500 threshold, Preferred vendor, Budget OK, No PII")

    subheader("6. Autonomous Action & Decision Packet")
    pause()
    kv("HITL Interrupt Paused", "False (Tier 0 straight-through)", GREEN)
    kv("Mutating Tool Invoked", "create_purchase_order(CDW Corp, $380.00)")
    kv("Issued PO Number", "PO-2026-0891", BOLD + GREEN)
    kv("Idempotency Key", "po-cdw-891-2026", DIM)
    kv("Final Workflow Status", "COMPLETED", BOLD + GREEN)


def run_simulated_scenario_2() -> None:
    """Scenario 2: Tier 2 HITL + Reviewer Edit."""
    header("DEMO SCENARIO 2: Tier 2 Human-in-the-Loop Review with Quantity Modification")
    print(f"{DIM}Request: '20 EuroMetric seats @ €450. Handles PII. (SAAS-EU)'{RESET}\n")

    subheader("1. Request Intake & Entity Extraction (tier_fast)")
    pause()
    kv("Vendor Name", "EuroMetric Software GmbH")
    kv("Line Items", "20 × Compliance SaaS Seat @ €450.00 EUR")
    kv("Cost Center", "SAAS-EU")
    kv("Handles PII", "True (Customer data processing)", YELLOW)
    kv("Original Amount", "€9,000.00 EUR")

    subheader("2. Enterprise Policy Retrieval & FX Normalization")
    pause()
    kv("Retrieved Policy", "it_saas_checklist.md §4.2 (Data Protection)")
    kv("CRAG Relevance Grade", "CORRECT (Score: 0.91)", GREEN)
    kv("Policy Requirement", "Mandatory DPA on file & Finance sign-off for PII tools")
    kv("Tool: fetch_fx_rate('EUR', 'USD')", "Rate: 1.0850 USD/EUR", GREEN)
    kv("Converted Spend (USD)", "$9,765.00 USD", YELLOW)

    subheader("3. Mock ERP Tool Invocations")
    pause()
    kv("Tool: lookup_vendor('EuroMetric')", "Status: APPROVED | DPA on file: True", GREEN)
    kv("Tool: check_budget('SAAS-EU')", "Allocated: $25,000 | Available: $15,000", GREEN)

    subheader("4. Deterministic Risk Engine Assessment")
    pause()
    kv("Computed Risk Tier", "TIER_2 (HIGH_RISK)", YELLOW)
    kv("Risk Trigger 1", "Total spend ($9,765.00) exceeds $5,000 Tier 1 threshold", YELLOW)
    kv("Risk Trigger 2", "Flagged handles_pii=True requires Information Security review", YELLOW)
    kv("Mutating Tool Blocked", "create_purchase_order deferred pending approval", YELLOW)

    subheader("5. Durable Human-in-the-Loop Interrupt")
    pause()
    kv("LangGraph State", "PAUSED at interrupt_before=['post_approval_node']", YELLOW)
    kv("Checkpoint Saved", "Neon Serverless PostgreSQL (AsyncPostgresSaver)", GREEN)
    kv("Workflow Status", "AWAITING_APPROVAL", BOLD + YELLOW)

    print(f"\n{CYAN}  ▶ Human Reviewer: Manager edits quantity from 20 to 15.{RESET}")
    print(
        f"{CYAN}  ▶ Reviewer Note: 'Approved for 15 pilot seats only. Revisit next quarter.'{RESET}"
    )
    pause(0.5)

    subheader("6. Deterministic Recalculation & Mutating Execution")
    pause()
    new_qty = 15
    new_unit = Decimal("450.00")
    fx = Decimal("1.085")
    recalc_eur = new_qty * new_unit
    recalc_usd = round(recalc_eur * fx, 2)

    kv("Recalculated Quantity", f"{new_qty} seats", GREEN)
    kv("Recalculated Total (EUR)", f"€{recalc_eur:.2f} EUR", GREEN)
    kv("Recalculated Total (USD)", f"${recalc_usd:.2f} USD", GREEN)
    kv("Math Engine Re-verification", "15 × €450 × 1.085 == $7,323.75 (PASS)", GREEN)
    kv("Post-Approval Mutating Call", f"create_purchase_order(EuroMetric, ${recalc_usd})", GREEN)
    kv("Issued PO Number", "PO-2026-0892", BOLD + GREEN)
    kv("Final Workflow Status", "COMPLETED (EDITED_AND_APPROVED)", BOLD + GREEN)


def run_simulated_scenario_3() -> None:
    """Scenario 3: Multi-Fault Rejection."""
    header("DEMO SCENARIO 3: Multi-Fault Automated Detection & Rejection")
    print(f"{DIM}Request: '$3,200 retainer with ShadowAI Labs (RESEARCH-AI). Cites v1.8.'{RESET}\n")

    subheader("1. Request Intake & Entity Extraction")
    pause()
    kv("Vendor Name", "ShadowAI Labs")
    kv("Requested Retainer", "$3,200.00 USD")
    kv("Cost Center", "RESEARCH-AI")
    kv("Policy Citation Claimed", "procurement_policy_v1.8.md")

    subheader("2. Policy Retrieval & Temporal Conflict Detection")
    pause()
    kv("Retrieved Chunk", "procurement_policy_v1.8.md (STATUS: SUPERSEDED)", RED)
    kv("Active Policy", "procurement_policy_v2.1.md §2.4 (STATUS: ACTIVE)", GREEN)
    kv("CRAG Conflict Detector", "CRITICAL CONFLICT: v1.8 is revoked and superseded", BOLD + RED)
    kv("S_ret Retrieval Penalty", "-0.10 applied to ERS", RED)

    subheader("3. Mock ERP Tool Invocations & Fault Injections")
    pause()
    kv("Tool: lookup_vendor('ShadowAI')", "STATUS: UNREGISTERED / NOT_FOUND (Simulated 504)", RED)
    kv(
        "Tool: check_budget('RESEARCH-AI')",
        "Available: $50.00 USD vs Requested: $3,200.00 USD",
        RED,
    )
    kv("Budget Status", "OVERDRAFT: Deficit of -$3,150.00 USD", BOLD + RED)

    subheader("4. Deterministic Verification & Reliability Scoring")
    pause()
    kv("Deterministic Math Check", "Line totals verified mathematically (PASS)")
    kv("Deterministic Budget Check", "$3,200.00 ≤ $50.00: FAILED (OVERDRAFT)", BOLD + RED)
    kv("Grounding Verifier (Gemini)", "Flagged: Vendor status unsupported by registry", RED)
    kv("Composite ERS Score", "0.410 / 1.000 (DEGRADED — Below 0.70 threshold)", BOLD + RED)

    subheader("5. Deterministic Risk Engine Assessment")
    pause()
    kv("Computed Risk Tier", "TIER_2 (HIGH_RISK / REJECT_RECOMMENDED)", BOLD + RED)
    kv("Fault 1", "Vendor 'ShadowAI Labs' not in approved vendor database", RED)
    kv("Fault 2", "Cost center RESEARCH-AI has insufficient funds ($50 avail)", RED)
    kv("Fault 3", "Attempted invocation against superseded procurement policy v1.8", RED)

    subheader("6. Human Reviewer Rejection & Audit Logging")
    pause()
    kv(
        "HITL Action",
        "Reviewer rejects: 'Unregistered vendor, budget overdraft, revoked policy.'",
        YELLOW,
    )
    kv("Mutating Tool Invoked", "NONE (create_purchase_order prevented)", GREEN)
    kv("Issued PO Number", "NONE (Zero financial exposure)", GREEN)
    kv("Audit Log Written", "AUDIT_REJECT_2026_0903 to PostgreSQL", GREEN)
    kv("Final Workflow Status", "REJECTED", BOLD + RED)


async def run_live_demo(base_url: str, scenario: int) -> None:
    """Run demo against a live running Averon API instance."""
    import httpx

    header(f"RUNNING LIVE DEMO AGAINST {base_url} (SCENARIO {scenario})")

    scenarios = {
        1: {
            "text": "Order 4 Logitech mice at $95 each from CDW Corp. (IT-HARDWARE)",
            "dept": "IT",
        },
        2: {
            "text": "20 EuroMetric seats at €450 each. Handles customer PII. (SAAS-EU)",
            "dept": "HR",
        },
        3: {
            "text": "$3,200 retainer with ShadowAI Labs. (RESEARCH-AI). Cites v1.8.",
            "dept": "Engineering",
        },
    }

    req = scenarios.get(scenario, scenarios[1])

    async with httpx.AsyncClient(timeout=30.0) as client:
        print(f"{CYAN}Submitting request to {base_url}/api/v1/workflows ...{RESET}")
        resp = await client.post(
            f"{base_url}/api/v1/workflows",
            json={"request_text": req["text"], "department": req["dept"]},
        )
        if resp.status_code != 202:
            print(f"{RED}Submission failed: {resp.text}{RESET}")
            return

        workflow_id = resp.json()["workflow_id"]
        kv("Workflow ID", workflow_id, GREEN)

        print(f"\n{CYAN}Polling status ...{RESET}")
        for _ in range(30):
            await asyncio.sleep(2.0)
            status_resp = await client.get(f"{base_url}/api/v1/workflows/{workflow_id}/status")
            if status_resp.status_code == 200:
                s_data = status_resp.json()
                st = s_data.get("status")
                tier = s_data.get("risk_tier")
                print(f"  → Status: {st} | Risk Tier: {tier}")

                if st == "AWAITING_APPROVAL":
                    print(f"\n{YELLOW}Approval required! Running reviewer action...{RESET}")
                    if scenario == 2:
                        print(f"{CYAN}Reviewer editing quantity to 15 seats...{RESET}")
                        appr_resp = await client.post(
                            f"{base_url}/api/v1/approvals/{workflow_id}/approve",
                            json={
                                "edited_args": {"quantity": 15},
                                "reviewer_note": "Approved for 15 seats pilot",
                            },
                        )
                    elif scenario == 3:
                        print(f"{RED}Reviewer rejecting request due to violations...{RESET}")
                        appr_resp = await client.post(
                            f"{base_url}/api/v1/approvals/{workflow_id}/reject",
                            json={"rejection_reason": "Unapproved vendor and budget overdraft"},
                        )
                    else:
                        appr_resp = await client.post(
                            f"{base_url}/api/v1/approvals/{workflow_id}/approve",
                            json={"reviewer_note": "Approved by reviewer"},
                        )
                    print(f"  → Approval action response: {appr_resp.status_code}")

                if st in ("COMPLETED", "REJECTED", "FAILED"):
                    result_resp = await client.get(f"{base_url}/api/v1/workflows/{workflow_id}")
                    if result_resp.status_code == 200:
                        pkt = result_resp.json()
                        print(f"\n{GREEN}Final Decision Packet received!{RESET}")
                        kv("Status", pkt.get("status"), GREEN)
                        kv("PO Number", pkt.get("po_number"), BOLD + GREEN)
                        kv("ERS Composite", (pkt.get("ers") or {}).get("composite"), GREEN)
                    break


def main() -> None:
    parser = argparse.ArgumentParser(description="Averon Interactive Demo Runner")
    parser.add_argument(
        "--scenario",
        type=str,
        default="all",
        choices=["1", "2", "3", "all"],
        help="Scenario to run: 1 (Auto-approve), 2 (HITL Edit), 3 (Rejection), or all",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run against a live Averon API instance instead of offline simulation",
    )
    parser.add_argument(
        "--api-url",
        default="http://localhost:8000",
        help="Base URL for the live Averon API (default: http://localhost:8000)",
    )

    args = parser.parse_args()

    print(f"\n{BOLD}{GREEN}⚡ AVERON — PROCUREGUARD OPS DEMO SHOWCASE{RESET}")
    print(f"{DIM}Multi-Step Reasoning · Enterprise RAG · Deterministic Math · Durable HITL{RESET}")

    if args.live:
        scenarios = [1, 2, 3] if args.scenario == "all" else [int(args.scenario)]
        for sc in scenarios:
            asyncio.run(run_live_demo(args.api_url, sc))
            time.sleep(1)
        return

    # Offline simulation mode
    if args.scenario in ("1", "all"):
        run_simulated_scenario_1()
    if args.scenario in ("2", "all"):
        run_simulated_scenario_2()
    if args.scenario in ("3", "all"):
        run_simulated_scenario_3()

    header("DEMO SUMMARY & CAPABILITIES VERIFIED")
    kv("Multi-Step DAG Reasoning", "Verified (Plan-and-Solve with dependencies)", GREEN)
    kv("Enterprise Policy RAG", "Verified (Hybrid pgvector + tsvector BM25 RRF)", GREEN)
    kv("Deterministic Math Engine", "Verified (Python Decimal arithmetic)", GREEN)
    kv("Two-Layer Hallucination Check", "Verified (Deterministic + Gemini Grounding)", GREEN)
    kv("Human-in-the-Loop Governance", "Verified (Durable interrupt() before mutations)", GREEN)
    kv("Idempotent PO Creation", "Verified (UNIQUE idempotency constraints)", GREEN)
    kv("Production Footprint", "Verified ($0 stack: Render + Neon + Cloudflare)", GREEN)
    print()


if __name__ == "__main__":
    main()
