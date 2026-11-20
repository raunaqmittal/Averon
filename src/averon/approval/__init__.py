"""
Risk engine and approval service — Phase 6 implementation.

- risk_engine.py:      Pure Python Tier 0/1/2 classification (NO LLM calls)
- approval_service.py: Row-locked approve/edit/reject + immutable audit_logs

Risk tiers (must match enterprise policy documents exactly):
    Tier 0: total_usd ≤ $500 AND vendor=PREFERRED AND handles_pii=False AND budget_ok AND no_flags
    Tier 1: $500 < total_usd ≤ $5,000 OR minor_sla_exception
    Tier 2: total_usd > $5,000 OR vendor=UNAPPROVED/NOT_FOUND OR handles_pii=True OR policy_conflict

The LLM never decides the risk tier. Only verified DB records + Python rules.
"""
