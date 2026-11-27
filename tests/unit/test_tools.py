"""
Unit tests for Phase 3 tools.

All DB and HTTP calls are mocked — no live connections needed.

Tests cover:
  ERPDatabaseTools:
    - lookup_vendor: found and not found
    - check_budget: found and available_usd calculation
    - create_purchase_order: new PO and idempotent duplicate

  FXAPIClient:
    - get_rate: live API success
    - get_rate: fallback when API fails
    - get_rate: same currency returns 1.0 (no API call)
    - get_rate: unknown pair with no fallback raises

  ToolRegistry:
    - catalog() returns all tool names
    - is_mutating() correctly classifies tools
    - call() dispatches lookup_vendor and compute_total
    - call() returns error dict for unknown tool
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# ERPDatabaseTools tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
async def test_lookup_vendor_found():
    """lookup_vendor returns a VendorRecord when the DB row exists."""
    from averon.tools.erp_db import ERPDatabaseTools, VendorRecord

    fake_row = ("CDW-001", "CDW Corp", "PREFERRED", "LOW", True, True, 5000.00)

    mock_cur = AsyncMock()
    mock_cur.fetchone = AsyncMock(return_value=fake_row)
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=False)

    mock_conn = MagicMock()
    mock_conn.cursor = MagicMock(return_value=mock_cur)
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.erp_db.get_connection", return_value=mock_conn):
        tools = ERPDatabaseTools()
        result = await tools.lookup_vendor("CDW Corp")

    assert isinstance(result, VendorRecord)
    assert result.vendor_id == "CDW-001"
    assert result.status == "PREFERRED"
    assert result.max_auto_usd == 5000.00


@pytest.mark.unit
@pytest.mark.asyncio
async def test_lookup_vendor_not_found():
    """lookup_vendor returns None when vendor is not in the registry."""
    from averon.tools.erp_db import ERPDatabaseTools

    mock_cur = AsyncMock()
    mock_cur.fetchone = AsyncMock(return_value=None)
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=False)

    mock_conn = MagicMock()
    mock_conn.cursor = MagicMock(return_value=mock_cur)
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.erp_db.get_connection", return_value=mock_conn):
        tools = ERPDatabaseTools()
        result = await tools.lookup_vendor("ShadowAI Labs")

    assert result is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_check_budget_available_usd():
    """check_budget returns BudgetRecord with correct available_usd calculation."""
    from averon.tools.erp_db import BudgetRecord, ERPDatabaseTools

    # allocated=50000, spent=22000, reserved=0 → available=28000
    fake_row = ("IT-HARDWARE", "Information Technology", 50000.00, 22000.00, 0.00)

    mock_cur = AsyncMock()
    mock_cur.fetchone = AsyncMock(return_value=fake_row)
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=False)

    mock_conn = MagicMock()
    mock_conn.cursor = MagicMock(return_value=mock_cur)
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.erp_db.get_connection", return_value=mock_conn):
        tools = ERPDatabaseTools()
        budget = await tools.check_budget("IT-HARDWARE")

    assert isinstance(budget, BudgetRecord)
    assert budget.available_usd == 28000.00


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_purchase_order_new():
    """create_purchase_order inserts a new PO and returns a PO number."""
    from averon.tools.erp_db import ERPDatabaseTools

    mock_cur = AsyncMock()
    # First fetchone: idempotency check → None (no existing PO)
    # Second fetchone: COUNT(*)+1 → seq=1
    mock_cur.fetchone = AsyncMock(side_effect=[None, (1,)])
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=False)

    mock_conn = MagicMock()
    mock_conn.cursor = MagicMock(return_value=mock_cur)
    mock_conn.commit = AsyncMock()
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.erp_db.get_connection", return_value=mock_conn):
        tools = ERPDatabaseTools()
        po = await tools.create_purchase_order(
            vendor_id="CDW-001",
            cost_center="IT-HARDWARE",
            amount_usd=380.00,
            idempotency_key="idem-abc-123",
            workflow_id="wf-001",
        )

    import datetime
    assert po.startswith(f"PO-{datetime.date.today().year}-")
    mock_conn.commit.assert_called_once()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_purchase_order_idempotent():
    """Duplicate idempotency_key returns existing PO without inserting again."""
    from averon.tools.erp_db import ERPDatabaseTools

    mock_cur = AsyncMock()
    # Idempotency check returns existing PO
    mock_cur.fetchone = AsyncMock(return_value=("PO-2026-0001",))
    mock_cur.__aenter__ = AsyncMock(return_value=mock_cur)
    mock_cur.__aexit__ = AsyncMock(return_value=False)

    mock_conn = MagicMock()
    mock_conn.cursor = MagicMock(return_value=mock_cur)
    mock_conn.commit = AsyncMock()
    mock_conn.__aenter__ = AsyncMock(return_value=mock_conn)
    mock_conn.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.erp_db.get_connection", return_value=mock_conn):
        tools = ERPDatabaseTools()
        po = await tools.create_purchase_order(
            vendor_id="CDW-001",
            cost_center="IT-HARDWARE",
            amount_usd=380.00,
            idempotency_key="idem-abc-123",
            workflow_id="wf-001",
        )

    assert po == "PO-2026-0001"
    # commit must NOT have been called (no new row inserted)
    mock_conn.commit.assert_not_called()


# ---------------------------------------------------------------------------
# FXAPIClient tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.asyncio
async def test_fx_same_currency():
    """Same from/to currency returns 1.0 without an API call."""
    from averon.tools.fx_api import FXAPIClient

    client = FXAPIClient()
    with patch("httpx.AsyncClient") as mock_http:
        rate, degraded = await client.get_rate("USD", "USD")

    mock_http.assert_not_called()
    assert rate == 1.0
    assert degraded is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fx_live_rate_success():
    """get_rate returns live rate and degraded=False on successful API call."""
    from averon.tools.fx_api import FXAPIClient

    fake_resp = MagicMock()
    fake_resp.raise_for_status = MagicMock()
    fake_resp.json = MagicMock(return_value={"rates": {"USD": 1.085}})

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(return_value=fake_resp)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.fx_api.httpx.AsyncClient", return_value=mock_client):
        client = FXAPIClient()
        rate, degraded = await client.get_rate("EUR", "USD")

    assert rate == 1.085
    assert degraded is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fx_fallback_on_api_error():
    """get_rate uses seeded fallback and returns degraded=True when API fails."""
    from averon.tools.fx_api import FXAPIClient

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=Exception("connection timeout"))
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.fx_api.httpx.AsyncClient", return_value=mock_client):
        client = FXAPIClient()
        rate, degraded = await client.get_rate("EUR", "USD")

    assert rate == 1.085   # seeded fallback value
    assert degraded is True


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fx_unknown_pair_raises():
    """get_rate raises if the API fails and there is no seeded fallback."""
    from averon.tools.fx_api import FXAPIClient

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=Exception("API down"))
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("averon.tools.fx_api.httpx.AsyncClient", return_value=mock_client):
        client = FXAPIClient()
        with pytest.raises(Exception, match="API down|connection|no seeded"):
            await client.get_rate("ZZZ", "USD")  # no seeded fallback for ZZZ


# ---------------------------------------------------------------------------
# ToolRegistry tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_registry_catalog_contains_all_tools():
    """catalog() lists all 5 expected tools."""
    from averon.tools.registry import ToolRegistry

    reg = ToolRegistry()
    names = {t["name"] for t in reg.catalog()}
    assert names == {
        "lookup_vendor", "check_budget", "get_fx_rate",
        "compute_total", "create_purchase_order",
    }


@pytest.mark.unit
def test_registry_is_mutating():
    """is_mutating() returns True only for create_purchase_order."""
    from averon.tools.registry import ToolRegistry

    reg = ToolRegistry()
    assert reg.is_mutating("create_purchase_order") is True
    assert reg.is_mutating("lookup_vendor") is False
    assert reg.is_mutating("check_budget") is False
    assert reg.is_mutating("get_fx_rate") is False
    assert reg.is_mutating("compute_total") is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_registry_call_compute_total():
    """registry.call('compute_total') returns correct USD totals."""
    from averon.tools.registry import ToolRegistry

    reg = ToolRegistry()
    result = await reg.call("compute_total", {
        "quantity": 4.0,
        "unit_price": 95.0,
        "fx_rate": 1.0,
        "tax_rate": 0.0,
    })

    assert result["ok"] is True
    assert result["data"]["grand_total_usd"] == 380.00
    assert result["degraded"] is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_registry_call_unknown_tool():
    """registry.call() returns ok=False for an unknown tool name."""
    from averon.tools.registry import ToolRegistry

    reg = ToolRegistry()
    result = await reg.call("does_not_exist", {})

    assert result["ok"] is False
    assert "Unknown tool" in result["error"]
