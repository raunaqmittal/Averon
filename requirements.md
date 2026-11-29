# Averon — Requirements Overview

This document provides a concise summary of the core business and architectural requirements for **Averon** (ProcureGuard Ops). For the comprehensive, exhaustive specifications, refer directly to [`Docs/Project_Requirements.md`](Docs/Project_Requirements.md).

---

## 1. Executive Mandate

Build an agentic AI workflow that:
1. Interprets a business purchase request and extracts structured requirements.
2. Reasons across multiple dependency-aware steps using a Directed Acyclic Graph (DAG).
3. Retrieves enterprise knowledge using hybrid RAG (semantic + lexical) with CRAG relevance grading.
4. Invokes external tools and mock ERP databases (vendor compliance, budget check, FX conversion, PO creation).
5. Enforces deterministic Human-in-the-Loop (HITL) approval gates before any mutating action.
6. Performs two-layer hallucination verification (deterministic Python Decimal math + cross-family Gemini grounding).
7. Computes a transparent Execution Reliability Score (ERS) and returns a validated Pydantic v2 `ProcurementDecisionPacket`.
8. Provides automated evaluation benchmarks (ProcureBench-35) and deploys within strict $0 free-tier constraints.

---

## 2. System Architecture & Invariants

| Component | Technology | Responsibility |
|---|---|---|
| **Language & Environment** | Python 3.13.6 · uv | Strict typing, Pydantic v2 schemas, modular `src/averon/` layout |
| **Backend API** | FastAPI + Uvicorn | Async workflow submission (`HTTP 202`), polling, RFC 7807 error envelopes |
| **Agent Orchestration** | LangGraph 1.x | State machine, conditional DAG routing, durable HITL pause/resume via `interrupt()` |
| **Database & Vector Search** | Neon PostgreSQL | Serverless PostgreSQL + pgvector (`halfvec(768)`) + `tsvector`, checkpoint persistence |
| **LLM Gateway** | LiteLLM SDK | Provider-agnostic routing: Groq (reasoning) → Gemini (verification) → OpenRouter (fallback) |
| **Tracing & Observability** | LangSmith | `@traceable` call tracking, execution traces, token auditing |
| **Evaluation Suite** | ProcureBench-35 | 35 curated benchmark cases, retrieval & verification ablation studies |
| **Frontend** | React 18 + Vite + TypeScript | Interactive SPA with submit, live polling, approval actions, and ERS score display |

---

## 3. Critical Safety Rules (Non-Negotiable)

1. **Rule 0 — Clean, Readable Code:** Write simple, short, well-structured code suitable for an advanced collegiate engineering showcase.
2. **Rule 1 — No Hardcoded Models:** All model strings originate dynamically from `settings.llm_tier_*`.
3. **Rule 2 — Raw SQL with Parameterization:** No heavy ORMs (no SQLAlchemy). All database queries use raw `psycopg3` with `%s` parameterized arguments.
4. **Rule 3 — Deterministic Risk Tiers:** Risk classification (Tier 0 / Tier 1 / Tier 2) is calculated in pure Python by `RiskEngine` using verified DB data—never by an LLM.
5. **Rule 4 — Python Decimal Math:** All financial math, conversions, and totals are computed strictly in Python `Decimal`. LLMs are never trusted for math.
6. **Rule 5 — Cross-Family Verification:** Primary Groq reasoning is audited by an independent model family (Gemini). Never allow same-model self-checking.
7. **Rule 6 — Mutating Tools After `interrupt()`:** Mutating database or API calls (e.g. `create_purchase_order`) only occur in `post_approval_node` after human review.
8. **Rule 7 — Enforced Module Boundaries:** Only `orchestration/` imports LangGraph. Only `api/` imports FastAPI.
9. **Rule 8 — Idempotency Guarantees:** All purchase order creations enforce a database `UNIQUE(idempotency_key)` constraint.
10. **Rule 9 — Zero Secrets in LLM Prompts:** Credentials and API keys never enter LLM prompt contexts.
11. **Rule 10 — Privacy Compliance:** Only synthetic or redacted data is transmitted to free-tier cloud LLMs.
