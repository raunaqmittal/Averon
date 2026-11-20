"""
Deterministic arithmetic engine — Phase 3 implementation.

All procurement math runs through Python Decimal (28-digit precision).
LLMs are NEVER trusted for arithmetic.

Operations:
- compute_line_total(qty, unit_price) → Decimal
- apply_fx_conversion(amount, fx_rate) → Decimal
- compute_grand_total(line_total, fx_rate, tax_rate=0) → Decimal
- verify_budget_sufficiency(available, requested) → bool

The DeterministicVerifier (verification/deterministic.py) calls this engine
to cross-check LLM-generated totals. Any mismatch → verification failure.

Math FAR (False Acceptance Rate) target: 0% on planted arithmetic errors.
"""

from decimal import ROUND_HALF_UP, Decimal


def compute_line_total(quantity: float, unit_price: float) -> Decimal:
    """qty × unit_price with Decimal precision."""
    return (Decimal(str(quantity)) * Decimal(str(unit_price))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def apply_fx_conversion(amount_local: Decimal, fx_rate: float) -> Decimal:
    """Convert local currency amount to USD using exact Decimal arithmetic."""
    return (amount_local * Decimal(str(fx_rate))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def compute_grand_total(
    line_total_usd: Decimal,
    tax_rate: float = 0.0,
) -> Decimal:
    """Grand total including optional tax. Tax applied after FX conversion."""
    tax = line_total_usd * Decimal(str(tax_rate))
    return (line_total_usd + tax).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def verify_budget_sufficiency(available_usd: Decimal, requested_usd: Decimal) -> bool:
    """Return True if budget is sufficient for the requested amount."""
    return available_usd >= requested_usd
