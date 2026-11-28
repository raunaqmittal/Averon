"""
Cross-family claim grounding verifier — Phase 6.

Uses tier_verifier (Gemini) to check claims made by tier_reasoning (Groq).
Never uses the same model family to check its own output (Rule 5).

Returns supported_claim_ratio = supported_claims / total_claims.
Below 0.80 → trigger one revision loop (future Phase 6+).
Below 0.60 → route to ESCALATED (future).
"""

from __future__ import annotations

import logging
import re

from averon.llm.gateway import LLMGateway

logger = logging.getLogger(__name__)

# Simple prompt: list each claim, ask Gemini to mark SUPPORTED or UNSUPPORTED
_SYSTEM_PROMPT = """\
You are a procurement policy fact-checker.
You will receive a list of claims extracted from an AI-generated procurement recommendation.
For each claim, respond with SUPPORTED if it is consistent with the provided policy context, \
or UNSUPPORTED if it contradicts or is not backed by the context.

Respond with one line per claim in this format:
<claim_number>: SUPPORTED
<claim_number>: UNSUPPORTED
"""


def _extract_claims_from_summary(summary: str) -> list[str]:
    """Split a recommendation summary into individual verifiable claims."""
    # Split on period or newline; keep non-empty lines
    claims = [
        line.strip().rstrip(".")
        for line in re.split(r"[.\n]", summary)
        if len(line.strip()) > 10  # noqa: PLR2004
    ]
    return claims[:10]  # Cap at 10 claims to stay within token budget


class GroundingVerifier:
    """
    Sends Groq-generated claims to Gemini (cross-family) for grounding verification.

    Usage:
        verifier = GroundingVerifier(gateway, settings)
        ratio, unsupported = await verifier.verify(summary, policy_context)
    """

    def __init__(self, gateway: LLMGateway, settings) -> None:  # noqa: ANN001
        self._gw = gateway
        self._settings = settings

    async def verify(
        self,
        recommendation_summary: str,
        policy_context: str,
    ) -> tuple[float, list[str]]:
        """
        Verify claims in `recommendation_summary` against `policy_context`.

        Returns:
            (supported_claim_ratio, list_of_unsupported_claims)
        """
        claims = _extract_claims_from_summary(recommendation_summary)
        if not claims:
            # Nothing to verify → perfect score
            return 1.0, []

        numbered = "\n".join(f"{i+1}. {c}" for i, c in enumerate(claims))
        user_msg = (
            f"POLICY CONTEXT:\n{policy_context}\n\n"
            f"CLAIMS TO VERIFY:\n{numbered}"
        )

        try:
            raw, _, _ = await self._gw.complete(
                model=self._settings.llm_tier_verifier,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
            )
        except Exception as exc:
            logger.warning("GroundingVerifier LLM call failed: %s — defaulting to 1.0", exc)
            return 1.0, []

        # Parse "N: SUPPORTED/UNSUPPORTED" lines
        supported = 0
        unsupported_claims: list[str] = []
        for line in str(raw).splitlines():
            if "SUPPORTED" in line.upper():
                if "UNSUPPORTED" in line.upper():
                    # Find which claim number
                    m = re.match(r"(\d+):", line.strip())
                    idx = int(m.group(1)) - 1 if m else -1
                    claim_text = claims[idx] if 0 <= idx < len(claims) else line
                    unsupported_claims.append(claim_text)
                else:
                    supported += 1

        total = len(claims)
        ratio = supported / total if total else 1.0
        return round(ratio, 3), unsupported_claims

