# Averon

> **Agentic AI Procurement, Vendor Approval & Budget Verification Service (ProcureGuard Ops)**

Averon is a stateful agentic AI workflow service engineered to automate enterprise procurement intake, vendor compliance, and budget verification with multi-step reasoning, deterministic arithmetic verification, hybrid enterprise retrieval, and durable human-in-the-loop (HITL) approval gates.

---

## Architecture & Technology Stack

| Component | Technology | Implementation Status |
|---|---|---|
| **Language & Environment** | Python 3.13.6 · uv 0.11.6 | Active (`src/averon/` src-layout) |
| **Backend API** | FastAPI + Uvicorn | `health`, `workflows`, `approvals` routes implemented (`documents` route is still a placeholder). Status and results are read from the `workflow_runs` table |
| **Agent Orchestration** | **LangGraph 1.x** | `StateGraph` DAG execution, conditional routing, durable Postgres checkpointing, HITL pause via dynamic `interrupt()` in the side-effect-free `approval_gate_node` |
| **LLM Gateway** | **LiteLLM SDK** | Provider-agnostic routing across Groq (primary/fast fallback) and Gemini (verifier) with exponential backoff retries |
| **Database & Vector Search** | **Neon Serverless Postgres** | Relational tables, `pgvector` embeddings (`halfvec(768)`) + `tsvector` full-text search, Neon project configured (`.neon`) |
| **Retrieval Engine (RAG)** | Hybrid `pgvector` + `tsvector` | Reciprocal Rank Fusion (SQL RRF) combining semantic cosine distance and BM25 rank, validated by CRAG grading |
| **Tracing & Evaluation** | **LangSmith** + ProcureBench-35 | Optional `@traceable` span decorator in `gateway.py` (`LANGSMITH_TRACING=true`); 35 benchmark cases in `evals/procurebench/cases.json` |
| **Frontend UI** | React 18 + TypeScript + Vite | SPA in `frontend/` using plain CSS and native `fetch()`, Cloudflare Pages config (`wrangler.toml`, `_redirects`) |

---

## Core Invariants & Safety Rules

1. **Strict LangGraph vs. LangSmith separation:** LangGraph runs the in-process stateful workflow (`StateGraph`, `interrupt()`); LangSmith provides optional external telemetry (`@traceable`).
2. **Deterministic arithmetic:** Core financial calculations, currency conversions, and budget sufficiency checks run in Python `Decimal` (`math_engine.py` + `deterministic.py`).
3. **Deterministic risk classification:** Risk tiers (Tier 0: Auto-approve ≤ $500; Tier 1: Manager approval ≤ $5,000; Tier 2: Finance sign-off) are computed in pure Python rules (`RiskEngine`) — never by an LLM.
4. **Cross-family verification:** Primary planning and claims (Groq LLaMA models) are verified by an independent model family (Gemini) to eliminate same-model self-preference bias.
5. **Durable HITL governance:** Mutating tools (`create_purchase_order`) run strictly in `post_approval_node`. Tier 1/2 pause first in `approval_gate_node`; Tier 0 goes straight there. The PO insert, budget reservation and audit rows share one transaction, with `UNIQUE(idempotency_key)` in PostgreSQL.
6. **Tool arguments are bound in code:** the LLM chooses which tools run; vendor IDs, amounts, FX rates and idempotency keys are built by `bind_args()` from verified data.
7. **Modern Google SDK:** Uses the unified `google-genai` SDK (`from google import genai`) rather than deprecated `google-generativeai`.

---

## Current Repository Status (Verified 2026-12-15)

The original Phases 0–10 scaffold could not start or complete a workflow. A 17-step hardening roadmap is fixing that with tests against a real Postgres. **Hardening roadmap Steps 0–10 of 17 complete (2026-12-15).**

| Area | Current Status | Details |
|---|---|---|
| **Tests** | ✅ **411 passing** | 148 unit, 28 integration, 156 workflow, 79 security. Integration, workflow and security suites run the real app, graph, tools and SQL against a local pgvector Postgres; only the LLM, embedding API and FX HTTP call are faked, and a network guard blocks any outside connection. |
| **Ruff / Mypy** | ✅ **Clean / 0 errors** | `uv run ruff check src/ tests/ evals/ scripts/` and `uv run mypy src/averon/ --ignore-missing-imports`. |
| **End-to-end workflow** | ✅ **Works locally** | Submit → extract → plan → retrieve → tools → verify → risk → (approval) → PO → packet, with rows in `workflow_runs`, `approval_requests`, `audit_logs`, `purchase_orders`. |
| **HITL** | ✅ **Works locally** | Approve, reject, quantity edit with full re-check, re-approval when an edit raises the tier, restart recovery. |
| **Financial safety** | ✅ **Works locally** | `Decimal` totals with FX, atomic budget reservation, one PO per workflow under concurrency, blacklisted vendors blocked. |
| **Authentication** | ✅ **Works locally** | Per-user API keys with roles on every business route; reviewer authority and identity enforced and recorded on approvals; safe error bodies. |
| **Verification and retrieval** | ✅ **Works locally** | Independent `Decimal` total check, fail-closed cross-family grounding, policy-conflict rule, batched CRAG grading, per-user rate limit and prompt-injection screening — all tested with a scripted LLM and offline embeddings only; real-model quality is unmeasured. |
| **Eval runners** | ⚠️ **Not runnable** | `evals/run_eval.py` and `evals/ablations.py` still need alignment (Step 11); no reports generated. |
| **Frontend** | ❌ **Broken against the API** | Builds cleanly but sends no API key, so every call returns 401; does not handle `AWAITING_CLARIFICATION` (Step 14). |
| **Deployment** | ❌ **Not deployed** | Migrations `002`–`004` are not applied to Neon and no users are seeded there. No real LLM call has been made by the new code paths. |

See [`Docs/progress.md`](Docs/progress.md) for the step-by-step record and the open issue list.

---

## Quickstart

```bash
# 1. Install backend dependencies
uv sync

# 2. Start the local test database (pgvector Postgres on port 5433), then run all tests
#    PowerShell: $env:AVERON_DB_PORT = "5433"; docker compose up db -d
#    bash:       AVERON_DB_PORT=5433 docker compose up db -d
uv run pytest tests/ -v
#    Unit tests only (no database needed):
uv run pytest tests/unit/ -v

# 3. Check linting
uv run ruff check src/ tests/ evals/ scripts/

# 4. Run offline multi-scenario demo showcase
uv run python scripts/demo.py

# 5. Start local backend API server (Windows SelectorEventLoop)
uv run python -m averon.api.main
# Or on Linux/Mac:
uv run uvicorn averon.api.main:app --reload --port 8000

# 6. Start React frontend
cd frontend
npm install
npm run dev
```

---

## Documentation

- [`Docs/Project_Requirements.md`](Docs/Project_Requirements.md) — Functional and operational requirements specification.
- [`Docs/context.md`](Docs/context.md) — Architecture, directory layout, env vars, and design rules.
- [`Docs/progress.md`](Docs/progress.md) — Phase-by-phase progress, verification logs, and verified known issues.
- [`Docs/deployment.md`](Docs/deployment.md) — Render, Neon, Cloudflare Pages, and Docker Compose deployment guide.
- [`Docs/demo_walkthrough.md`](Docs/demo_walkthrough.md) — Presentation walkthrough, 3 scenarios, and examiner Q&A.
- [`requirements.md`](requirements.md) — Concise requirements overview.
- [`CLAUDE.md`](CLAUDE.md) — AI developer context and critical design rules.
- [`frontend/README.md`](frontend/README.md) — Frontend stack and Cloudflare Pages build guide.
