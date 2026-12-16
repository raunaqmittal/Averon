"""
Approval API routes — reviewers only (MANAGER / FINANCE / ADMIN).

POST  /api/v1/approvals/{workflow_id}/approve   Approve (or edit quantity & approve)
POST  /api/v1/approvals/{workflow_id}/reject    Reject with reason
GET   /api/v1/approvals/pending                 Reviewer inbox: requests you may decide

Responses: 401 no/invalid key · 403 role may not decide this request (or it is your own)
           409 workflow is not awaiting approval · 400 invalid decision
"""

import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from averon.api.dependencies import AppSettings, Graph, Reviewer
from averon.api.middleware import User, reviewer
from averon.approval.approval_service import (
    ApprovalService,
    NotAuthorizedError,
    NotAwaitingApprovalError,
    UnknownDemoWorkflow,
)
from averon.orchestration.graph import validate_decision
from averon.orchestration.runner import apply_decision

# Auth is on the ROUTER: every route added here is reviewer-only by default.
# Which reviewer may decide which request is checked in ApprovalService.decide().
router = APIRouter(prefix="/approvals", tags=["Approvals"], dependencies=[Depends(reviewer)])


class EditedArgs(BaseModel):
    """The only thing a reviewer may change. Totals are always recomputed server-side."""

    model_config = ConfigDict(extra="forbid")   # vendor_id, amount_usd, ... → 422

    quantity: float = Field(gt=0, le=1_000_000)


class ApproveBody(BaseModel):
    edited_args: EditedArgs | None = None   # Optional reviewer modification
    reviewer_note: str | None = Field(default=None, max_length=1000)


class RejectBody(BaseModel):
    rejection_reason: str = Field(min_length=1, max_length=1000)


async def _decide(graph, workflow_id: uuid.UUID, decision: dict, user: User) -> dict:  # noqa: ANN001
    """Apply a reviewer decision, turning known failures into safe HTTP errors."""
    try:
        validate_decision(decision)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc   # our own safe text

    try:
        result = await apply_decision(graph, str(workflow_id), decision, asdict(user))
    except UnknownDemoWorkflow as exc:
        raise HTTPException(status_code=404, detail="Workflow not found.") from exc
    except NotAwaitingApprovalError as exc:
        raise HTTPException(status_code=409, detail="Workflow is not awaiting approval.") from exc
    except NotAuthorizedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    # Anything else is unexpected: it goes to the global handler (logged, generic 500 body)

    return {
        "workflow_id": str(workflow_id),
        "status": decision["decision"],
        "final_packet": result.get("final_packet"),
    }


@router.get("/pending")
async def list_pending_approvals(settings: AppSettings, user: Reviewer) -> dict:
    """Reviewer inbox: open requests this reviewer's role may decide, minus their own."""
    return {"pending": await ApprovalService().pending_for(asdict(user))}


@router.post("/{workflow_id}/approve", status_code=200)
async def approve_workflow(
    workflow_id: uuid.UUID,
    body: ApproveBody,
    settings: AppSettings,
    graph: Graph,
    user: Reviewer,
) -> dict:
    """
    Resume a paused workflow with an APPROVED decision.
    Optionally supply edited_args={"quantity": n}; every check is then re-run.
    """
    decision = {
        "decision": "EDITED" if body.edited_args else "APPROVED",
        "edited_args": body.edited_args.model_dump() if body.edited_args else {},
        "reviewer_note": body.reviewer_note,
    }
    return await _decide(graph, workflow_id, decision, user)


@router.post("/{workflow_id}/reject", status_code=200)
async def reject_workflow(
    workflow_id: uuid.UUID,
    body: RejectBody,
    settings: AppSettings,
    graph: Graph,
    user: Reviewer,
) -> dict:
    """Reject a pending workflow. No PO is created."""
    decision = {"decision": "REJECTED", "reviewer_note": body.rejection_reason}
    return await _decide(graph, workflow_id, decision, user)
