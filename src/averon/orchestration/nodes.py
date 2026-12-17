"""
LangGraph node functions — Phase 6.

Each node does one job, updates WorkflowState, and returns only the keys it changed.
Business logic lives in domain modules (planner, retrieval, tools, risk_engine, verification).

Flow:
  intake_node → finalize_node                    (mandatory fields missing → ask the requester)
  intake_node → planner_node → retrieval_node → executor_node → verification_node → risk_node
  risk_node → post_approval_node                 (Tier 0: auto-approved)
            → approval_gate_node → interrupt()   (Tier 1/2: waits for a human)
  risk_node → finalize_node                      (blacklisted vendor: blocked, no human asked)
  On resume: approved → post_approval_node → finalize_node
             rejected → finalize_node
             edited   → apply_edit_node → executor_node → verification_node → risk_node
                        (every check runs again; a higher tier pauses for approval again)

RULE: post_approval_node is the ONLY node that runs mutating tools.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from decimal import Decimal

from langgraph.types import interrupt

from averon.approval.risk_engine import RiskEngine
from averon.config import get_settings
from averon.llm.gateway import GatewayError, LLMGateway
from averon.orchestration.state import WorkflowState
from averon.planner.dag_planner import DAGPlanner, PlannerError
from averon.planner.extractor import IntentExtractor, screen_for_injection
from averon.retrieval.crag import CRAGGrader, cited_policy_terms, find_policy_conflict
from averon.retrieval.embedder import EmbeddingProvider, GeminiEmbeddingProvider
from averon.retrieval.store import HybridSearchStore
from averon.schemas.approval import RiskTier
from averon.schemas.decision import (
    PolicyCitation,
    ProcurementDecisionPacket,
    VerificationReport,
    WorkflowStatus,
)
from averon.schemas.plan import ExecutionPlan, PlanStep
from averon.schemas.request import ExtractedRequest, WorkflowRequest
from averon.tools.registry import ToolRegistry, bind_args, is_mutating
from averon.verification.deterministic import DeterministicVerifier
from averon.verification.grounding import GroundingVerifier
from averon.verification.reliability_score import calculate_ers
from averon.verification.synthesis import Synthesizer, contradictions

logger = logging.getLogger(__name__)

_settings = get_settings()
_gateway = LLMGateway()   # every LLM call in the graph goes through this one object
_registry = ToolRegistry()
_extractor = IntentExtractor(_gateway, _settings)
_planner = DAGPlanner(_gateway, _registry, _settings)
_risk_engine = RiskEngine()
_det_verifier = DeterministicVerifier()
_grounding_verifier = GroundingVerifier(_gateway, _settings)
_synthesizer = Synthesizer(_gateway, _settings)
_store = HybridSearchStore()
_crag = CRAGGrader(_gateway, _settings)
_embedder: EmbeddingProvider | None = None   # created on first use (needs GEMINI_API_KEY)
_TIER_RANK = {"TIER_0": 0, "TIER_1": 1, "TIER_2": 2}

# Reasons a workflow is stopped outright — no reviewer can override these
BLOCK_VENDOR = "Vendor is blacklisted — purchase orders are not allowed"
BLOCK_MATH = "Computed total failed deterministic verification — no purchase order can be created"


def _evidence(state: WorkflowState, done: dict) -> str:
    """
    Everything a claim may be checked against: what the tools actually returned,
    and the ACTIVE policy excerpts that were graded relevant.
    """
    extracted = state.get("extracted_request") or {}
    vendor = done.get("lookup_vendor")
    budget = done.get("check_budget")

    lines = ["TOOL RESULTS (verified by the system):"]
    if vendor:
        lines.append(f"- Vendor \"{vendor.get('name')}\": status {vendor.get('status')}")
    else:
        lines.append(f"- Vendor \"{extracted.get('vendor_name')}\": NOT FOUND in the registry")
    if budget:
        lines.append(
            f"- Budget for {budget.get('cost_center')}: ${budget.get('available_usd')} available"
        )
    else:
        lines.append(f"- Budget for {extracted.get('cost_center')}: not found")
    lines.append(f"- FX rate to USD: {state.get('fx_rate') or 'not available'}")
    lines.append(f"- Total: {state.get('total_usd') or 'could not be computed'} USD")

    lines.append("\nPOLICY EXCERPTS:")
    for retrieval in state.get("retrieval_results") or []:
        for chunk in retrieval.get("chunks", []):
            if chunk.get("crag_grade") == "CORRECT" and chunk.get("doc_status") == "ACTIVE":
                lines.append(
                    f"[{chunk.get('doc_key')} {chunk.get('doc_version')}] {chunk.get('content')}"
                )
    return "\n".join(lines)[:4000]   # cap to stay within the token budget


def _get_embedder() -> EmbeddingProvider:
    global _embedder
    if _embedder is None:
        _embedder = GeminiEmbeddingProvider(api_key=_settings.gemini_api_key)
    return _embedder


def _done_tools(state: WorkflowState) -> dict:
    """tool_name → data, for every plan step that succeeded and returned data."""
    plan = state.get("execution_plan") or {}
    results = state.get("tool_results") or {}
    done = {}
    for step in plan.get("steps", []):
        result = results.get(step["step_id"]) or {}
        if result.get("ok") and result.get("data") is not None:
            done[step["tool_name"]] = result["data"]
    return done


async def _run_step(step: PlanStep, extracted: dict, done: dict, workflow_id: str) -> dict:
    """Run one tool. Arguments are built in code (bind_args), never taken from the LLM."""
    try:
        args = bind_args(step.tool_name, extracted, done, workflow_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "degraded": False}
    result = await _registry.call(step.tool_name, args, workflow_id)
    return {**result, "args": args}   # keep what was actually sent, for the audit trail


# ---------------------------------------------------------------------------
# 1. intake_node
# ---------------------------------------------------------------------------

async def intake_node(state: WorkflowState) -> dict:
    """Screen the raw request for prompt injection, then extract structured fields."""
    screen, guard_tokens = await screen_for_injection(_gateway, _settings, state["raw_request"])

    req = WorkflowRequest(
        request_text=state["raw_request"],
        department=state.get("department"),
    )
    extracted, tokens = await _extractor.extract(req)
    return {
        "injection_screen": screen,
        "extracted_request": extracted.model_dump(mode="json"),
        "total_tokens": state.get("total_tokens", 0) + tokens + guard_tokens,
    }


# ---------------------------------------------------------------------------
# 2. planner_node
# ---------------------------------------------------------------------------

async def planner_node(state: WorkflowState) -> dict:
    """
    Build the execution DAG from the extracted request.
    If the LLM fails or its plan is invalid/incomplete, use the fixed default plan.
    """
    extracted = ExtractedRequest.model_validate(state["extracted_request"])
    tokens, fallback_reason = 0, None
    try:
        plan, tokens = await _planner.plan(extracted)
        _planner.check_complete(plan, extracted)
    except (PlannerError, GatewayError) as exc:
        logger.warning("LLM plan rejected, using default plan", extra={"reason": str(exc)})
        plan, fallback_reason = _planner.default_plan(extracted), str(exc)

    return {
        "execution_plan": plan.model_dump(mode="json"),
        "plan_fallback_reason": fallback_reason,
        "total_tokens": state.get("total_tokens", 0) + tokens,
    }


# ---------------------------------------------------------------------------
# 3. retrieval_node
# ---------------------------------------------------------------------------

async def retrieval_node(state: WorkflowState) -> dict:
    """Hybrid search + CRAG grading for procurement policy docs."""
    extracted = state.get("extracted_request") or {}
    # Ask for the rules that decide a purchase, not for the policy document in general
    query = (
        f"Approval tiers and spending limits for buying {extracted.get('item_description') or ''} "
        f"from {extracted.get('vendor_name') or 'a vendor'}"
    )

    try:
        [embedding] = await _get_embedder().embed([query], task_type="RETRIEVAL_QUERY")
        chunks = await _store.hybrid_search(query, embedding, top_k=5)   # ACTIVE policy only
        result, tokens = await _crag.grade(query, chunks)

        # Does the request itself rely on superseded policy (e.g. "v1.8", "$3,500")?
        terms = cited_policy_terms(state.get("raw_request") or "")
        result.conflict_detail = find_policy_conflict(await _store.statuses_mentioning(terms))
        result.policy_conflict_detected = result.conflict_detail is not None
    except Exception as exc:
        # Retrieval is evidence, not a tool the workflow can't live without:
        # keep going, but record the failure so risk_node blocks auto-approval.
        logger.error("Policy retrieval failed", extra={"error": str(exc)})
        return {"retrieval_results": [], "retrieval_error": type(exc).__name__}

    return {
        "retrieval_results": [result.model_dump(mode="json")],
        "policy_conflict_detected": result.policy_conflict_detected,
        "total_tokens": state.get("total_tokens", 0) + tokens,
    }


# ---------------------------------------------------------------------------
# 4. executor_node — READ_ONLY steps only (no mutating tools here)
# ---------------------------------------------------------------------------

async def executor_node(state: WorkflowState) -> dict:
    """
    Run the READ_ONLY plan steps via ToolRegistry.
    Steps whose dependencies are done run together with asyncio.gather.
    """
    plan = ExecutionPlan.model_validate(state["execution_plan"])
    extracted = state.get("extracted_request") or {}
    tool_results: dict = dict(state.get("tool_results") or {})

    # Mutating tools are skipped here no matter how the plan labels them (Rule 6).
    # Steps that already have a result are not run again (after a reviewer edit,
    # apply_edit_node removes the results that must be recomputed).
    remaining = [
        s for s in plan.steps
        if not is_mutating(s.tool_name) and s.step_id not in tool_results
    ]

    while remaining:
        ready = [s for s in remaining if all(dep in tool_results for dep in s.depends_on)]
        if not ready:
            break   # unmet or circular dependencies — leave those steps un-run

        done = _done_tools({**state, "tool_results": tool_results})
        results = await asyncio.gather(
            *[_run_step(s, extracted, done, state["workflow_id"]) for s in ready]
        )
        for step, result in zip(ready, results, strict=True):
            tool_results[step.step_id] = result

        remaining = [s for s in remaining if s not in ready]

    # The one total used everywhere (risk, verification, packet, PO)
    done = _done_tools({**state, "tool_results": tool_results})
    total = done.get("compute_total", {}).get("grand_total_usd")
    is_usd = (extracted.get("currency") or "").upper() == "USD"

    return {
        "tool_results": tool_results,
        "total_usd": None if total is None else str(Decimal(str(total)).quantize(Decimal("0.01"))),
        "fx_rate": 1.0 if is_usd else done.get("get_fx_rate", {}).get("rate"),
    }


# ---------------------------------------------------------------------------
# 5. verification_node — deterministic + cross-family grounding (Phase 6)
# ---------------------------------------------------------------------------

async def verification_node(state: WorkflowState) -> dict:
    """
    Two-layer verification. Stores state["verification_report"] for risk_node / finalize_node.

    Layer 1 — deterministic (no LLM): independent Decimal recomputation of the total,
              budget, mandatory fields.
    Layer 2 — grounding: tier_reasoning writes a rationale as claims; code compares its
              stated facts with the tool results; tier_verifier (another model family)
              checks every claim against the tool results + policy excerpts.

    Fails closed: if the rationale cannot be written, the verifier cannot be reached, its
    answer is invalid, or any claim is unsupported, grounding_ok is False and risk_node
    refuses auto-approval.
    """
    extracted = state.get("extracted_request") or {}
    tool_results = state.get("tool_results") or {}
    done = _done_tools(state)

    # Layer 1: deterministic checks (no LLM)
    det_result = _det_verifier.run(
        extracted=extracted,
        tool_results=tool_results,
        fx_rate=state.get("fx_rate") or 1.0,
        reported_total=state.get("total_usd"),
    )

    # Layer 2: synthesis → contradiction check → cross-family grounding
    evidence = _evidence(state, done)
    claims: list[str] = []
    grounding_flags: list[str] = []
    unsupported: list[str] = []
    ratio, tokens = 0.0, 0

    try:
        synthesis, tokens = await _synthesizer.synthesize(extracted, evidence)
        claims = synthesis.claims
        grounding_flags = contradictions(synthesis, done, state.get("total_usd"))
    except Exception as exc:
        logger.error("Rationale synthesis failed", extra={"error": str(exc)})
        grounding_flags = ["Rationale could not be generated — nothing could be verified"]

    if claims:
        ratio, unsupported = await _grounding_verifier.verify(claims, evidence)
    if grounding_flags:
        ratio = 0.0   # a rationale that contradicts the tools earns no grounding credit

    report = {
        "math_ok": det_result.math_ok,
        "budget_ok": det_result.budget_ok,
        "schema_ok": det_result.schema_ok,
        "stated_total_ok": det_result.stated_total_ok,
        "det_flags": det_result.flags,
        "det_all_pass": det_result.all_pass,
        "claims": claims,
        "supported_claim_ratio": ratio,
        "unsupported_claims": unsupported,
        "grounding_flags": grounding_flags,
        # Every claim supported AND nothing contradicts the tool results
        "grounding_ok": bool(claims) and ratio == 1.0 and not grounding_flags,
    }

    return {
        "verification_report": report,
        "total_tokens": state.get("total_tokens", 0) + tokens,
    }


# ---------------------------------------------------------------------------
# 6. risk_node — Pure Python, never LLM
# ---------------------------------------------------------------------------

async def risk_node(state: WorkflowState) -> dict:
    """
    Classify risk tier from verified tool results.
    Uses RiskEngine (pure Python rules — no LLM).
    Anything that could not be verified goes to a human — never auto-approved.
    """
    extracted = state.get("extracted_request") or {}
    verification_report = state.get("verification_report") or {}
    done = _done_tools(state)

    vendor_status = done.get("lookup_vendor", {}).get("status", "UNKNOWN")
    available = Decimal(str(done.get("check_budget", {}).get("available_usd", 0)))
    total_text = state.get("total_usd")
    total = Decimal(total_text) if total_text else None

    assessment = _risk_engine.classify(
        total_usd=total if total is not None else Decimal(0),
        vendor_status=vendor_status,
        handles_pii=extracted.get("handles_pii", False),
        budget_sufficient=total is not None and available >= total,
        policy_conflict_detected=state.get("policy_conflict_detected", False),
        tier_0_max=_settings.tier_0_max_usd,
        tier_1_max=_settings.tier_1_max_usd,
        foreign_currency=(extracted.get("currency") or "USD").upper() != "USD",
    )
    tier, reasons = assessment.tier, list(assessment.reasons)

    # No trustworthy total (missing price, FX rate unavailable, ...) → finance review
    if total is None:
        tier = RiskTier.TIER_2
        reasons.append("Total could not be computed — human review required")

    # Hard-blocks: these never allow Tier 0 auto-approval
    blocks = []
    if not verification_report.get("det_all_pass", True):
        blocks.append("Deterministic math/schema check failed — Tier 0 blocked")
    if state.get("retrieval_error"):
        blocks.append("Policy retrieval failed — Tier 0 blocked")
    if not verification_report.get("grounding_ok", False):   # missing = not verified
        blocks.append("Grounding verification failed — Tier 0 blocked")
    if state.get("injection_screen") == "FLAGGED":
        blocks.append("Request flagged as a possible prompt injection — Tier 0 blocked")
    elif state.get("injection_screen") != "CLEAN":           # guard unavailable = not screened
        blocks.append("Prompt-injection screening did not run — Tier 0 blocked")
    if blocks and tier == RiskTier.TIER_0:
        tier = RiskTier.TIER_1

    # Outright blocks. A blacklisted vendor can never be approved by anyone, and a
    # total that fails the independent recomputation can never be paid.
    blocked_reason = None
    if vendor_status == "BLACKLISTED":
        blocked_reason = BLOCK_VENDOR
    elif verification_report.get("math_ok") is False:
        blocked_reason = BLOCK_MATH

    update: dict = {
        "risk_tier": tier.value,
        "risk_reasons": reasons + blocks,
        "blocked_reason": blocked_reason,
    }

    # A reviewer edit is being re-checked in this pass: record the outcome, and if the
    # edit pushed the request into a HIGHER tier than the one that was approved, drop
    # the approval so the workflow pauses for the right reviewer again.
    edit = state.get("last_edit")
    if edit and "new_tier" not in edit:
        escalated = _TIER_RANK[tier.value] > _TIER_RANK[edit["approved_tier"]]
        update["last_edit"] = {
            **edit,
            "new_total_usd": total_text,
            "new_tier": tier.value,
            "reapproval_required": escalated,
        }
        if escalated:
            update["approval_decision"] = None

    return update


# ---------------------------------------------------------------------------
# 7. approval_gate_node — human-in-the-loop pause (NO side effects)
# ---------------------------------------------------------------------------

async def approval_gate_node(state: WorkflowState) -> dict:
    """
    Pause the workflow until a human decides (Tier 1/2 only).

    interrupt() saves the state and stops the graph. On resume LangGraph runs this
    node again from the top and interrupt() returns the reviewer's decision — so this
    node must never call a tool or write to the DB (Rule 6).
    """
    answer = interrupt({
        "risk_tier": state.get("risk_tier"),
        "risk_reasons": state.get("risk_reasons") or [],
        "total_usd": state.get("total_usd"),
    })

    if answer.get("decision") not in ("APPROVED", "EDITED", "REJECTED"):
        raise ValueError(f"Invalid approval decision: {answer.get('decision')!r}")

    return {
        "approval_decision": answer["decision"],
        "reviewer_note": answer.get("reviewer_note"),
        "reviewer_id": answer.get("reviewer_id"),
        "edited_args": answer.get("edited_args"),
        "last_edit": None,   # set again by apply_edit_node if this decision is an edit
    }


# ---------------------------------------------------------------------------
# 7b. apply_edit_node — reviewer changed the quantity (NO side effects)
# ---------------------------------------------------------------------------

async def apply_edit_node(state: WorkflowState) -> dict:
    """
    Apply the reviewer's quantity edit, then send the workflow back through
    executor → verification → risk so nothing about the edited request is assumed.

    Only the quantity changes. The FX rate result is kept (same rate as the reviewer
    saw); vendor, budget and total results are dropped so executor_node re-runs them.
    The new total is computed by the compute_total tool — never taken from the reviewer.
    """
    plan = state.get("execution_plan") or {}
    extracted = state.get("extracted_request") or {}
    results = state.get("tool_results") or {}
    new_quantity = (state.get("edited_args") or {})["quantity"]

    keep = {s["step_id"] for s in plan.get("steps", []) if s["tool_name"] == "get_fx_rate"}

    return {
        "extracted_request": {**extracted, "quantity": new_quantity},
        "tool_results": {step_id: r for step_id, r in results.items() if step_id in keep},
        # Remember the very first values, across repeated edits
        "original_quantity": state.get("original_quantity") or extracted.get("quantity"),
        "original_total_usd": state.get("original_total_usd") or state.get("total_usd"),
        "last_edit": {
            "from_quantity": extracted.get("quantity"),
            "to_quantity": new_quantity,
            "old_total_usd": state.get("total_usd"),
            "approved_tier": state.get("risk_tier"),
        },
    }


async def preview_quantity(state: WorkflowState, quantity: float) -> dict:
    """
    What the same tools and risk rules say about another quantity on a paused request.
    Reuses the recorded FX rate, vendor and budget: no writes, model calls or FX lookups.
    An estimate only — a real edit runs every check again.
    """
    extracted = {**(state.get("extracted_request") or {}), "quantity": quantity}
    done = _done_tools(state)
    step = PlanStep(step_id="preview", tool_name="compute_total", description="Preview")
    result = await _run_step(step, extracted, done, state["workflow_id"])
    total = (Decimal(str(result["data"]["grand_total_usd"])).quantize(Decimal("0.01"))
             if result.get("ok") else None)
    risk = await risk_node({**state, "extracted_request": extracted, "last_edit": None,
                            "total_usd": None if total is None else str(total)})

    available = (done.get("check_budget") or {}).get("available_usd")
    warnings = []
    if "lookup_vendor" not in done:
        warnings.append("The supplier is not in the registry. Approval cannot register it, "
                        "so no order would be created.")
    if available is None:
        warnings.append("The cost center was not found, so no order would be created.")
    elif total is not None and Decimal(str(available)) < total:
        warnings.append(f"Only ${available:,.2f} was available at the last budget check. "
                        "The order would fail unless funds are added.")
    if total is None:
        warnings.append("The total could not be calculated, so no order would be created.")
    raises_tier = _TIER_RANK[risk["risk_tier"]] > _TIER_RANK[state.get("risk_tier") or "TIER_2"]
    if raises_tier:
        warnings.append("This quantity raises the risk tier. Finance must approve it after "
                        "the recheck.")

    return {
        "original": {"quantity": (state.get("extracted_request") or {}).get("quantity"),
                     "total_usd": state.get("total_usd")},
        "proposed": {"quantity": quantity, "total_usd": None if total is None else str(total)},
        "unit_price": extracted.get("unit_price"),
        "currency": extracted.get("currency"),
        "fx_rate": state.get("fx_rate"),
        "risk_tier": risk["risk_tier"],
        "needs_new_approval": raises_tier,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 8. post_approval_node — ONLY node that runs mutating tools
# ---------------------------------------------------------------------------

async def post_approval_node(state: WorkflowState) -> dict:
    """
    Executes create_purchase_order (the sole MUTATING tool).
    Reached directly for Tier 0, or after a human approves at approval_gate_node.
    """
    decision = state.get("approval_decision")
    if decision == "REJECTED":
        return {"terminal_status": WorkflowStatus.REJECTED}

    # Second line of defence: the graph should never route here without approval,
    # but if it ever does, do nothing rather than create a purchase order.
    approved = state.get("risk_tier") == "TIER_0" or decision in ("APPROVED", "EDITED")
    if not approved:
        logger.error("post_approval_node reached without approval — no tools run")
        return {}
    if (state.get("verification_report") or {}).get("math_ok") is False:
        logger.error("post_approval_node reached with a failed math check — no tools run")
        return {}

    plan = ExecutionPlan.model_validate(state["execution_plan"])
    extracted = state.get("extracted_request") or {}
    tool_results: dict = dict(state.get("tool_results") or {})
    done = _done_tools(state)

    # PO arguments come from verified tool results (bind_args), not from the LLM plan.
    # A reviewer's quantity edit has already been applied and re-checked by
    # apply_edit_node → executor → verification → risk before we get here.
    for step in plan.steps:
        if is_mutating(step.tool_name):
            tool_results[step.step_id] = await _run_step(
                step, extracted, done, state["workflow_id"]
            )

    return {"tool_results": tool_results}


# ---------------------------------------------------------------------------
# 9. finalize_node — assemble ProcurementDecisionPacket
# ---------------------------------------------------------------------------

def review_evidence(state: WorkflowState) -> tuple[list[PolicyCitation], VerificationReport]:
    """The policy passages used and what was verified. Shown to a reviewer before they
    decide, and stored in the final packet."""
    report = state.get("verification_report") or {}

    # The ACTIVE policy passages that were graded relevant (the evidence used)
    citations = [
        PolicyCitation(
            doc_key=chunk["doc_key"],
            doc_version=chunk["doc_version"],
            section_heading=chunk.get("section_heading"),
            page_num=chunk.get("page_num"),
            excerpt=chunk["content"][:300],
        )
        for retrieval in state.get("retrieval_results") or []
        for chunk in retrieval.get("chunks", [])
        if chunk.get("crag_grade") == "CORRECT" and chunk.get("doc_status") == "ACTIVE"
    ]

    claims = report.get("claims") or []
    unsupported = report.get("unsupported_claims") or []
    verification = VerificationReport(
        math_verified=report.get("math_ok", False),
        budget_sufficient=report.get("budget_ok"),
        all_citations_valid=report.get("grounding_ok", False),
        schema_valid=report.get("schema_ok", False),
        total_claims=len(claims),
        supported_claims=len(claims) - len(unsupported),
        supported_claim_ratio=report.get("supported_claim_ratio", 0.0),
        unsupported_claims=unsupported,
        flags=(report.get("det_flags") or []) + (report.get("grounding_flags") or []),
    )
    return citations, verification


async def finalize_node(state: WorkflowState) -> dict:
    """Build the final decision packet and determine terminal status."""

    tool_results = state.get("tool_results") or {}
    extracted = state.get("extracted_request") or {}
    verification_report = state.get("verification_report") or {}

    # Clarification exit: mandatory fields are missing, so nothing was planned or run.
    if extracted.get("missing_fields"):
        packet = ProcurementDecisionPacket(
            workflow_id=uuid.UUID(state["workflow_id"]),
            thread_id=state["thread_id"],
            status=WorkflowStatus.AWAITING_CLARIFICATION,
            vendor_name=extracted.get("vendor_name"),
            item_description=extracted.get("item_description"),
            quantity=extracted.get("quantity"),
            unit_price=extracted.get("unit_price"),
            currency=extracted.get("currency"),
            cost_center=extracted.get("cost_center"),
            missing_fields=extracted["missing_fields"],
            clarification_questions=extracted.get("clarification_questions") or [],
            total_tokens=state.get("total_tokens"),
            created_at=datetime.utcnow(),
        )
        return {
            "final_packet": packet.model_dump(mode="json"),
            "terminal_status": WorkflowStatus.AWAITING_CLARIFICATION.value,
        }

    # Work out the PO number if one was created
    po_number = None
    for res in tool_results.values():
        if res.get("ok") and "po_number" in (res.get("data") or {}):
            po_number = res["data"]["po_number"]

    # Count tool successes / failures for ERS
    total_tools = len(tool_results)
    ok_tools = sum(1 for r in tool_results.values() if r.get("ok"))
    degraded_tools = [
        k for k, r in tool_results.items() if r.get("degraded")
    ]
    failed_tools = [k for k, r in tool_results.items() if not r.get("ok")]

    s_tool = ok_tools / total_tools if total_tools else 1.0

    # ERS from retrieval quality
    retrieval_results = state.get("retrieval_results") or []
    correct_chunks = sum(
        1 for rr in retrieval_results
        for c in rr.get("chunks", [])
        if c.get("crag_grade") == "CORRECT"
    )
    total_chunks = sum(len(rr.get("chunks", [])) for rr in retrieval_results)
    crag_ratio = correct_chunks / total_chunks if total_chunks else 0.0   # no evidence = 0
    policy_conflicts = 1 if state.get("policy_conflict_detected") else 0

    ers = calculate_ers(
        crag_correct_ratio=crag_ratio,
        policy_conflicts=policy_conflicts,
        tool_success_rate=s_tool,
        deterministic_pass=verification_report.get("det_all_pass", True),
        supported_claim_ratio=verification_report.get("supported_claim_ratio", 0.0),
        schema_first_pass=verification_report.get("schema_ok", True),
    )

    # Terminal status
    approval_decision = state.get("approval_decision")
    risk_tier = state.get("risk_tier")
    blocked = state.get("blocked_reason")
    edited = state.get("original_quantity") is not None

    citations, verification = review_evidence(state)
    if approval_decision == "REJECTED" or blocked:
        status = WorkflowStatus.REJECTED
    elif po_number:
        status = WorkflowStatus.COMPLETED
    else:
        status = WorkflowStatus.FAILED   # approved, but no purchase order was created

    total_usd = state.get("total_usd")
    original_total = state.get("original_total_usd")

    packet = ProcurementDecisionPacket(
        workflow_id=uuid.UUID(state["workflow_id"]),
        thread_id=state["thread_id"],
        status=status,
        vendor_name=extracted.get("vendor_name"),
        item_description=extracted.get("item_description"),
        quantity=extracted.get("quantity"),
        unit_price=extracted.get("unit_price"),
        currency=extracted.get("currency"),
        total_usd=float(total_usd) if total_usd else None,
        cost_center=extracted.get("cost_center"),
        handles_pii=extracted.get("handles_pii", False),
        risk_tier=state.get("risk_tier"),
        risk_reasons=(state.get("risk_reasons") or []) + ([blocked] if blocked else []),
        approval_mode=(
            "VERIFICATION_BLOCKED" if blocked == BLOCK_MATH
            else "POLICY_BLOCKED" if blocked
            else "HUMAN_REJECTED" if approval_decision == "REJECTED"
            else "HUMAN_EDITED" if edited
            else "AUTO_TIER_0" if risk_tier == "TIER_0"
            else "HUMAN_APPROVED" if approval_decision == "APPROVED"
            else None
        ),
        human_edited=edited,
        original_quantity=state.get("original_quantity"),
        original_total_usd=float(original_total) if original_total else None,
        reviewer_note=state.get("reviewer_note"),
        po_number=po_number,
        degraded_tools=degraded_tools,
        failed_tools=failed_tools,
        policy_citations=citations,
        verification=verification,
        rationale=" ".join(f"{c}." for c in verification_report.get("claims") or []) or None,
        ers=ers,
        total_tokens=state.get("total_tokens"),
        created_at=datetime.utcnow(),
    )

    return {
        "final_packet": packet.model_dump(mode="json"),
        "terminal_status": status.value,
    }
