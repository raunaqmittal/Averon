"""
Rationale synthesis + deterministic contradiction check.

  Synthesizer.synthesize()  tier_reasoning (Groq) writes the rationale as a list of claims,
                            plus the key facts it relied on.
  contradictions()          pure Python: compares those stated facts with what the tools
                            actually returned. No LLM — a rationale that says the vendor is
                            PREFERRED when the registry says UNAPPROVED is caught here.

The claims themselves are then checked by GroundingVerifier (a different model family).
"""

from __future__ import annotations

import json
from decimal import Decimal

from pydantic import BaseModel, Field

from averon.llm.gateway import LLMGateway
from averon.llm.prompts.synthesis import SYNTHESIS_SYSTEM_PROMPT

MAX_CLAIMS = 6
_CENT = Decimal("0.01")


class Synthesis(BaseModel):
    """The rationale for a purchase request, as checkable claims."""

    claims: list[str] = Field(default_factory=list, description="One short factual sentence each.")

    # Facts the rationale relied on, copied from the tool results (null if not given)
    vendor_status: str | None = None
    total_usd: float | None = None
    available_budget_usd: float | None = None


class Synthesizer:
    """
    Usage:
        synthesizer = Synthesizer(gateway, settings)
        synthesis, tokens = await synthesizer.synthesize(extracted, evidence)
    """

    def __init__(self, gateway: LLMGateway, settings) -> None:  # noqa: ANN001
        self._gw = gateway
        self._settings = settings

    async def synthesize(self, extracted: dict, evidence: str) -> tuple[Synthesis, int]:
        """Return (Synthesis, tokens_used). Raises GatewayError if the LLM cannot answer."""
        user_message = (
            f"PURCHASE REQUEST:\n{json.dumps(extracted, default=str, indent=2)}\n\n"
            f"EVIDENCE:\n{evidence}"
        )
        result, prompt_tokens, completion_tokens = await self._gw.complete(
            model=self._settings.llm_tier_reasoning,
            messages=[
                {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            response_model=Synthesis,
        )
        assert isinstance(result, Synthesis)

        # One line per claim, no blanks, at most MAX_CLAIMS
        claims = [" ".join(c.split()) for c in result.claims if c.strip()]
        result.claims = claims[:MAX_CLAIMS]
        return result, prompt_tokens + completion_tokens


def _differs(stated: float, actual: object) -> bool:
    """True if a stated amount is not the actual amount (to the cent)."""
    if actual is None:
        return True
    return abs(Decimal(str(stated)) - Decimal(str(actual))) > _CENT


def contradictions(synthesis: Synthesis, done: dict, total_usd: str | None) -> list[str]:
    """
    Compare the facts the rationale states with the actual tool results.

    Args:
        done:      tool_name → data of tools that succeeded.
        total_usd: the workflow's computed total (None if it could not be computed).

    Returns a list of human-readable contradictions (empty = consistent).
    """
    found: list[str] = []

    actual_status = done.get("lookup_vendor", {}).get("status", "UNKNOWN")
    stated_status = (synthesis.vendor_status or "").upper().replace("_", " ")
    if actual_status == "UNKNOWN" and stated_status in ("NOT FOUND", "UNREGISTERED"):
        stated_status = "UNKNOWN"   # different words for the same fact
    if stated_status and stated_status != actual_status:
        found.append(
            f"Rationale says vendor status is {stated_status}, "
            f"vendor registry says {actual_status}"
        )

    if synthesis.total_usd is not None and _differs(synthesis.total_usd, total_usd):
        found.append(
            f"Rationale says the total is {synthesis.total_usd}, computed total is {total_usd}"
        )

    actual_budget = done.get("check_budget", {}).get("available_usd")
    if synthesis.available_budget_usd is not None and _differs(
        synthesis.available_budget_usd, actual_budget
    ):
        found.append(
            f"Rationale says available budget is {synthesis.available_budget_usd}, "
            f"budget system says {actual_budget}"
        )

    return found
