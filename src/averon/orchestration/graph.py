"""
LangGraph StateGraph assembly — Phase 5.

Wires all nodes, conditional edges, and durable checkpointing.

Usage (new run):
    result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": tid}})

Usage (HITL resume):
    from langgraph.types import Command
    result = await graph.ainvoke(
        Command(resume={"decision": "APPROVED"}),
        config={"configurable": {"thread_id": tid}},
    )

Call setup_checkpointer() once at FastAPI startup (in lifespan).
"""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from averon.orchestration.nodes import (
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

# ---------------------------------------------------------------------------
# Conditional edge: after risk_node decide auto-approve vs HITL pause
# ---------------------------------------------------------------------------

def _route_after_risk(state: WorkflowState) -> str:
    """Tier 0 → auto-finalize. Tier 1/2 → interrupt (wait for human)."""
    if state.get("risk_tier") == "TIER_0":
        return "finalize_node"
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
    builder.add_node("post_approval_node", post_approval_node)
    builder.add_node("finalize_node", finalize_node)

    # Linear edges
    builder.add_edge(START, "intake_node")
    builder.add_edge("intake_node", "planner_node")
    builder.add_edge("planner_node", "retrieval_node")
    builder.add_edge("retrieval_node", "executor_node")
    builder.add_edge("executor_node", "verification_node")
    builder.add_edge("verification_node", "risk_node")

    # Conditional: Tier 0 auto-approve vs HITL interrupt
    builder.add_conditional_edges(
        "risk_node",
        _route_after_risk,
        {"finalize_node": "finalize_node", "wait_for_approval": "post_approval_node"},
    )

    # post_approval (mutating tools) → finalize
    builder.add_edge("post_approval_node", "finalize_node")
    builder.add_edge("finalize_node", END)

    # interrupt_before post_approval_node so LangGraph pauses BEFORE mutating tools run
    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=["post_approval_node"],
    )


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
