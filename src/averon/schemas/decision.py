"""
Final decision packet schema — Phase 5/6 implementation.

ProcurementDecisionPacket:  Structured output for every workflow terminal state
ERS:                        Decomposed Execution Reliability Score

Every workflow run terminates by emitting a ProcurementDecisionPacket.
The packet is stored in workflow_runs.final_packet_json and returned
by GET /api/v1/workflows/{id}.

ERS formula (from analysis artifact):
    ERS = 0.25·S_ret + 0.25·S_tool + 0.20·S_det + 0.20·S_ground + 0.10·S_schema

All sub-scores are logged alongside the composite to explain degraded runs.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class WorkflowStatus(StrEnum):
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    ESCALATED = "ESCALATED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    AWAITING_CLARIFICATION = "AWAITING_CLARIFICATION"
    FAILED = "FAILED"


class PolicyCitation(BaseModel):
    """A specific policy passage cited in the decision."""

    doc_key: str
    doc_version: str
    section_heading: str | None = None
    page_num: int | None = None
    excerpt: str = Field(description="Verbatim policy text excerpt.")


class VerificationReport(BaseModel):
    """Results of Layer 1 (deterministic) and Layer 2 (cross-family) verification."""

    # Layer 1: Deterministic checks
    math_verified: bool = False
    budget_sufficient: bool | None = None
    all_citations_valid: bool = False
    schema_valid: bool = False

    # Layer 2: Cross-family grounding
    total_claims: int = 0
    supported_claims: int = 0
    supported_claim_ratio: float | None = None
    unsupported_claims: list[str] = Field(default_factory=list)

    # Flags
    flags: list[str] = Field(default_factory=list, description="Warning or error flags.")


class ERS(BaseModel):
    """
    Decomposed Execution Reliability Score (0.0 – 1.0).

    Formula: ERS = 0.25·S_ret + 0.25·S_tool + 0.20·S_det + 0.20·S_ground + 0.10·S_schema
    Sub-scores exposed so reviewers see WHY a run scored 0.84 instead of 0.97.
    """

    composite: float = Field(ge=0.0, le=1.0, description="Overall ERS (weighted composite).")
    s_ret: float = Field(ge=0.0, le=1.0, description="Retrieval quality (CRAG grade ratio).")
    s_tool: float = Field(ge=0.0, le=1.0, description="Tool execution success rate.")
    s_det: float = Field(ge=0.0, le=1.0, description="Deterministic math/schema pass (0 or 1).")
    s_ground: float = Field(ge=0.0, le=1.0, description="Cross-family supported-claim ratio.")
    s_schema: float = Field(
        ge=0.0, le=1.0, description="First-pass Pydantic schema validity (0 or 1)."
    )


class ProcurementDecisionPacket(BaseModel):
    """
    Terminal output for every workflow run. Returned by GET /api/v1/workflows/{id}.
    Stored in workflow_runs.final_packet_json.
    """

    # Identity
    workflow_id: UUID
    thread_id: str
    status: WorkflowStatus

    # Extracted request
    vendor_name: str | None = None
    item_description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    currency: str | None = None
    total_usd: float | None = None
    cost_center: str | None = None
    handles_pii: bool = False

    # Clarification (status AWAITING_CLARIFICATION): what the requester must still provide
    missing_fields: list[str] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)

    # Risk classification
    risk_tier: str | None = None
    risk_reasons: list[str] = Field(default_factory=list)

    # Approval
    approval_mode: str | None = Field(
        default=None,
        description="'AUTO_TIER_0', 'HUMAN_APPROVED', 'HUMAN_EDITED', 'HUMAN_REJECTED'.",
    )
    human_edited: bool = False
    original_quantity: float | None = Field(
        default=None, description="Quantity requested before the reviewer edited it."
    )
    original_total_usd: float | None = None
    reviewer_note: str | None = None

    # Purchase order
    po_number: str | None = None

    # Evidence
    policy_citations: list[PolicyCitation] = Field(default_factory=list)
    policy_conflicts_resolved: list[dict] = Field(default_factory=list)

    # Verification
    verification: VerificationReport | None = None
    rationale: str | None = Field(
        default=None,
        description="LLM-written rationale. Informational only — it never decides the outcome; "
                    "each claim in it was checked (see verification).",
    )

    # Reliability
    ers: ERS | None = None

    # Tool execution summary
    degraded_tools: list[str] = Field(
        default_factory=list,
        description="Tools that failed and fell back to degraded mode.",
    )
    failed_tools: list[str] = Field(default_factory=list)

    # Performance
    total_tokens: int | None = None
    estimated_cost_usd: float | None = None
    latency_ms: int | None = None

    # Tracing
    langfuse_trace_url: str | None = None
    created_at: datetime | None = None
