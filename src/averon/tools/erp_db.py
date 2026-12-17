"""
Mock Enterprise ERP database tools — Phase 3 implementation.

Three tools, all using raw psycopg3 (no SQLAlchemy, Rule 2):

  lookup_vendor(vendor_name)         → VendorRecord | None
  check_budget(cost_center)          → BudgetRecord | None
  create_purchase_order(...)         → po_number string  [MUTATING]

create_purchase_order is idempotent: UNIQUE(idempotency_key) means a duplicate
call returns the existing PO number instead of creating a second one (Rule 8).

MUTATING tools must only be called from the post_approval_node in the
LangGraph workflow — never before interrupt() (Rule 6).
"""

import logging
from dataclasses import dataclass
from decimal import Decimal

from psycopg import AsyncCursor
from psycopg.errors import ForeignKeyViolation

from averon.db.audit import write_audit
from averon.db.demo import current_demo_run
from averon.db.pool import get_connection
from averon.db.workflow_store import workflow_owner

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Return types — simple dataclasses (no Pydantic overhead for internal tools)
# ---------------------------------------------------------------------------

@dataclass
class VendorRecord:
    vendor_id: str
    name: str
    status: str           # PREFERRED | APPROVED | UNAPPROVED | BLACKLISTED
    risk_level: str       # LOW | MEDIUM | HIGH
    soc2_verified: bool
    dpa_on_file: bool
    max_auto_usd: float | None


@dataclass
class BudgetRecord:
    cost_center: str
    department: str
    allocated_usd: float
    spent_usd: float
    reserved_usd: float

    @property
    def available_usd(self) -> float:
        """Spendable amount = allocated − spent − reserved."""
        return self.allocated_usd - self.spent_usd - self.reserved_usd


class InsufficientBudgetError(Exception):
    """The cost center cannot cover this purchase order."""


class VendorBlockedError(Exception):
    """The vendor is blacklisted — no purchase order may be created."""


async def _budget_scope(cur: AsyncCursor, workflow_id: str) -> str | None:
    """Allow standalone staff reads, but never lose or replace an active demo run."""
    active = current_demo_run.get()
    if active and workflow_id != active:
        raise ValueError("Unexpected workflow in demo execution")
    if not workflow_id:
        return None
    _, sid = await workflow_owner(cur, workflow_id)
    if active and not sid:
        raise ValueError("Missing demo ownership")
    return sid


# ---------------------------------------------------------------------------
# ERP tools
# ---------------------------------------------------------------------------

class ERPDatabaseTools:
    """
    Read-only lookups (lookup_vendor, check_budget) and one MUTATING tool
    (create_purchase_order). All hits the mock enterprise_* tables in Neon.
    """

    async def lookup_vendor(self, vendor_name: str) -> VendorRecord | None:
        """
        Find a vendor by name (case-insensitive ILIKE search).
        Returns the best match or None if not in the approved registry.

        READ_ONLY — safe to run concurrently.
        """
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                    SELECT vendor_id, name, status, risk_level,
                           soc2_verified, dpa_on_file, max_auto_usd
                    FROM enterprise_vendors
                    WHERE name ILIKE %s
                    LIMIT 1
                    """,
                (f"%{vendor_name}%",),
            )
            row = await cur.fetchone()

        if row is None:
            logger.info("Vendor not found in registry", extra={"vendor_name": vendor_name})
            return None

        return VendorRecord(
            vendor_id=row[0],
            name=row[1],
            status=row[2],
            risk_level=row[3],
            soc2_verified=row[4],
            dpa_on_file=row[5],
            max_auto_usd=float(row[6]) if row[6] is not None else None,
        )

    async def directory(self) -> dict:
        """Suppliers that can be bought from and all cost centers, by name. READ_ONLY."""
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT name, status FROM enterprise_vendors "
                "WHERE status IN ('PREFERRED', 'APPROVED') ORDER BY status DESC, name"
            )
            suppliers = [{"name": r[0], "status": r[1]} for r in await cur.fetchall()]
            await cur.execute(
                "SELECT cost_center, department FROM enterprise_budgets ORDER BY cost_center"
            )
            centers = [{"code": r[0], "department": r[1]} for r in await cur.fetchall()]
        return {"suppliers": suppliers, "cost_centers": centers}

    async def check_budget(self, cost_center: str, workflow_id: str = "") -> BudgetRecord | None:
        """
        Return the budget record for a cost center.
        Returns None if the cost center does not exist.

        READ_ONLY — safe to run concurrently.
        """
        async with get_connection() as conn, conn.cursor() as cur:
            sid = await _budget_scope(cur, workflow_id)
            if sid:
                await cur.execute(
                    """SELECT cost_center, department, allocated_usd, spent_usd, reserved_usd
                       FROM demo_budgets WHERE cost_center=%s AND demo_session_id=%s""",
                    (cost_center, sid),
                )
            else:
                await cur.execute(
                    """SELECT cost_center, department, allocated_usd, spent_usd, reserved_usd
                       FROM enterprise_budgets WHERE cost_center=%s""", (cost_center,),
                )
            row = await cur.fetchone()

        if row is None:
            logger.info("Cost center not found", extra={"cost_center": cost_center})
            return None

        return BudgetRecord(
            cost_center=row[0],
            department=row[1],
            allocated_usd=float(row[2]),
            spent_usd=float(row[3]),
            reserved_usd=float(row[4]),
        )

    async def create_purchase_order(
        self,
        vendor_id: str,
        cost_center: str,
        amount_usd: float,
        idempotency_key: str,
        workflow_id: str,
        description: str = "",
    ) -> str:
        """
        Insert a new purchase order and return its PO number.

        MUTATING — only call this from post_approval_node, after interrupt().
        Idempotent: if idempotency_key already exists, returns the existing PO number.

        PO number format: PO-{YYYY}-{NNNN} (e.g. PO-2026-0891), numbered by a DB sequence.

        ONE transaction: vendor check, PO insert, budget reservation and audit rows.
        If any part fails, none of it is kept.
          - VendorBlockedError       vendor is blacklisted right now
          - InsufficientBudgetError  the cost center cannot cover the amount
        """
        amount = Decimal(str(amount_usd))

        async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
            # Re-read the vendor's CURRENT status (it may have changed while the request
            # waited for approval). A blacklisted vendor never gets a PO.
            await cur.execute(
                "SELECT status FROM enterprise_vendors WHERE vendor_id = %s FOR SHARE",
                (vendor_id,),
            )
            vendor = await cur.fetchone()
            if vendor and vendor[0] == "BLACKLISTED":
                raise VendorBlockedError(f"Vendor {vendor_id} is blacklisted — no PO allowed")

            try:
                if not workflow_id:
                    raise LookupError("Missing purchase workflow")
                sid = await _budget_scope(cur, workflow_id)
            except LookupError as exc:
                raise ForeignKeyViolation("Missing purchase workflow") from exc
            if sid:
                # Exactly one synthetic order per workflow, even on resumed calls.
                idempotency_key = f"demo-po-{workflow_id}"

            # One atomic statement: insert, unless this idempotency key already has a PO.
            # The number comes from a sequence, so concurrent POs never share one.
            await cur.execute(
                """
                INSERT INTO purchase_orders
                    (po_number, workflow_id, vendor_id, cost_center,
                     amount_usd, idempotency_key, description, status)
                VALUES (
                    COALESCE(%s, 'PO-' || to_char(NOW(), 'YYYY') || '-'
                          || lpad(nextval('po_number_seq')::text, 4, '0')),
                    %s, %s, %s, %s, %s, %s, 'APPROVED'
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING po_number
                """,
                (f"DEMO-{workflow_id}" if sid else None, workflow_id, vendor_id, cost_center,
                 amount, idempotency_key, description),
            )
            row = await cur.fetchone()

            if row is None:
                # Duplicate call (retry / resume): return the PO that already exists
                await cur.execute(
                    """SELECT po_number FROM purchase_orders
                       WHERE idempotency_key = %s AND workflow_id=%s""",
                    (idempotency_key, workflow_id),
                )
                existing = await cur.fetchone()
                if not existing:
                    raise ValueError("Order belongs to another workflow")
                logger.info(
                    "Idempotent PO: returning existing PO",
                    extra={"po_number": existing[0], "idempotency_key": idempotency_key},  # type: ignore[index]
                )
                return existing[0]  # type: ignore[index]

            po_number = row[0]

            # Reserve the money — only reached for a NEW PO, so a retry never reserves twice.
            # The WHERE clause is checked while this row is locked, so concurrent purchase
            # orders queue up here and can never push the budget below zero.
            if sid:
                await cur.execute(
                    """UPDATE demo_budgets SET reserved_usd=reserved_usd+%s, updated_at=now()
                       WHERE cost_center=%s AND demo_session_id=%s
                         AND allocated_usd-spent_usd-reserved_usd >= %s
                       RETURNING reserved_usd, allocated_usd-spent_usd-reserved_usd""",
                    (amount, cost_center, sid, amount),
                )
            else:
                await cur.execute(
                    """UPDATE enterprise_budgets SET reserved_usd=reserved_usd+%s, updated_at=now()
                       WHERE cost_center=%s AND allocated_usd-spent_usd-reserved_usd >= %s
                       RETURNING reserved_usd, allocated_usd-spent_usd-reserved_usd""",
                    (amount, cost_center, amount),
                )
            budget = await cur.fetchone()
            if budget is None:
                # Raising rolls back the PO insert above
                raise InsufficientBudgetError(
                    f"Insufficient budget in {cost_center} for ${amount:,.2f}"
                )

            # Same transaction: a PO never exists without its reservation and audit rows
            await write_audit(
                cur, workflow_id or None, "AGENT", "BUDGET_RESERVED",
                {"cost_center": cost_center, "amount_usd": str(amount),
                 "reserved_after_usd": str(budget[0]), "available_after_usd": str(budget[1])},
            )
            await write_audit(
                cur, workflow_id or None, "AGENT", "PO_CREATED",
                {"po_number": po_number, "vendor_id": vendor_id, "cost_center": cost_center,
                 "amount_usd": str(amount)},
            )

        logger.info(
            "Purchase order created",
            extra={"po_number": po_number, "amount_usd": amount_usd},
        )
        return po_number
