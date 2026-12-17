"""
Workflow runner — runs the graph and keeps the database records in step with it.

  run_workflow()    start a new workflow (workflow_runs row must already exist)
  current_stage()   which step a running workflow is on
  read_evidence()   verification and policy passages of a stopped workflow
  preview_edit()    what a different quantity would cost — writes nothing
  apply_decision()  record a reviewer's decision, then resume the paused workflow
  recover_runs()    at startup: finish or fail anything a crash left as RUNNING

Errors are never swallowed: a graph failure is recorded as FAILED with the reason,
and a database failure while recording is raised (and repaired by recover_runs).
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime

from langsmith import tracing_context

from averon.approval.approval_service import ApprovalService
from averon.db import demo
from averon.db import workflow_store as store
from averon.db.pool import get_connection
from averon.orchestration.graph import APPROVAL_NODE, resume_with_decision, validate_decision
from averon.orchestration.nodes import preview_quantity, review_evidence
from averon.orchestration.state import WorkflowState

logger = logging.getLogger(__name__)

_approvals = ApprovalService()


@asynccontextmanager
async def execution_scope(workflow_id: str) -> AsyncIterator[str | None]:
    """Rebind from durable ownership on every entry, including process recovery."""
    async with get_connection() as conn, conn.cursor() as cur:
        user_id, sid = await store.workflow_owner(cur, workflow_id)
    token = demo.current_demo_run.set(workflow_id if sid else None)
    try:
        with tracing_context(enabled=False) if sid else nullcontext():
            yield user_id
    finally:
        demo.current_demo_run.reset(token)


def _config(workflow_id: str) -> dict:
    return {"configurable": {"thread_id": workflow_id}, "recursion_limit": 15}


async def _sync(graph, workflow_id: str) -> dict:  # noqa: ANN001
    """Copy the graph's current outcome into the database. Returns the state values."""
    state = await graph.aget_state(_config(workflow_id))
    await store.sync_run(workflow_id, state.values, paused=APPROVAL_NODE in state.next)
    return state.values


async def _failed(graph, workflow_id: str, reason: str) -> bool:  # noqa: ANN001
    """
    The graph stopped with an error. If the order was already committed, finish from the last
    checkpoint instead: creating an order is idempotent, so this cannot buy twice.
    Returns True if the workflow is recorded as failed.
    """
    if await store.has_order(workflow_id):
        try:
            async with execution_scope(workflow_id):
                await graph.ainvoke(None, config=_config(workflow_id))
            return False
        except Exception:
            logger.exception("Could not finish after the order", extra={"workflow_id": workflow_id})
    await store.mark_failed(workflow_id, reason)
    return True


async def run_workflow(graph, workflow_id: str, request_text: str, department: str | None) -> None:  # noqa: ANN001
    """Run a new workflow until it ends or pauses for approval, then record the outcome."""
    initial_state: WorkflowState = {
        "workflow_id": workflow_id,
        "thread_id": workflow_id,
        "user_id": None,
        "raw_request": request_text,
        "department": department,
        "injection_screen": None,
        "extracted_request": None,
        "execution_plan": None,
        "plan_fallback_reason": None,
        "retrieval_results": [],
        "policy_conflict_detected": False,
        "retrieval_error": None,
        "tool_results": {},
        "total_usd": None,
        "fx_rate": None,
        "verification_report": None,
        "risk_tier": None,
        "risk_reasons": [],
        "blocked_reason": None,
        "approval_id": None,
        "approval_decision": None,
        "edited_args": None,
        "reviewer_note": None,
        "reviewer_id": None,
        "original_quantity": None,
        "original_total_usd": None,
        "last_edit": None,
        "final_packet": None,
        "terminal_status": None,
        "total_tokens": 0,
        "error": None,
    }
    try:
        async with execution_scope(workflow_id) as user_id:
            initial_state["user_id"] = user_id
            await graph.ainvoke(initial_state, config=_config(workflow_id))
    except Exception as exc:
        logger.exception("Workflow run failed", extra={"workflow_id": workflow_id})
        if await _failed(graph, workflow_id, f"{type(exc).__name__}: {exc}"):
            return

    await _sync(graph, workflow_id)


# Graph node → the step shown to people while a workflow runs
_STAGES = {
    "intake_node": "READ", "planner_node": "PLAN", "retrieval_node": "POLICY",
    "apply_edit_node": "CHECKS", "executor_node": "CHECKS", "verification_node": "VERIFY",
    "risk_node": "DECIDE", "post_approval_node": "DECIDE", "finalize_node": "DECIDE",
}


async def current_stage(graph, workflow_id: str) -> str | None:  # noqa: ANN001
    """The step running now, read from the latest checkpoint. None if it is not known."""
    try:
        state = await graph.aget_state(_config(workflow_id))
    except Exception as exc:   # progress is a nicety: the status itself must still be returned
        logger.warning("Could not read workflow progress", extra={"error": str(exc)})
        return None
    return next((_STAGES[node] for node in state.next if node in _STAGES), None)


async def read_evidence(graph, workflow_id: str) -> dict:  # noqa: ANN001
    """What was verified and which policy passages were used, before or after a decision."""
    values = (await graph.aget_state(_config(workflow_id))).values
    report = values.get("verification_report")
    citations, verification = review_evidence(values)
    return {
        "claims": (report or {}).get("claims") or [],
        "verification": verification.model_dump(mode="json") if report else None,
        "policy_citations": [c.model_dump(mode="json") for c in citations],
    }


async def preview_edit(graph, workflow_id: str, quantity: float, reviewer: dict,  # noqa: ANN001
                       revision: datetime | None) -> dict:
    """Preview a quantity on a paused request, for a reviewer who may decide it."""
    await _approvals.check(workflow_id, reviewer, revision)
    state = await graph.aget_state(_config(workflow_id))
    return await preview_quantity(state.values, quantity)


async def apply_decision(graph, workflow_id: str, decision: dict, reviewer: dict,  # noqa: ANN001
                         revision: datetime | None = None) -> dict:
    """
    Record a reviewer's decision and resume the workflow. Returns the final state values.

    reviewer: {"id", "email", "role"} of the authenticated user making the decision.

    Raises ValueError for an invalid decision or edit, NotAwaitingApprovalError if the
    workflow is not waiting for one (this is what stops double approvals), and
    NotAuthorizedError if this reviewer may not decide this request.
    """
    validate_decision(decision)
    decision = {**decision, "reviewer_id": reviewer["id"]}

    # Row-locked: checks the reviewer's authority, and only one caller gets past here
    await _approvals.decide(workflow_id, decision, reviewer, revision)

    try:
        async with execution_scope(workflow_id):
            await resume_with_decision(graph, workflow_id, decision)
    except Exception as exc:
        logger.exception("Resume after approval failed", extra={"workflow_id": workflow_id})
        if await _failed(graph, workflow_id, f"{type(exc).__name__}: {exc}"):
            raise

    return await _sync(graph, workflow_id)


def _already_applied(decision: dict, values: dict) -> bool:
    """True if this edit ran, raised the tier and paused again before that was recorded.
    Applying it a second time would approve an amount its reviewer may not approve."""
    edit = values.get("last_edit") or {}
    return (decision["decision"] == "EDITED" and bool(edit.get("reapproval_required"))
            and (decision["edited_args"] or {}).get("quantity") == edit.get("to_quantity"))


async def recover_runs(graph) -> None:  # noqa: ANN001
    """
    Repair workflows a crash left as RUNNING, using the checkpoint as the truth:
      - decision recorded but graph still paused → apply the decision now, unless it is the
        edit that caused this pause (then record the new pause)
      - graph already ended or paused            → record that outcome
      - graph stopped mid-run                    → finish it if the order exists, else FAILED
    """
    for workflow_id in await store.running_ids():
        state = await graph.aget_state(_config(workflow_id))
        paused = APPROVAL_NODE in state.next
        decision = await _approvals.decided(workflow_id) if paused else None

        if decision and not _already_applied(decision, state.values):
            async with execution_scope(workflow_id):
                await resume_with_decision(graph, workflow_id, decision)
            await _sync(graph, workflow_id)
        elif paused or state.values.get("terminal_status"):
            await _sync(graph, workflow_id)
        else:
            reason = "Interrupted by a restart before it finished"
            if not await _failed(graph, workflow_id, reason):
                await _sync(graph, workflow_id)
        logger.warning("Recovered unfinished workflow", extra={"workflow_id": workflow_id})
