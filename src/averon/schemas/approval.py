"""
Approval request and decision schemas — Phase 5/6 implementation.

ApprovalRequest:  Durable HITL gate record persisted to PostgreSQL
ApprovalDecision: Human reviewer's response (approve / edit / reject)

Risk tiers determine which role must approve:
- Tier 1 ($500–$5,000): MANAGER
- Tier 2 (>$5,000, PII, unapproved vendor): FINANCE or ADMIN

Implements the 4-action HITL contract from agent-inbox (archived Sep 2026):
APPROVED, EDITED (approve with modified args), REJECTED, EXPIRED (SLA timeout).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class RiskTier(StrEnum):
    TIER_0 = "TIER_0"   # Auto-approve (no human needed)
    TIER_1 = "TIER_1"   # Manager approval
    TIER_2 = "TIER_2"   # Finance / Admin approval


class ApprovalStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    EDITED = "EDITED"     # Approved with modified arguments
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"   # SLA timeout — auto-rejects


class ApprovalRequest(BaseModel):
    """HITL gate record — serialized from LangGraph interrupt() payload."""

    approval_id: UUID
    workflow_id: UUID
    required_role: str = Field(description="'MANAGER', 'FINANCE', or 'ADMIN'.")
    action_name: str = Field(
        description="Tool to execute after approval (e.g., 'create_purchase_order')."
    )
    proposed_args: dict = Field(description="Tool arguments awaiting approval.")
    risk_tier: RiskTier
    risk_reasons: list[str] = Field(default_factory=list, description="Human-readable risk flags.")
    evidence_summary: str | None = Field(
        default=None, description="Key policy citations for the reviewer."
    )
    status: ApprovalStatus = ApprovalStatus.PENDING
    expires_at: datetime
    created_at: datetime


class ApprovalDecision(BaseModel):
    """Human reviewer's response submitted to POST /approvals/{workflow_id}/approve|reject."""

    approval_id: UUID
    # For approve endpoint:
    edited_args: dict | None = Field(
        default=None,
        description="Modified tool arguments (if reviewer edits before approving).",
    )
    reviewer_note: str | None = None
    # For reject endpoint:
    rejection_reason: str | None = None
    allow_replan: bool = Field(
        default=False,
        description="If True, graph attempts to replan after rejection.",
    )
