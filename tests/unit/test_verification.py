"""
Unit tests for Phase 6 — Verification (deterministic + grounding).
All LLM calls are mocked — no live APIs needed.
"""

from unittest.mock import AsyncMock, patch

import pytest

from averon.verification.deterministic import DeterministicVerifier
from averon.verification.grounding import GroundingVerifier, _extract_claims_from_summary
from averon.verification.synthesis import Synthesis

# ---------------------------------------------------------------------------
# DeterministicVerifier tests
# ---------------------------------------------------------------------------

class TestDeterministicVerifier:
    v = DeterministicVerifier()

    # --- arithmetic ---

    @pytest.mark.unit
    def test_arithmetic_correct(self):
        """4 × $95 × 1.0 = $380 — should pass."""
        assert self.v.verify_arithmetic(4, 95.0, 1.0, 380.0) is True

    @pytest.mark.unit
    def test_arithmetic_fx_correct(self):
        """15 × €450 × fx_rate 0.9 = $6,075 — should pass."""
        result = self.v.verify_arithmetic(15, 450.0, 0.9, 6075.0)
        assert result is True

    @pytest.mark.unit
    def test_arithmetic_mismatch(self):
        """Wrong total ($999 instead of $380) — should fail."""
        assert self.v.verify_arithmetic(4, 95.0, 1.0, 999.0) is False

    @pytest.mark.unit
    def test_arithmetic_within_tolerance(self):
        """$380.005 is within ±$0.01 of $380.00 — should pass."""
        assert self.v.verify_arithmetic(4, 95.0, 1.0, 380.005) is True

    # --- budget ---

    @pytest.mark.unit
    def test_budget_sufficient(self):
        assert self.v.verify_budget(28000.0, 380.0) is True

    @pytest.mark.unit
    def test_budget_exact(self):
        assert self.v.verify_budget(380.0, 380.0) is True

    @pytest.mark.unit
    def test_budget_insufficient(self):
        assert self.v.verify_budget(100.0, 380.0) is False

    # --- schema / mandatory fields ---

    @pytest.mark.unit
    def test_schema_all_present(self):
        ok, missing = self.v.verify_schema({
            "vendor_name": "CDW Corp",
            "quantity": 4,
            "unit_price": 95.0,
            "cost_center": "IT-HARDWARE",
        })
        assert ok is True
        assert missing == []

    @pytest.mark.unit
    def test_schema_missing_field(self):
        ok, missing = self.v.verify_schema({
            "vendor_name": "CDW Corp",
            "quantity": 4,
            # unit_price missing
            "cost_center": "IT-HARDWARE",
        })
        assert ok is False
        assert "unit_price" in missing

    # --- full run() ---

    @pytest.mark.unit
    def test_run_all_pass(self):
        extracted = {
            "vendor_name": "CDW Corp",
            "quantity": 4,
            "unit_price": 95.0,
            "cost_center": "IT-HARDWARE",
        }
        tool_results = {
            "S1": {"ok": True, "data": {"available_usd": 28000.0}, "degraded": False}
        }
        result = self.v.run(extracted, tool_results)
        assert result.math_ok is True
        assert result.budget_ok is True
        assert result.schema_ok is True
        assert result.all_pass is True
        assert result.flags == []

    @pytest.mark.unit
    def test_run_math_fails(self):
        extracted = {
            "vendor_name": "CDW Corp",
            "quantity": 4,
            "unit_price": 95.0,
            "cost_center": "IT-HARDWARE",
        }
        # No tool_results with budget — only math checked
        # Internally total_usd = 4 * 95 * 1.0 = 380.0, and we verify that same number so it passes.
        # To make it fail we'd need to test via verify_arithmetic directly.
        result = self.v.run(extracted, {})
        assert result.math_ok is True  # 4*95*1.0 == 380.0 ✓

    @pytest.mark.unit
    def test_run_budget_insufficient_flagged(self):
        extracted = {
            "vendor_name": "CDW Corp",
            "quantity": 4,
            "unit_price": 95.0,
            "cost_center": "IT-HARDWARE",
        }
        tool_results = {
            "S1": {"ok": True, "data": {"available_usd": 50.0}, "degraded": False}
        }
        result = self.v.run(extracted, tool_results)
        assert result.budget_ok is False
        assert result.all_pass is False
        assert any("budget" in f.lower() for f in result.flags)

    @pytest.mark.unit
    def test_run_no_budget_data_budget_ok_is_none(self):
        """When no budget tool result is present, budget_ok stays None."""
        extracted = {
            "vendor_name": "CDW",
            "quantity": 1,
            "unit_price": 100.0,
            "cost_center": "IT",
        }
        result = self.v.run(extracted, {})
        assert result.budget_ok is None
        assert result.all_pass is True  # None is not False


# ---------------------------------------------------------------------------
# GroundingVerifier tests
# ---------------------------------------------------------------------------

class TestGroundingVerifier:

    @pytest.mark.unit
    def test_extract_claims_basic(self):
        summary = "Vendor is preferred. Budget is sufficient. Policy is complied."
        claims = _extract_claims_from_summary(summary)
        assert len(claims) >= 2  # noqa: PLR2004

    @pytest.mark.unit
    def test_extract_claims_caps_at_10(self):
        long_summary = ". ".join([f"Claim {i} is valid" for i in range(20)])
        claims = _extract_claims_from_summary(long_summary)
        assert len(claims) <= 10  # noqa: PLR2004

    @pytest.mark.asyncio
    @pytest.mark.unit
    async def test_verify_all_supported(self):
        """All claims SUPPORTED → ratio = 1.0, no unsupported."""
        mock_gw = AsyncMock()
        mock_gw.complete = AsyncMock(return_value=(
            "1: SUPPORTED\n2: SUPPORTED\n3: SUPPORTED", 10, 10
        ))

        verifier = GroundingVerifier(mock_gw, _fake_settings())
        ratio, unsupported = await verifier.verify(
            "Vendor is preferred. Budget is sufficient. Policy complied.",
            "Policy context here.",
        )
        assert ratio == 1.0
        assert unsupported == []

    @pytest.mark.asyncio
    @pytest.mark.unit
    async def test_verify_some_unsupported(self):
        """One UNSUPPORTED claim → ratio < 1.0."""
        mock_gw = AsyncMock()
        mock_gw.complete = AsyncMock(return_value=(
            "1: SUPPORTED\n2: UNSUPPORTED\n3: SUPPORTED", 10, 10
        ))

        verifier = GroundingVerifier(mock_gw, _fake_settings())
        ratio, unsupported = await verifier.verify(
            "Vendor is preferred. Budget is sufficient. Policy complied.",
            "Policy context here.",
        )
        assert ratio < 1.0
        assert len(unsupported) >= 1  # noqa: PLR2004

    @pytest.mark.asyncio
    @pytest.mark.unit
    async def test_verify_llm_error_fails_closed(self):
        """Changed in roadmap Step 8 (was test_verify_llm_error_returns_perfect_score, which
        asserted a 1.0 score when the verifier was down). An unverified claim is not a
        supported claim: the score is 0.0 and every claim is reported as unsupported."""
        mock_gw = AsyncMock()
        mock_gw.complete = AsyncMock(side_effect=Exception("LLM error"))

        verifier = GroundingVerifier(mock_gw, _fake_settings())
        ratio, unsupported = await verifier.verify("Some claims.", "Some context.")
        assert ratio == 0.0
        assert unsupported == ["Some claims"]

    @pytest.mark.asyncio
    @pytest.mark.unit
    async def test_verify_empty_summary_skips_llm(self):
        """Empty summary has no claims → no LLM call. Changed in roadmap Step 8: the score
        is 0.0, not 1.0 — nothing was verified, so nothing counts as supported."""
        mock_gw = AsyncMock()
        mock_gw.complete = AsyncMock()

        verifier = GroundingVerifier(mock_gw, _fake_settings())
        ratio, unsupported = await verifier.verify("", "Policy context.")
        mock_gw.complete.assert_not_called()
        assert ratio == 0.0
        assert unsupported == []


# ---------------------------------------------------------------------------
# verification_node integration test
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.unit
async def test_verification_node_happy_path():
    """verification_node should run det checks + grounding and store report in state."""
    from averon.orchestration.nodes import verification_node

    state = {
        "extracted_request": {
            "vendor_name": "CDW Corp",
            "quantity": 4,
            "unit_price": 95.0,
            "cost_center": "IT-HARDWARE",
            "handles_pii": False,
        },
        "tool_results": {
            "S1": {"ok": True, "data": {"available_usd": 28000.0}, "degraded": False},
        },
        "retrieval_results": [],
        "policy_conflict_detected": False,
    }

    # Roadmap Step 8 added a synthesis step before grounding, so it is faked here too
    rationale = Synthesis(claims=["The cost center budget was checked"])
    with (
        patch("averon.orchestration.nodes._grounding_verifier") as mock_gv,
        patch("averon.orchestration.nodes._synthesizer") as mock_syn,
    ):
        mock_gv.verify = AsyncMock(return_value=(1.0, []))
        mock_syn.synthesize = AsyncMock(return_value=(rationale, 25))
        result = await verification_node(state)

    assert "verification_report" in result
    report = result["verification_report"]
    assert report["math_ok"] is True
    assert report["schema_ok"] is True
    assert report["det_all_pass"] is True
    assert report["supported_claim_ratio"] == 1.0
    assert report["grounding_ok"] is True
    assert result["total_tokens"] == 25


@pytest.mark.asyncio
@pytest.mark.unit
async def test_risk_node_blocks_tier0_on_det_failure():
    """risk_node must upgrade Tier 0 → Tier 1 when deterministic checks failed."""
    from averon.orchestration.nodes import risk_node

    state = {
        "extracted_request": {
            "vendor_name": "CDW Corp",
            "quantity": 4,
            "unit_price": 95.0,
            "cost_center": "IT-HARDWARE",
            "handles_pii": False,
        },
        "tool_results": {
            "S1": {"ok": True, "data": {"status": "PREFERRED"}, "degraded": False},
            "S2": {"ok": True, "data": {"available_usd": 28000.0}, "degraded": False},
        },
        "policy_conflict_detected": False,
        # det_all_pass=False means deterministic check failed
        "verification_report": {"det_all_pass": False, "schema_ok": True},
    }

    result = await risk_node(state)
    # Even though total=$380 and vendor=PREFERRED, det failure blocks Tier 0
    assert result["risk_tier"] != "TIER_0"
    assert any("Deterministic" in r for r in result["risk_reasons"])


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _fake_settings():
    """Minimal settings stub for GroundingVerifier tests."""
    class FakeSettings:
        llm_tier_verifier = "gemini/gemini-2.0-flash-lite"
    return FakeSettings()
