"""
RFC 7807 Problem Details error schema + application-level error codes.

Used in:
- FastAPI exception handlers (api/main.py)
- API route error responses
- Logging and audit trail payloads
"""

from typing import Any

from pydantic import BaseModel, Field


class APIError(BaseModel):
    """
    RFC 7807-compatible error envelope returned by all API error responses.

    Example JSON:
        {
            "error_code": "WORKFLOW_NOT_FOUND",
            "message": "No workflow with ID abc-123 exists.",
            "details": {"workflow_id": "abc-123"},
            "trace_id": "lf-trace-xyz"
        }
    """

    error_code: str = Field(description="Machine-readable error identifier.")
    message: str = Field(description="Human-readable error description.")
    details: Any | None = Field(default=None, description="Structured error context.")
    trace_id: str | None = Field(default=None, description="Langfuse trace ID for debugging.")


# ---------------------------------------------------------------------------
# Standard error code constants
# ---------------------------------------------------------------------------
class ErrorCode:
    # Auth
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"

    # Validation
    SCHEMA_VALIDATION_ERROR = "SCHEMA_VALIDATION_ERROR"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"

    # Rate limiting
    RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"

    # Workflow lifecycle
    WORKFLOW_NOT_FOUND = "WORKFLOW_NOT_FOUND"
    WORKFLOW_NOT_PAUSED = "WORKFLOW_NOT_PAUSED"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    PROMPT_INJECTION_DETECTED = "PROMPT_INJECTION_DETECTED"

    # Approval
    APPROVAL_NOT_FOUND = "APPROVAL_NOT_FOUND"
    APPROVAL_ALREADY_DECIDED = "APPROVAL_ALREADY_DECIDED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"

    # System
    INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"
    DATABASE_UNAVAILABLE = "DATABASE_UNAVAILABLE"
    LLM_PROVIDER_UNAVAILABLE = "LLM_PROVIDER_UNAVAILABLE"
