# Averon — AI Assistant Context

## What is Averon?
Averon is an agentic AI workflow service for **Procurement, Vendor Approval, and Budget Verification** (ProcureGuard Ops). It implements:
- Multi-step agentic reasoning (LangGraph `StateGraph` DAG planning & execution)
- Enterprise knowledge retrieval (hybrid `pgvector` + `tsvector` SQL RRF with CRAG grading)
- External tool/API invocation (vendor DB, budget DB, FX rate API, idempotent PO creation)
- Human-in-the-loop approval (LangGraph dynamic `interrupt()` inside the side-effect-free `approval_gate_node` + PostgreSQL checkpointing)
- Two-layer hallucination verification (deterministic Python `Decimal` math + cross-family Gemini judge)
- Evaluation & tracing (ProcureBench-35 dataset + ablation scripts in `evals/`, optional LangSmith `@traceable`)
- Production deployment blueprint ($0 target stack: Render Free + Neon Free + Cloudflare Pages)

## Stack
| Layer | Technology | Current Implementation Status |
|---|---|---|
| Language | Python 3.13.6 · uv 0.11.6 | Active (`src/averon/` src-layout) |
| Backend | FastAPI + Uvicorn | Implemented (`health`, `workflows`, `approvals`; `documents` placeholder) |
| Agent Orchestration | LangGraph 1.x | Implemented (`state.py`, `nodes.py`, `graph.py`; see Known Gaps for `nodes.py` wiring fixes needed) |
| Tracing & Observability | LangSmith | Wired in `src/averon/llm/gateway.py` via conditional `@traceable` (`LANGSMITH_TRACING=true`) |
| LLM Routing | LiteLLM SDK | Implemented in `LLMGateway` (Groq primary/fallback, Gemini verifier, retry/backoff) |
| Database | Neon Serverless Postgres + `pgvector` (`halfvec(768)`) + `tsvector` | Live Neon schema applied (`001_initial_schema.sql`) + seeded (`scripts/seed_db.py`) |
| RAG | `pgvector` HNSW + `tsvector` GIN, SQL RRF, CRAG grading | Implemented in `src/averon/retrieval/` (`parser`, `chunker`, `embedder`, `store`, `crag`) |
| Auth | Bearer API key | `verify_api_key()` in `api/middleware.py` (defined; not yet wired into workflow/approval routes) |
| Evaluation | ProcureBench-35 + ablations | `evals/procurebench/cases.json` (35 cases) written; `run_eval.py` & `ablations.py` need API/schema alignment |
| Frontend | React 18 + TypeScript + Vite | Implemented (`frontend/`); plain CSS (no Tailwind), builds cleanly (`dist/`), Cloudflare Pages config ready |
| Packaging | `uv` + `pyproject.toml` | Active (`src` layout) |

## LLM Models (never hardcode — use `settings.llm_tier_*`)
| Setting | Default | Used For |
|---|---|---|
| `llm_tier_fast` | `groq/llama-3.1-8b-instant` | Intent extraction, CRAG chunk grading |
| `llm_tier_reasoning` | `groq/llama-3.3-70b-versatile` | DAG planning, final synthesis |
| `llm_tier_verifier` | `gemini/gemini-2.0-flash-lite` | Cross-family hallucination check |
| `llm_tier_guard` | `groq/llama-prompt-guard-2-86m` | Prompt injection guard (configured; middleware screening pending) |

## Project Structure
```
src/averon/           ← Main Python package (src layout)
  config.py           ← Pydantic Settings (single source of env vars)
  logging_config.py   ← Structured JSON logging
  api/                ← FastAPI layer (ONLY module that imports fastapi)
  schemas/            ← Pydantic v2 data contracts
  llm/                ← LiteLLM gateway (LangSmith @traceable) + prompt templates
  db/                 ← psycopg3 pool + SQL migrations (001_initial_schema.sql)
  retrieval/          ← RAG pipeline (parser, chunker, embedder, store, crag)
  tools/              ← External tool registry (registry, erp_db, fx_api, math_engine, notifier [stub])
  planner/            ← Intent extraction + DAG planning
  verification/       ← Deterministic checks + cross-family grounding + ERS
  approval/           ← Risk engine + approval service [stub]
  orchestration/      ← LangGraph (ONLY module that imports langgraph)
```

## Critical Design Rules — Never Violate These

0. **Coding Convention** When you write code, write simple short humanly code, don't use unnecessary complex coding style, code should be to the point, because I am a college 4th year student so write code that is easy to understand and does only the asked job in optimal short code.

1. **No model names in code.** All LLM model strings come from `settings.llm_tier_*`. Groq's free roster changes without notice.

2. **No SQLAlchemy.** Use raw `psycopg3` with parameterized queries (`%s`). SQL migrations live in `src/averon/db/migrations/`.

3. **Risk tier never decided by LLM.** `src/averon/approval/risk_engine.py` computes Tier 0/1/2 from verified DB data using pure Python rules.

4. **All arithmetic in Python `Decimal`.** LLMs cannot do math. Core precision arithmetic lives in `src/averon/tools/math_engine.py` and checks live in `src/averon/verification/deterministic.py`.

5. **Cross-family verification only.** Groq output is verified by Gemini (not the same Groq model). Never same-model self-checking.

6. **Mutating tools only after `interrupt()`.** All tool calls that write to DB or external APIs must live in `post_approval_node`, never in or before `risk_node`. Tier 1/2 pause in `approval_gate_node`, which calls `interrupt()` and nothing else: LangGraph re-executes the interrupted node on resume, so that node must stay free of side effects. Tier 0 routes straight from `risk_node` to `post_approval_node`. Resume only through `resume_with_decision()` in `orchestration/graph.py`.

7. **Module boundaries are enforced.** Only `orchestration/` imports `langgraph`. Only `api/` imports `fastapi`. Everything else is pure Python with no framework deps.

8. **Idempotency keys on all mutations.** Every `create_purchase_order` call includes a `UNIQUE(idempotency_key)` constraint. Duplicate calls return the existing PO, never create duplicates.

9. **Never put secrets in LLM context.** API keys, DB URLs, and other secrets stay in env vars. Never injected into prompts.

10. **Free-tier Gemini trains on data.** Only synthetic/redacted data may be sent to free-tier Gemini API. Display "Demo Mode — Synthetic Data Only" notice in UI. SDK note: `google-genai` (`from google import genai`) is active; legacy `google-generativeai` is deprecated.

11. **LangGraph vs. LangSmith distinction.** LangGraph handles runtime agent execution and stateful workflow control flow (nodes, edges, interrupts, Postgres checkpointing). LangSmith handles external tracing (`@traceable` in `gateway.py`) and observability spans.

## Business Use Case — ProcureGuard Ops
Employee submits a natural-language purchase request. The agent:
1. Extracts entities (vendor, qty, price, cost center, deadline, PII flag)
2. Plans a DAG of steps (parallel read-only → sequential dependent → mutating)
3. Retrieves enterprise policies via hybrid RAG + CRAG grading
4. Checks live budget and vendor status via SQL tools
5. Fetches FX rate (`get_fx_rate`) if multi-currency
6. Verifies arithmetic deterministically + policy claims via cross-family judge
7. Classifies risk tier (Tier 0: auto-approve; Tier 1/2: human approval required)
8. Pauses for human reviewer at `approval_gate_node` (approve / edit & approve / reject); requests missing mandatory fields end as `AWAITING_CLARIFICATION` and are resubmitted
9. Creates PO idempotently if approved
10. Returns `ProcurementDecisionPacket` with citations, ERS score, full trace

## Three Demo Scenarios
1. **Tier 0 Auto-Approve (Happy Path):** 4 Logitech mice at $95/ea from CDW Corp → auto-approved, PO-2026-0891, ERS ≥ 0.90
2. **Tier 2 HITL + Edit:** 20 EuroMetric SaaS seats at €450 (PII flag) → pauses, Finance edits qty to 15, deterministic recalculation ($7,323.75), PO-2026-0892
3. **Multi-Fault Rejection:** ShadowAI Labs retainer ($3,200), superseded policy claim (v1.8), unregistered vendor + tight budget ($50 avail) → Tier 2 pause, human rejects, zero PO created

## Implementation Status & Known Verification State

All **Phases 0–10** scaffold and core features are complete in code, with **92/92 unit tests passing** and **`ruff` + Vite frontend build clean**. However, **CI type-checking (`mypy`) and live E2E execution still have known wiring/signature gaps** tracked below (see `Docs/progress.md` for line-level details):

| Phase | Description | Status | Notes |
|---|---|---|---|
| 0 | Environment & repo setup | ✅ Done | Config, DB pool, schema migration, math engine, ERS |
| 1 | Enterprise policies & RAG pipeline | ✅ Done | 6 docs in `data/policies/`; `parser`, `chunker`, `embedder`, `store`, `crag` |
| 2 | LLM gateway & fallback chain | ✅ Done | `LLMGateway.complete()` with LiteLLM + backoff + fallback |
| 3 | Tool registry & mock ERP integrations | ✅ Done | 5 tools (`lookup_vendor`, `check_budget`, `get_fx_rate`, `compute_total`, `create_purchase_order`); `notifier.py` stub |
| 4 | Planner & intent extractor | ⚠️ Wiring fix needed | `extractor.py` & `dag_planner.py` call `gateway.complete(system_prompt=..., user_message=...)` instead of `(model, messages)` & 3-tuple return |
| 5 | LangGraph orchestration | ⚠️ Wiring fix needed | `nodes.py` has constructor/arg mismatches calling `retrieval` classes & `ToolRegistry.call()` |
| 6 | Verification, risk engine & security | ✅ Core / ⚠️ Stubs | `RiskEngine`, `DeterministicVerifier`, `GroundingVerifier` implemented; `ApprovalService` is stub |
| 7 | React frontend & API routes | ✅ Done | `health`, `workflows`, `approvals` implemented; `documents.py` placeholder; plain CSS frontend builds cleanly |
| 8 | Evaluation, observability & CI | ⚠️ Fixes needed | `cases.json` (35 cases) & LangSmith `@traceable` done; `mypy` has 14 errors failing CI; `run_eval.py` & `ablations.py` need schema/import alignment |
| 9 | Docker, deployment & hardening | ✅ Ready to deploy | `Dockerfile`, `.dockerignore`, `render.yaml`, `docker-compose.yml`, `wrangler.toml`, `Docs/deployment.md` ready |
| 10 | Demo polish & documentation | ✅ Done | `scripts/demo.py` (offline simulation works; `--live` needs Phase 4/5/8 wiring fixes), `Docs/demo_walkthrough.md` |

## Common Commands
```bash
# Install dependencies
uv sync

# Start dev server (Windows — uses SelectorEventLoop for psycopg3 compat)
uv run python -m averon.api.main
# Or Linux/Mac:
uv run uvicorn averon.api.main:app --reload --port 8000

# Start frontend
cd frontend
npm install
npm run dev

# Run all unit tests (92 tests total; 79 marked -m unit, 13 unmarked in test_orchestration.py)
uv run pytest tests/unit/ -v

# Lint + typecheck
uv run ruff check src/ tests/ evals/ scripts/
uv run mypy src/averon/ --ignore-missing-imports

# DB migrations, seeding & policy ingestion
uv run python scripts/migrate.py
uv run python scripts/seed_db.py
uv run python scripts/ingest.py

# Offline demo CLI showcase
uv run python scripts/demo.py --scenario 1
```
