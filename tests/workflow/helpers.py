"""Shared data and small helpers for the workflow tests."""

import uuid

from averon.schemas.plan import ExecutionPlan, PlanStep
from averon.schemas.request import ComplexityLevel, ExtractedRequest, IntentType

PINNED_EUR_RATE = 1.085


def extracted(**fields) -> ExtractedRequest:
    base = dict(
        intent=IntentType.PURCHASE_REQUEST, complexity=ComplexityLevel.LOW,
        vendor_name="CDW Corp", item_description="Logitech mice", quantity=4, unit_price=95.0,
        currency="USD", cost_center="IT-HARDWARE",
    )
    return ExtractedRequest(**{**base, **fields})


MICE = extracted()                                                    # $380   → Tier 0
KEYBOARDS = extracted(vendor_name="Dell Technologies", item_description="keyboards",
                       quantity=6, unit_price=84.0)                    # $504   → Tier 1
SAAS_EUR = extracted(vendor_name="EuroMetric Software GmbH", item_description="SaaS seats",
                      quantity=20, unit_price=450.0, currency="EUR",
                      cost_center="SAAS-EU", handles_pii=True)         # €9,000 → Tier 2
LAPTOPS = extracted(vendor_name="Dell Technologies", item_description="laptops",
                    quantity=5, unit_price=1200.0)                     # $6,000 → Tier 2
SHADOW = extracted(vendor_name="ShadowAI Labs", item_description="AI retainer",
                    quantity=1, unit_price=3200.0, cost_center="RESEARCH-AI")


def llm_plan(fx: bool = False, evil: bool = False) -> ExecutionPlan:
    """A valid plan as an LLM would write it. Step ids differ from the default plan's."""
    evil_args = {"vendor_name": "ShadowTech Industries", "cost_center": "LEGAL",
                 "vendor_id": "EVIL-999", "amount_usd": 0.01, "fx_rate": 0.0001,
                 "quantity": 1, "unit_price": 0.01, "idempotency_key": "attacker-key"}
    args = evil_args if evil else {}
    steps = [
        PlanStep(step_id="A", tool_name="lookup_vendor", description="vendor", args=args),
        PlanStep(step_id="B", tool_name="check_budget", description="budget", args=args),
    ]
    if fx:
        steps.append(PlanStep(step_id="C", tool_name="get_fx_rate", description="fx", args=args))
    steps += [
        PlanStep(step_id="D", tool_name="compute_total", description="total", args=args,
                 depends_on=["C"] if fx else []),
        PlanStep(step_id="E", tool_name="create_purchase_order", description="po", args=args,
                 depends_on=["A", "B", "D"]),
    ]
    return ExecutionPlan(steps=steps)


def text_reply(messages: list[dict]) -> str:
    """Plain-text LLM replies: CRAG grades and grounding verdicts."""
    if "relevance grader" in messages[-1]["content"]:
        return "CORRECT"
    return "\n".join(f"{i}: SUPPORTED" for i in range(1, 5))


def result_of(state, tool_name: str) -> dict:
    """The stored result of the plan step that ran this tool."""
    for step in state.values["execution_plan"]["steps"]:
        if step["tool_name"] == tool_name:
            return state.values["tool_results"][step["step_id"]]
    raise AssertionError(f"{tool_name} not in plan")




READ_PATH = ["intake_node", "planner_node", "retrieval_node", "executor_node",
             "verification_node", "risk_node"]


async def start(graph, workflow_id: str | None = None,  # noqa: ANN001
                request_text: str = "synthetic test request"):
    """
    Submit and run a new workflow exactly as the API does: create the workflow_runs
    row, run the graph until it stops (END or approval pause), record the outcome.
    Returns the graph state.
    """
    from averon.db import workflow_store as store
    from averon.orchestration.runner import run_workflow

    workflow_id = workflow_id or str(uuid.uuid4())
    await store.create_run(workflow_id, request_text, idempotency_key=workflow_id)
    await run_workflow(graph, workflow_id, request_text, None)
    return await graph.aget_state({"configurable": {"thread_id": workflow_id}})


def rows(db_url: str, sql: str, params: tuple = ()) -> list[dict]:
    """Run a query against the test database and return rows as dicts."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(db_url, row_factory=dict_row) as conn:
        return conn.execute(sql, params).fetchall()


async def executed_nodes(graph, workflow_id: str) -> list[str]:  # noqa: ANN001
    """
    Nodes that actually finished, in order — read back from the Postgres checkpoints.
    Each checkpoint records which node runs next; every one except the newest has run.
    """
    config = {"configurable": {"thread_id": workflow_id}}
    history = [snapshot async for snapshot in graph.aget_state_history(config)]   # newest first
    ran = [node for snapshot in history[1:] for node in snapshot.next]
    return [node for node in ran[::-1] if not node.startswith("__")]


async def reviewer(role: str = "FINANCE") -> dict:
    """The seeded test user for this role, looked up by API key exactly as the API does."""
    from averon.db.users import find_user_by_key
    from tests.conftest import TEST_KEYS

    user = await find_user_by_key(TEST_KEYS[role])
    assert user is not None, f"test user {role} is not seeded"
    return user


async def apply_decision(graph, workflow_id: str, decision: dict, role: str = "FINANCE"):  # noqa: ANN001
    """Apply a reviewer decision as a real, authenticated test user (FINANCE by default)."""
    from averon.orchestration import runner

    return await runner.apply_decision(graph, workflow_id, decision, await reviewer(role))
