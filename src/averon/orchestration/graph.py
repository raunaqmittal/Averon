"""
LangGraph StateGraph assembly.
Builds and compiles the full workflow graph with:
- All nodes registered
- Conditional edges (risk tier → auto-approve vs interrupt)
- recursion_limit=15
- AsyncPostgresSaver for durable checkpointing to Neon Postgres

Usage:
    result = await graph.ainvoke(initial_state, config={"configurable": {"thread_id": tid}})

HITL resume:
    result = await graph.ainvoke(
        Command(resume=decision), config={"configurable": {"thread_id": tid}}
    )

Call AsyncPostgresSaver.setup() once at startup (in FastAPI lifespan).
Implementation: Phase 5
"""

# graph = workflow_graph.compile(checkpointer=saver)
