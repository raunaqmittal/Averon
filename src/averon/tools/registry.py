"""
Tool registry — catalog of all tools available to the DAG planner.

READ_ONLY tools: safe to run concurrently via asyncio.gather.
MUTATING tools:  require human approval before execution (Rule 6).

The DAG planner (Phase 4) reads TOOL_CATALOG to know which tools exist
and their risk tier. It never hardcodes tool names.
"""

from enum import StrEnum

from averon.tools.erp_db import ERPDatabaseTools
from averon.tools.fx_api import FXAPIClient
from averon.tools.math_engine import (
    apply_fx_conversion,
    compute_grand_total,
    compute_line_total,
)


class ToolRiskTier(StrEnum):
    READ_ONLY = "READ_ONLY"   # safe to run concurrently, no approval needed
    MUTATING = "MUTATING"     # writes to DB/external, requires human approval


# ---------------------------------------------------------------------------
# Tool catalog — single source of truth for the planner prompt injection
# ---------------------------------------------------------------------------

TOOL_CATALOG: list[dict] = [
    {
        "name": "lookup_vendor",
        "description": "Find a vendor by name in the approved vendor registry.",
        "risk_tier": ToolRiskTier.READ_ONLY,
        "args": {"vendor_name": "str"},
    },
    {
        "name": "check_budget",
        "description": "Return allocated, spent, and available budget for a cost center.",
        "risk_tier": ToolRiskTier.READ_ONLY,
        "args": {"cost_center": "str"},
    },
    {
        "name": "get_fx_rate",
        "description": "Fetch live FX exchange rate from {from_currency} to USD.",
        "risk_tier": ToolRiskTier.READ_ONLY,
        "args": {"from_currency": "str"},
    },
    {
        "name": "compute_total",
        "description": "Deterministically compute line total and grand total in USD.",
        "risk_tier": ToolRiskTier.READ_ONLY,
        "args": {
            "quantity": "float", "unit_price": "float",
            "fx_rate": "float", "tax_rate": "float",
        },
    },
    {
        "name": "create_purchase_order",
        "description": "Create an approved purchase order. MUTATING — requires approval first.",
        "risk_tier": ToolRiskTier.MUTATING,
        "args": {
            "vendor_id": "str",
            "cost_center": "str",
            "amount_usd": "float",
            "idempotency_key": "str",
            "description": "str",
        },
    },
]


def is_mutating(tool_name: str) -> bool:
    """True if the tool writes data. Decided by the catalog — never by the LLM."""
    return any(
        t["name"] == tool_name and t["risk_tier"] == ToolRiskTier.MUTATING for t in TOOL_CATALOG
    )


def bind_args(tool_name: str, extracted: dict, done: dict, workflow_id: str) -> dict:
    """
    Build a tool's arguments in code. The LLM only chooses WHICH tools run —
    it never supplies vendor IDs, amounts, FX rates or idempotency keys.

    Args:
        extracted:   ExtractedRequest dict (what the user asked for).
        done:        tool_name → data of tools that already succeeded.
        workflow_id: used to build the PO idempotency key.

    Raises ValueError when a needed value is missing (the step is then marked failed).
    """
    currency = (extracted.get("currency") or "").upper()

    if tool_name == "lookup_vendor":
        if not extracted.get("vendor_name"):
            raise ValueError("Vendor name is missing")
        return {"vendor_name": extracted["vendor_name"]}

    if tool_name == "check_budget":
        if not extracted.get("cost_center"):
            raise ValueError("Cost center is missing")
        return {"cost_center": extracted["cost_center"]}

    if tool_name == "get_fx_rate":
        if not currency:
            raise ValueError("Currency is missing")
        return {"from_currency": currency}

    if tool_name == "compute_total":
        if extracted.get("quantity") is None or extracted.get("unit_price") is None:
            raise ValueError("Quantity or unit price is missing")
        if currency == "USD":
            fx_rate = 1.0
        elif "get_fx_rate" in done:
            fx_rate = done["get_fx_rate"]["rate"]
        else:
            raise ValueError(f"No FX rate available for currency '{currency}'")
        return {
            "quantity": extracted["quantity"],
            "unit_price": extracted["unit_price"],
            "fx_rate": fx_rate,
        }

    if tool_name == "create_purchase_order":
        if "lookup_vendor" not in done:
            raise ValueError("Vendor is not in the registry — cannot create a purchase order")
        if done["lookup_vendor"].get("status") == "BLACKLISTED":
            raise ValueError("Vendor is blacklisted — purchase orders are not allowed")
        if "compute_total" not in done:
            raise ValueError("Total was not computed — cannot create a purchase order")
        if not extracted.get("cost_center"):
            raise ValueError("Cost center is missing")
        return {
            "vendor_id": done["lookup_vendor"]["vendor_id"],
            "cost_center": extracted["cost_center"],
            "amount_usd": done["compute_total"]["grand_total_usd"],
            "idempotency_key": f"po-{workflow_id}",
            "description": f"{extracted.get('quantity'):g} x {extracted.get('item_description')}",
        }

    raise ValueError(f"Unknown tool: {tool_name}")


class ToolRegistry:
    """
    Instantiates tool clients and dispatches tool calls by name.
    Used by the executor node (Phase 5) to run plan steps.
    """

    def __init__(self) -> None:
        self._erp = ERPDatabaseTools()
        self._fx = FXAPIClient()

    def catalog(self) -> list[dict]:
        """Return the tool catalog (for planner prompt injection)."""
        return TOOL_CATALOG

    def is_mutating(self, tool_name: str) -> bool:
        """Return True if the named tool is MUTATING (requires approval)."""
        return is_mutating(tool_name)

    async def call(self, tool_name: str, args: dict, workflow_id: str = "") -> dict:
        """
        Dispatch a tool call by name. Returns a result dict with:
          {"ok": True, "data": ..., "degraded": False}  on success
          {"ok": False, "error": "...", "degraded": True} on failure

        Degraded results (FX fallback) set ok=True but degraded=True
        so ERS.s_tool can be penalized without halting the workflow.
        """
        try:
            if tool_name == "lookup_vendor":
                vendor = await self._erp.lookup_vendor(args["vendor_name"])
                data = vendor.__dict__ if vendor else None
                return {"ok": True, "data": data, "degraded": False}

            if tool_name == "check_budget":
                budget = await self._erp.check_budget(args["cost_center"], workflow_id)
                if budget:
                    data = {**budget.__dict__, "available_usd": budget.available_usd}
                else:
                    data = None
                return {"ok": True, "data": data, "degraded": False}

            if tool_name == "get_fx_rate":
                rate, degraded = await self._fx.get_rate(args["from_currency"])
                return {"ok": True, "data": {"rate": rate}, "degraded": degraded}

            if tool_name == "compute_total":
                line = compute_line_total(args["quantity"], args["unit_price"])
                fx_rate = args.get("fx_rate", 1.0)
                if fx_rate != 1.0:
                    line = apply_fx_conversion(line, fx_rate)
                grand = compute_grand_total(line, args.get("tax_rate", 0.0))
                return {
                    "ok": True,
                    "data": {"line_total_usd": float(line), "grand_total_usd": float(grand)},
                    "degraded": False,
                }

            if tool_name == "create_purchase_order":
                po = await self._erp.create_purchase_order(
                    vendor_id=args["vendor_id"],
                    cost_center=args["cost_center"],
                    amount_usd=args["amount_usd"],
                    idempotency_key=args["idempotency_key"],
                    workflow_id=workflow_id,
                    description=args.get("description", ""),
                )
                return {"ok": True, "data": {"po_number": po}, "degraded": False}

            return {"ok": False, "error": f"Unknown tool: {tool_name}", "degraded": False}

        except Exception as exc:
            return {"ok": False, "error": str(exc), "degraded": True}
