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

        # Enforce mandatory-field check regardless of what LLM returned
        for field in self._MANDATORY:
            if getattr(result, field, None) is None and field not in result.missing_fields:
                result.missing_fields.append(field)
                result.clarification_questions.append(
                    f"Could you please provide the {field.replace('_', ' ')}?"
                )

        return result, prompt_tokens + completion_tokens
