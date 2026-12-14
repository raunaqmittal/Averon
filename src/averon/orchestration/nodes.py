"""
LangGraph node functions — Phase 6.

Each node does one job, updates WorkflowState, and returns only the keys it changed.
Business logic lives in domain modules (planner, retrieval, tools, risk_engine, verification).

Flow:
  intake_node → planner_node → executor_node → retrieval_node → verification_node → risk_node
  risk_node → finalize_node (Tier 0 auto-approve)
            → interrupt()   (Tier 1/2, waits for human)
  On resume: post_approval_node → finalize_node

RULE: post_approval_node is the ONLY node that runs mutating tools.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime

from averon.approval.risk_engine import RiskEngine
from averon.config import get_settings
from averon.db.pool import get_connection
from averon.llm.gateway import LLMGateway
from averon.orchestration.state import WorkflowState
from averon.planner.dag_planner import DAGPlanner
from averon.planner.extractor import IntentExtractor
from averon.retrieval.crag import CRAGGrader
from averon.retrieval.embedder import GeminiEmbeddingProvider
from averon.retrieval.store import HybridSearchStore
from averon.schemas.decision import ProcurementDecisionPacket, WorkflowStatus
from averon.schemas.request import WorkflowRequest
from averon.tools.registry import ToolRegistry
from averon.verification.deterministic import DeterministicVerifier
from averon.verification.grounding import GroundingVerifier
from averon.verification.reliability_score import calculate_ers

_settings = get_settings()
_gateway = LLMGateway()
_registry = ToolRegistry()
_extractor = IntentExtractor(_gateway, _settings)
_planner = DAGPlanner(_gateway, _registry, _settings)
_risk_engine = RiskEngine()
_det_verifier = DeterministicVerifier()
_grounding_verifier = GroundingVerifier(_gateway, _settings)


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
    """Build the execution DAG from the extracted request."""
    from averon.schemas.request import ExtractedRequest

    extracted = ExtractedRequest.model_validate(state["extracted_request"])
    plan, tokens = await _planner.plan(extracted)
    return {
        "execution_plan": plan.model_dump(mode="json"),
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

    async with get_connection() as conn:
        embedder = GeminiEmbeddingProvider(_settings)
        store = HybridSearchStore(conn, embedder)
        chunks = await store.hybrid_search(query, top_k=5)

    grader = CRAGGrader(_settings)
    result = await grader.grade(query, chunks)

    return {
        "retrieval_results": [result.model_dump(mode="json")],
        "policy_conflict_detected": result.policy_conflict_detected,
    }


# ---------------------------------------------------------------------------
# 4. executor_node — READ_ONLY steps only (no mutating tools here)
# ---------------------------------------------------------------------------

async def executor_node(state: WorkflowState) -> dict:
    """
    Dispatch READ_ONLY plan steps via ToolRegistry.
    Independent steps run concurrently with asyncio.gather.
    """
    from averon.schemas.plan import ExecutionPlan, RiskTier

    plan = ExecutionPlan.model_validate(state["execution_plan"])
    tool_results: dict = dict(state.get("tool_results") or {})

    # Separate into waves: steps with no unmet deps run first (concurrent),
    # then each subsequent wave that depends on the previous.
    remaining = [s for s in plan.steps if s.risk_tier == RiskTier.READ_ONLY]

    for _ in range(len(remaining) + 1):
        # Find steps whose deps are all done
        ready = [
            s for s in remaining
            if all(dep in tool_results for dep in s.depends_on)
        ]
        if not ready:
            break

        # Run all ready steps concurrently
        async def _run(step):  # noqa: ANN001
            result = await _registry.call(step.tool_name, **step.args)
            return step.step_id, result

        results = await asyncio.gather(*[_run(s) for s in ready], return_exceptions=True)

        for step, outcome in zip(ready, results, strict=False):
            if isinstance(outcome, Exception):
                tool_results[step.step_id] = {"ok": False, "error": str(outcome), "degraded": False}
            else:
                step_id, res = outcome
                tool_results[step_id] = res

        # Remove completed steps
        done_ids = {s.step_id for s in ready}
        remaining = [s for s in remaining if s.step_id not in done_ids]

    return {"tool_results": tool_results}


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
    det_result = _det_verifier.run(extracted=extracted, tool_results=tool_results)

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
    qty = extracted.get("quantity", 0)
    price = extracted.get("unit_price", 0)
    cost_center = extracted.get("cost_center", "unknown")
    summary = (
        f"Vendor {vendor} is approved for procurement. "
        f"Total cost {float(qty)*float(price):.2f} USD is within budget. "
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
    Hard-blocks Tier 0 auto-approve when deterministic checks fail (s_det = 0).
    """
    extracted = state.get("extracted_request") or {}
    tool_results = state.get("tool_results") or {}
    verification_report = state.get("verification_report") or {}

    # Pull vendor status from lookup_vendor result
    vendor_result = next(
        (v for v in tool_results.values() if v.get("ok") and "status" in (v.get("data") or {})),
        None,
    )
    vendor_status = (vendor_result or {}).get("data", {}).get("status", "UNKNOWN")

    # Pull budget info from check_budget result
    budget_result = next(
        (
            v for v in tool_results.values()
            if v.get("ok") and "available_usd" in (v.get("data") or {})
        ),
        None,
    )
    available_usd = (budget_result or {}).get("data", {}).get("available_usd", 0.0)

    qty = extracted.get("quantity") or 0
    price = extracted.get("unit_price") or 0
    total_usd = float(qty) * float(price)

    assessment = _risk_engine.classify(
        total_usd=total_usd,
        vendor_status=vendor_status,
        handles_pii=extracted.get("handles_pii", False),
        budget_sufficient=available_usd >= total_usd,
        policy_conflict_detected=state.get("policy_conflict_detected", False),
        tier_0_max=_settings.tier_0_max_usd,
        tier_1_max=_settings.tier_1_max_usd,
    )

    reasons = list(assessment.reasons)

    # Hard-block: if deterministic checks failed, force at least Tier 1
    det_ok = verification_report.get("det_all_pass", True)
    if not det_ok and assessment.tier.value == "TIER_0":
        from averon.schemas.approval import RiskTier
        assessment = type(assessment)(
            tier=RiskTier.TIER_1,
            reasons=reasons + ["Deterministic math/schema check failed — Tier 0 blocked"],
            required_role="MANAGER",
        )

    return {
        "risk_tier": assessment.tier.value,
        "risk_reasons": assessment.reasons,
    }


# ---------------------------------------------------------------------------
# 6. post_approval_node — ONLY node that runs mutating tools
# ---------------------------------------------------------------------------

async def post_approval_node(state: WorkflowState) -> dict:
    """
    Runs ONLY after the human approves via interrupt() resume.
    Executes create_purchase_order (the sole MUTATING tool).
    """
    from averon.schemas.plan import ExecutionPlan, RiskTier

    decision = state.get("approval_decision")
    if decision == "REJECTED":
        return {"terminal_status": WorkflowStatus.REJECTED}

    plan = ExecutionPlan.model_validate(state["execution_plan"])
    tool_results: dict = dict(state.get("tool_results") or {})
    edited_args: dict = state.get("edited_args") or {}

    mutating_steps = [s for s in plan.steps if s.risk_tier == RiskTier.MUTATING]

    for step in mutating_steps:
        args = {**step.args, **edited_args}  # Reviewer edits override defaults
        result = await _registry.call(step.tool_name, **args)
        tool_results[step.step_id] = result

    return {"tool_results": tool_results}


# ---------------------------------------------------------------------------
# 7. finalize_node — assemble ProcurementDecisionPacket
# ---------------------------------------------------------------------------

async def finalize_node(state: WorkflowState) -> dict:
    """Build the final decision packet and determine terminal status."""

    tool_results = state.get("tool_results") or {}
    extracted = state.get("extracted_request") or {}
    verification_report = state.get("verification_report") or {}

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
    crag_ratio = correct_chunks / total_chunks if total_chunks else 1.0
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
    if approval_decision == "REJECTED":
        status = WorkflowStatus.REJECTED
    elif po_number or risk_tier == "TIER_0":
        status = WorkflowStatus.COMPLETED
    else:
        status = WorkflowStatus.FAILED

    qty = extracted.get("quantity") or 0
    price = extracted.get("unit_price") or 0

    packet = ProcurementDecisionPacket(
        workflow_id=uuid.UUID(state["workflow_id"]),
        thread_id=state["thread_id"],
        status=status,
        vendor_name=extracted.get("vendor_name"),
        item_description=extracted.get("item_description"),
        quantity=qty,
        unit_price=price,
        currency=extracted.get("currency"),
        total_usd=float(qty) * float(price) if qty and price else None,
        cost_center=extracted.get("cost_center"),
        handles_pii=extracted.get("handles_pii", False),
        risk_tier=state.get("risk_tier"),
        risk_reasons=state.get("risk_reasons") or [],
        approval_mode=(
            "AUTO_TIER_0" if risk_tier == "TIER_0"
            else ("HUMAN_EDITED" if approval_decision == "EDITED"
                  else "HUMAN_APPROVED" if approval_decision == "APPROVED"
                  else "HUMAN_REJECTED" if approval_decision == "REJECTED"
                  else None)
        ),
        human_edited=approval_decision == "EDITED",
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
