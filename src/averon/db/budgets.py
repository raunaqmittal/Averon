"""Starting balances shared by the seed script and isolated demos."""

STARTING_BUDGETS = (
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
)
