# Averon — AI Assistant Context

## What is Averon?
Averon is a **production-grade agentic AI workflow service** for Procurement, Vendor Approval, and Budget Verification. It demonstrates every requirement in the project statement:
- Multi-step agentic reasoning (LangGraph StateGraph)
- Enterprise knowledge retrieval (hybrid pgvector + tsvector RAG with CRAG grading)
- External tool/API invocation (vendor DB, budget DB, FX rate API, PO creation)
- Human-in-the-loop approval (durable LangGraph interrupt() + PostgreSQL checkpoint)
- Hallucination verification (deterministic Python + cross-family Gemini judge)
- Evaluation metrics & tracing (ProcureBench-35 + LangSmith [planned])
- Failure handling (retry/backoff, LiteLLM provider failover, circuit breakers)
- Production deployment ($0: Render Free + Neon Free + Cloudflare Pages)

## Stack
| Layer | Technology |
|---|---|
| Language | Python 3.13.6 · uv 0.11.6 |
| Backend | FastAPI + Uvicorn (1 async worker) |
| Agent Orchestration | LangGraph 1.x (single stateful agent, conditional routing, HITL interrupt/resume) |
| Tracing & Observability | LangSmith (planned — replaces Langfuse; OTel tracing & evaluation datasets) |
| LLM Routing | LiteLLM SDK → Groq (primary) + Gemini (verifier) + OpenRouter (fallback) |
| Database | Neon Serverless Postgres + pgvector (halfvec) + tsvector |
| RAG | pgvector HNSW + tsvector GIN, SQL RRF, CRAG grading |
| Auth | Bearer API key (env-configured, dev bypass when empty) |
| Evaluation | ProcureBench-35 + LangSmith eval suite [planned] |
| Frontend | React + Vite → Cloudflare Pages |
| Packaging | uv + pyproject.toml (src layout) |

## LLM Models (never hardcode — use `settings.llm_tier_*`)
| Setting | Default | Used For |
|---|---|---|
| `llm_tier_fast` | `groq/llama-3.1-8b-instant` | Intent extraction, quick classification |
| `llm_tier_reasoning` | `groq/llama-3.3-70b-versatile` | DAG planning, final synthesis |
| `llm_tier_verifier` | `gemini/gemini-2.0-flash-lite` | Cross-family hallucination check |
| `llm_tier_guard` | `groq/llama-prompt-guard-2-86m` | Prompt injection guard |

## Project Structure
```
src/averon/           ← Main Python package (src layout)
  config.py           ← Pydantic Settings (single source of env vars)
  logging_config.py   ← Structured JSON logging
  api/                ← FastAPI layer (ONLY module that imports fastapi)
  schemas/            ← Pydantic v2 data contracts (zero external deps)
  llm/                ← LiteLLM gateway + versioned prompt templates
  db/                 ← psycopg3 pool + SQL migrations
  retrieval/          ← RAG pipeline (parser, chunker, embedder, store, crag)
  tools/              ← External tool registry (erp_db, fx_api, math_engine)
  planner/            ← Intent extraction + DAG planning
  verification/       ← Deterministic checks + cross-family grounding + ERS
  approval/           ← Risk engine + approval service
  orchestration/      ← LangGraph (ONLY module that imports langgraph)
```

## Critical Design Rules — Never Violate These

0. **Coding Convention** When you write code , write simple short humanly codes , dont use un-necessary complex coding style , code should be to the point, because i am a college 4th year student so write code that  is easy to understand for me and do only asked job in optimal short code

1. **No model names in code.** All LLM model strings come from `settings.llm_tier_*`. Groq's free roster changes without notice.

2. **No SQLAlchemy.** Use raw `psycopg3` with parameterized queries. SQL migrations live in `src/averon/db/migrations/`.

3. **Risk tier never decided by LLM.** `src/averon/approval/risk_engine.py` computes Tier 0/1/2 from verified DB data using pure Python rules.

4. **All arithmetic in Python `Decimal`.** LLMs cannot do math. `src/averon/verification/deterministic.py`.

5. **Cross-family verification only.** Groq output is verified by Gemini (not the same Groq model). Never same-model self-checking.

6. **Mutating tools only after `interrupt()`.** All tool calls that write to DB or external APIs must live in `post_approval_node`, never in or before `risk_node`. LangGraph re-executes the interrupted node on resume — a mutating tool before `interrupt()` will run twice.

7. **Module boundaries are enforced.** Only `orchestration/` imports `langgraph`. Only `api/` imports `fastapi`. All other modules are pure Python with no framework deps.

8. **Idempotency keys on all mutations.** Every `create_purchase_order` call includes a `UNIQUE(idempotency_key)` constraint. Duplicate calls return the existing PO, never create duplicates.

9. **Never put secrets in LLM context.** API keys, DB URLs, and other secrets stay in env vars. Never injected into prompts.

10. **Free-tier Gemini trains on data.** Only synthetic/redacted data may be sent to free-tier Gemini API. Display "Demo Mode — Synthetic Data Only" notice in UI. Note on SDK: `google-genai` is the modern official Google GenAI SDK; legacy `google-generativeai` is deprecated.

11. **LangGraph vs. LangSmith distinction.** LangGraph handles runtime agent execution and stateful workflow control flow (nodes, edges, interrupts, Postgres checkpointing). LangSmith handles external tracing, observability spans (`@traceable` in `gateway.py`), and evaluation datasets/benchmarks (`evals/run_eval.py`, `evals/ablations.py`).

### Phase 4 — What's Done ✅
- `src/averon/planner/extractor.py` — `IntentExtractor` using `tier_fast` model; mandatory field enforcement & clarification questions
- `src/averon/planner/dag_planner.py` — `DAGPlanner` using `tier_reasoning` model; tool catalog injection, DAG validation, max 8 steps
- 12 unit tests in `tests/unit/test_planner.py` — all pass (53 total passing)

### Phase 5 — What's Done ✅
- `src/averon/orchestration/state.py` — `WorkflowState` TypedDict
- `src/averon/orchestration/nodes.py` — intake, planner, retrieval, executor, risk_node, post_approval_node, finalize_node
- `src/averon/orchestration/graph.py` — StateGraph assembly, `interrupt_before=["post_approval_node"]`, conditional routing
- `src/averon/approval/risk_engine.py` — Pure Python deterministic `RiskEngine.classify()` (Tier 0/1/2)
- 15 unit tests in `tests/unit/test_orchestration.py` — all pass (58 total passing)

### Phase 6 — What's Done ✅
- `src/averon/verification/deterministic.py` — `DeterministicVerifier`: arithmetic, budget, schema checks (all math in Decimal)
- `src/averon/verification/grounding.py` — `GroundingVerifier`: cross-family Gemini judge checks Groq claims
- `verification_node` inserted into LangGraph between `executor_node` and `risk_node`
- 21 unit tests in `tests/unit/test_verification.py` — all pass (79 total passing)

### Phase 7 — What's Done ✅
- `src/averon/api/routes/workflows.py` — POST submit, GET status, GET result
- `src/averon/api/routes/approvals.py` — POST approve, POST reject, GET pending
- `frontend/` — Full React 18 + Vite + TypeScript SPA with Submit, Status polling, and Approval views + ERS visualization
- Clean production build: `npm run build` passes with zero errors

### Phase 8 — What's Done ✅
- `evals/procurebench/cases.json` — 35 curated benchmark cases
- `evals/run_eval.py` — Async eval runner against live API with automated approval handling and JSON reporting
- `evals/ablations.py` — Retrieval mode (BM25 vs Vector vs Hybrid RRF) & verification depth ablations
- `src/averon/llm/gateway.py` — LangSmith `@traceable` wrapper wired
- `.github/workflows/ci.yml` — Added frontend build job, mypy type checks, lint + unit test matrix

### Phase 9 — What's Done ✅
- `Dockerfile` — Multi-stage Python 3.13-slim build, non-root user, uv layer caching
- `.dockerignore` — Excludes dev artifacts, venvs, and secrets
- `render.yaml` — Blueprint for automated Render Free Web Service deployment
- `frontend/wrangler.toml` — Cloudflare Pages deployment configuration
- `Docs/deployment.md` — Step-by-step production runbook ($0 stack)
- Frontend cold-start resilience: warmup polling banner for Render free-tier sleep cycles

### Phase 10 — What's Done ✅
- `scripts/demo.py` — Multi-scenario interactive terminal demo runner (scenarios 1, 2, 3)
- `Docs/demo_walkthrough.md` — Comprehensive project presentation, live walkthrough, and viva defense guide
- `data/policies/budget_guide.md` — Complete enterprise cost center and budget allocation guide
- Frontend HITL modification support in `ApprovalPage.tsx` (edit quantity directly in UI)
- All legacy leftovers removed, 100% test suite passing (79 unit tests), ruff and build clean

## Business Use Case — ProcureGuard Ops
An employee submits a natural-language purchase request. The agent:
1. Extracts entities (vendor, qty, price, cost center, deadline, PII flag)
2. Plans a DAG of steps (parallel read-only → sequential dependent → mutating)
3. Retrieves enterprise policies via hybrid RAG + CRAG grading
4. Checks live budget and vendor status via SQL tools
5. Fetches FX rate if multi-currency
6. Verifies arithmetic deterministically + policy claims via cross-family judge
7. Classifies risk tier (Tier 0: auto-approve; Tier 1/2: human approval required)
8. Pauses for human reviewer (approve / edit & approve / reject)
9. Creates PO idempotently if approved
10. Returns `ProcurementDecisionPacket` with citations, ERS score, full trace

## Three Demo Scenarios (always keep these reproducible)
1. **Tier 0 Auto-Approve (Happy Path):** 4 Logitech mice at $95/ea from CDW Corp → auto-approved, PO-2026-0891 created, ERS ≥ 0.90
2. **Tier 2 HITL + Edit:** 20 EuroMetric SaaS seats at €450 (PII flag) → pauses, Finance edits qty to 15, deterministic recalculation, PO-2026-0892 created for $7,323.75
3. **Multi-Fault Rejection:** ShadowAI Labs retainer, superseded policy claim, vendor HTTP 504, unregistered vendor → Tier 2 pause, human rejects, zero PO created

## Implementation Phases

| Phase | Description | Status |
|---|---|---|
| 0 | Environment & repository setup | ✅ COMPLETE |
| 1 | Enterprise knowledge documents & RAG pipeline | ✅ COMPLETE |
| 2 | LLM gateway & provider fallback chain | ✅ COMPLETE |
| 3 | Tool registry & external integrations | ✅ COMPLETE |
| 4 | Planner & intent extractor | ✅ COMPLETE |
| 5 | LangGraph orchestration (full workflow) | ✅ COMPLETE |
| 6 | Verification, risk engine & security | ✅ COMPLETE |
| 7 | React frontend (Cloudflare Pages) | ✅ COMPLETE |
| 8 | Evaluation, observability & CI | ✅ COMPLETE |
| 9 | Docker, deployment & production hardening | ✅ COMPLETE |
| 10 | Demo polish & documentation | ✅ COMPLETE |

### Phase 0 — What's Done ✅
- All `src/averon/` modules created (config, db, api, schemas, llm, retrieval, tools, planner, verification, approval, orchestration)
- `math_engine.py` and `reliability_score.py` **fully implemented**
- 20/20 unit tests passing (`test_config`, `test_ers`, `test_health`, `test_math_engine`)
- FastAPI app boots: `GET /health` → `{"status":"ok","service":"Averon","version":"0.1.0"}`
- 177 packages resolved, ruff clean

### Phase 1 — What's Done ✅
- **Policy docs** in `data/policies/`: `procurement_policy_v2.1.md` (ACTIVE), `procurement_policy_v1.8.md` (SUPERSEDED, old $3,500 threshold), `it_saas_checklist.md`, `preferred_vendors.csv` (11 vendors), `hardware_cap_schedule.md`
- **`retrieval/parser.py`** — dispatches .md / .pdf / .docx / .csv to right parser
- **`retrieval/chunker.py`** — section-aware split on `##` headings, 400-token windows, 50-token overlap
- **`retrieval/embedder.py`** — `GeminiEmbeddingProvider` async batching; `FakeEmbeddingProvider` for tests
- **`retrieval/store.py`** — `HybridSearchStore`: upsert + SQL RRF hybrid search (pgvector + BM25)
- **`retrieval/crag.py`** — `CRAGGrader`: LLM grades CORRECT/AMBIGUOUS/INCORRECT + regex temporal conflict detector
- **`scripts/ingest.py`** — full parse → chunk → embed → store pipeline, idempotent
- **Migration** — added `UNIQUE INDEX document_chunks_doc_chunk_uniq` for ON CONFLICT upsert
- Ruff ✅ · 20/20 unit tests ✅

### Phase 2 — What's Done ✅
- `src/averon/llm/gateway.py` — `LLMGateway.complete()` with LiteLLM routing, retry/backoff, structured output, token accounting, provider fallback guard (`GatewayError` custom exception)
- 8 unit tests in `tests/unit/test_gateway.py` — all pass

### Phase 3 — What's Done ✅
- `src/averon/tools/erp_db.py` — `ERPDatabaseTools`: `lookup_vendor()`, `check_budget()`, `create_purchase_order()` (idempotent)
- `src/averon/tools/fx_api.py` — `FXAPIClient.get_rate()` with live API + seeded fallback + `degraded` flag
- `src/averon/tools/registry.py` — `TOOL_CATALOG` (5 tools), `ToolRegistry.call()` dispatcher
- `scripts/seed_db.py` — 6 vendors + 6 budgets seeded to live Neon; all 3 demo scenarios reproducible
- 13 unit tests in `tests/unit/test_tools.py` — all pass

## Common Commands
```bash
# Install dependencies
uv sync

# Run development server
uv run uvicorn averon.api.main:app --reload --port 8000

# Run database migrations
uv run python scripts/migrate.py

# Run tests (unit only — no live APIs)
uv run pytest tests/unit/ -v -m unit

# Lint + format
uv run ruff check src/ tests/
uv run ruff format src/ tests/

# Ingest policy documents
uv run python scripts/ingest.py --file data/policies/procurement_policy_v2.1.md

# Seed mock ERP data
uv run python scripts/seed_db.py
```

