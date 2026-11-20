"""
Server-side risk policy engine.
Classifies procurement actions into Tier 0 / 1 / 2 using pure Python rules.
The LLM NEVER determines the risk tier.

Tier 0 (auto-approve):   total ≤ $500 AND preferred vendor AND no PII
Tier 1 (manager approval): total ≤ $5,000 AND no PII AND no policy conflict
Tier 2 (finance approval): anything else (high value, PII, bad vendor, conflict)

Thresholds come from settings (tier_0_max_usd, tier_1_max_usd).
Implementation: Phase 6
"""

from dataclasses import dataclass, field

from averon.schemas.approval import RiskTier


@dataclass
class RiskAssessment:
    tier: RiskTier
    reasons: list[str] = field(default_factory=list)
    required_role: str | None = None   # None for Tier 0


class RiskEngine:
    """Phase 6 implementation pending."""

    def classify(
        self,
        total_usd: float,
        vendor_status: str,
        handles_pii: bool,
        budget_sufficient: bool,
        policy_conflict_detected: bool,
        tier_0_max: float = 500.0,
        tier_1_max: float = 5000.0,
    ) -> RiskAssessment:
        """Classify risk tier from verified data. No LLM involved."""
        raise NotImplementedError("Phase 6")
