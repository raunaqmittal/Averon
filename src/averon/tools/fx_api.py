"""
FX Rate API client — Phase 3 implementation.

Primary:  open.er-api.com (free, no API key required)
Fallback: SEEDED_FX_RATES dict (used when API times out or returns error)

Returns (rate, degraded):
  - degraded=False → live rate from API
  - degraded=True  → seeded fallback rate; ERS.s_tool will be penalized
                      but the workflow continues (Scenario 3 fault injection)

Supported pairs: any {FROM}_USD (e.g. EUR_USD, GBP_USD).
If FROM == USD, returns 1.0 immediately (no API call needed).
"""

import logging

import httpx

logger = logging.getLogger(__name__)

# Seeded fallback rates (USD per 1 unit of FROM currency)
# Update these periodically to keep demo scenarios realistic.
SEEDED_FX_RATES: dict[str, float] = {
    "EUR_USD": 1.085,
    "GBP_USD": 1.270,
    "INR_USD": 0.012,
    "CAD_USD": 0.733,
    "AUD_USD": 0.650,
}

_FX_API_URL = "https://open.er-api.com/v6/latest/{base}"
_TIMEOUT_S = 5.0  # keeps Render Free latency budget under control


class FXAPIClient:
    """
    Fetches live FX rates with automatic fallback to seeded values.

    Usage:
        client = FXAPIClient()
        rate, degraded = await client.get_rate("EUR", "USD")
        # rate=1.085, degraded=False  (live)
        # rate=1.085, degraded=True   (fallback after API error)
    """

    async def get_rate(self, from_currency: str, to_currency: str = "USD") -> tuple[float, bool]:
        """
        Return (exchange_rate, degraded).

        Args:
            from_currency: ISO 4217 code (e.g. "EUR").
            to_currency:   ISO 4217 code, almost always "USD".

        Returns:
            (rate, degraded) where rate is how many to_currency per 1 from_currency.
        """
        from_currency = from_currency.upper()
        to_currency = to_currency.upper()

        # No conversion needed
        if from_currency == to_currency:
            return 1.0, False

        pair_key = f"{from_currency}_{to_currency}"

        # Try the live API
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
                resp = await client.get(_FX_API_URL.format(base=from_currency))
                resp.raise_for_status()
                data = resp.json()

            rate = data["rates"].get(to_currency)
            if rate is None:
                raise ValueError(f"Rate for {to_currency} not in API response")

            logger.info(
                "FX rate fetched (live)",
                extra={"pair": pair_key, "rate": rate},
            )
            return float(rate), False

        except Exception as exc:
            # API failed — fall back to seeded rates
            seeded = SEEDED_FX_RATES.get(pair_key)
            if seeded is not None:
                logger.warning(
                    "FX API failed, using seeded fallback",
                    extra={"pair": pair_key, "rate": seeded, "error": str(exc)},
                )
                return seeded, True

            # Unknown pair with no seeded fallback — re-raise so caller can handle
            logger.error(
                "FX API failed and no seeded fallback available",
                extra={"pair": pair_key, "error": str(exc)},
            )
            raise
