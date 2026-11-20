"""Unit tests for math_engine — all arithmetic via Python Decimal."""
from decimal import Decimal

import pytest

from averon.tools.math_engine import (
    apply_fx_conversion,
    compute_grand_total,
    compute_line_total,
    verify_budget_sufficiency,
)


@pytest.mark.unit
def test_compute_line_total_scenario_1():
    """Scenario 1: CDW Corp, 4 mice × $95 = $380.00"""
    result = compute_line_total(4, 95.0)
    assert result == Decimal("380.00")


@pytest.mark.unit
def test_compute_line_total_zero_quantity():
    result = compute_line_total(0, 95.0)
    assert result == Decimal("0.00")


@pytest.mark.unit
def test_fx_conversion_scenario_2():
    """Scenario 2: 15 × €450 × 1.085 = $7,323.75"""
    line = compute_line_total(15, 450.0)
    total_usd = apply_fx_conversion(line, 1.085)
    assert total_usd == Decimal("7323.75")


@pytest.mark.unit
def test_fx_conversion_no_conversion():
    """Rate of 1.0 (USD → USD) should return same amount."""
    line = compute_line_total(4, 95.0)
    total_usd = apply_fx_conversion(line, 1.0)
    assert total_usd == Decimal("380.00")


@pytest.mark.unit
def test_compute_grand_total():
    """Grand total of a single line (no tax) should equal line total."""
    line = compute_line_total(4, 95.0)
    assert compute_grand_total(line) == Decimal("380.00")


@pytest.mark.unit
def test_compute_grand_total_with_tax():
    """10% tax on $380 = $418.00"""
    line = compute_line_total(4, 95.0)
    assert compute_grand_total(line, tax_rate=0.10) == Decimal("418.00")


@pytest.mark.unit
def test_budget_sufficiency_passes():
    assert verify_budget_sufficiency(Decimal("18450.00"), Decimal("380.00")) is True


@pytest.mark.unit
def test_budget_sufficiency_fails():
    assert verify_budget_sufficiency(Decimal("100.00"), Decimal("380.00")) is False


@pytest.mark.unit
def test_budget_sufficiency_exact_boundary():
    """Exactly equal should pass (not over budget)."""
    assert verify_budget_sufficiency(Decimal("380.00"), Decimal("380.00")) is True
