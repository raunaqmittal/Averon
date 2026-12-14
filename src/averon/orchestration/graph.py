"""
LangGraph StateGraph assembly — Phase 5.

Wires all nodes, conditional edges, and durable checkpointing.

Usage (new run):
    result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": tid}})

Usage (HITL resume — Tier 1/2 pause at approval_gate_node):
    result = await resume_with_decision(graph, workflow_id, {"decision": "APPROVED"})

A reviewer EDIT (quantity only) does not go straight to the PO: apply_edit_node sets the
new quantity, then vendor/budget/total, verification and the risk engine all run again.
If the edit moved the request into a higher tier, it pauses for approval again.

Call setup_checkpointer() once at FastAPI startup (in lifespan).
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from averon.approval.approval_service import NotAwaitingApprovalError
from averon.orchestration.nodes import (
    apply_edit_node,
    approval_gate_node,
    executor_node,
    finalize_node,
    intake_node,
    planner_node,
    post_approval_node,
    retrieval_node,
    risk_node,
    verification_node,
)
from averon.orchestration.state import WorkflowState

# Node where Tier 1/2 workflows wait for a human
APPROVAL_NODE = "approval_gate_node"
DECISIONS = ("APPROVED", "EDITED", "REJECTED")
MAX_QUANTITY = 1_000_000


def validate_decision(decision: dict) -> None:
    """
    Raise ValueError unless this is a well-formed reviewer decision.
    A reviewer may change the QUANTITY only — never a price, amount, vendor or key.
    """
    kind = decision.get("decision")
    if kind not in DECISIONS:
        raise ValueError(f"Invalid approval decision: {kind!r}")

    edits = decision.get("edited_args") or {}
    if kind != "EDITED":
        if edits:
            raise ValueError("edited_args are only allowed with an EDITED decision")
        return

    error = f"An edit must contain only 'quantity', a number above 0 and at most {MAX_QUANTITY:,}"
    quantity = edits.get("quantity")
    if set(edits) != {"quantity"}:
        raise ValueError(error)
    if isinstance(quantity, bool) or not isinstance(quantity, int | float):
        raise ValueError(error)
    if not 0 < quantity <= MAX_QUANTITY:   # also rejects NaN
        raise ValueError(error)


# ---------------------------------------------------------------------------
# Conditional edges. These read values set by pure-Python code only
# (extractor's mandatory-field check, RiskEngine) — never an LLM's opinion.
# ---------------------------------------------------------------------------

def _route_after_intake(state: WorkflowState) -> str:
    """Mandatory fields missing → stop and ask the requester. Otherwise plan."""
    if (state.get("extracted_request") or {}).get("missing_fields"):
        return "finalize_node"
    return "planner_node"


def _route_after_risk(state: WorkflowState) -> str:
    """
    Blocked by policy → finish (rejected), no human asked.
    Tier 0 → straight to the PO node.
    Reviewer's edit re-checked and still within what they approved → PO node.
    Otherwise → wait for a human. (After an edit that raised the tier, risk_node
    clears the decision, so this is where the workflow waits again.)
    """
    if state.get("blocked_reason"):
        return "finalize_node"
    if state.get("risk_tier") == "TIER_0":
        return "post_approval_node"
    if state.get("approval_decision") == "EDITED":
        return "post_approval_node"
    return "wait_for_approval"


def _route_after_approval(state: WorkflowState) -> str:
    """After the human decides: rejected → finalize, edited → re-run the checks,
    approved → run mutating tools."""
    if state.get("approval_decision") == "REJECTED":
        return "finalize_node"
    if state.get("approval_decision") == "EDITED":
        return "apply_edit_node"
    return "post_approval_node"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_graph(checkpointer=None):  # noqa: ANN001
    """Build and return the compiled StateGraph. Pass a checkpointer to make it durable."""
    builder = StateGraph(WorkflowState)

    # Register nodes
    builder.add_node("intake_node", intake_node)
    builder.add_node("planner_node", planner_node)
    builder.add_node("retrieval_node", retrieval_node)
    builder.add_node("executor_node", executor_node)
    builder.add_node("verification_node", verification_node)
    builder.add_node("risk_node", risk_node)
    builder.add_node(APPROVAL_NODE, approval_gate_node)
    builder.add_node("apply_edit_node", apply_edit_node)
    builder.add_node("post_approval_node", post_approval_node)
    builder.add_node("finalize_node", finalize_node)

    # Linear edges
    builder.add_edge(START, "intake_node")
    builder.add_conditional_edges(
        "intake_node",
        _route_after_intake,
        {"planner_node": "planner_node", "finalize_node": "finalize_node"},
    )
    builder.add_edge("planner_node", "retrieval_node")
    builder.add_edge("retrieval_node", "executor_node")
    builder.add_edge("executor_node", "verification_node")
    builder.add_edge("verification_node", "risk_node")

    # Conditional: Tier 0 auto-approve vs HITL pause
    builder.add_conditional_edges(
        "risk_node",
        _route_after_risk,
        {
            "post_approval_node": "post_approval_node",
            "wait_for_approval": APPROVAL_NODE,
            "finalize_node": "finalize_node",
        },
    )

    # After the human decides: approved → mutating tools, rejected → straight to finalize,
    # edited → apply the edit and run executor → verification → risk again
    builder.add_conditional_edges(
        APPROVAL_NODE,
        _route_after_approval,
        {
            "post_approval_node": "post_approval_node",
            "finalize_node": "finalize_node",
            "apply_edit_node": "apply_edit_node",
        },
    )
    builder.add_edge("apply_edit_node", "executor_node")

    # post_approval (mutating tools) → finalize
    builder.add_edge("post_approval_node", "finalize_node")
    builder.add_edge("finalize_node", END)

    return builder.compile(checkpointer=checkpointer)


# ---------------------------------------------------------------------------
# HITL resume
# ---------------------------------------------------------------------------

async def resume_with_decision(graph, workflow_id: str, decision: dict) -> dict:  # noqa: ANN001
    """
    Resume a workflow paused at the approval gate.

    decision: {"decision": "APPROVED" | "EDITED" | "REJECTED",
               "reviewer_note": str | None, "edited_args": dict | None}

    Raises NotAwaitingApprovalError if the workflow is not paused there (unknown id,
    still running, or already decided) — so a decision can never be applied twice.
    Raises ValueError for an unknown decision or an invalid edit.
    """
    # Validate BEFORE resuming: LangGraph saves the resume value, so a bad value that
    # reached the gate node would be replayed on every later attempt.
    validate_decision(decision)

    config = {"configurable": {"thread_id": workflow_id}, "recursion_limit": 15}
    state = await graph.aget_state(config)
    if APPROVAL_NODE not in state.next:
        raise NotAwaitingApprovalError(f"Workflow {workflow_id} is not awaiting approval")
    return await graph.ainvoke(Command(resume=decision), config)


# ---------------------------------------------------------------------------
# Checkpointer setup (call once at startup)
# ---------------------------------------------------------------------------

async def setup_checkpointer():
    """
    Open a small connection pool for LangGraph checkpoints and create its tables.
    Call once in the FastAPI lifespan. Returns (graph, pool) — close the pool at shutdown.
    """
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from averon.config import get_settings

    # The saver needs autocommit + dict rows. prepare_threshold=None keeps it
    # compatible with Neon's PgBouncer pooled URL (no server-side prepared statements).
    pool = AsyncConnectionPool(
        conninfo=get_settings().neon_pool_url,
        min_size=1,
        max_size=2,   # keep small: Render Free has 512 MB RAM
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=10.0)

    saver = AsyncPostgresSaver(pool)
    await saver.setup()   # creates the checkpoint tables if they don't exist (safe to re-run)

    return build_graph(saver), pool


# Module-level graph (no checkpointer — unit tests only; the API uses app.state.graph)
graph = build_graph()
