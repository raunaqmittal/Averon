"""
Execution plan schemas — Phase 4 implementation.

The DAG Planner emits an ExecutionPlan: a list of PlanSteps
with explicit dependency references. Independent steps are dispatched
concurrently via asyncio.gather in the executor node.

Implements LLMCompiler-style parallel DAG planning:
Kim et al., ICML 2024 (arXiv:2312.04511)
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class StepStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    DEGRADED = "DEGRADED"   # Completed with fallback (e.g., FX API timeout)


class RiskTier(StrEnum):
    READ_ONLY = "READ_ONLY"   # Can run concurrently, no approval needed
    MUTATING = "MUTATING"     # Requires human approval before execution


class PlanStep(BaseModel):
    """A single step in the execution DAG."""

    step_id: str = Field(description="Unique step identifier (e.g., 'S1', 'S2').")
    tool_name: str = Field(description="Tool to invoke (must exist in ToolRegistry).")
    description: str = Field(description="Human-readable step description.")
    args: dict = Field(default_factory=dict, description="Tool arguments (Pydantic-validated).")
    depends_on: list[str] = Field(
        default_factory=list,
        description="Step IDs that must complete before this step runs.",
    )
    risk_tier: RiskTier = RiskTier.READ_ONLY
    status: StepStatus = StepStatus.PENDING
    result: dict | None = None
    error: str | None = None
    latency_ms: int | None = None


class ExecutionPlan(BaseModel):
    """
    DAG of steps produced by the DAG Planner.
    max_steps=8 is enforced by the planner prompt.
    """

    steps: list[PlanStep] = Field(default_factory=list)
    total_steps: int = 0
    replan_count: int = Field(default=0, description="Number of bounded replanning iterations.")
    max_replans: int = Field(default=2, description="Hard limit on replanning iterations.")
