"""Fixtures for workflow tests: replace ONLY the three external services."""

import pytest

from averon.orchestration import nodes
from averon.retrieval.embedder import FakeEmbeddingProvider
from averon.schemas.plan import ExecutionPlan
from averon.schemas.request import ExtractedRequest
from averon.verification.synthesis import Synthesis
from tests.conftest import FakeGateway
from tests.workflow.helpers import PINNED_EUR_RATE, start

# What a well-behaved LLM would write: checkable claims, no invented facts
HONEST_RATIONALE = Synthesis(claims=[
    "The vendor was looked up in the vendor registry",
    "The cost center budget was checked",
    "The total was computed by the system",
])
ALL_SUPPORTED = "1: SUPPORTED\n2: SUPPORTED\n3: SUPPORTED"


class Fakes:
    """Handles to the faked services, plus a record of every real tool call."""

    def __init__(self, monkeypatch) -> None:  # noqa: ANN001
        self._monkeypatch = monkeypatch
        self.calls: list[tuple] = []     # (tool_name, args, workflow_id)
        self.llm: FakeGateway | None = None

    def set_llm(self, extracted, plan, rationale=HONEST_RATIONALE, verdicts=ALL_SUPPORTED) -> None:  # noqa: ANN001
        """
        Script the LLM. `rationale` is what the reasoning model writes (a Synthesis, or an
        Exception to raise); `verdicts` is the verifier model's reply (text, or an Exception).
        """
        def text_reply(messages: list[dict]):
            if "relevance grader" in messages[-1]["content"]:
                return "CORRECT"          # CRAG chunk grading
            return verdicts               # grounding verifier

        self.llm = FakeGateway(
            {ExtractedRequest: extracted, ExecutionPlan: plan, Synthesis: rationale},
            text=text_reply,
        )
        self._monkeypatch.setattr(nodes._gateway, "complete", self.llm.complete)

    def tool_calls(self, tool_name: str) -> list[dict]:
        return [args for name, args, _ in self.calls if name == tool_name]


@pytest.fixture
def fakes(monkeypatch):
    fakes = Fakes(monkeypatch)
    real_call = nodes._registry.call

    async def spy_call(tool_name, args, workflow_id=""):   # records, then runs the REAL tool
        fakes.calls.append((tool_name, args, workflow_id))
        return await real_call(tool_name, args, workflow_id)

    async def pinned_rate(from_currency, to_currency="USD"):
        return PINNED_EUR_RATE, False

    monkeypatch.setattr(nodes._registry, "call", spy_call)
    monkeypatch.setattr(nodes._registry._fx, "get_rate", pinned_rate)
    monkeypatch.setattr(nodes, "_embedder", FakeEmbeddingProvider())
    return fakes


@pytest.fixture
def run(app, policies, fakes):
    """run(extracted, plan) → graph state after the workflow stops (END or HITL pause)."""

    async def _run(extracted, plan, **llm):
        fakes.set_llm(extracted, plan, **llm)
        return await start(app.state.graph)

    _run.calls = fakes.calls
    _run.fakes = fakes
    return _run
