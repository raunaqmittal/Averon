#!/usr/bin/env python3
"""
Seed the mock ERP tables with demo data.

Populates enterprise_vendors and enterprise_budgets with records
needed to reproduce the three demo scenarios exactly:

  Scenario 1 — Tier 0 Auto-Approve (Happy Path)
    Vendor: CDW Corp (PREFERRED, soc2_verified, max_auto_usd=5000)
    CC:     IT-HARDWARE → $50,000 allocated, $22,000 spent

  Scenario 2 — Tier 2 HITL + Edit (PII flag, multi-currency)
    Vendor: EuroMetric Software GmbH (APPROVED, dpa_on_file=True)
    CC:     SAAS-EU → €20,000 allocated equivalent

  Scenario 3 — Multi-Fault Rejection
    Vendor: ShadowAI Labs (UNAPPROVED — not in registry deliberately)
    CC:     RESEARCH-AI → low budget to trigger INSUFFICIENT flag

Usage:
    uv run python scripts/seed_db.py
"""

import asyncio
import os
import selectors
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


async def seed(database_url: str, users: list[tuple[str, str, str]] | None = None) -> None:
    """
    Seed vendors and budgets. `users` is an optional list of (email, role, api_key):
    each becomes a row in the users table (only the key's SHA-256 hash is stored).
    """
    import psycopg

    from averon.db.users import new_key_hash

    # Validate and hash every key BEFORE touching the database (raises on a short key)
    user_rows = [(email, role, new_key_hash(key)) for email, role, key in users or []]

    async with await psycopg.AsyncConnection.connect(database_url, autocommit=False) as conn:
        # ------------------------------------------------------------------
        # Vendors
        # ------------------------------------------------------------------
        vendors = [
            # Scenario 1: CDW Corp — PREFERRED, Tier-0 eligible (max_auto >= purchase)
            (
                "CDW-001", "CDW Corp", "PREFERRED", "LOW",
                True, True, 5000.00, "procurement@cdw.com",
            ),
            # Scenario 2: EuroMetric — APPROVED, handles PII data, DPA on file
            (
                "EURO-001", "EuroMetric Software GmbH", "APPROVED", "MEDIUM",
                True, True, None, "sales@eurometric.de",
            ),
            # Additional preferred vendors for general tests
            (
                "DELL-001", "Dell Technologies", "PREFERRED", "LOW",
                True, True, 10000.00, "procurement@dell.com",
            ),
            (
                "MSFT-001", "Microsoft Corporation", "PREFERRED", "LOW",
                True, True, 50000.00, "enterprise@microsoft.com",
            ),
            (
                "AWS-001", "Amazon Web Services", "APPROVED", "LOW",
                True, True, 25000.00, "aws-billing@amazon.com",
            ),
            # Blacklisted — for negative test cases
            (
                "SHADOW-001", "ShadowTech Industries", "BLACKLISTED", "HIGH",
                False, False, None, None,
            ),
        ]

        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO enterprise_vendors
                    (vendor_id, name, status, risk_level, soc2_verified, dpa_on_file,
                     max_auto_usd, contact_email)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (vendor_id) DO UPDATE SET
                    status        = EXCLUDED.status,
                    risk_level    = EXCLUDED.risk_level,
                    soc2_verified = EXCLUDED.soc2_verified,
                    dpa_on_file   = EXCLUDED.dpa_on_file,
                    max_auto_usd  = EXCLUDED.max_auto_usd,
                    contact_email = EXCLUDED.contact_email,
                    updated_at    = NOW()
                """,
                vendors,
            )
        print(f"  -> {len(vendors)} vendors seeded OK")

        # ------------------------------------------------------------------
        # Budgets
        # ------------------------------------------------------------------
        budgets = [
            # Scenario 1: IT-HARDWARE — plenty of room for a $380 purchase
            ("IT-HARDWARE", "Information Technology", 50000.00, 22000.00, 0.00),
            # Scenario 2: SAAS-EU — room for a ~$7,323 SaaS purchase
            ("SAAS-EU", "Software & Cloud Services", 30000.00, 15000.00, 0.00),
            # Scenario 3: RESEARCH-AI — intentionally tight to trigger INSUFFICIENT
            ("RESEARCH-AI", "Research & Development", 1000.00, 950.00, 0.00),
            # General purpose cost centers
            ("MARKETING", "Marketing", 20000.00, 8000.00, 0.00),
            ("OPERATIONS", "Operations", 100000.00, 45000.00, 10000.00),
            ("LEGAL", "Legal & Compliance", 15000.00, 7000.00, 2000.00),
        ]

        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO enterprise_budgets
                    (cost_center, department, allocated_usd, spent_usd, reserved_usd)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (cost_center) DO UPDATE SET
                    allocated_usd = EXCLUDED.allocated_usd,
                    spent_usd     = EXCLUDED.spent_usd,
                    reserved_usd  = EXCLUDED.reserved_usd,
                    updated_at    = NOW()
                """,
                budgets,
            )
        print(f"  -> {len(budgets)} budget records seeded OK")

        # ------------------------------------------------------------------
        # Users (API keys). Re-running updates the key and role for an email.
        # ------------------------------------------------------------------
        if user_rows:
            async with conn.cursor() as cur:
                await cur.executemany(
                    """
                    INSERT INTO users (email, role, hashed_key)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (email) DO UPDATE SET
                        role = EXCLUDED.role, hashed_key = EXCLUDED.hashed_key,
                        is_active = TRUE, updated_at = NOW()
                    """,
                    user_rows,
                )
        print(f"  -> {len(user_rows)} users seeded OK")

        await conn.commit()


def _load_env_url() -> str | None:
    env_path = Path(__file__).parent.parent / ".env"
    if not env_path.exists():
        return None
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("NEON_DATABASE_URL=") and not line.startswith("#"):
            value = line.split("=", 1)[1].strip().strip('"').strip("'")
            return value or None
    return None


def main() -> None:
    url = os.environ.get("NEON_DATABASE_URL") or _load_env_url()
    if not url:
        print("Error: NEON_DATABASE_URL not set in environment or .env")
        sys.exit(1)

    from averon.config import get_settings
    from averon.logging_config import safe_db_label

    print("Averon -- Seed Database")
    print(f"Target: {safe_db_label(url)}\n")   # host/db only — never credentials

    # Demo users: one per role, created only for keys that are set in the environment
    settings = get_settings()
    users = [
        (email, role, key)
        for email, role, key in (
            ("requester@averon.demo", "REQUESTER", settings.demo_requester_api_key),
            ("manager@averon.demo", "MANAGER", settings.demo_manager_api_key),
            ("finance@averon.demo", "FINANCE", settings.demo_finance_api_key),
        )
        if key
    ]
    if not users:
        print("NOTE: no DEMO_*_API_KEY set — no users seeded, so nobody can call the API.\n")

    loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
    asyncio.set_event_loop(loop)
    loop.run_until_complete(seed(url, users))
    loop.close()

    print("\nSeed complete. Demo scenarios are ready.")
    print("  Scenario 1: vendor='CDW Corp', cost_center='IT-HARDWARE'")
    print("  Scenario 2: vendor='EuroMetric Software GmbH', cost_center='SAAS-EU'")
    print("  Scenario 3: vendor='ShadowAI Labs' (not in registry), cost_center='RESEARCH-AI'")


if __name__ == "__main__":
    main()
