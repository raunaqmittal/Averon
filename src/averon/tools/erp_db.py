"""
Mock Enterprise ERP database tools.
- lookup_vendor(name) → vendor record from enterprise_vendors table
- check_budget(cost_center) → budget record from enterprise_budgets table
- create_purchase_order(...) → creates PO (MUTATING — only called after interrupt())

All SQL uses psycopg3 parameterized queries (%s placeholders, never f-strings).
create_purchase_order is idempotent via UNIQUE(idempotency_key).
Implementation: Phase 3
"""


class ERPDatabaseTools:
    """Phase 3 implementation pending."""
    pass
