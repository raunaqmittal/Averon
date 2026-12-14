"""
Approval API routes — Phase 7.

POST  /api/v1/approvals/{workflow_id}/approve   Approve (or edit & approve) a HITL gate
POST  /api/v1/approvals/{workflow_id}/reject    Reject with reason
GET   /api/v1/approvals/pending                 Reviewer inbox — all AWAITING_APPROVAL workflows
"""

import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from averon.api.dependencies import AppSettings, Graph
from averon.approval.approval_service import NotAwaitingApprovalError
from averon.orchestration.runner import apply_decision

router = APIRouter(prefix="/approvals", tags=["Approvals"])


class EditedArgs(BaseModel):
    """The only thing a reviewer may change. Totals are always recomputed server-side."""

    model_config = ConfigDict(extra="forbid")   # vendor_id, amount_usd, ... → 422

    quantity: float = Field(gt=0, le=1_000_000)


class ApproveBody(BaseModel):
    edited_args: EditedArgs | None = None   # Optional reviewer modification
    reviewer_note: str | None = None


class RejectBody(BaseModel):
    rejection_reason: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/pending")
async def list_pending_approvals(settings: AppSettings) -> dict:
    """
    Return all workflows currently paused at the HITL interrupt.
    Frontend uses this to build the approval queue.
    """
    # NOTE: without a persistent store index we can't enumerate all threads.
    # For the demo, the frontend passes the workflow_id it already has.
    # A production system would query workflow_runs WHERE status='AWAITING_APPROVAL'.
    return {"message": "Pass workflow_id directly to /approve or /reject", "pending": []}


@router.post("/{workflow_id}/approve", status_code=200)
async def approve_workflow(
    workflow_id: uuid.UUID,
    body: ApproveBody,
    settings: AppSettings,
    graph: Graph,
) -> dict:
    """
    Resume a paused workflow with an APPROVED decision.
    Optionally supply edited_args to modify the purchase order arguments.
    """
    decision = {
        "decision": "EDITED" if body.edited_args else "APPROVED",
        "edited_args": body.edited_args.model_dump() if body.edited_args else {},
        "reviewer_note": body.reviewer_note,
    }

    try:
        result = await apply_decision(graph, str(workflow_id), decision)
    except NotAwaitingApprovalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "workflow_id": str(workflow_id),
        "status": "APPROVED",
        "final_packet": result.get("final_packet") if isinstance(result, dict) else None,
    }


@router.post("/{workflow_id}/reject", status_code=200)
async def reject_workflow(
    workflow_id: uuid.UUID,
    body: RejectBody,
    settings: AppSettings,
    graph: Graph,
) -> dict:
    """Reject a pending workflow. No PO is created."""
    decision = {"decision": "REJECTED", "reviewer_note": body.rejection_reason}

    try:
        result = await apply_decision(graph, str(workflow_id), decision)
    except NotAwaitingApprovalError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "workflow_id": str(workflow_id),
        "status": "REJECTED",
        "final_packet": result.get("final_packet") if isinstance(result, dict) else None,
    }

