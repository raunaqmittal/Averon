"""
DAG Planner — uses tier_reasoning LLM to produce an ExecutionPlan
from an ExtractedRequest.

Output: list of PlanSteps with depends_on references.
Independent READ_ONLY steps are run concurrently by executor_node.
Validation: cycle detection, tool name check, max 8 steps, MUTATING steps last.
Implementation: Phase 4
"""


class DAGPlanner:
    """Phase 4 implementation pending."""
    pass
