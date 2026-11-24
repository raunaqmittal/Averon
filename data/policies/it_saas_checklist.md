# IT Security Checklist for SaaS Purchases
**Status:** ACTIVE  
**Version:** 1.3  
**Effective Date:** 2024-03-01  
**Owner:** IT Security Team

---

## Purpose

This checklist must be completed for any SaaS (Software-as-a-Service) purchase that involves:
- Processing, storing, or transmitting **personally identifiable information (PII)**
- Access to internal systems or corporate network
- Integration with existing enterprise data sources

Failure to complete this checklist blocks Tier 2 approval.

---

## Section A — Vendor Security Posture

### A1. Certifications (Required)
- [ ] SOC 2 Type II report obtained and reviewed (must be less than 12 months old)
- [ ] ISO 27001 certification (preferred, not mandatory)
- [ ] Vendor has a published security contact / PSIRT team

### A2. Data Processing Agreement
- [ ] DPA signed between vendor and organization
- [ ] DPA covers GDPR / CCPA / applicable local regulations
- [ ] Sub-processor list reviewed and approved by Legal

### A3. Penetration Testing
- [ ] Vendor provides annual pentest summary (last 12 months)
- [ ] No critical or high-severity unresolved findings

---

## Section B — Data Classification

### B1. What data will the vendor access?
Select all that apply:
- [ ] Employee PII (names, emails, HR data)
- [ ] Customer PII (names, payment data, contact info)
- [ ] Financial data (invoices, budgets, payroll)
- [ ] Intellectual property / source code
- [ ] None of the above — no PII involved

> If ANY PII box is checked, this purchase is automatically classified as **Tier 2** regardless of amount.

### B2. Data Residency
- [ ] Data stored in approved regions (EU / US / confirmed by contract)
- [ ] No data transfer to countries without adequacy decision (unless SCCs in place)

---

## Section C — Access Control

### C1. Authentication
- [ ] Vendor supports SSO / SAML 2.0 integration with our identity provider
- [ ] MFA enforced for all user accounts
- [ ] Role-based access control (RBAC) available

### C2. Offboarding
- [ ] Data deletion / export process documented
- [ ] Vendor confirms deletion within 30 days of contract termination

---

## Section D — Incident Response

- [ ] Vendor has documented incident response plan
- [ ] Breach notification SLA ≤ 72 hours (GDPR requirement)
- [ ] Contact point for security incidents provided

---

## Approval

| Field | Value |
|---|---|
| Requester | — |
| Vendor Name | — |
| Completion Date | — |
| IT Security Reviewer | — |
| Decision | APPROVED / REJECTED / CONDITIONAL |

> A CONDITIONAL approval requires all conditions resolved within 30 days or the PO is cancelled.
