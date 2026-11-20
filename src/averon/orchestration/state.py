"""
LangGraph WorkflowState — Phase 5 implementation.

The TypedDict state is the single shared mutable context passed between
all graph nodes. Every field that a node reads or writes must be declared here.

Using TypedDict (not Pydantic) because LangGraph requires TypedDict for state.
Pydantic schemas are used for the domain objects stored within the state.
"""

from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict


class WorkflowState(TypedDict):
    """Phase 5 implementation pending — fields defined here as documentation."""

    # Identity
    workflow_id: str
    thread_id: str
    user_id: str | None

    # Input
    raw_request: str
    attachment_text: str | None   # Parsed PDF/CSV content

    # Extraction (Phase 4)
    extracted_request: dict | None   # ExtractedRequest serialized

    # Planning (Phase 4)
    execution_plan: dict | None      # ExecutionPlan serialized

    # Retrieval (Phase 1)
    retrieval_results: list[dict]    # list[RetrievalResult serialized]
    policy_conflict_detected: bool

    # Tool results (Phase 3)
    tool_results: dict[str, Any]     # step_id → ToolResult

    # Verification (Phase 6)
    verification_report: dict | None  # VerificationReport serialized
    revision_count: int               # Max 1 revision loop

    # Risk & approval (Phase 6)
    risk_tier: str | None
    risk_reasons: list[str]
    approval_id: str | None           # Set when interrupt() is called
    approval_decision: str | None     # 'APPROVED', 'EDITED', 'REJECTED'
    edited_args: dict | None          # Reviewer's modified tool args

    # Output (Phase 5)
    final_packet: dict | None         # ProcurementDecisionPacket serialized
    terminal_status: str | None

    # Telemetry
    total_tokens: int
    estimated_cost_usd: float
    langfuse_trace_id: str | None
