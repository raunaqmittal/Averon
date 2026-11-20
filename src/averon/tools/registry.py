"""
Tool registry — catalog of all tools with risk-tier classification.
READ_ONLY tools run concurrently via asyncio.gather.
MUTATING tools require an approved approval_id before execution.
Implementation: Phase 3
"""

from enum import StrEnum


class ToolRiskTier(StrEnum):
    READ_ONLY = "READ_ONLY"   # safe to run concurrently, no approval needed
    MUTATING = "MUTATING"     # writes to DB/external, requires human approval


class ToolRegistry:
    """Phase 3 implementation pending."""
    pass
