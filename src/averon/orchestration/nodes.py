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
from averon.planner.extractor import IntentExtractor
from averon.retrieval.crag import CRAGGrader
from averon.retrieval.embedder import EmbeddingProvider, GeminiEmbeddingProvider
from averon.retrieval.store import HybridSearchStore
from averon.schemas.approval import RiskTier
from averon.schemas.decision import ProcurementDecisionPacket, WorkflowStatus
from averon.schemas.plan import ExecutionPlan, PlanStep
from averon.schemas.request import ExtractedRequest, WorkflowRequest
from averon.tools.registry import ToolRegistry, bind_args, is_mutating
from averon.verification.deterministic import DeterministicVerifier
from averon.verification.grounding import GroundingVerifier
from averon.verification.reliability_score import calculate_ers

logger = logging.getLogger(__name__)

_settings = get_settings()
_gateway = LLMGateway()   # every LLM call in the graph goes through this one object
_registry = ToolRegistry()
_extractor = IntentExtractor(_gateway, _settings)
_planner = DAGPlanner(_gateway, _registry, _settings)
_risk_engine = RiskEngine()
_det_verifier = DeterministicVerifier()
_grounding_verifier = GroundingVerifier(_gateway, _settings)
_store = HybridSearchStore()
_crag = CRAGGrader(_gateway, _settings)
_embedder: EmbeddingProvider | None = None   # created on first use (needs GEMINI_API_KEY)
_TIER_RANK = {"TIER_0": 0, "TIER_1": 1, "TIER_2": 2}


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
    """Extract structured fields from the raw request text."""
    req = WorkflowRequest(
        request_text=state["raw_request"],
        department=state.get("department"),
    )
    extracted, tokens = await _extractor.extract(req)
    return {
        "extracted_request": extracted.model_dump(mode="json"),
        "total_tokens": state.get("total_tokens", 0) + tokens,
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
    query = (
        f"{extracted.get('vendor_name', '')} "
        f"{extracted.get('item_description', '')} "
        f"procurement policy"
    ).strip()

    try:
        [embedding] = await _get_embedder().embed([query])
        chunks = await _store.hybrid_search(query, embedding, top_k=5)
        result, tokens = await _crag.grade(query, chunks)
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
    Run deterministic arithmetic checks (no LLM) + cross-family grounding (Gemini).
    Stores results in state["verification_report"] for risk_node and finalize_node.
    """
    extracted = state.get("extracted_request") or {}
    tool_results = state.get("tool_results") or {}

    # 1. Deterministic checks (no LLM)
    det_result = _det_verifier.run(
        extracted=extracted,
        tool_results=tool_results,
        fx_rate=state.get("fx_rate") or 1.0,
    )

    # 2. Cross-family grounding — build a brief recommendation summary to verify
    # We use retrieval context as the policy evidence
    retrieval_results = state.get("retrieval_results") or []
    policy_context = "\n\n".join(
        c.get("content", "")
        for rr in retrieval_results
        for c in rr.get("chunks", [])
        if c.get("crag_grade") == "CORRECT"
    )[:3000]  # Cap context to stay within token budget

    # Build a summary of the key claims to verify
    vendor = extracted.get("vendor_name", "unknown vendor")
    cost_center = extracted.get("cost_center", "unknown")
    summary = (
        f"Vendor {vendor} is approved for procurement. "
        f"Total cost {state.get('total_usd') or 'unknown'} USD is within budget. "
        f"Cost center {cost_center} has sufficient funds. "
        f"This purchase complies with the active procurement policy."
    )

    if policy_context:
        ground_ratio, unsupported = await _grounding_verifier.verify(summary, policy_context)
    else:
        # No retrieved context — skip grounding (perfect score, no claims to dispute)
        ground_ratio, unsupported = 1.0, []

    report = {
        "math_ok": det_result.math_ok,
        "budget_ok": det_result.budget_ok,
        "schema_ok": det_result.schema_ok,
        "det_flags": det_result.flags,
        "det_all_pass": det_result.all_pass,
        "supported_claim_ratio": ground_ratio,
        "unsupported_claims": unsupported,
    }

    return {"verification_report": report}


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
    if blocks and tier == RiskTier.TIER_0:
        tier = RiskTier.TIER_1

    update: dict = {
        "risk_tier": tier.value,
        "risk_reasons": reasons + blocks,
        # A blacklisted vendor can never be approved by anyone — stop here.
        "blocked_reason": (
            "Vendor is blacklisted — purchase orders are not allowed"
            if vendor_status == "BLACKLISTED" else None
        ),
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
        supported_claim_ratio=verification_report.get("supported_claim_ratio", 1.0),
        schema_first_pass=verification_report.get("schema_ok", True),
    )

    # Terminal status
    approval_decision = state.get("approval_decision")
    risk_tier = state.get("risk_tier")
    blocked = state.get("blocked_reason")
    edited = state.get("original_quantity") is not None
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
            "POLICY_BLOCKED" if blocked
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
        ers=ers,
        total_tokens=state.get("total_tokens"),
        created_at=datetime.utcnow(),
    )

    return {
        "final_packet": packet.model_dump(mode="json"),
        "terminal_status": status.value,
    }
