"""
LangGraph StateGraph assembly — Phase 5.

Wires all nodes, conditional edges, and durable checkpointing.

Usage (new run):
    result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": tid}})

Usage (HITL resume — Tier 1/2 pause at approval_gate_node):
    result = await resume_with_decision(graph, workflow_id, {"decision": "APPROVED"})

Call setup_checkpointer() once at FastAPI startup (in lifespan).
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from averon.approval.approval_service import NotAwaitingApprovalError
from averon.orchestration.nodes import (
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
    """Tier 0 → straight to the PO node. Tier 1/2 → wait for a human."""
    if state.get("risk_tier") == "TIER_0":
        return "post_approval_node"
    return "wait_for_approval"


def _route_after_approval(state: WorkflowState) -> str:
    """After human decision: rejected → finalize directly, else run mutating tools."""
    if state.get("approval_decision") == "REJECTED":
        return "finalize_node"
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
        {"post_approval_node": "post_approval_node", "wait_for_approval": APPROVAL_NODE},
    )

    # After the human decides: approved → mutating tools, rejected → straight to finalize
    builder.add_conditional_edges(
        APPROVAL_NODE,
        _route_after_approval,
        {"post_approval_node": "post_approval_node", "finalize_node": "finalize_node"},
    )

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
    Raises ValueError for an unknown decision.
    """
    # Validate BEFORE resuming: LangGraph saves the resume value, so a bad value that
    # reached the gate node would be replayed on every later attempt.
    if decision.get("decision") not in DECISIONS:
        raise ValueError(f"Invalid approval decision: {decision.get('decision')!r}")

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
