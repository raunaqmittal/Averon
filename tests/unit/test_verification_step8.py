"""
Roadmap Step 8 — unit tests for the real deterministic check, fail-closed grounding,
and the deterministic contradiction check. Pure Python; the gateway is a scripted fake.
"""

from decimal import Decimal

import pytest

from averon.llm.gateway import GatewayError
from averon.schemas.request import ExtractedRequest
from averon.verification.deterministic import DeterministicVerifier
from averon.verification.grounding import GroundingVerifier
from averon.verification.synthesis import Synthesis, Synthesizer, contradictions
from tests.conftest import FakeGateway

pytestmark = pytest.mark.unit

MICE = {"vendor_name": "CDW Corp", "quantity": 4, "unit_price": 95.0, "cost_center": "IT-HARDWARE"}
SEATS = {"vendor_name": "EuroMetric", "quantity": 20, "unit_price": 450.0, "cost_center": "SAAS-EU"}


def _total_tool(amount: float) -> dict:
    return {"T": {"ok": True, "data": {"grand_total_usd": amount}, "degraded": False}}


class _Settings:
    llm_tier_verifier = "gemini/verifier"
    llm_tier_reasoning = "groq/reasoning"


# ---------------------------------------------------------------------------
# Deterministic verifier — independent recomputation
# ---------------------------------------------------------------------------

class TestDeterministicPlantedErrors:
    v = DeterministicVerifier()

    def test_correct_totals_pass(self):
        result = self.v.run(MICE, _total_tool(380.0), reported_total="380.00")
        assert result.math_ok is True and result.all_pass is True and result.flags == []

    def test_wrong_tool_total_is_caught(self):
        """The compute_total tool reports $400 for 4 × $95."""
        result = self.v.run(MICE, _total_tool(400.0), reported_total="400.00")
        assert result.math_ok is False and result.all_pass is False
        assert any("compute_total tool reports 400.0" in f and "380.00" in f for f in result.flags)

    def test_wrong_workflow_total_is_caught_even_if_tool_is_right(self):
        """The tool is right, but the total the workflow would pay is not."""
        result = self.v.run(MICE, _total_tool(380.0), reported_total="38.00")
        assert result.math_ok is False
        assert any("workflow total reports 38.00" in f for f in result.flags)

    def test_off_by_more_than_a_cent_is_caught_but_one_cent_is_tolerated(self):
        assert self.v.run(MICE, _total_tool(380.01)).math_ok is True
        assert self.v.run(MICE, _total_tool(380.02)).math_ok is False

    def test_missing_fx_conversion_is_caught(self):
        """20 × €450 at 1.085 is $9,765 — a total of 9,000 forgot the FX rate."""
        result = self.v.run(SEATS, _total_tool(9000.0), fx_rate=1.085, reported_total="9000.00")
        assert result.math_ok is False
        assert any("9765.00" in f for f in result.flags)

    def test_correct_fx_total_passes(self):
        result = self.v.run(SEATS, _total_tool(9765.0), fx_rate=1.085, reported_total="9765.00")
        assert result.math_ok is True and result.all_pass is True

    def test_total_without_quantity_or_price_cannot_be_verified(self):
        result = self.v.run({**MICE, "unit_price": None}, _total_tool(380.0))
        assert result.math_ok is False

    def test_stated_total_that_matches_passes(self):
        """'50 licences at $36 ... that's $1,800 total' — correct."""
        request = {**MICE, "quantity": 50, "unit_price": 36.0, "stated_total": 1800.0}
        result = self.v.run(request, _total_tool(1800.0), reported_total="1800.00")
        assert result.stated_total_ok is True and result.all_pass is True

    def test_planted_wrong_stated_total_is_caught(self):
        """'10 chairs at $500 each, $4,000 total' — the requester's arithmetic is wrong."""
        request = {**MICE, "quantity": 10, "unit_price": 500.0, "stated_total": 4000.0}
        result = self.v.run(request, _total_tool(5000.0), reported_total="5000.00")

        assert result.math_ok is True               # the system's own total is right
        assert result.stated_total_ok is False      # the request's stated total is not
        assert result.all_pass is False
        assert any("Stated total 4000.0" in f and "5000.00" in f for f in result.flags)

    def test_stated_total_is_compared_in_the_request_currency(self):
        """'20 seats at €450, €9,000 total' is right even though the USD total is 9,765."""
        request = {**SEATS, "stated_total": 9000.0}
        result = self.v.run(request, _total_tool(9765.0), fx_rate=1.085, reported_total="9765.00")
        assert result.stated_total_ok is True and result.all_pass is True

    def test_recomputation_does_not_use_the_math_engine(self, monkeypatch):
        """Independence: breaking the tool's math functions must not change the verifier."""
        from averon.tools import math_engine

        monkeypatch.setattr(math_engine, "compute_line_total", lambda q, p: Decimal("1.00"))
        monkeypatch.setattr(math_engine, "apply_fx_conversion", lambda a, r: Decimal("1.00"))

        assert self.v.expected_total(4, 95.0, 1.0) == Decimal("380.00")
        assert self.v.run(MICE, _total_tool(1.0)).math_ok is False


def test_extracted_request_accepts_stated_total():
    request = ExtractedRequest(intent="PURCHASE_REQUEST", complexity="LOW", stated_total=1800)
    assert request.stated_total == 1800.0
    assert ExtractedRequest(intent="PURCHASE_REQUEST", complexity="LOW").stated_total is None


# ---------------------------------------------------------------------------
# Grounding verifier — fails closed
# ---------------------------------------------------------------------------

CLAIMS = ["Vendor CDW Corp has status PREFERRED", "The total is 380.00 USD", "Budget is sufficient"]


def _verifier(reply) -> tuple[GroundingVerifier, FakeGateway]:
    gateway = FakeGateway(text=reply)
    return GroundingVerifier(gateway, _Settings()), gateway


class TestGroundingFailsClosed:
    async def test_short_and_two_sentence_claims_are_checked_and_reported_as_written(self):
        """They used to be dropped or split, so people saw them as supported."""
        claims = ["Tier 2.", "Vendor is listed. Total is $380.00", "Budget is fine"]
        verifier, gateway = _verifier("1: UNSUPPORTED\n2: UNSUPPORTED\n3: SUPPORTED")
        assert await verifier.verify(claims, "evidence") == (0.333, claims[:2])
        assert "1. Tier 2.\n2. Vendor is listed. Total is $380.00\n3." in (
            gateway.calls[0]["messages"][-1]["content"])

    async def test_all_supported_is_a_pass(self):
        verifier, gateway = _verifier("1: SUPPORTED\n2: SUPPORTED\n3: SUPPORTED")
        assert await verifier.verify(CLAIMS, "evidence") == (1.0, [])
        assert gateway.calls[0]["model"] == "gemini/verifier"      # cross-family model

    async def test_unsupported_and_contradicted_claims_are_reported(self):
        verifier, _ = _verifier("1: SUPPORTED\n2: CONTRADICTED\n3: UNSUPPORTED")
        ratio, unsupported = await verifier.verify(CLAIMS, "evidence")
        assert ratio == 0.333
        assert unsupported == ["The total is 380.00 USD", "Budget is sufficient"]

    @pytest.mark.parametrize("failure", [
        GatewayError("All retries exhausted"),           # provider down / timed out
        TimeoutError("verifier timed out"),
        RuntimeError("anything unexpected"),
    ])
    async def test_verifier_failure_or_timeout_scores_zero(self, failure):
        verifier, _ = _verifier(failure)
        assert await verifier.verify(CLAIMS, "evidence") == (0.0, CLAIMS)

    @pytest.mark.parametrize("reply", [
        "",                                              # empty reply
        "All three claims look fine to me.",             # wrong format
        "1: SUPPORTED\n2: SUPPORTED",                    # one claim has no verdict
        "1: SUPPORTED\n1: SUPPORTED\n1: SUPPORTED",      # same claim three times
        "SUPPORTED\nSUPPORTED\nSUPPORTED",               # no claim numbers
    ])
    async def test_invalid_verifier_output_scores_zero(self, reply):
        verifier, _ = _verifier(reply)
        ratio, unsupported = await verifier.verify(CLAIMS, "evidence")
        assert ratio == 0.0 and len(unsupported) == 3

    async def test_no_claims_is_not_a_pass(self):
        verifier, gateway = _verifier("1: SUPPORTED")
        assert await verifier.verify([], "evidence") == (0.0, [])
        assert gateway.calls == []

    async def test_evidence_and_claims_are_sent_to_the_verifier(self):
        verifier, gateway = _verifier("1: SUPPORTED\n2: SUPPORTED\n3: SUPPORTED")
        await verifier.verify(CLAIMS, "TOOL RESULTS: vendor status PREFERRED")
        sent = gateway.calls[0]["messages"][-1]["content"]
        assert "TOOL RESULTS: vendor status PREFERRED" in sent
        assert "2. The total is 380.00 USD" in sent


# ---------------------------------------------------------------------------
# Synthesis + deterministic contradiction check
# ---------------------------------------------------------------------------

DONE = {"lookup_vendor": {"status": "APPROVED"}, "check_budget": {"available_usd": 15000.0}}


class TestContradictions:
    def test_consistent_facts_have_no_contradictions(self):
        rationale = Synthesis(claims=["x"], vendor_status="approved", total_usd=9765.0,
                              available_budget_usd=15000.0)
        assert contradictions(rationale, DONE, "9765.00") == []

    def test_other_words_for_an_unregistered_vendor_are_not_a_contradiction(self):
        for words in ("NOT FOUND", "not_found", "Unregistered", "UNKNOWN"):
            assert contradictions(Synthesis(vendor_status=words), {}, None) == []

    def test_facts_left_out_are_not_contradictions(self):
        assert contradictions(Synthesis(claims=["x"]), DONE, "9765.00") == []

    def test_wrong_vendor_status_is_a_contradiction(self):
        found = contradictions(Synthesis(vendor_status="PREFERRED"), DONE, "9765.00")
        assert found == ["Rationale says vendor status is PREFERRED, vendor registry says APPROVED"]

    def test_claiming_a_status_for_an_unknown_vendor_is_a_contradiction(self):
        found = contradictions(Synthesis(vendor_status="APPROVED"), {}, "100.00")
        assert "vendor registry says UNKNOWN" in found[0]

    def test_wrong_total_is_a_contradiction(self):
        found = contradictions(Synthesis(total_usd=9000.0), DONE, "9765.00")
        assert found == ["Rationale says the total is 9000.0, computed total is 9765.00"]

    def test_stating_a_total_when_none_was_computed_is_a_contradiction(self):
        assert len(contradictions(Synthesis(total_usd=380.0), DONE, None)) == 1

    def test_wrong_budget_is_a_contradiction(self):
        found = contradictions(Synthesis(available_budget_usd=50000.0), DONE, "9765.00")
        assert "budget system says 15000.0" in found[0]


async def test_synthesizer_uses_reasoning_model_and_cleans_claims():
    scripted = Synthesis(claims=["  The vendor\nwas checked  ", "", "   "] + ["c"] * 10)
    gateway = FakeGateway({Synthesis: scripted})

    result, tokens = await Synthesizer(gateway, _Settings()).synthesize(MICE, "EVIDENCE TEXT")

    assert result.claims[0] == "The vendor was checked"      # one line, trimmed
    assert len(result.claims) == 6                           # blanks dropped, capped
    assert tokens == 15
    call = gateway.calls[0]
    assert call["model"] == "groq/reasoning"
    assert "EVIDENCE TEXT" in call["messages"][-1]["content"]
    assert "CDW Corp" in call["messages"][-1]["content"]
