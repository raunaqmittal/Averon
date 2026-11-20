"""
Approval API routes — Phase 5/6 implementation.

POST   /api/v1/approvals/{workflow_id}/approve  Approve (or edit & approve) a HITL gate
POST   /api/v1/approvals/{workflow_id}/reject   Reject with mandatory rationale
GET    /api/v1/approvals/pending                Reviewer inbox queue
"""

from fastapi import APIRouter

router = APIRouter(prefix="/approvals", tags=["Approvals"])

# ---------------------------------------------------------------------------
# Phase 5/6: Full implementation
# ---------------------------------------------------------------------------

