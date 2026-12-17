"""
Workflow API routes.

POST  /api/v1/workflows               Submit new procurement request → 202 + workflow_id
GET   /api/v1/workflows               List workflows (paged, optional status filter)
GET   /api/v1/workflows/stats         Counts and averages — reviewers only
GET   /api/v1/workflows/{id}          Full ProcurementDecisionPacket
GET   /api/v1/workflows/{id}/status   Lightweight status check
GET   /api/v1/workflows/{id}/trace    Tool steps + audit timeline (redacted)
GET   /api/v1/workflows/{id}/evidence Verification report + cited policy passages

Status and results are read from the workflow_runs table (durable), not from memory.

All routes require authentication. A REQUESTER sees only their own workflows.
Reviewers see all workflows within their workspace.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query

from averon.api.dependencies import AppSettings, CurrentUser, Graph, Reviewer
from averon.api.middleware import REVIEWER_ROLES, User, current_user
from averon.approval.approval_service import ApprovalService, refusal
from averon.db import workflow_store as store
from averon.orchestration.runner import current_stage, read_evidence, run_workflow
from averon.schemas.decision import WorkflowStatus
from averon.schemas.request import WorkflowRequest

# Auth is on the ROUTER: every route added here needs a valid API key by default.
router = APIRouter(
    prefix="/workflows", tags=["Workflows"], dependencies=[Depends(current_user)]
)


async def _visible_run(workflow_id: uuid.UUID, user: User) -> dict:
    """Load a run the user may see. Unknown and not-yours both give 404 (no id probing)."""
    await ApprovalService().expire_overdue()
    run = await store.get_run(str(workflow_id), user.demo_session_id)
    if run is None or (user.role not in REVIEWER_ROLES and run["user_id"] != user.id):
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return run


@router.post("", status_code=202)
async def submit_workflow(
    request: WorkflowRequest,
    background_tasks: BackgroundTasks,
    graph: Graph,
    user: CurrentUser,
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
) -> dict:
    """
    Submit a new procurement request.
    Returns 202 Accepted with a workflow_id — poll GET /workflows/{id}/status.

    Send an Idempotency-Key header to make retries safe: a repeated key returns the
    original workflow instead of starting a second one. Keys are per user.
    """
    if user.demo_session_id and user.role != "REQUESTER":
        raise HTTPException(403, "Switch to Requester to submit a demo purchase.")

    workflow_id = str(uuid.uuid4())
    key = f"{user.id}:{idempotency_key}" if idempotency_key else workflow_id

    # The workflow_runs row is written BEFORE the graph starts: tool records,
    # approval requests and purchase orders all reference it.
    owner_id = await store.create_run(
        workflow_id, request.request_text, key, user_id=user.id,
        demo_session_id=user.demo_session_id, generation=user.generation,
    )
    if owner_id != workflow_id:
        return {
            "workflow_id": owner_id,
            "status": "DUPLICATE",
            "message": "This Idempotency-Key was already used. Returning the original workflow.",
        }

    background_tasks.add_task(
        run_workflow, graph, workflow_id, request.request_text, request.department
    )
    return {
        "workflow_id": workflow_id,
        "status": "RUNNING",
        "message": "Workflow started. Poll /status for updates.",
        "submitted_at": datetime.utcnow().isoformat(),
    }


# The two fixed GET paths are declared BEFORE /{workflow_id}, so "stats" is never
# read as a workflow id.

@router.get("")
async def list_workflows(
    user: CurrentUser,
    status: WorkflowStatus | Literal["RUNNING"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """One page of workflows, newest first. A REQUESTER gets only their own."""
    await ApprovalService().expire_overdue()
    owner = None if user.role in REVIEWER_ROLES else user.id
    return await store.list_runs(owner, status, limit, offset, user.demo_session_id)


@router.get("/stats")
async def workflow_stats(user: Reviewer) -> dict:
    """Counts by status and tier, average ERS and latency, total tokens. Reviewers only."""
    await ApprovalService().expire_overdue()
    return await store.get_stats(user.demo_session_id)


@router.get("/{workflow_id}/trace")
async def get_workflow_trace(workflow_id: uuid.UUID, user: CurrentUser) -> dict:
    """
    Tool steps and audit timeline of one workflow, oldest first (same access as detail).
    Only reviewers get the cost center's budget figures.
    """
    run = await _visible_run(workflow_id, user)
    return await store.get_trace(
        str(workflow_id), run["status"], reviewer=user.role in REVIEWER_ROLES
    )


@router.get("/{workflow_id}/evidence")
async def get_workflow_evidence(workflow_id: uuid.UUID, graph: Graph, user: CurrentUser) -> dict:
    """The claims, what was verified and the policy passages used (same access as detail).
    Available while a request waits for approval, so a reviewer sees it before deciding."""
    run = await _visible_run(workflow_id, user)
    if run["status"] == "RUNNING":
        raise HTTPException(status_code=202, detail="Workflow has not stopped yet.")
    return await read_evidence(graph, str(workflow_id))


@router.get("/{workflow_id}/status")
async def get_workflow_status(workflow_id: uuid.UUID, graph: Graph, user: CurrentUser) -> dict:
    """
    Lightweight status check. Frontend polls this while status is RUNNING.

    `approval` is set while a decision is open. Its `revision` goes back with a preview or
    decision. The request text is returned only to the person who wrote it.
    """
    run = await _visible_run(workflow_id, user)
    approval = run["approval"]
    if approval:
        approval = {
            **approval,
            "revision": approval["due_at"],
            "can_review": refusal(
                user.id, user.role, approval["required_role"], run["user_id"]) is None,
        }

    return {
        "workflow_id": str(workflow_id),
        "status": run["status"],
        "risk_tier": run["risk_tier"],
        "risk_reasons": run["risk_reasons"],
        "summary": run["summary"],
        "approval": approval,
        "decision": run["decision"],
        "po_number": run["po_number"],
        "has_packet": bool(run["final_packet"]),
        "running_for_s": run["running_for_s"],
        "stage": await current_stage(graph, str(workflow_id))
        if run["status"] == "RUNNING" else None,
        "request_text": run["raw_request"] if run["user_id"] == user.id else None,
    }


@router.get("/{workflow_id}")
async def get_workflow_result(
    workflow_id: uuid.UUID, settings: AppSettings, user: CurrentUser
) -> dict:
    """
    Return the full ProcurementDecisionPacket for a finished workflow.
    Returns 404 if not found, 202 if it has no packet yet (running or awaiting approval).
    """
    run = await _visible_run(workflow_id, user)
    if not run["final_packet"]:
        raise HTTPException(status_code=202, detail="Workflow has not finished yet.")

    return run["final_packet"]
