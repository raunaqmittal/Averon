"""
Server-side risk policy engine — Phase 5.
Classifies procurement actions into Tier 0 / 1 / 2 using pure Python rules.
The LLM NEVER determines the risk tier.

Tier 0 (auto-approve):    total ≤ tier_0_max AND preferred vendor AND no PII AND no conflict
Tier 1 (manager):         total ≤ tier_1_max AND preferred/approved vendor AND no PII
                          AND no conflict (an APPROVED vendor is never Tier 0)
Tier 2 (finance/admin):   anything else (high value, PII, bad vendor, conflict), or a
                          foreign-currency purchase above foreign_max
"""

from dataclasses import dataclass, field
from decimal import Decimal

from averon.schemas.approval import RiskTier


@dataclass
class RiskAssessment:
    tier: RiskTier
    reasons: list[str] = field(default_factory=list)
    required_role: str | None = None   # None for Tier 0


class RiskEngine:
    """Pure Python risk classifier — no LLM, no DB calls."""

    def classify(
        self,
        total_usd: Decimal | float,
        vendor_status: str,
        handles_pii: bool,
        budget_sufficient: bool,
        policy_conflict_detected: bool,
        tier_0_max: float = 500.0,
        tier_1_max: float = 5000.0,
        foreign_currency: bool = False,
        foreign_max: float = 2000.0,
    ) -> RiskAssessment:
        """Return RiskAssessment with tier and human-readable reasons."""
        reasons: list[str] = []

        # Collect risk flags
        if not budget_sufficient:
            reasons.append("Insufficient budget")
        if handles_pii:
            reasons.append("Request handles PII data")
        if policy_conflict_detected:
            reasons.append("Active vs superseded policy conflict detected")
        if vendor_status not in ("PREFERRED", "APPROVED"):
            reasons.append(f"Vendor status is {vendor_status!r} (not preferred/approved)")
        if total_usd > tier_1_max:
            reasons.append(f"Total ${total_usd:,.2f} exceeds Tier 1 limit ${tier_1_max:,.0f}")
        elif total_usd > tier_0_max:
            reasons.append(f"Total ${total_usd:,.2f} exceeds Tier 0 limit ${tier_0_max:,.0f}")

        # Procurement Policy v2.1 §2: multi-currency purchases above $2,000 need finance
        foreign_over_limit = foreign_currency and total_usd > foreign_max
        if foreign_over_limit:
            reasons.append(f"Foreign-currency purchase exceeds ${foreign_max:,.0f}")

        # Tier 2: any high-risk flag
        tier2_flags = [
            not budget_sufficient,
            handles_pii,
            policy_conflict_detected,
            vendor_status not in ("PREFERRED", "APPROVED"),
            total_usd > tier_1_max,
            foreign_over_limit,
        ]
        if any(tier2_flags):
            return RiskAssessment(tier=RiskTier.TIER_2, reasons=reasons, required_role="FINANCE")

        # Tier 1: over the Tier 0 limit, or an APPROVED (not PREFERRED) vendor.
        # Procurement Policy v2.1 §2: only Preferred vendors may be auto-approved.
        if vendor_status != "PREFERRED":
            reasons.append("Vendor is APPROVED, not PREFERRED — manager approval required")
        if total_usd > tier_0_max or vendor_status != "PREFERRED":
            return RiskAssessment(tier=RiskTier.TIER_1, reasons=reasons, required_role="MANAGER")

        # Tier 0: preferred vendor, low value, no flags
        return RiskAssessment(tier=RiskTier.TIER_0, reasons=[], required_role=None)
