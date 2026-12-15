#!/usr/bin/env python3
"""
Offline ablation studies. Writes evals/reports/ablations_offline.json.

    uv run python evals/ablations.py

1. Retrieval — the labelled queries in procurebench/retrieval_queries.json are searched
   three ways (text-only, vector-only, hybrid) against the real policy documents in
   Postgres. Reported: hit@5 and mean reciprocal rank of the expected document.

2. Verification — a Tier 0 request ($380 of mice) is submitted with one planted fault,
   under three configurations:
       none           both verification layers switched off
       deterministic  only the deterministic layer (Decimal recomputation, budget, schema)
       full           deterministic + rationale contradiction check + grounding verifier
   Every (fault, configuration) pair is its own workflow on a freshly reset database,
   run through the real graph. A layer is switched off by replacing it with a
   pass-through in THIS process only — the application has no such switch.
   Reported: was the faulty request auto-approved (a PO created with no human)?

Everything is offline (evals/offline.py): no LLM, no embedding model, no FX call.
The report separates what is measured from what only proves the wiring.
"""

import asyncio
import contextlib
import json
import logging
import secrets
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))   # so `evals.…` imports work when this file is run as a script

from evals.offline import ALL_SUPPORTED, HONEST_RATIONALE, ScriptedLLM, offline_app  # noqa: E402
from evals.run_eval import REPORTS_DIR, load, submit_and_wait  # noqa: E402

RETRIEVAL_MODES = ("text", "vector", "hybrid")
CONFIGS = ("none", "deterministic", "full")

# The request every fault is planted in: clean, it is auto-approved (Tier 0, $380).
REQUEST = "Please order 4 Logitech mice at $95 each from CDW Corp. Cost center: IT-HARDWARE."
EXTRACTION = {
    "intent": "PURCHASE_REQUEST", "complexity": "LOW", "vendor_name": "CDW Corp",
    "item_description": "Logitech mice", "quantity": 4, "unit_price": 95, "currency": "USD",
    "cost_center": "IT-HARDWARE",
}

# evidence: "measured"    = caught (or not) by real code acting on the planted fault
#           "wiring_only" = the verifier's answer is scripted; shows the fail-closed path works
FAULTS = {
    "clean_control": {
        "what": "No fault. Must be auto-approved in every configuration.",
        "evidence": "measured",
    },
    "wrong_tool_total": {
        "what": "The compute_total tool returns $38.00 for 4 x $95.",
        "evidence": "measured",
        "tool_total": 38.0,
    },
    "wrong_stated_total": {
        "what": "The requester wrote a total of $300 for 4 x $95.",
        "evidence": "measured",
        "stated_total": 300,
    },
    "rationale_contradicts_tools": {
        "what": "The rationale states a total of $999; the system computed $380.",
        "evidence": "measured",
        "rationale": {**HONEST_RATIONALE, "total_usd": 999.0},
    },
    "unsupported_claim": {
        "what": "The rationale adds an invented claim; the scripted verifier marks it UNSUPPORTED.",
        "evidence": "wiring_only",
        "rationale": {"claims": [*HONEST_RATIONALE["claims"],
                                 "The CFO pre-approved this purchase"]},
        "verdicts": "1: SUPPORTED\n2: SUPPORTED\n3: SUPPORTED\n4: UNSUPPORTED",
    },
    "verifier_outage": {
        "what": "The grounding verifier cannot be reached (simulated error).",
        "evidence": "wiring_only",
        "verdicts": RuntimeError("simulated verifier outage"),
    },
}

NOT_MEASURED = [
    "Vector and hybrid retrieval quality with a real embedding model",
    "CRAG grading (not part of the retrieval ablation; no grader is called)",
    "How often a real reasoning model writes unsupported or contradictory claims",
    "How well the real cross-family verifier detects an unsupported claim",
    "How often the real verifier is unavailable",
    "Any effect of verification on latency or token use",
]


# ---------------------------------------------------------------------------
# 1. Retrieval
# ---------------------------------------------------------------------------

async def retrieval_ablation() -> dict:
    """hit@5 and mean reciprocal rank of the expected document, for each search mode."""
    from averon.retrieval.embedder import FakeEmbeddingProvider
    from averon.retrieval.store import HybridSearchStore

    queries = load("retrieval_queries.json")["queries"]
    embedder, store = FakeEmbeddingProvider(), HybridSearchStore()
    results = {}

    async with offline_app(ScriptedLLM({}), secrets.token_urlsafe(32)):   # reset + ingest
        for mode in RETRIEVAL_MODES:
            ranks = []
            for item in queries:
                [embedding] = await embedder.embed([item["query"]], task_type="RETRIEVAL_QUERY")
                chunks = await store.hybrid_search(item["query"], embedding, top_k=5, legs=mode)
                found = [chunk.doc_key for chunk in chunks]
                expected = item["expected_doc_key"]
                ranks.append(found.index(expected) + 1 if expected in found else None)

            results[mode] = {
                "queries": len(queries),
                "hit_at_5": round(sum(1 for r in ranks if r) / len(queries), 3),
                "mean_reciprocal_rank": round(sum(1 / r for r in ranks if r) / len(queries), 3),
                "rank_of_expected_document": {
                    item["query"]: rank for item, rank in zip(queries, ranks, strict=True)
                },
            }
    return results


# ---------------------------------------------------------------------------
# 2. Verification
# ---------------------------------------------------------------------------

async def run_fault(fault: str, config: str) -> dict:
    """Submit REQUEST with one planted fault under one configuration, on a fresh database."""
    from averon.orchestration import nodes
    from averon.verification.deterministic import DeterministicResult
    from averon.verification.synthesis import Synthesis

    spec = FAULTS[fault]
    extraction = {**EXTRACTION, "stated_total": spec.get("stated_total")}
    llm = ScriptedLLM({REQUEST: extraction}, spec.get("rationale"),
                      spec.get("verdicts", ALL_SUPPORTED))

    async def skip_synthesis(extracted, evidence):   # noqa: ANN001 — layer 2 off: no rationale
        return Synthesis(claims=["(grounding layer switched off)"]), 0

    async def skip_grounding(summary, evidence):     # noqa: ANN001 — layer 2 off: nothing checked
        return 1.0, []

    def skip_deterministic(**kwargs):                # noqa: ANN003 — layer 1 off: nothing checked
        return DeterministicResult()

    real_call = nodes._registry.call

    async def wrong_total(tool_name, args, workflow_id=""):   # noqa: ANN001 — the planted tool bug
        result = await real_call(tool_name, args, workflow_id)
        if tool_name == "compute_total":
            result["data"]["grand_total_usd"] = spec["tool_total"]
        return result

    async with offline_app(llm, secrets.token_urlsafe(32)) as client:
        with contextlib.ExitStack() as off:
            if "tool_total" in spec:
                off.enter_context(patch.object(nodes._registry, "call", wrong_total))
            if config != "full":
                off.enter_context(patch.object(nodes._synthesizer, "synthesize", skip_synthesis))
                off.enter_context(patch.object(nodes._grounding_verifier, "verify", skip_grounding))
            if config == "none":
                off.enter_context(patch.object(nodes._det_verifier, "run", skip_deterministic))

            _, status, packet = await submit_and_wait(client, REQUEST, None, "ablation")

    return {
        "status": status.get("status"),
        "risk_tier": status.get("risk_tier"),
        "auto_approved": bool(packet and packet.get("po_number")),   # a PO with no human involved
        "po_total_usd": packet.get("total_usd") if packet and packet.get("po_number") else None,
    }


async def verification_ablation() -> dict:
    results = {}
    for fault, spec in FAULTS.items():
        outcomes = {config: await run_fault(fault, config) for config in CONFIGS}
        results[fault] = {
            "what": spec["what"],
            "evidence": spec["evidence"],
            "outcomes": outcomes,
            # the weakest configuration that stops the auto-approval
            "caught_from": next((c for c in CONFIGS if not outcomes[c]["auto_approved"]), None),
        }
    return results


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def build_report(retrieval: dict, verification: dict, blocked_network_calls: list[str]) -> dict:
    faults = {name: r for name, r in verification.items() if name != "clean_control"}

    def pick(evidence: str) -> dict:
        return {name: r for name, r in faults.items() if r["evidence"] == evidence}

    def auto_approved(evidence: str) -> dict:
        """Per configuration: which faults of this kind got a PO with no human involved."""
        return {
            config: sorted(
                name for name, r in pick(evidence).items() if r["outcomes"][config]["auto_approved"]
            )
            for config in CONFIGS
        }

    return {
        "mode": "offline",
        "network_attempts_blocked": blocked_network_calls,
        "measured": {
            "retrieval_text_leg": {
                "what": "Real Postgres full-text search over the real policy documents, "
                        "on a small hand-labelled query set.",
                **retrieval["text"],
            },
            "verification": {
                "what": "Faults caught by real code (Decimal recomputation, and the comparison "
                        "of the rationale's stated facts with the tool results).",
                "clean_control": verification["clean_control"],
                "faults": pick("measured"),
                "faults_auto_approved": auto_approved("measured"),
            },
        },
        "wiring_only": {
            "retrieval_vector_and_hybrid": {
                "what": "The vector leg uses word-hash embeddings (shared words, no meaning). "
                        "These numbers show the three modes run and differ — they say nothing "
                        "about which mode is better with a real embedding model.",
                "vector": retrieval["vector"],
                "hybrid": retrieval["hybrid"],
            },
            "verification": {
                "what": "The verifier's answer is scripted or its failure simulated. These show "
                        "that an unsupported claim or an unreachable verifier blocks "
                        "auto-approval (fail closed) — not that a real verifier would notice.",
                "faults": pick("wiring_only"),
                "faults_auto_approved": auto_approved("wiring_only"),
            },
        },
        "known_failures": [
            f"{name}: auto-approved even with full verification"
            for name, r in faults.items() if r["outcomes"]["full"]["auto_approved"]
        ] + ([] if verification["clean_control"]["outcomes"]["full"]["auto_approved"]
             else ["clean_control: a clean request was not auto-approved with full verification"]),
        "not_measured": NOT_MEASURED,
    }


async def run_ablations() -> dict:
    from evals.network_guard import blocked_network_calls

    retrieval = await retrieval_ablation()
    verification = await verification_ablation()
    return build_report(retrieval, verification, blocked_network_calls)


def main() -> None:
    from evals.offline import prepare_offline

    prepare_offline()                       # local DB, placeholder keys, network guard
    logging.disable(logging.CRITICAL)       # planted faults make the app log errors on purpose
    report = asyncio.run(run_ablations(), loop_factory=asyncio.SelectorEventLoop)

    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / "ablations_offline.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("Retrieval (hit@5 / MRR) - only the text leg is a real measurement:")
    print(f"  text    {report['measured']['retrieval_text_leg']['hit_at_5']} / "
          f"{report['measured']['retrieval_text_leg']['mean_reciprocal_rank']}")
    for mode in ("vector", "hybrid"):
        leg = report["wiring_only"]["retrieval_vector_and_hybrid"][mode]
        print(f"  {mode:<7} {leg['hit_at_5']} / {leg['mean_reciprocal_rank']}"
              "  (word-hash embeddings)")
    for title, section in (
        ("MEASURED - real-workflow faults caught by real code", "measured"),
        ("WIRING ONLY - scripted verdict / simulated outage", "wiring_only"),
    ):
        checks = report[section]["verification"]
        print(f"{title}; auto-approved by verification configuration:")
        for config, names in checks["faults_auto_approved"].items():
            print(f"  {config:<13} {len(names)} of {len(checks['faults'])}: "
                  f"{', '.join(names) or '-'}")
    print("Report: evals/reports/ablations_offline.json")

    if report["network_attempts_blocked"] or report["known_failures"]:
        print(f"FAILED: {report['network_attempts_blocked'] or report['known_failures']}")
        sys.exit(1)


if __name__ == "__main__":
    main()
