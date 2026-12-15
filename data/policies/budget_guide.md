# Enterprise Cost Center & Budget Management Guide (v2.1)

> **Document ID:** DOC-POL-BUDGET-2026-v2.1  
> **Status:** ACTIVE  
> **Effective Date:** January 1, 2026  
> **Author:** Global Corporate Finance & Controller Office  

---

## 1. Purpose & Scope

This guide defines the authoritative cost center codes, departmental ownership, annual budget caps, and fiscal authorization thresholds across all global business units. All procurement requests submitted to Averon must map to an active cost center code verified in the enterprise ERP database.

---

## 2. Standard Cost Center Codes & Allocations

| Cost Center ID | Department | Primary Focus | Standard Annual Allocation (USD) | Approval Tier Level |
|---|---|---|---|---|
| `IT-HARDWARE` | Information Technology | Laptops, peripherals, monitors, networking gear | $150,000 | Tier 0 / Tier 1 |
| `SAAS-EU` | Operations & Compliance | Enterprise cloud software, European data infrastructure | $80,000 | Tier 1 / Tier 2 (if PII) |
| `RESEARCH-AI` | R&D / Advanced Technology | Specialized compute, experimental tooling, R&D consulting | $35,000 | Tier 1 / Tier 2 |
| `MARKETING` | Growth & Marketing | Ad platforms, campaign tooling, collateral production | $60,000 | Tier 1 |
| `OPERATIONS` | General Operations | Office logistics, shipping, facilities equipment | $45,000 | Tier 0 / Tier 1 |
| `LEGAL` | Legal & Governance | Regulatory compliance, contract analysis, external audit | $50,000 | Tier 2 |

---

## 3. Budget Checking & Overdraft Policy

1. **Deterministic Verification Required:** Before generating a purchase order, the agent or procurement system must execute an automated balance check (`check_budget`) against the ERP database.
2. **Strict Zero-Overdraft Rule:** No purchase order shall be issued if the line-item total exceeds the cost center's available funds (`available_usd < requested_amount`).
3. **Multi-Currency Normalization:** All non-USD purchase amounts (EUR, GBP, CAD, etc.) must be converted using certified FX rates prior to assessing budget sufficiency.
4. **Insufficient Funds Protocol:** When available funds are insufficient, the workflow must halt and flag an overdraft error (`budget_ok = False`), escalating the request to Finance for supplemental budget reallocation.

---

## 4. Spend Authority Tiers

- **Tier 0 (≤ $500 USD):** Automatic straight-through processing if vendor is `PREFERRED` and no data privacy risks are present.
- **Tier 1 ($500.01 – $5,000 USD, or any amount up to $5,000 USD from an `APPROVED` vendor):** Requires Department Manager approval via Human-in-the-Loop review.
- **Tier 2 (> $5,000 USD, or Special Triggers):** Requires Corporate Finance & Legal sign-off. Triggered automatically by:
  - Spend exceeding $5,000 USD
  - Vendors with status `UNAPPROVED` or `BLACKLISTED`
  - Handling of employee or customer PII / confidential data
  - Policy discrepancies or superseded policy citations
