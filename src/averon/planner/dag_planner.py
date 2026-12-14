"""
DAG Planner — uses tier_reasoning LLM to produce an ExecutionPlan
from an ExtractedRequest.

Output: list of PlanSteps with depends_on references.
Independent READ_ONLY steps are run concurrently by executor_node.
Validation: tool name check, max 8 steps, MUTATING steps last.
"""

from __future__ import annotations

from averon.llm.gateway import LLMGateway
from averon.llm.prompts.planner import PLANNER_SYSTEM_PROMPT
from averon.schemas.plan import ExecutionPlan, RiskTier, StepStatus
from averon.schemas.request import ExtractedRequest
from averon.tools.registry import ToolRegistry


class PlannerError(Exception):
    """Raised when the planner produces an invalid plan."""


class DAGPlanner:
    """
    Calls the tier_reasoning LLM to produce an ExecutionPlan DAG.

    Usage:
        planner = DAGPlanner(gateway, registry, settings)
        plan, tokens = await planner.plan(extracted_request)
    """

    MAX_STEPS = 8

    def __init__(self, gateway: LLMGateway, registry: ToolRegistry, settings) -> None:  # noqa: ANN001
        self._gw = gateway
        self._registry = registry
        self._settings = settings

    def _build_user_message(self, request: ExtractedRequest) -> str:
        """Build the user message: request JSON + available tools catalog."""
        catalog_lines = []
        for tool in self._registry.catalog():
            mutating = "MUTATING" if self._registry.is_mutating(tool["name"]) else "READ_ONLY"
            catalog_lines.append(
                f"  - {tool['name']} ({mutating}): {tool['description']}"
            )
        catalog_text = "\n".join(catalog_lines)

        return (
            f"TOOL CATALOG:\n{catalog_text}\n\n"
            f"PURCHASE REQUEST:\n{request.model_dump_json(indent=2)}"
        )

    def _validate(self, plan: ExecutionPlan, known_tools: set[str]) -> None:
        """Raise PlannerError if the plan violates any constraint."""
        if len(plan.steps) > self.MAX_STEPS:
            raise PlannerError(
                f"Plan has {len(plan.steps)} steps — max is {self.MAX_STEPS}."
            )

        step_ids = {s.step_id for s in plan.steps}

        for step in plan.steps:
            # Tool must exist in registry
            if step.tool_name not in known_tools:
                raise PlannerError(
                    f"Step {step.step_id} references unknown tool '{step.tool_name}'."
                )
            # Dependency IDs must reference real step IDs
            for dep in step.depends_on:
                if dep not in step_ids:
                    raise PlannerError(
                        f"Step {step.step_id} depends on '{dep}' which does not exist."
                    )

        # MUTATING steps must come after all READ_ONLY steps
        seen_mutating = False
        for step in plan.steps:
            if step.risk_tier == RiskTier.MUTATING:
                seen_mutating = True
            elif seen_mutating:
                raise PlannerError(
                    f"READ_ONLY step '{step.step_id}' appears after a MUTATING step."
                )

    async def plan(self, request: ExtractedRequest) -> tuple[ExecutionPlan, int]:
        """
        Call the reasoning LLM and return (validated ExecutionPlan, tokens_used).

        Raises PlannerError for invalid plans, GatewayError for LLM failures.
        """
        known_tools = {t["name"] for t in self._registry.catalog()}
        user_message = self._build_user_message(request)

        plan, prompt_tokens, completion_tokens = await self._gw.complete(
            model=self._settings.llm_tier_reasoning,
            messages=[
                {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            response_model=ExecutionPlan,
        )
        assert isinstance(plan, ExecutionPlan)

        # Set total_steps and reset all statuses to PENDING
        plan.total_steps = len(plan.steps)
        for step in plan.steps:
            step.status = StepStatus.PENDING

        self._validate(plan, known_tools)
        return plan, prompt_tokens + completion_tokens
