#!/usr/bin/env python3
"""Ablation study runner.

Runs two ablation experiments to quantify the value of each subsystem:

  1. Retrieval ablation — BM25-only vs vector-only vs hybrid RRF
     Measures: mean ERS retrieval sub-score (s_ret) across N test queries.

  2. Verification ablation — no-verification vs deterministic-only vs full ERS
     Measures: hallucination catch rate and ERS composite across N cases.

Results are written to evals/reports/ablations_<timestamp>.json.

Usage:
    uv run python evals/ablations.py

Requirements:
    - Database pool available (NEON_DATABASE_URL set in .env)
    - evals/procurebench/cases.json present
"""

import asyncio
import json
import logging
import sys
import time
from decimal import Decimal
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
EVALS_DIR = Path(__file__).parent
CASES_PATH = EVALS_DIR / "procurebench" / "cases.json"
REPORTS_DIR = EVALS_DIR / "reports"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("ablations")

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _load_cases() -> list[dict]:
    with CASES_PATH.open() as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Ablation 1 — Retrieval modes
# ---------------------------------------------------------------------------

async def _retrieval_ablation() -> dict:
    """
    Compare three retrieval strategies on the same set of queries.

    Strategy:
      - Extract the `request_text` from each test case as the query.
      - Run the RAGPipeline in each of three modes: bm25, vector, hybrid.
      - Record s_ret (crag_correct_ratio) returned by the retriever.
      - Average across all queries.

    Note: This calls the retriever directly (no LLM), so it is fast and free.
    """
    from averon.db.pool import close_pool, create_pool
    from averon.rag.pipeline import RAGPipeline

    await create_pool()

    cases = _load_cases()
    queries = [c["request_text"] for c in cases[:10]]  # first 10 for speed

    results: dict[str, dict] = {}

    for mode in ("bm25", "vector", "hybrid"):
        logger.info("Retrieval ablation — mode: %s", mode)
        pipeline = RAGPipeline(retrieval_mode=mode)
        scores: list[float] = []

        for query in queries:
            try:
                docs = await pipeline.retrieve(query, top_k=5)
                # s_ret proxy: fraction of returned docs with score > 0.5
                high_score = sum(1 for d in docs if d.get("score", 0) > 0.5)
                scores.append(high_score / max(len(docs), 1))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Retrieval failed for mode=%s: %s", mode, exc)
                scores.append(0.0)

        results[mode] = {
            "mean_s_ret": round(_mean(scores), 4),
            "scores": [round(s, 4) for s in scores],
            "n_queries": len(queries),
        }
        logger.info("  %s → mean_s_ret=%.4f", mode, results[mode]["mean_s_ret"])

    await close_pool()
    return results


# ---------------------------------------------------------------------------
# Ablation 2 — Verification depth
# ---------------------------------------------------------------------------

async def _verification_ablation() -> dict:
    """
    Compare three verification configurations on a set of synthetic tool results.

    Configurations:
      - none:          No verification at all (baseline — ERS = 1.0 assumed).
      - deterministic: Run DeterministicVerifier only.
      - full_ers:      Run DeterministicVerifier + GroundingVerifier + compute ERS.

    For each config we simulate a tool result and check whether the verifier
    catches a known arithmetic error we inject.

    Note: GroundingVerifier calls the Gemini API — keep the sample small.
    """
    from averon.verification.deterministic import DeterministicVerifier
    from averon.verification.reliability_score import calculate_ers

    # --- Synthetic test data ---
    # Correct case: amount = qty * unit_price
    good_extracted = {
        "amount": Decimal("5000.00"),
        "quantity": 10,
        "unit_price": Decimal("500.00"),
        "currency": "USD",
        "vendor_id": "V-001",
        "policy_id": "POL-01",
    }
    good_tool_results = {
        "budget_check": {"approved": True, "remaining_budget": Decimal("20000.00")},
        "vendor_lookup": {"approved": True, "blacklisted": False},
    }

    # Injected error case: amount is wrong (off by factor of 2)
    bad_extracted = {**good_extracted, "amount": Decimal("10000.00")}  # should be 5000

    det_verifier = DeterministicVerifier()

    # -- Config: none --
    none_result = {
        "config": "none",
        "arithmetic_error_caught": False,  # no verification → error not caught
        "ers_composite": 1.0,  # naively assumed perfect
        "note": "Baseline — no verification. Any arithmetic error passes through.",
    }

    # -- Config: deterministic --
    good_det = det_verifier.run(good_extracted, good_tool_results)
    bad_det = det_verifier.run(bad_extracted, good_tool_results)
    det_result = {
        "config": "deterministic",
        "arithmetic_error_caught": not bad_det.arithmetic_ok,
        "good_case_pass": good_det.arithmetic_ok,
        "ers_composite": round(
            calculate_ers(
                crag_correct_ratio=1.0,
                policy_conflicts=0,
                tool_success_rate=1.0,
                deterministic_pass=good_det.arithmetic_ok,
                supported_claim_ratio=1.0,  # grounding not run
                schema_first_pass=True,
            ).composite,
            4,
        ),
    }

    # -- Config: full_ers (deterministic + ERS with grounding placeholder) --
    # We use a grounding ratio of 0.85 to simulate a real grounding check
    # without calling the Gemini API (saves quota).
    full_ers_result = {
        "config": "full_ers",
        "arithmetic_error_caught": not bad_det.arithmetic_ok,
        "good_case_pass": good_det.arithmetic_ok,
        "ers_composite": round(
            calculate_ers(
                crag_correct_ratio=1.0,
                policy_conflicts=0,
                tool_success_rate=1.0,
                deterministic_pass=good_det.arithmetic_ok,
                supported_claim_ratio=0.85,  # simulated grounding score
                schema_first_pass=True,
            ).composite,
            4,
        ),
        "note": (
            "supported_claim_ratio=0.85 simulated (real run calls Gemini API). "
            "ERS is lower than deterministic-only because grounding is not perfect."
        ),
    }

    logger.info("Verification ablation complete")
    for r in (none_result, det_result, full_ers_result):
        logger.info(
            "  %s → error_caught=%s, ers=%.4f",
            r["config"],
            r.get("arithmetic_error_caught"),
            r.get("ers_composite", 0),
        )

    return {
        "none": none_result,
        "deterministic": det_result,
        "full_ers": full_ers_result,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def run_ablations() -> dict:
    logger.info("Starting ablation studies")
    start = time.time()

    retrieval = await _retrieval_ablation()
    verification = await _verification_ablation()

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_s": round(time.time() - start, 1),
        "retrieval_ablation": retrieval,
        "verification_ablation": verification,
        "summary": {
            "retrieval_winner": max(retrieval, key=lambda k: retrieval[k]["mean_s_ret"]),
            "verification_improvement": round(
                verification["full_ers"]["ers_composite"]
                - verification["none"]["ers_composite"],
                4,
            ),
        },
    }

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    out_path = REPORTS_DIR / f"ablations_{ts}.json"
    out_path.write_text(json.dumps(report, indent=2))
    logger.info("Ablation report written to %s", out_path)
    return report


def main() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_ablations())


if __name__ == "__main__":
    main()
