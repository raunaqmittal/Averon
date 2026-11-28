"""
Approval API routes — Phase 7.

POST  /api/v1/approvals/{workflow_id}/approve   Approve (or edit & approve) a HITL gate
POST  /api/v1/approvals/{workflow_id}/reject    Reject with reason
GET   /api/v1/approvals/pending                 Reviewer inbox — all AWAITING_APPROVAL workflows
"""

from fastapi import APIRouter, HTTPException
from langgraph.types import Command
from pydantic import BaseModel

from averon.api.dependencies import AppSettings
from averon.orchestration.graph import graph

router = APIRouter(prefix="/approvals", tags=["Approvals"])


class ApproveBody(BaseModel):
    edited_args: dict | None = None   # Optional reviewer modifications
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
    workflow_id: str,
    body: ApproveBody,
    settings: AppSettings,
) -> dict:
    """
    Resume a paused workflow with an APPROVED decision.
    Optionally supply edited_args to modify the purchase order arguments.
    """
    config = {"configurable": {"thread_id": workflow_id}, "recursion_limit": 15}

    # Update state with approval decision then resume
    updates = {
        "approval_decision": "EDITED" if body.edited_args else "APPROVED",
        "edited_args": body.edited_args or {},
        "reviewer_note": body.reviewer_note,
    }

    try:
        await graph.aupdate_state(config, updates)
        result = await graph.ainvoke(Command(resume=updates), config=config)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "workflow_id": workflow_id,
        "status": "APPROVED",
        "final_packet": result.get("final_packet") if isinstance(result, dict) else None,
    }


@router.post("/{workflow_id}/reject", status_code=200)
async def reject_workflow(
    workflow_id: str,
    body: RejectBody,
    settings: AppSettings,
) -> dict:
    """Reject a pending workflow. No PO is created."""
    config = {"configurable": {"thread_id": workflow_id}, "recursion_limit": 15}

    updates = {
        "approval_decision": "REJECTED",
        "reviewer_note": body.rejection_reason,
    }

    try:
        await graph.aupdate_state(config, updates)
        result = await graph.ainvoke(Command(resume=updates), config=config)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "workflow_id": workflow_id,
        "status": "REJECTED",
        "final_packet": result.get("final_packet") if isinstance(result, dict) else None,
    }

