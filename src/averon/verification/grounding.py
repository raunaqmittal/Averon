"""
Cross-family claim grounding verifier.

Uses tier_verifier (Gemini) to check claims made by tier_reasoning (Groq).
Never uses the same model family to check its own output (Rule 5).

Returns supported_claim_ratio = supported_claims / total_claims.

FAILS CLOSED: if the verifier cannot be reached, times out, answers in the wrong
format, skips a claim, or there are no claims at all, the result is 0.0 — never a
free pass. The caller (verification_node / risk_node) then blocks auto-approval.
"""

from __future__ import annotations

import logging
import re

from averon.llm.gateway import LLMGateway

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are a procurement fact-checker.
You will receive EVIDENCE (tool results verified by the system, and policy excerpts)
and a numbered list of CLAIMS from an AI-generated procurement rationale.

For each claim answer:
  SUPPORTED    only if the evidence states it or it follows directly from the evidence
  UNSUPPORTED  if the evidence does not back it, or contradicts it

Use ONLY the evidence. Do not judge whether a claim sounds reasonable.

Respond with exactly one line per claim, in this format:
<claim_number>: SUPPORTED
<claim_number>: UNSUPPORTED
"""

_VERDICT = re.compile(r"\s*(\d+)\s*[:.)\-]\s*(SUPPORTED|UNSUPPORTED|CONTRADICTED)", re.IGNORECASE)


def _extract_claims_from_summary(summary: str) -> list[str]:
    """Split a rationale into individual claims: one per line or sentence."""
    # Split on newlines, or after sentence punctuation followed by a space.
    # ("$380.00" is not split: its period is not followed by a space.)
    claims = [
        part.strip().rstrip(".")
        for part in re.split(r"(?<=[.!?])\s+|\n", summary)
        if len(part.strip()) > 10  # noqa: PLR2004
    ]
    return claims[:10]  # Cap at 10 claims to stay within token budget


class GroundingVerifier:
    """
    Sends Groq-generated claims to Gemini (cross-family) for grounding verification.

    Usage:
        verifier = GroundingVerifier(gateway, settings)
        ratio, unsupported = await verifier.verify(rationale, evidence)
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
        Verify claims in `recommendation_summary` against `policy_context` (the evidence).

        Returns:
            (supported_claim_ratio, list_of_unsupported_claims)
            (0.0, all claims) whenever verification could not be completed.
        """
        claims = _extract_claims_from_summary(recommendation_summary)
        if not claims:
            # Nothing was claimed, so nothing was verified — that is not a pass
            return 0.0, []

        numbered = "\n".join(f"{i+1}. {c}" for i, c in enumerate(claims))
        user_msg = (
            f"EVIDENCE:\n{policy_context}\n\n"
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
            # Verifier down / timed out / rate limited → fail closed
            logger.warning("GroundingVerifier call failed — treating claims as unverified: %s", exc)
            return 0.0, claims

        # Parse "N: SUPPORTED / UNSUPPORTED" lines into claim index → supported?
        verdicts: dict[int, bool] = {}
        for line in str(raw).splitlines():
            match = _VERDICT.match(line)
            if match:
                verdicts[int(match.group(1)) - 1] = match.group(2).upper() == "SUPPORTED"

        # Invalid output: a claim without a verdict is not verified → fail closed
        if any(i not in verdicts for i in range(len(claims))):
            logger.warning("GroundingVerifier reply did not cover every claim — failing closed")
            return 0.0, claims

        unsupported = [claim for i, claim in enumerate(claims) if not verdicts[i]]
        ratio = (len(claims) - len(unsupported)) / len(claims)
        return round(ratio, 3), unsupported
