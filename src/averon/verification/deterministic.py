"""
Deterministic arithmetic + schema verifier.
Verifies procurement decisions without any LLM calls.

Checks:
1. qty × unit_price × fx_rate ≈ reported_total (±$0.01 tolerance)
2. budget_available ≥ total_usd (live DB check)
3. All cited chunk_ids exist in document_chunks
4. ProcurementDecisionPacket is Pydantic-valid

A math failure immediately sets s_det=0 in ERS.
Implementation: Phase 6
"""

from decimal import Decimal


class DeterministicVerifier:
    """Phase 6 implementation pending."""

    def verify_arithmetic(
        self,
        quantity: float,
        unit_price: float,
        fx_rate: float,
        reported_total_usd: float,
        tolerance: Decimal = Decimal("0.01"),
    ) -> bool:
        """Return True if reported_total matches qty × unit_price × fx_rate."""
        from averon.tools.math_engine import apply_fx_conversion, compute_line_total

        expected = apply_fx_conversion(compute_line_total(quantity, unit_price), fx_rate)
        reported = Decimal(str(reported_total_usd)).quantize(Decimal("0.01"))
        return abs(expected - reported) <= tolerance
