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

def build_graph():
    """Build and return the compiled StateGraph (without checkpointer)."""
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
    return builder.compile(interrupt_before=["post_approval_node"])


# ---------------------------------------------------------------------------
# Checkpointer setup (call once at startup)
# ---------------------------------------------------------------------------

async def setup_checkpointer():
    """
    Create AsyncPostgresSaver backed by Neon and attach it to the graph.
    Call this inside FastAPI lifespan before the app starts serving.
    Returns the compiled graph with checkpointer attached.
    """
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from averon.config import get_settings

    settings = get_settings()
    saver = AsyncPostgresSaver.from_conn_string(settings.neon_pool_url)
    await saver.setup()   # Creates langgraph checkpoint tables if they don't exist

    return build_graph().with_config({"checkpointer": saver})


# Module-level graph (no checkpointer — used for unit tests and local dev)
graph = build_graph()
