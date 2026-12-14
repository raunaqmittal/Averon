# Averon — Requirements Overview

This document provides a concise summary of the core business and architectural requirements for **Averon** (ProcureGuard Ops). For the comprehensive specifications, refer to [`Docs/Project_Requirements.md`](Docs/Project_Requirements.md), and for current verification status, see [`Docs/progress.md`](Docs/progress.md).

---

## 1. Executive Mandate

Build an agentic AI workflow that:
1. Interprets a business purchase request and extracts structured requirements.
2. Reasons across multiple dependency-aware steps using a Directed Acyclic Graph (DAG).
3. Retrieves enterprise knowledge using hybrid RAG (semantic + lexical) with CRAG relevance grading.
4. Invokes external tools and mock ERP databases (vendor compliance, budget check, FX conversion, PO creation).
5. Enforces deterministic Human-in-the-Loop (HITL) approval gates before any mutating action.
6. Performs two-layer hallucination verification (deterministic Python `Decimal` math + cross-family Gemini grounding).
7. Computes a transparent Execution Reliability Score (ERS) and returns a validated Pydantic v2 `ProcurementDecisionPacket`.
8. Provides automated evaluation benchmarks (ProcureBench-35) and deploys within strict $0 free-tier constraints.

---

## 2. System Architecture & Current Status

| Component | Technology | Role & Current Code Status |
|---|---|---|
| **Language & Environment** | Python 3.13.6 · uv | `src/averon/` layout, Pydantic v2 schemas |
| **Backend API** | FastAPI + Uvicorn | `health`, `workflows`, `approvals` implemented; `documents` route placeholder; per-user API-key auth with roles on every `/api/v1` route |
| **Agent Orchestration** | LangGraph 1.x | `StateGraph` DAG routing, Postgres checkpointing, HITL via dynamic `interrupt()` in the side-effect-free `approval_gate_node`; runs end to end against a local Postgres |
| **Database & Vector Search** | Neon PostgreSQL | `pgvector` (`halfvec(768)`) + `tsvector` schema & Neon project configured; live seed/migrate scripts ready |
| **LLM Gateway** | LiteLLM SDK | Implemented routing for Groq (reasoning/fast fallback) and Gemini (verifier) with backoff retries |
| **Tracing & Observability** | LangSmith | Conditional `@traceable` wrapper wired in `src/averon/llm/gateway.py` |
| **Evaluation Suite** | ProcureBench-35 | 35 cases in `evals/procurebench/cases.json`; `run_eval.py` & `ablations.py` pending API/import alignment |
| **Frontend** | React 18 + Vite + TypeScript | Plain-CSS SPA (`SubmitPage`, `StatusPage`, `ApprovalPage`, `DecisionPacket`), clean production build |

---

## 3. Critical Safety Rules (Non-Negotiable)

1. **Rule 0 — Clean, Readable Code:** Write simple, short, well-structured code suitable for a 4th-year college engineering showcase.
2. **Rule 1 — No Hardcoded Models:** All model strings originate dynamically from `settings.llm_tier_*`.
3. **Rule 2 — Raw SQL with Parameterization:** No SQLAlchemy. All database queries use raw `psycopg3` with `%s` parameterized arguments.
4. **Rule 3 — Deterministic Risk Tiers:** Risk classification (Tier 0 / Tier 1 / Tier 2) is calculated in pure Python by `RiskEngine` using verified DB data — never by an LLM.
5. **Rule 4 — Python Decimal Math:** Core financial calculations and deterministic checks use Python `Decimal` (`math_engine.py`, `deterministic.py`).
6. **Rule 5 — Cross-Family Verification:** Primary Groq reasoning is audited by an independent model family (Gemini). Never allow same-model self-checking.
7. **Rule 6 — Mutating Tools After `interrupt()`:** Mutating database or API calls (`create_purchase_order`) only execute in `post_approval_node`. Tier 1/2 pause first in `approval_gate_node`, which calls `interrupt()` and nothing else.
8. **Rule 7 — Enforced Module Boundaries:** Only `orchestration/` imports LangGraph. Only `api/` imports FastAPI.
9. **Rule 8 — Idempotency Guarantees:** Purchase order creation enforces a database `UNIQUE(idempotency_key)` constraint.
10. **Rule 9 — Zero Secrets in LLM Prompts:** Credentials and API keys never enter LLM prompt contexts.
11. **Rule 10 — Privacy Compliance:** Only synthetic or redacted data is transmitted to free-tier cloud LLMs (`google-genai` SDK).
