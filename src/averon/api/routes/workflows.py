"""
Workflow API routes — Phase 7.

POST  /api/v1/workflows           Submit new procurement request → 202 + workflow_id
GET   /api/v1/workflows/{id}      Full ProcurementDecisionPacket
GET   /api/v1/workflows/{id}/status   Lightweight status check
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException

from averon.api.dependencies import AppSettings, Graph
from averon.orchestration.state import WorkflowState
from averon.schemas.request import WorkflowRequest

router = APIRouter(prefix="/workflows", tags=["Workflows"])


# ---------------------------------------------------------------------------
# Background task: run the LangGraph workflow
# ---------------------------------------------------------------------------

async def _run_workflow(graph: Any, workflow_id: str, request: WorkflowRequest) -> None:
    """Run the LangGraph graph in the background and persist the result."""
    initial_state: WorkflowState = {
        "workflow_id": workflow_id,
        "thread_id": workflow_id,
        "user_id": None,
        "raw_request": request.request_text,
        "department": request.department,
        "extracted_request": None,
        "execution_plan": None,
        "retrieval_results": [],
        "policy_conflict_detected": False,
        "tool_results": {},
        "verification_report": None,
        "risk_tier": None,
        "risk_reasons": [],
        "approval_id": None,
        "approval_decision": None,
        "edited_args": None,
        "reviewer_note": None,
        "final_packet": None,
        "terminal_status": None,
        "total_tokens": 0,
        "error": None,
    }
    import contextlib
    config = {"configurable": {"thread_id": workflow_id}, "recursion_limit": 15}
    with contextlib.suppress(Exception):
        await graph.ainvoke(initial_state, config=config)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("", status_code=202)
async def submit_workflow(
    request: WorkflowRequest,
    background_tasks: BackgroundTasks,
    settings: AppSettings,
    graph: Graph,
) -> dict:
    """
    Submit a new procurement request.
    Returns 202 Accepted with a workflow_id — poll GET /workflows/{id}/status.
    """
    workflow_id = str(uuid.uuid4())
    background_tasks.add_task(_run_workflow, graph, workflow_id, request)
    return {
        "workflow_id": workflow_id,
        "status": "RUNNING",
        "message": "Workflow started. Poll /status for updates.",
        "submitted_at": datetime.utcnow().isoformat(),
    }


@router.get("/{workflow_id}/status")
async def get_workflow_status(workflow_id: str, settings: AppSettings, graph: Graph) -> dict:
    """
    Lightweight status check — returns current terminal_status from graph state.
    Frontend polls this every 2s while status is RUNNING.
    """
    config = {"configurable": {"thread_id": workflow_id}}
    try:
        state = await graph.aget_state(config)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Workflow not found: {exc}") from exc

    if not state or not state.values:
        return {"workflow_id": workflow_id, "status": "RUNNING"}

    values = state.values
    terminal = values.get("terminal_status")
    risk_tier = values.get("risk_tier")

    # Waiting for human approval
    if state.next and "post_approval_node" in state.next:
        return {
            "workflow_id": workflow_id,
            "status": "AWAITING_APPROVAL",
            "risk_tier": risk_tier,
            "risk_reasons": values.get("risk_reasons", []),
        }

    return {
        "workflow_id": workflow_id,
        "status": terminal or "RUNNING",
        "risk_tier": risk_tier,
    }


@router.get("/{workflow_id}")
async def get_workflow_result(workflow_id: str, settings: AppSettings, graph: Graph) -> dict:
    """
    Return the full ProcurementDecisionPacket for a completed workflow.
    Returns 404 if not found, 202 if still running.
    """
    config = {"configurable": {"thread_id": workflow_id}}
    try:
        state = await graph.aget_state(config)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Workflow not found: {exc}") from exc

    if not state or not state.values:
        raise HTTPException(status_code=202, detail="Workflow is still running")

    values = state.values
    packet = values.get("final_packet")
    if not packet:
        raise HTTPException(status_code=202, detail="Workflow is still running")

    return packet

