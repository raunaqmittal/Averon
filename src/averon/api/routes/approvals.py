"""
Approval API routes — reviewers only (MANAGER / FINANCE / ADMIN).

POST  /api/v1/approvals/{workflow_id}/preview   Cost and warnings for another quantity (no writes)
POST  /api/v1/approvals/{workflow_id}/approve   Approve (or edit quantity & approve)
POST  /api/v1/approvals/{workflow_id}/reject    Reject with reason
GET   /api/v1/approvals/pending                 Reviewer inbox: requests you may decide

Responses: 401 no/invalid key · 403 role may not decide this request (or it is your own)
           409 not awaiting approval, or changed since it was loaded · 400 invalid decision

`revision` (from GET /workflows/{id}/status) ties a preview or decision to the version of
the request the reviewer saw. It is optional, for clients that do not track it.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from averon.api.dependencies import AppSettings, Graph, Reviewer
from averon.api.middleware import User, reviewer
from averon.approval.approval_service import (
    ApprovalExpiredError,
    ApprovalService,
    NotAuthorizedError,
    NotAwaitingApprovalError,
    RevisionChangedError,
    UnknownDemoWorkflow,
)
from averon.orchestration.graph import validate_decision
from averon.orchestration.runner import apply_decision, preview_edit

# Auth is on the ROUTER: every route added here is reviewer-only by default.
# Which reviewer may decide which request is checked in ApprovalService.decide().
router = APIRouter(prefix="/approvals", tags=["Approvals"], dependencies=[Depends(reviewer)])


class EditedArgs(BaseModel):
    """The only thing a reviewer may change. Totals are always recomputed server-side."""

    model_config = ConfigDict(extra="forbid")   # vendor_id, amount_usd, ... → 422

    quantity: float = Field(gt=0, le=1_000_000)


class PreviewBody(EditedArgs):
    revision: datetime | None = None


class ApproveBody(BaseModel):
    edited_args: EditedArgs | None = None   # Optional reviewer modification
    reviewer_note: str | None = Field(default=None, max_length=1000)
    revision: datetime | None = None


class RejectBody(BaseModel):
    rejection_reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    revision: datetime | None = None


@contextmanager
def _safe_errors() -> Iterator[None]:
    """Known approval failures as safe HTTP errors. Anything else reaches the global handler."""
    try:
        yield
    except UnknownDemoWorkflow as exc:
        raise HTTPException(status_code=404, detail="Workflow not found.") from exc
    except RevisionChangedError as exc:
        raise HTTPException(
            status_code=409, detail="This request changed after you opened it. Review it again."
        ) from exc
    except ApprovalExpiredError as exc:
        raise HTTPException(
            status_code=409, detail="The time to decide this request has passed."
        ) from exc
    except NotAwaitingApprovalError as exc:
        raise HTTPException(status_code=409, detail="Workflow is not awaiting approval.") from exc
    except NotAuthorizedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


async def _decide(graph, workflow_id: uuid.UUID, decision: dict, user: User,  # noqa: ANN001
                  revision: datetime | None) -> dict:
    """Apply a reviewer decision. An approval does not guarantee an order: `workflow_status`
    says what happened next (AWAITING_APPROVAL again if an edit raised the tier)."""
    try:
        validate_decision(decision)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc   # our own safe text

    with _safe_errors():
        result = await apply_decision(graph, str(workflow_id), decision, asdict(user), revision)

    return {
        "workflow_id": str(workflow_id),
        "status": decision["decision"],
        "decision": decision["decision"],
        "workflow_status": result.get("terminal_status") or "AWAITING_APPROVAL",
        "final_packet": result.get("final_packet"),
    }


@router.get("/pending")
async def list_pending_approvals(settings: AppSettings, user: Reviewer) -> dict:
    """Reviewer inbox: open requests this reviewer's role may decide, minus their own."""
    service = ApprovalService()
    await service.expire_overdue()
    return {"pending": await service.pending_for(asdict(user))}


@router.post("/{workflow_id}/preview")
async def preview_workflow(
    workflow_id: uuid.UUID, body: PreviewBody, graph: Graph, user: Reviewer
) -> dict:
    """Original and proposed totals for a quantity. Same checks as approving; writes nothing."""
    with _safe_errors():
        return await preview_edit(
            graph, str(workflow_id), body.quantity, asdict(user), body.revision
        )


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
    return await _decide(graph, workflow_id, decision, user, body.revision)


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
    return await _decide(graph, workflow_id, decision, user, body.revision)
