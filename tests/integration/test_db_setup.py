"""
Integration tests against a real Postgres — no mocks.

Proves: migrations apply, seed data loads, and the read-only ERP tools run real SQL.
"""

import psycopg
import pytest

from averon.tools.erp_db import ERPDatabaseTools

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "users", "workflow_runs", "tool_invocations", "approval_requests", "audit_logs",
    "knowledge_documents", "document_chunks", "enterprise_budgets", "enterprise_vendors",
    "purchase_orders", "evaluation_runs",
}


async def test_migration_creates_all_tables(db):
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()
    assert {r[0] for r in rows} >= EXPECTED_TABLES


async def test_pgvector_halfvec_column_exists(db):
    with psycopg.connect(db) as conn:
        row = conn.execute(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid = 'document_chunks'::regclass AND attname = 'embedding'"
        ).fetchone()
    assert row[0] == "halfvec(768)"


async def test_lookup_vendor_real_sql(db):
    vendor = await ERPDatabaseTools().lookup_vendor("CDW Corp")
    assert vendor is not None
    assert vendor.vendor_id == "CDW-001"
    assert vendor.status == "PREFERRED"


async def test_lookup_vendor_unknown_returns_none(db):
    assert await ERPDatabaseTools().lookup_vendor("ShadowAI Labs") is None


async def test_check_budget_real_sql(db):
    budget = await ERPDatabaseTools().check_budget("IT-HARDWARE")
    assert budget is not None
    assert budget.available_usd == 28000.00

    tight = await ERPDatabaseTools().check_budget("RESEARCH-AI")
    assert tight.available_usd == 50.00


async def test_app_tables_start_empty(db):
    """The db fixture must give every test a clean slate."""
    with psycopg.connect(db) as conn:
        count = conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]
    assert count == 0
