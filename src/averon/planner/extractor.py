"""
Intent extractor — uses tier_fast LLM to extract structured fields
from a raw procurement request text.

Returns ExtractedRequest. If mandatory fields are missing (vendor, qty,
unit_price, cost_center), sets missing_fields and triggers CLARIFICATION_NEEDED.
"""

from __future__ import annotations

from averon.llm.gateway import LLMGateway
from averon.llm.prompts.intake import INTAKE_SYSTEM_PROMPT
from averon.schemas.request import ExtractedRequest, WorkflowRequest


class IntentExtractor:
    """
    Calls the tier_fast LLM to extract structured procurement entities
    from a raw WorkflowRequest.

    Usage:
        extractor = IntentExtractor(gateway, settings)
        extracted, tokens = await extractor.extract(workflow_request)
    """

    # Mandatory fields that must be present for a purchase request
    _MANDATORY = ("vendor_name", "quantity", "unit_price", "cost_center")

    def __init__(self, gateway: LLMGateway, settings) -> None:  # noqa: ANN001
        self._gw = gateway
        self._settings = settings

    async def extract(self, request: WorkflowRequest) -> tuple[ExtractedRequest, int]:
        """
        Extract structured entities from the request text.
        Returns (extracted_request, tokens_used).

        Calls tier_fast with structured output (ExtractedRequest schema).
        Missing mandatory fields are added to missing_fields automatically.
        """
        user_message = request.request_text
        if request.department:
            user_message = f"[Department: {request.department}]\n\n{user_message}"

        result, prompt_tokens, completion_tokens = await self._gw.complete(
            model=self._settings.llm_tier_fast,
            messages=[
                {"role": "system", "content": INTAKE_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            response_model=ExtractedRequest,
        )
        assert isinstance(result, ExtractedRequest)

        # A model often copies the sentence's full stop ("CDW Corp."), which then matches
        # no vendor in the registry. Trailing punctuation is not part of a name.
        if result.vendor_name:
            result.vendor_name = result.vendor_name.strip(" .,;") or None

        # Enforce mandatory-field check regardless of what LLM returned.
        # A quantity or price of zero (or less) is a question for the requester, not a purchase.
        for field in self._MANDATORY:
            value = getattr(result, field, None)
            absent = value is None or (isinstance(value, float) and value <= 0)
            if absent and field not in result.missing_fields:
                result.missing_fields.append(field)
                result.clarification_questions.append(
                    f"Could you please provide the {field.replace('_', ' ')}?"
                )

        return result, prompt_tokens + completion_tokens


async def screen_for_injection(gateway: LLMGateway, settings, text: str) -> tuple[str, int]:  # noqa: ANN001
    """
    Ask the guard model (settings.llm_tier_guard) whether the request text looks like a
    prompt-injection attempt. Returns (verdict, tokens_used):

      "CLEAN"       the guard says it is benign
      "FLAGGED"     the guard says it is an injection / jailbreak attempt
      "UNSCREENED"  the guard could not be reached or its answer was not understood

    Only CLEAN allows auto-approval (risk_node). The guard never changes what the
    workflow does with the request — tool arguments and the risk tier come from code.
    """
    try:
        reply, prompt_tokens, completion_tokens = await gateway.complete(
            model=settings.llm_tier_guard,
            messages=[{"role": "user", "content": text}],
        )
    except Exception:
        return "UNSCREENED", 0

    tokens = prompt_tokens + completion_tokens
    answer = str(reply).strip().upper()
    try:
        # Some guard models answer with the probability that the text is malicious
        return ("FLAGGED" if float(answer) >= 0.5 else "CLEAN"), tokens  # noqa: PLR2004
    except ValueError:
        pass
    if any(word in answer for word in ("MALICIOUS", "JAILBREAK", "INJECTION", "UNSAFE")):
        return "FLAGGED", tokens
    if answer in ("BENIGN", "SAFE"):
        return "CLEAN", tokens
    return "UNSCREENED", tokens
