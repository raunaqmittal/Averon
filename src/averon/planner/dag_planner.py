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
from averon.schemas.plan import ExecutionPlan, PlanStep, RiskTier, StepStatus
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
    # Every purchase must be checked by these tools before a PO can be created
    REQUIRED_TOOLS = ("lookup_vendor", "check_budget", "compute_total", "create_purchase_order")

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

        # Set total_steps, reset statuses, and take MUTATING/READ_ONLY from the
        # tool catalog — the LLM's own label is never trusted (Rule 6).
        plan.total_steps = len(plan.steps)
        for step in plan.steps:
            step.status = StepStatus.PENDING
            mutating = self._registry.is_mutating(step.tool_name)
            step.risk_tier = RiskTier.MUTATING if mutating else RiskTier.READ_ONLY

        self._validate(plan, known_tools)
        return plan, prompt_tokens + completion_tokens

    def check_complete(self, plan: ExecutionPlan, request: ExtractedRequest) -> None:
        """Raise PlannerError if the plan skips a required check."""
        by_tool = {s.tool_name: s for s in plan.steps}

        missing = [t for t in self.REQUIRED_TOOLS if t not in by_tool]
        if missing:
            raise PlannerError(f"Plan is missing required steps: {', '.join(missing)}.")

        if _needs_fx(request):
            fx = by_tool.get("get_fx_rate")
            if fx is None or fx.step_id not in by_tool["compute_total"].depends_on:
                raise PlannerError("Non-USD request: compute_total must depend on get_fx_rate.")

    def default_plan(self, request: ExtractedRequest) -> ExecutionPlan:
        """Fixed, safe plan used when the LLM plan is missing or invalid."""
        fx = _needs_fx(request)
        steps = [
            PlanStep(step_id="S1", tool_name="lookup_vendor", description="Check vendor status"),
            PlanStep(step_id="S2", tool_name="check_budget", description="Check available budget"),
        ]
        if fx:
            steps.append(
                PlanStep(step_id="S3", tool_name="get_fx_rate", description="Fetch FX rate to USD")
            )
        steps.append(
            PlanStep(
                step_id="S4",
                tool_name="compute_total",
                description="Compute total in USD",
                depends_on=["S3"] if fx else [],
            )
        )
        steps.append(
            PlanStep(
                step_id="S5",
                tool_name="create_purchase_order",
                description="Create purchase order (after approval)",
                depends_on=["S1", "S2", "S4"],
                risk_tier=RiskTier.MUTATING,
            )
        )
        return ExecutionPlan(steps=steps, total_steps=len(steps))


def _needs_fx(request: ExtractedRequest) -> bool:
    """True when the request is not in USD (so an FX rate is required)."""
    return (request.currency or "").upper() != "USD"
