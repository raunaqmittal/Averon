"""
FX Rate API client.
Primary: open.er-api.com (free, no key needed)
Fallback: SEEDED_FX_RATES dict below (used when API times out or returns 504)

On fallback: returns seeded rate + sets degraded=True in ToolResult.
ERS.s_tool is penalized but the workflow keeps running.
Implementation: Phase 3
"""

# Seeded fallback rates — updated periodically
SEEDED_FX_RATES: dict[str, float] = {
    "EUR_USD": 1.085,
    "GBP_USD": 1.270,
    "INR_USD": 0.012,
    "CAD_USD": 0.733,
    "AUD_USD": 0.650,
}


class FXAPIClient:
    """Phase 3 implementation pending."""
    pass
