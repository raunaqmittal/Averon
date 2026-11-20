"""
External tool integrations — Phase 3 implementation.

Tool registry with risk-tier classification:
- registry.py:    ToolRegistry — typed tool catalog with READ_ONLY/MUTATING tiers
- erp_db.py:      Vendor lookup, budget check, PO creation (psycopg3 parameterized SQL)
- fx_api.py:      Free public FX rate API with retry + seeded fallback
- math_engine.py: Python Decimal precision arithmetic (qty × price × fx + tax)
- notifier.py:    Webhook notification sink (fire-and-forget)

Security rules:
- Zero f-string SQL — all queries use psycopg3 parameterized placeholders
- MUTATING tools require server-verified approval_id before execution
- create_purchase_order uses UNIQUE(idempotency_key) — duplicate-safe
"""
