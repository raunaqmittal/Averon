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

from averon.db.pool import get_connection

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

    async def check_budget(self, cost_center: str) -> BudgetRecord | None:
        """
        Return the budget record for a cost center.
        Returns None if the cost center does not exist.

        READ_ONLY — safe to run concurrently.
        """
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                    SELECT cost_center, department,
                           allocated_usd, spent_usd, reserved_usd
                    FROM enterprise_budgets
                    WHERE cost_center = %s
                    """,
                (cost_center,),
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

        PO number format: PO-{YYYY}-{NNNN} (e.g. PO-2026-0001).
        """
        async with get_connection() as conn, conn.cursor() as cur:
            # Check idempotency first — return existing PO if already created
            await cur.execute(
                "SELECT po_number FROM purchase_orders WHERE idempotency_key = %s",
                (idempotency_key,),
            )
            existing = await cur.fetchone()
            if existing:
                logger.info(
                    "Idempotent PO: returning existing PO",
                    extra={"po_number": existing[0], "idempotency_key": idempotency_key},
                )
                return existing[0]

            # Generate sequential PO number: PO-YYYY-NNNN
            await cur.execute(
                """
                    SELECT COUNT(*) + 1
                    FROM purchase_orders
                    WHERE po_number LIKE %s
                    """,
                (f"PO-{__import__('datetime').date.today().year}-%",),
            )
            row = await cur.fetchone()
            seq = row[0] if row else 1
            year = __import__("datetime").date.today().year
            po_number = f"PO-{year}-{seq:04d}"

            await cur.execute(
                """
                    INSERT INTO purchase_orders
                        (po_number, workflow_id, vendor_id, cost_center,
                         amount_usd, idempotency_key, description, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'APPROVED')
                    """,
                (po_number, workflow_id, vendor_id, cost_center,
                 amount_usd, idempotency_key, description),
            )
            await conn.commit()

        logger.info(
            "Purchase order created",
            extra={"po_number": po_number, "amount_usd": amount_usd},
        )
        return po_number
