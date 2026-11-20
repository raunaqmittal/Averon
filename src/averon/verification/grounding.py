"""
Cross-family claim grounding verifier.
Uses tier_verifier (Gemini) to check claims made by tier_reasoning (Groq).
Never uses the same model family to check its own output.

Returns supported_claim_ratio = supported_claims / total_claims.
Below 0.80 → trigger one revision loop.
Below 0.60 → route directly to ESCALATED.
Implementation: Phase 6
"""


class GroundingVerifier:
    """Phase 6 implementation pending."""
    pass
