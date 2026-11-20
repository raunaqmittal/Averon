"""
LangGraph node adapters.
Each node calls a domain module and updates WorkflowState.
No business logic lives here — logic lives in the domain modules.

Flow:
  intake_node → planner_node → executor_node → verifier_node → risk_node
  risk_node → finalize_node (Tier 0) or interrupt() (Tier 1/2)
  On resume: post_approval_node → finalize_node

RULE: post_approval_node is the ONLY place mutating tools run.
Implementation: Phase 5
"""

# async def intake_node(state: WorkflowState) -> WorkflowState: ...
# async def planner_node(state: WorkflowState) -> WorkflowState: ...
# async def executor_node(state: WorkflowState) -> WorkflowState: ...
# async def verifier_node(state: WorkflowState) -> WorkflowState: ...
# async def risk_node(state: WorkflowState) -> WorkflowState: ...
# async def post_approval_node(state: WorkflowState) -> WorkflowState: ...  # MUTATING tools here
# async def finalize_node(state: WorkflowState) -> WorkflowState: ...
