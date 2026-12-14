"""
create_purchase_order against a real Postgres — idempotency, numbering, integrity.

Replaces the two mock-cursor unit tests (test_create_purchase_order_new / _idempotent)
with the same checks on a real database, plus concurrency, rollback and foreign keys.
"""

import asyncio
import datetime
import re
import uuid
from decimal import Decimal

import psycopg
import pytest

from averon.db import workflow_store as store
from averon.tools import erp_db
from averon.tools.erp_db import ERPDatabaseTools

pytestmark = pytest.mark.integration

PO_FORMAT = re.compile(rf"^PO-{datetime.date.today().year}-\d{{4,}}$")


async def _new_run() -> str:
    workflow_id = str(uuid.uuid4())
    await store.create_run(workflow_id, "test request", idempotency_key=workflow_id)
    return workflow_id


def _create(workflow_id: str, key: str, amount: float = 380.00):
    return ERPDatabaseTools().create_purchase_order(
        vendor_id="CDW-001", cost_center="IT-HARDWARE", amount_usd=amount,
        idempotency_key=key, workflow_id=workflow_id, description="4 x mice",
    )


def _pos(db_url: str) -> list[tuple]:
    with psycopg.connect(db_url) as conn:
        return conn.execute(
            "SELECT po_number, workflow_id::text, vendor_id, cost_center, amount_usd, "
            "idempotency_key, status FROM purchase_orders ORDER BY po_number"
        ).fetchall()


async def test_new_po_is_inserted_with_correct_values(db):
    workflow_id = await _new_run()
    po_number = await _create(workflow_id, "key-1")

    assert PO_FORMAT.match(po_number)
    assert _pos(db) == [
        (po_number, workflow_id, "CDW-001", "IT-HARDWARE", Decimal("380.00"), "key-1", "APPROVED")
    ]


async def test_same_idempotency_key_returns_existing_po(db):
    workflow_id = await _new_run()
    first = await _create(workflow_id, "key-1")
    second = await _create(workflow_id, "key-1", amount=999.99)   # a retry — must not re-insert

    assert second == first
    assert len(_pos(db)) == 1
    assert _pos(db)[0][4] == Decimal("380.00")                    # original amount kept


async def test_ten_concurrent_calls_with_one_key_create_one_po(db):
    workflow_id = await _new_run()
    numbers = await asyncio.gather(*[_create(workflow_id, "same-key") for _ in range(10)])

    assert len(set(numbers)) == 1
    assert len(_pos(db)) == 1


async def test_concurrent_pos_with_different_keys_get_distinct_numbers(db):
    workflow_id = await _new_run()
    numbers = await asyncio.gather(*[_create(workflow_id, f"key-{i}") for i in range(10)])

    assert len(set(numbers)) == 10
    assert len(_pos(db)) == 10


async def test_po_and_audit_row_are_written_together(db):
    workflow_id = await _new_run()
    po_number = await _create(workflow_id, "key-1")

    with psycopg.connect(db) as conn:
        audit = conn.execute(
            "SELECT actor_type, payload_json FROM audit_logs "
            "WHERE workflow_id = %s AND event_type = 'PO_CREATED'", (workflow_id,)
        ).fetchall()
    assert len(audit) == 1
    assert audit[0][0] == "AGENT"
    assert audit[0][1]["po_number"] == po_number
    assert audit[0][1]["amount_usd"] == "380.0"


async def test_failed_audit_write_rolls_back_the_po(db, monkeypatch):
    """If any part of the PO transaction fails, no purchase order is left behind."""
    async def broken_audit(*args, **kwargs):
        raise RuntimeError("audit table unavailable")

    monkeypatch.setattr(erp_db, "write_audit", broken_audit)
    workflow_id = await _new_run()

    with pytest.raises(RuntimeError, match="audit table unavailable"):
        await _create(workflow_id, "key-1")
    assert _pos(db) == []


async def test_po_requires_an_existing_workflow_run(db):
    """Foreign key: a PO cannot point at a workflow that was never recorded."""
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await _create(str(uuid.uuid4()), "key-1")
    assert _pos(db) == []


async def test_po_requires_a_registered_vendor(db):
    workflow_id = await _new_run()
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await ERPDatabaseTools().create_purchase_order(
            vendor_id="NOPE-999", cost_center="IT-HARDWARE", amount_usd=10.0,
            idempotency_key="key-1", workflow_id=workflow_id,
        )
    assert _pos(db) == []


async def test_po_amount_must_be_positive(db):
    workflow_id = await _new_run()
    with pytest.raises(psycopg.errors.CheckViolation):
        await _create(workflow_id, "key-1", amount=0)
    assert _pos(db) == []


async def test_audit_log_is_append_only(db):
    workflow_id = await _new_run()                        # writes a WORKFLOW_SUBMITTED row
    with psycopg.connect(db) as conn:
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            conn.execute("UPDATE audit_logs SET event_type = 'TAMPERED'")
        conn.rollback()
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            conn.execute("DELETE FROM audit_logs")
        conn.rollback()
        count = conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE workflow_id = %s", (workflow_id,)
        ).fetchone()[0]
    assert count == 1
