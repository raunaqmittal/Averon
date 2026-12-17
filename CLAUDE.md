# Averon — AI Assistant Context

## What is Averon?
Averon is an agentic AI workflow service for **Procurement, Vendor Approval, and Budget Verification** (ProcureGuard Ops). It implements:
- Multi-step agentic reasoning (LangGraph `StateGraph` DAG planning & execution)
- Enterprise knowledge retrieval (hybrid `pgvector` + `tsvector` SQL RRF with CRAG grading)
- External tool/API invocation (vendor DB, budget DB, FX rate API, idempotent PO creation)
- Human-in-the-loop approval (LangGraph dynamic `interrupt()` inside the side-effect-free `approval_gate_node` + PostgreSQL checkpointing)
- Two-layer hallucination verification (deterministic Python `Decimal` math + cross-family Gemini judge)
- Evaluation & tracing (ProcureBench-35 dataset + ablation scripts in `evals/`, optional LangSmith `@traceable`)
- Production deployment on a $0 stack (Render Free + Neon Free + Cloudflare Pages)

### Minimal Implementation Principle

Before creating a new file, class, abstraction, dependency or configuration option, check whether the requirement can be satisfied cleanly using the existing implementation.

Prefer the smallest readable change that fully satisfies the current roadmap requirement.

Do not optimize for maximum architectural sophistication. Optimize for correctness, security, maintainability and simplicity.

If a proposed change adds significant complexity, explain why it is necessary before implementing it.

Never trade essential security, validation, reliability or test coverage for fewer lines of code.

### Working Rules (apply to every task)

1. **Scope:** do only the current roadmap step. Note anything else you find; do not fix it.
2. **Reuse first:** put code in an existing module. A new file or dependency needs a one-line reason in the report.
3. **One rule, one place:** do not copy a business rule or constant into a second module.
4. **No unrelated refactoring.**
5. **Tests:** test behaviour, one test per distinct behaviour, at the lowest level that proves it. Never weaken a test or a security control to make something pass.
6. **No external calls in tests** (LLM, embeddings, FX, LangSmith, Neon). Connections to localhost (the test Postgres) are allowed. Fake at the gateway; the suite's network guard blocks the rest. A live test must be marked `live` and approved first.
7. **Secrets:** never print, log or return secrets, credentials or connection strings. Never read `.env`.
8. **Subagents** only for large, independent work. Do not re-explore code already read.
9. **Docs:** update only documentation that has become inaccurate or that the task explicitly asks for.
10. **Reports:** short and plain — what changed and why, test evidence, limits, unverified claims.

## Stack
| Layer | Technology | Current Implementation Status |
|---|---|---|
| Language | Python 3.13.6 · uv 0.11.6 | Active (`src/averon/` src-layout) |
| Backend | FastAPI + Uvicorn | `health`, `demo` (public session, role switch), `workflows` (list, stats, status, trace, evidence), `approvals` (inbox, preview, approve, reject), `documents` (list, directory, text). Status/results read from `workflow_runs`; the trace returns only allow-listed fields and never stored exception text |
| Agent Orchestration | LangGraph 1.x | Working end to end (`state.py`, `nodes.py`, `graph.py`, `runner.py`); Postgres checkpointer attached via `app.state.graph` |
| Tracing & Observability | LangSmith | Wired in `src/averon/llm/gateway.py` via conditional `@traceable` (`LANGSMITH_TRACING=true`) |
| LLM Routing | LiteLLM SDK | Implemented in `LLMGateway` (Groq primary/fallback, Gemini verifier, retry/backoff) |
| Database | Neon Serverless Postgres + `pgvector` (`halfvec(768)`) + `tsvector` | Migrations 001–005; vendors, budgets, staff users and 6 policy documents loaded |
| RAG | `pgvector` HNSW + `tsvector` GIN, SQL RRF, CRAG grading | Implemented in `src/averon/retrieval/` (`parser`, `chunker`, `embedder`, `store`, `crag`) |
| Auth | Bearer token | Staff: API key per user. Visitors: short-lived demo session token with private budgets (`db/demo.py`). Both SHA-256 hashed; roles REQUESTER / MANAGER / FINANCE / ADMIN; `current_user` / `reviewer` in `api/middleware.py` on every business route; reviewer authority checked in `ApprovalService.decide()` |
| Evaluation | ProcureBench-35 + ablations | Offline (scripted LLM, network guard): 33/35. Real models (`run_eval.py --api-url`, 2026-12-17): 31/35 in the full run, 33/35 after fixes. Reports go to `evals/reports/` (git-ignored) |
| Frontend | React 18 + TypeScript + Vite 7 | `frontend/`: no sign-in needed for visitors, welcome screens once per tab, About page, one page per request from checks to outcome, evidence panel, inbox, statistics, policies. Plain CSS, hash URLs (no router). 31 Vitest and 32 Playwright tests |
| Packaging | `uv` + `pyproject.toml` | Active (`src` layout) |

## LLM Models (never hardcode — use `settings.llm_tier_*`)
| Setting | Default | Used For |
|---|---|---|
| `llm_tier_fast` | `groq/openai/gpt-oss-20b` | Intent extraction, CRAG chunk grading |
| `llm_tier_reasoning` | `groq/openai/gpt-oss-120b` | DAG planning, final synthesis |
| `llm_tier_verifier` | `gemini/gemini-3.5-flash-lite` | Cross-family hallucination check |
| `embedding_model` | `gemini-embedding-001` | Policy and query embeddings at 768 dimensions, normalised in code. Changing it requires clearing and re-ingesting every policy document (`Docs/deployment.md`) |
| `llm_tier_guard` | `groq/meta-llama/llama-prompt-guard-2-86m` | Prompt-injection screening of every request before extraction (`screen_for_injection` in `planner/extractor.py`); only a clean verdict allows auto-approval |

## Project Structure
```
src/averon/           ← Main Python package (src layout)
  config.py           ← Pydantic Settings (single source of env vars)
  logging_config.py   ← Structured JSON logging
  api/                ← FastAPI layer (ONLY module that imports fastapi)
  schemas/            ← Pydantic v2 data contracts
  llm/                ← LiteLLM gateway (LangSmith @traceable) + prompt templates
  db/                 ← psycopg3 pool, SQL migrations (001–005), workflow_store.py (durable run records), audit.py (append-only audit), users.py (API-key lookup), demo.py (demo sessions, quotas, private budgets), budgets.py
  retrieval/          ← RAG pipeline (parser, chunker, embedder, store, crag)
  tools/              ← External tool registry (registry + bind_args, erp_db, fx_api, math_engine, notifier [stub])
  planner/            ← Intent extraction + DAG planning
  verification/       ← Independent deterministic checks + synthesis (rationale as claims) + cross-family grounding + ERS
  approval/           ← Risk engine + approval service (row-locked reviewer decisions)
  orchestration/      ← LangGraph (ONLY module that imports langgraph): state, nodes, graph, runner (run / apply decision / startup recovery)
```

## Critical Design Rules — Never Violate These

0. **Coding Convention** When you write code, write simple short humanly code, don't use unnecessary complex coding style, code should be to the point, because I am a college 4th year student so write code that is easy to understand and does only the asked job in optimal short code.

1. **No model names in code.** All LLM model strings come from `settings.llm_tier_*`. Groq's free roster changes without notice.

2. **No SQLAlchemy.** Use raw `psycopg3` with parameterized queries (`%s`). SQL migrations live in `src/averon/db/migrations/`.

3. **Risk tier never decided by LLM.** `src/averon/approval/risk_engine.py` computes Tier 0/1/2 from verified DB data using pure Python rules. Procurement Policy v2.1 is authoritative: Tier 0 needs a `PREFERRED` vendor; an `APPROVED` vendor is at least Tier 1; a foreign-currency purchase over $2,000 is Tier 2.

4. **All arithmetic in Python `Decimal`.** LLMs cannot do math. Core precision arithmetic lives in `src/averon/tools/math_engine.py` and checks live in `src/averon/verification/deterministic.py`.

5. **Cross-family verification only.** Groq output is verified by Gemini (not the same Groq model). Never same-model self-checking. Verification **fails closed**: a verifier error, timeout, malformed reply or unsupported claim blocks auto-approval — never score an unverified claim as supported.

   **Auth is mandatory.** Auth sits on the routers (`dependencies=[Depends(current_user)]`, or `reviewer` for approvals), so every route under `/api/v1` is protected by default; add new routes to an existing router or give a new router the same dependency. `tests/security/test_auth.py` checks every operation in the app's OpenAPI schema. API keys must be at least 32 characters (`new_key_hash()` in `db/users.py`). Never add an "auth disabled" mode, and never return exception text in an error body.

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
1. **Tier 0 Auto-Approve (Happy Path):** 4 Logitech mice at $95/ea from CDW Corp → auto-approved, one PO
2. **Tier 2 HITL + Edit:** 20 EuroMetric SaaS seats at €450 (PII flag) → pauses, Finance edits qty to 15, deterministic recalculation at the recorded FX rate, one PO
3. **Multi-Fault Rejection:** ShadowAI Labs retainer ($3,200), unregistered vendor + tight budget ($50 avail) → Tier 2 pause, human rejects, zero PO created

## Status (2026-12-18)

Features are complete and frozen: only tests, fixes and documentation from here. The app is deployed (`https://averon-7vl.pages.dev`, API `https://averon-api-dxgg.onrender.com`). History, evidence and open issues: `Docs/progress.md`.

**Verified locally** (pgvector Postgres; LLM, embeddings and FX faked): 511 backend, 31 Vitest and 32 Playwright tests; `ruff` clean; `mypy` 0 errors.

**Keep in mind:**
- Real-model score: 31/35 in the full run; 33/35 after fixes (8 cases rerun, 27 results kept). PB-29 and PB-34 are documented mismatches. The prompts were tuned on these cases, so 33/35 is not independent.
- The benchmark contains no false claims, so it does not show how often the verifier catches one.
- Groq's free plan allows 100 requests a day for the fast model; a purchase uses 2. Benchmark runs and the live site share it. The shared demo caps stop visitors at about 28 purchases a day.
- When `EMBEDDING_MODEL` changes, clear the corpus and ingest again. Never mix old and new vectors (`Docs/deployment.md`).
- Hardware category price caps are not enforced (a request has no item category).
- Tests must never reach an external service. `evals/network_guard.py` fails a test on any outside connection, even a swallowed one. It does not cover subprocesses or native libraries.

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
npm test          # Vitest
npm run test:e2e  # Playwright: needs Chrome and the test database

# Tests need a local pgvector Postgres on port 5433 (integration + workflow suites):
#   PowerShell: $env:AVERON_DB_PORT = "5433"; docker compose up db -d
uv run pytest tests/ -v          # all suites

# Unit tests only (no database needed)
uv run pytest tests/unit/ -v

# Lint + typecheck
uv run ruff check src/ tests/ evals/ scripts/
uv run mypy src/averon/ --ignore-missing-imports

# DB migrations, seeding & policy ingestion
uv run python scripts/migrate.py
uv run python scripts/seed_db.py     # also creates demo users from DEMO_*_API_KEY env vars
uv run python scripts/ingest.py

# Offline evaluation (local test Postgres; no LLM, embedding or FX calls)
uv run python evals/run_eval.py      # ProcureBench-35 → evals/reports/procurebench_offline.json
uv run python evals/ablations.py     # retrieval + verification ablations

# Offline demo CLI showcase
uv run python scripts/demo.py --scenario 1
```
