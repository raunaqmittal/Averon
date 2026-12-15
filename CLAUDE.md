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
| Backend | FastAPI + Uvicorn | Implemented (`health`, `workflows` incl. list / stats / trace, `approvals` incl. reviewer inbox, `documents` list). Status/results read from `workflow_runs`; the trace returns only allow-listed fields and never stored exception text |
| Agent Orchestration | LangGraph 1.x | Working end to end (`state.py`, `nodes.py`, `graph.py`, `runner.py`); Postgres checkpointer attached via `app.state.graph` |
| Tracing & Observability | LangSmith | Wired in `src/averon/llm/gateway.py` via conditional `@traceable` (`LANGSMITH_TRACING=true`) |
| LLM Routing | LiteLLM SDK | Implemented in `LLMGateway` (Groq primary/fallback, Gemini verifier, retry/backoff) |
| Database | Neon Serverless Postgres + `pgvector` (`halfvec(768)`) + `tsvector` | Migrations 001–004 applied to Neon (PostgreSQL 18, pgvector 0.8); vendors, budgets, demo users and 33 policy chunks loaded (2026-12-16) |
| RAG | `pgvector` HNSW + `tsvector` GIN, SQL RRF, CRAG grading | Implemented in `src/averon/retrieval/` (`parser`, `chunker`, `embedder`, `store`, `crag`) |
| Auth | Bearer API key per user | `current_user` / `reviewer` dependencies in `api/middleware.py` on every business route; keys SHA-256 hashed in `users`; roles REQUESTER / MANAGER / FINANCE / ADMIN; reviewer authority checked in `ApprovalService.decide()` |
| Evaluation | ProcureBench-35 + ablations | `evals/run_eval.py` and `evals/ablations.py` run OFFLINE (scripted LLM, word-hash embeddings, network guard) and write `evals/reports/`. Offline score 32/35; no real-LLM or real-embedding measurement yet (Step 16) |
| Frontend | React 18 + TypeScript + Vite 7 | `frontend/`: sign-in with an API key (kept in `sessionStorage`), submit, request list and detail with trace, reviewer inbox and decision page, statistics, policies. Plain CSS, state-based navigation (no router). 22 Vitest tests for the API client; never run against a live backend |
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
  db/                 ← psycopg3 pool, SQL migrations (001–004), workflow_store.py (durable run records), audit.py (append-only audit), users.py (API-key lookup)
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

3. **Risk tier never decided by LLM.** `src/averon/approval/risk_engine.py` computes Tier 0/1/2 from verified DB data using pure Python rules. Procurement Policy v2.1 is authoritative: Tier 0 needs a `PREFERRED` vendor; an `APPROVED` vendor is at least Tier 1.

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
1. **Tier 0 Auto-Approve (Happy Path):** 4 Logitech mice at $95/ea from CDW Corp → auto-approved, PO-2026-0891, ERS ≥ 0.90
2. **Tier 2 HITL + Edit:** 20 EuroMetric SaaS seats at €450 (PII flag) → pauses, Finance edits qty to 15, deterministic recalculation ($7,323.75), PO-2026-0892
3. **Multi-Fault Rejection:** ShadowAI Labs retainer ($3,200), superseded policy claim (v1.8), unregistered vendor + tight budget ($50 avail) → Tier 2 pause, human rejects, zero PO created

## Implementation Status & Known Verification State

**Hardening roadmap Steps 0–15 of 17 complete (2026-12-15).** The original Phases 0–10 scaffold could not start or finish a workflow; the roadmap fixes that step by step with tests against a real Postgres. Full detail: `Docs/progress.md`.

**Verified now** (local pgvector Postgres, LLM / embedding API / FX HTTP call faked): **465 backend tests pass** (154 unit, 28 integration, 172 workflow, 111 security) and 22 frontend tests; `ruff` clean; `mypy` 0 errors.

| Roadmap step | What it delivered | Status |
|---|---|---|
| 0 | Real-Postgres test fixtures, `FakeGateway` | ✅ Done |
| 1 | App starts; checkpointer attached (`app.state.graph`) | ✅ Done |
| 2 | Extractor/planner call the gateway correctly; schema hint, one re-ask, timeout | ✅ Done |
| 3 | Node wiring; `bind_args()` (LLM never supplies IDs, amounts, FX rates, keys); `Decimal` total with FX; default-plan fallback | ✅ Done |
| 4 | `approval_gate_node` with `interrupt()`; Tier 0 → PO node; clarification exit | ✅ Done |
| 5 | `workflow_runs`, `tool_invocations`, `approval_requests`, append-only `audit_logs`; row-locked approvals; atomic idempotent PO; startup recovery | ✅ Done |
| 6 | Budget reservation inside the PO transaction; reviewer quantity edits re-run all checks; blacklisted vendors hard-blocked | ✅ Done |
| 7 | API-key auth with roles on every business route; reviewer authority + identity on approvals; safe error bodies; credentials removed from script output | ✅ Done |
| 8 | Independent deterministic total check; synthesis + cross-family grounding against tool results and policy text; fail-closed | ✅ Done |
| 9 | Retrieval: any-word full-text leg, one batched CRAG call, pure-Python policy-conflict rule, citations in the packet, HNSW index (migration 004) | ✅ Done |
| 10 | Vendor registry seeded from `preferred_vendors.csv`; budget guide ingested; per-user rate limit (429); prompt-injection screening | ✅ Done |
| 11 | ProcureBench runner + retrieval/verification ablations runnable offline; Tier 0 restricted to `PREFERRED` vendors (policy v2.1); network guard shared with the evals | ✅ Done |
| 12 | CI runs every suite against a Postgres service, lints `evals/` + `scripts/`, runs the offline ProcureBench gate and uploads its report. GitHub Actions run #16 on commit `1e344b3`: both jobs green, report artifact uploaded | ✅ Done |
| 13 | Read endpoints for the UI: workflow list, stats, allow-listed trace (budget figures for reviewers only), reviewer inbox, document list | ✅ Done |
| 14 | Frontend rebuild (all pages above, API-key sign-in, role-based navigation); reviewer inbox also returns item, quantity, unit price and currency | ✅ Done |
| 15 | Docker/Render/env fixes (`$PORT`, pinned `uv`, no prepared statements through the pooler, CORS without credentials), model defaults updated (`gemini-3.5-flash-lite`, `gemini-embedding-001`), Docker build job in CI, local load and memory test (`scripts/load_test.py`) | ✅ Done |
| 16–17 | Deployment, final docs | ⏳ Next |

**Still true — do not assume otherwise:**
- ProcureBench and the ablations have only run offline: extraction, grading, grounding verdicts and ERS inputs are scripted, so they say nothing about real LLM or embedding quality.
- Retrieval quality with real embeddings and a real grader has only been seen on three scenarios, not measured on the benchmark. The guard model's reply was understood in the live run (a clean request reached Tier 0).
- Neon is migrated (001–004), seeded and ingested, and the three demo scenarios passed against it with real Groq and Gemini calls from a local API (2026-12-16). Deployed the same day: backend on Render (`https://averon-api-dxgg.onrender.com`), frontend on Cloudflare Pages (`https://averon-7vl.pages.dev`); the three scenarios also passed on the deployed backend.
- On any later embedding-model change the corpus must be cleared and re-ingested — old and new vectors must never be mixed (`Docs/deployment.md`).
- The frontend has only been built and unit-tested (API client). It has never been clicked through against a running backend. Tooling: Vite 7.3 and Vitest 4.1, `npm audit` clean.
- Tests must never reach any external service. `tests/conftest.py` installs the network guard from `evals/network_guard.py` (localhost only) that fails a test on any outside connection attempt, even a swallowed one; the offline eval scripts install the same guard. Fake the gateway (`FakeGateway`) instead. It is not a full sandbox: subprocesses and native libraries that open connections without Python sockets are not covered (here only the Postgres driver, which the local-only database check covers). Verified on Windows and on Linux (GitHub Actions run #16).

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
npm test          # Vitest (API client)

# Tests need a local pgvector Postgres on port 5433 (integration + workflow suites):
#   PowerShell: $env:AVERON_DB_PORT = "5433"; docker compose up db -d
uv run pytest tests/ -v          # all 465 tests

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
