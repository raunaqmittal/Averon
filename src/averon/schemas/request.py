"""
Request and extraction schemas — Phase 2 implementation.

WorkflowRequest:   Raw API input from the requester
ExtractedRequest:  Structured entities extracted by the intake LLM node

The intake node uses tier_fast to extract WorkflowRequest → ExtractedRequest.
If mandatory fields are missing, the graph pauses with CLARIFICATION_NEEDED.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class IntentType(StrEnum):
    PURCHASE_REQUEST = "PURCHASE_REQUEST"
    VENDOR_ONBOARD = "VENDOR_ONBOARD"
    POLICY_QA = "POLICY_QA"
    AMBIGUOUS = "AMBIGUOUS"


class ComplexityLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class WorkflowRequest(BaseModel):
    """Raw API input submitted by a requester."""

    request_text: str = Field(
        min_length=10,
        max_length=4000,
        description="Natural-language business request.",
    )
    department: str | None = Field(default=None, description="Requester's department code.")
    attachment_b64: str | None = Field(
        default=None,
        description="Base64-encoded PDF/CSV vendor quote (optional).",
    )


class ExtractedRequest(BaseModel):
    """
    Structured entities extracted from a WorkflowRequest by the intake LLM.
    Populated by IntentExtractor (Phase 4).

    Missing mandatory fields trigger CLARIFICATION_NEEDED status.
    """

    intent: IntentType
    complexity: ComplexityLevel

    # Core procurement fields
    vendor_name: str | None = None
    item_description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    currency: str | None = Field(
        default=None, description="ISO 4217 currency code (e.g., USD, EUR)."
    )
    cost_center: str | None = None
    stated_total: float | None = Field(
        default=None,
        description="Total amount the requester explicitly wrote, in the request's currency. "
                    "Checked against quantity × unit price by the deterministic verifier.",
    )
    needed_by_date: date | None = None
    handles_pii: bool = False

    # Clarification
    missing_fields: list[str] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)

    # Raw extraction metadata
    extraction_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    raw_extras: dict[str, Any] = Field(default_factory=dict)
