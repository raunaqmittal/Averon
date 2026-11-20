"""Unit tests for config module."""
import pytest

from averon.config import Settings, get_settings


@pytest.mark.unit
def test_settings_instantiates():
    settings = get_settings()
    assert isinstance(settings, Settings)


@pytest.mark.unit
def test_app_name():
    assert get_settings().app_name == "Averon"


@pytest.mark.unit
def test_tier_thresholds_match_policy():
    s = get_settings()
    assert s.tier_0_max_usd == 500.0
    assert s.tier_1_max_usd == 5000.0
    assert s.tier_0_max_usd < s.tier_1_max_usd


@pytest.mark.unit
def test_safety_limits():
    s = get_settings()
    assert s.max_recursion_limit <= 20
    assert s.max_tokens_per_workflow <= 30000
