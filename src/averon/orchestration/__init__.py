"""
LangGraph orchestration — the ONLY module that imports langgraph.

All other modules are framework-agnostic pure Python.
This boundary keeps the codebase testable without LangGraph as a dependency
in unit tests, and insulates domain logic from LangGraph version upgrades.

Phase 5 implementation:
- state.py:  WorkflowState TypedDict (the shared mutable state)
- nodes.py:  Thin node adapters (each calls a domain module, no business logic)
- graph.py:  StateGraph assembly, conditional edges, interrupt(), AsyncPostgresSaver

Critical: ALL mutating tool calls live in post_approval_node (after interrupt()).
LangGraph re-executes the interrupted node from the top on resume.
Any side effect before interrupt() runs TWICE on approval → duplicate PO.
"""
