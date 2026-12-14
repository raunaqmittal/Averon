"""
Deterministic arithmetic + schema verifier (no LLM involved).

The verifier does NOT trust any total it is given. It recomputes
qty × unit_price × fx_rate itself in Decimal and compares that against:

  1. the total returned by the compute_total tool
  2. the total the workflow is carrying (the one a PO would be created for)
  3. any total the requester stated in the request text ("...that's $1,800 total")

and also checks:
  4. budget_available ≥ total
  5. all mandatory fields are present

math_ok = False (a system total is wrong) blocks the purchase order entirely.
stated_total_ok = False (the requester's own arithmetic is wrong) forces human review.
Any failure sets s_det = 0 in ERS and blocks Tier 0 auto-approval.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal


@dataclass
class DeterministicResult:
    math_ok: bool = True
    budget_ok: bool | None = None   # None when budget data not available
    schema_ok: bool = True
    stated_total_ok: bool = True    # False when the request's own stated total is wrong
    flags: list[str] = field(default_factory=list)

    @property
    def all_pass(self) -> bool:
        """True only when every available check passes."""
        return (
            self.math_ok
            and self.schema_ok
            and self.stated_total_ok
            and (self.budget_ok is not False)
        )


class DeterministicVerifier:
    """Run deterministic checks on the extracted request and tool results."""

    TOLERANCE = Decimal("0.01")

    @staticmethod
    def expected_total(quantity: float, unit_price: float, fx_rate: float) -> Decimal:
        """
        Independent recomputation: qty × unit_price × fx_rate, in Decimal.
        Deliberately does NOT call the math_engine functions the compute_total tool
        uses — a bug there must not be able to hide itself.
        """
        total = Decimal(str(quantity)) * Decimal(str(unit_price)) * Decimal(str(fx_rate))
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def verify_arithmetic(
        self,
        quantity: float,
        unit_price: float,
        fx_rate: float,
        reported_total_usd: float,
    ) -> bool:
        """Return True if reported_total matches qty × unit_price × fx_rate within ±$0.01."""
        expected = self.expected_total(quantity, unit_price, fx_rate)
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
        reported_total: str | float | None = None,
    ) -> DeterministicResult:
        """
        Run all deterministic checks and return a DeterministicResult.

        Args:
            extracted:      ExtractedRequest dict from state.
            tool_results:   tool_results dict from state (step_id → result).
            fx_rate:        FX rate used (1.0 for USD purchases).
            reported_total: the total the workflow is carrying (state["total_usd"]).
        """
        result = DeterministicResult()

        qty = extracted.get("quantity") or 0
        price = extracted.get("unit_price") or 0
        expected = self.expected_total(qty, price, fx_rate) if qty and price else None
        total_usd = float(expected) if expected is not None else 0.0

        # 1 + 2. Every total the SYSTEM produced must equal the independent recomputation
        reported: dict[str, str | float] = {}
        for res in tool_results.values():
            data = res.get("data") or {}
            if res.get("ok") and "grand_total_usd" in data:
                reported["compute_total tool"] = data["grand_total_usd"]
        if reported_total is not None:
            reported["workflow total"] = reported_total

        for source, value in reported.items():
            if expected is None or not self.verify_arithmetic(qty, price, fx_rate, float(value)):
                result.math_ok = False
                result.flags.append(
                    f"Math mismatch: {source} reports {value}, "
                    f"independent check gives {expected}"
                )

        # 3. A total stated by the requester (in the request's own currency, so no FX)
        stated = extracted.get("stated_total")
        if stated is not None and qty and price:
            in_request_currency = self.expected_total(qty, price, 1.0)
            if not self.verify_arithmetic(qty, price, 1.0, stated):
                result.stated_total_ok = False
                result.flags.append(
                    f"Stated total {stated} does not match "
                    f"quantity × unit price = {in_request_currency}"
                )

        # 4. Budget check — pull available_usd from tool results if present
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

        # 5. Schema / mandatory field check
        schema_ok, missing = self.verify_schema(extracted)
        result.schema_ok = schema_ok
        if missing:
            result.flags.append(f"Missing mandatory fields: {', '.join(missing)}")

        return result
