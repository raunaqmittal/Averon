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

    # Extraction — ExtractedRequest serialized to dict
    extracted_request: dict | None

    # Planning — ExecutionPlan serialized to dict
    execution_plan: dict | None

    # Retrieval — list of RetrievalResult dicts
    retrieval_results: list[dict]
    policy_conflict_detected: bool

    # Tool results — step_id → {"ok": bool, "data": ..., "degraded": bool}
    tool_results: dict[str, Any]

    # Verification — DeterministicResult + GroundingVerifier output (Phase 6)
    verification_report: dict | None   # serialized DeterministicResult + grounding fields

    # Risk (computed by risk_node, pure Python — never LLM)
    risk_tier: str | None      # "TIER_0" | "TIER_1" | "TIER_2"
    risk_reasons: list[str]

    # HITL — set when interrupt() fires, populated on resume
    approval_id: str | None
    approval_decision: str | None   # "APPROVED" | "EDITED" | "REJECTED"
    edited_args: dict | None        # Reviewer's modified args (EDITED only)
    reviewer_note: str | None

    # Final output — ProcurementDecisionPacket serialized to dict
    final_packet: dict | None
    terminal_status: str | None     # WorkflowStatus value

    # Telemetry
    total_tokens: int
    error: str | None
