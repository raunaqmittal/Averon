# Averon

> **Agentic AI Procurement, Vendor Approval & Budget Verification Service (ProcureGuard Ops)**

Averon is a stateful agentic AI workflow service engineered to automate enterprise procurement intake, vendor compliance, and budget verification with multi-step reasoning, deterministic arithmetic verification, hybrid enterprise retrieval, and durable human-in-the-loop (HITL) approval gates.

---

## Architecture & Technology Stack

| Component | Technology | Implementation Status |
|---|---|---|
| **Language & Environment** | Python 3.13.6 · uv 0.11.6 | Active (`src/averon/` src-layout) |
| **Backend API** | FastAPI + Uvicorn | `health`, `workflows`, `approvals` routes implemented (`documents` route is still a placeholder) |
| **Agent Orchestration** | **LangGraph 1.x** | `StateGraph` DAG execution, conditional routing, durable `interrupt_before=["post_approval_node"]` |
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
5. **Durable HITL governance:** Mutating tools (`create_purchase_order`) run strictly in `post_approval_node` *after* human approval and enforce `UNIQUE(idempotency_key)` in PostgreSQL.
6. **Modern Google SDK:** Uses the unified `google-genai` SDK (`from google import genai`) rather than deprecated `google-generativeai`.

---

## Current Repository Status (Verified 2026-12-14)

All 10 phases have been built out in the codebase. Below is the verified live status of each area:

| Area | Current Status | Details |
|---|---|---|
| **Unit Tests** | ✅ **92/92 Passing** | `uv run pytest tests/unit/ -v` passes all 92 tests (`-m unit` runs 79; 13 tests in `test_orchestration.py` lack the `@pytest.mark.unit` marker). |
| **Ruff Lint** | ✅ **Clean** | `uv run ruff check src/ tests/ evals/ scripts/` passes with 0 errors. |
| **Frontend Build** | ✅ **Clean** | `cd frontend && npm run build` (`tsc && vite build`) compiles cleanly into `frontend/dist/`. |
| **Demo CLI** | ✅ **Offline Works** | `uv run python scripts/demo.py` runs all 3 canonical scenarios in offline simulation mode. |
| **Mypy Type Check** | ❌ **14 Errors** | `uv run mypy src/averon/ --ignore-missing-imports` fails on 14 errors across 5 files (`store.py`, `embedder.py`, `extractor.py`, `dag_planner.py`, `nodes.py`). |
| **Live Runtime Wiring** | ⚠️ **Fixes Needed** | `extractor.py` & `dag_planner.py` call `LLMGateway.complete()` with mismatched kwargs/return unpacking; `nodes.py` has arg mismatches with `retrieval/` and `ToolRegistry.call()`. |
| **Eval Runners** | ⚠️ **Fixes Needed** | `evals/run_eval.py` and `evals/ablations.py` need field/import alignment (`cases.json` schema, `/api/v1/workflows/{id}`, `averon.retrieval`, `.math_ok`) before live runs; `evals/reports/` has no generated reports yet. |
| **Remaining Stubs** | ⚠️ **Pending** | `api/routes/documents.py`, `approval/approval_service.py`, `tools/notifier.py`, and empty test packages (`tests/integration/`, `tests/workflow/`, `tests/fault_injection/`). |

See [`Docs/progress.md`](Docs/progress.md) for the full phase-by-phase breakdown and line-level issue tracking.

---

## Quickstart

```bash
# 1. Install backend dependencies
uv sync

# 2. Run all unit tests (mocked — no live APIs required)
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
