"""Unit tests for Evidence Reliability Score (ERS) calculation."""
import pytest

from averon.verification.reliability_score import calculate_ers


@pytest.mark.unit
def test_perfect_ers():
    """All components at maximum should yield composite = 1.0."""
    ers = calculate_ers(
        crag_correct_ratio=1.0,
        policy_conflicts=0,
        tool_success_rate=1.0,
        deterministic_pass=True,
        supported_claim_ratio=1.0,
        schema_first_pass=True,
    )
    assert ers.composite == 1.0


@pytest.mark.unit
def test_degraded_tool_score():
    """Degraded tool reliability (s_tool=0.75) with all else perfect."""
    ers = calculate_ers(
        crag_correct_ratio=1.0,
        policy_conflicts=0,
        tool_success_rate=0.75,
        deterministic_pass=True,
        supported_claim_ratio=1.0,
        schema_first_pass=True,
    )
    assert ers.composite < 1.0
    assert ers.s_tool == 0.75


@pytest.mark.unit
def test_policy_conflicts_degrade_ers():
    """Each policy conflict should reduce s_ret and thus the composite score."""
    ers_clean = calculate_ers(1.0, 0, 1.0, True, 1.0, True)
    ers_dirty = calculate_ers(1.0, 2, 1.0, True, 1.0, True)
    assert ers_dirty.composite < ers_clean.composite


@pytest.mark.unit
def test_arithmetic_failure_degrades_ers():
    ers = calculate_ers(
        crag_correct_ratio=1.0,
        policy_conflicts=0,
        tool_success_rate=1.0,
        deterministic_pass=False,
        supported_claim_ratio=1.0,
        schema_first_pass=True,
    )
    assert ers.composite < 1.0


@pytest.mark.unit
def test_composite_bounded():
    """ERS composite must always be in [0.0, 1.0]."""
    ers = calculate_ers(
        crag_correct_ratio=0.0,
        policy_conflicts=10,
        tool_success_rate=0.0,
        deterministic_pass=False,
        supported_claim_ratio=0.0,
        schema_first_pass=False,
    )
    assert 0.0 <= ers.composite <= 1.0
