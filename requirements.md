# Averon — Requirements Overview

The brief: build an agentic AI workflow that interprets a business request, reasons across several steps, retrieves company knowledge, calls tools and returns a structured answer, with human approval, hallucination checks, evaluation, failure handling and a production deployment.

| Requirement | How Averon meets it |
|---|---|
| Interpret a request | Extracts supplier, item, quantity, price, currency, cost center and personal-data flag from plain English |
| Reason across steps | Plans a set of dependent steps and runs independent ones in parallel |
| Retrieve company knowledge | Meaning and keyword search over policy documents, with relevance grading |
| Call tools and APIs | Supplier registry, budget check, live exchange rates, total, purchase order |
| Structured answer | A validated decision packet with the outcome, evidence, score and order number |
| Human approval | Pauses before any order; a manager or finance reviewer approves, changes the quantity or rejects |
| Hallucination checks | Independent `Decimal` math, and a second AI family that checks every claim |
| Evaluation | ProcureBench-35 and two ablation experiments |
| Failure handling | Retries, model fallback, restart recovery; uncertain results go to a person |
| Deployment | Live on Render, Neon and Cloudflare Pages, all on free plans |

Full specification: [Docs/Project_Requirements.md](Docs/Project_Requirements.md). Results and known limits: [README.md](README.md).
