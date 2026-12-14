"""
Workflow API routes.

POST  /api/v1/workflows               Submit new procurement request → 202 + workflow_id
GET   /api/v1/workflows/{id}          Full ProcurementDecisionPacket
GET   /api/v1/workflows/{id}/status   Lightweight status check

Status and results are read from the workflow_runs table (durable), not from memory.

All routes need a valid API key. A REQUESTER sees only their own workflows;
reviewers (MANAGER / FINANCE / ADMIN) see all of them.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException

from averon.api.dependencies import AppSettings, CurrentUser, Graph
from averon.api.middleware import REVIEWER_ROLES, User, current_user
from averon.db import workflow_store as store
from averon.orchestration.runner import run_workflow
from averon.schemas.request import WorkflowRequest

# Auth is on the ROUTER: every route added here needs a valid API key by default.
router = APIRouter(
    prefix="/workflows", tags=["Workflows"], dependencies=[Depends(current_user)]
)


async def _visible_run(workflow_id: uuid.UUID, user: User) -> dict:
    """Load a run the user may see. Unknown and not-yours both give 404 (no id probing)."""
    run = await store.get_run(str(workflow_id))
    if run is None or (user.role not in REVIEWER_ROLES and run["user_id"] != user.id):
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return run


@router.post("", status_code=202)
async def submit_workflow(
    request: WorkflowRequest,
    background_tasks: BackgroundTasks,
    settings: AppSettings,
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
    # Rate limit per user — protects the shared free-tier LLM quota
    last_hour, last_day = await store.count_recent_runs(user.id)
    if last_hour >= settings.max_workflows_per_hour or last_day >= settings.max_workflows_per_day:
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit reached ({settings.max_workflows_per_hour} requests per hour, "
                   f"{settings.max_workflows_per_day} per day). Try again later.",
        )

    workflow_id = str(uuid.uuid4())
    key = f"{user.id}:{idempotency_key}" if idempotency_key else workflow_id

    # The workflow_runs row is written BEFORE the graph starts: tool records,
    # approval requests and purchase orders all reference it.
    owner_id = await store.create_run(workflow_id, request.request_text, key, user_id=user.id)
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


@router.get("/{workflow_id}/status")
async def get_workflow_status(
    workflow_id: uuid.UUID, settings: AppSettings, user: CurrentUser
) -> dict:
    """Lightweight status check. Frontend polls this while status is RUNNING."""
    run = await _visible_run(workflow_id, user)

    return {
        "workflow_id": str(workflow_id),
        "status": run["status"],
        "risk_tier": run["risk_tier"],
        "risk_reasons": run["risk_reasons"],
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
