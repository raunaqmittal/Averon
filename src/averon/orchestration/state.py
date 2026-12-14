"""
LangGraph WorkflowState — Phase 5.

TypedDict shared across every graph node.
Pydantic objects are stored as dicts (model_dump) so LangGraph can checkpoint them.
"""

from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict


class WorkflowState(TypedDict):
    # Identity
    workflow_id: str
    thread_id: str
    user_id: str | None

    # Raw input
    raw_request: str
    department: str | None
    injection_screen: str | None   # "CLEAN" | "FLAGGED" | "UNSCREENED" (prompt-injection guard)

    # Extraction — ExtractedRequest serialized to dict
    extracted_request: dict | None

    # Planning — ExecutionPlan serialized to dict
    execution_plan: dict | None
    plan_fallback_reason: str | None   # set when the LLM plan was unusable → default plan used

    # Retrieval — list of RetrievalResult dicts
    retrieval_results: list[dict]
    policy_conflict_detected: bool
    retrieval_error: str | None        # set when policy retrieval failed (blocks auto-approve)

    # Tool results — step_id → {"ok": bool, "data": ..., "degraded": bool}
    tool_results: dict[str, Any]

    # Money — computed by the compute_total tool (Decimal math), never by the LLM
    total_usd: str | None      # Decimal as text, e.g. "380.00". None = could not be computed
    fx_rate: float | None      # rate used to convert to USD (1.0 for USD requests)

    # Verification — DeterministicResult + GroundingVerifier output (Phase 6)
    verification_report: dict | None   # serialized DeterministicResult + grounding fields

    # Risk (computed by risk_node, pure Python — never LLM)
    risk_tier: str | None      # "TIER_0" | "TIER_1" | "TIER_2"
    risk_reasons: list[str]
    blocked_reason: str | None # set when policy forbids the purchase outright (blacklisted vendor)

    # HITL — set when interrupt() fires, populated on resume
    approval_id: str | None
    approval_decision: str | None   # "APPROVED" | "EDITED" | "REJECTED"
    edited_args: dict | None        # Reviewer's modified args (EDITED only): {"quantity": n}
    reviewer_note: str | None
    reviewer_id: str | None         # authenticated user who made the latest decision
    original_quantity: float | None # quantity before the first reviewer edit
    original_total_usd: str | None  # total before the first reviewer edit
    last_edit: dict | None          # the edit applied in this resume (for the audit trail)

    # Final output — ProcurementDecisionPacket serialized to dict
    final_packet: dict | None
    terminal_status: str | None     # WorkflowStatus value

    # Telemetry
    total_tokens: int
    error: str | None
