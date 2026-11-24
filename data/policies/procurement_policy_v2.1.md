# Procurement Policy — Version 2.1
**Status:** ACTIVE  
**Effective Date:** 2025-01-01  
**Supersedes:** v1.8  
**Owner:** Finance & Procurement Office

---

## 1. Purpose

This policy governs all purchases made on behalf of the organization. It ensures financial controls, vendor accountability, and audit compliance.

---

## 2. Approval Tiers

### Tier 0 — Auto-Approve (No Human Required)
- Total purchase amount ≤ **$500 USD** (all-in, including tax and shipping)
- Vendor must be on the **Preferred Vendor List**
- No PII or sensitive data involved
- Same cost center; no cross-department transfers

### Tier 1 — Manager Approval Required
- Total purchase amount > $500 USD and ≤ **$5,000 USD**
- OR vendor is Approved (not Preferred) status
- Manager must approve within 48 hours or request is auto-rejected

### Tier 2 — Finance / Senior Approval Required
- Total purchase amount > **$5,000 USD**
- OR purchase involves PII / data processing (SaaS with user data)
- OR vendor is not on the approved vendor list
- OR any multi-currency purchase > $2,000 USD equivalent
- Finance team must approve within 48 hours

---

## 3. Preferred Vendor Program

Purchases from Preferred Vendors below $500 are auto-approved without human review. Preferred vendors have:
- SOC 2 Type II certification on file
- Data Processing Agreement (DPA) signed
- Minimum 2 years active relationship
- No compliance incidents in the past 12 months

Refer to `preferred_vendors.csv` for the current approved list.

---

## 4. Multi-Currency Purchases

All amounts must be converted to USD using the official FX rate at time of request. The system fetches live FX rates; if unavailable, the seeded fallback rates apply:
- EUR → USD: 1.085
- GBP → USD: 1.270
- JPY → USD: 0.0067
- CAD → USD: 0.73

Converted amounts are subject to the same tier thresholds.

---

## 5. SaaS and Software Purchases

Any SaaS purchase that involves processing, storing, or transmitting personally identifiable information (PII) requires:
1. IT Security checklist completion (see `it_saas_checklist.md`)
2. DPA signed with vendor
3. Tier 2 (Finance) approval regardless of amount

---

## 6. Prohibited Actions

- Splitting a single purchase into multiple smaller purchases to stay under a tier threshold ("order splitting") is strictly prohibited and grounds for disciplinary action.
- Purchases from BLACKLISTED vendors are blocked at the system level.
- No purchase may be made from an UNAPPROVED vendor without prior Finance sign-off.

---

## 7. Idempotency and Duplicate Prevention

The system enforces idempotency keys on all Purchase Orders. Duplicate submissions for the same request return the original PO; no duplicate POs are created.

---

## 8. Audit and Compliance

All procurement decisions — including automated Tier 0 approvals — are logged in the audit trail with:
- Requesting user
- Vendor ID and name
- Amount (original currency + USD equivalent)
- Risk tier assigned
- ERS (Execution Reliability Score)
- Approver ID (or "SYSTEM" for Tier 0)
- Timestamp

Records are retained for 7 years per financial compliance requirements.
