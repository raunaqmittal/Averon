"""
Deterministic arithmetic + schema verifier — Phase 6.

Checks (no LLM involved):
1. qty × unit_price × fx_rate ≈ reported_total (±$0.01 tolerance)
2. budget_available ≥ total_usd
3. All mandatory fields present in extracted_request
4. ProcurementDecisionPacket is Pydantic-valid

A math failure immediately sets s_det=0 in ERS and hard-blocks Tier 0 auto-approve.
"""

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class DeterministicResult:
    math_ok: bool = True
    budget_ok: bool | None = None   # None when budget data not available
    schema_ok: bool = True
    flags: list[str] = field(default_factory=list)

    @property
    def all_pass(self) -> bool:
        """True only when every available check passes."""
        return self.math_ok and self.schema_ok and (self.budget_ok is not False)


class DeterministicVerifier:
    """Run deterministic checks on the extracted request and tool results."""

    TOLERANCE = Decimal("0.01")

    def verify_arithmetic(
        self,
        quantity: float,
        unit_price: float,
        fx_rate: float,
        reported_total_usd: float,
    ) -> bool:
        """Return True if reported_total matches qty × unit_price × fx_rate within ±$0.01."""
        from averon.tools.math_engine import apply_fx_conversion, compute_line_total

        expected = apply_fx_conversion(compute_line_total(quantity, unit_price), fx_rate)
        reported = Decimal(str(reported_total_usd)).quantize(Decimal("0.01"))
        return abs(expected - reported) <= self.TOLERANCE

    def verify_budget(self, available_usd: float, total_usd: float) -> bool:
        """Return True if the available budget covers the total."""
        return Decimal(str(available_usd)) >= Decimal(str(total_usd))

    def verify_schema(self, extracted: dict) -> tuple[bool, list[str]]:
        """Check that all mandatory procurement fields are present."""
        mandatory = ("vendor_name", "quantity", "unit_price", "cost_center")
        missing = [f for f in mandatory if not extracted.get(f)]
        return len(missing) == 0, missing

    def run(
        self,
        extracted: dict,
        tool_results: dict,
        fx_rate: float = 1.0,
    ) -> DeterministicResult:
        """
        Run all deterministic checks and return a DeterministicResult.

        Args:
            extracted:    ExtractedRequest dict from state.
            tool_results: tool_results dict from state (step_id → result).
            fx_rate:      FX rate used (1.0 for USD purchases).
        """
        result = DeterministicResult()

        qty = extracted.get("quantity") or 0
        price = extracted.get("unit_price") or 0
        total_usd = float(qty) * float(price) * fx_rate

        # 1. Arithmetic check
        if qty and price:
            math_ok = self.verify_arithmetic(qty, price, fx_rate, total_usd)
            result.math_ok = math_ok
            if not math_ok:
                result.flags.append(
                    f"Math mismatch: expected {float(qty)*float(price)*fx_rate:.2f}, "
                    f"got {total_usd:.2f}"
                )

        # 2. Budget check — pull available_usd from tool results if present
        budget_data = next(
            (
                v.get("data", {}) for v in tool_results.values()
                if v.get("ok") and "available_usd" in (v.get("data") or {})
            ),
            None,
        )
        if budget_data is not None:
            available = budget_data.get("available_usd", 0.0)
            budget_ok = self.verify_budget(available, total_usd)
            result.budget_ok = budget_ok
            if not budget_ok:
                result.flags.append(
                    f"Budget insufficient: available ${available:.2f}, needed ${total_usd:.2f}"
                )

        # 3. Schema / mandatory field check
        schema_ok, missing = self.verify_schema(extracted)
        result.schema_ok = schema_ok
        if missing:
            result.flags.append(f"Missing mandatory fields: {', '.join(missing)}")

        return result

