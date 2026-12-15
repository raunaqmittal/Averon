# Averon — Project Context

> **Read this first whenever you start a new chat.** This file is the single source of truth for the project.

---

## What is Averon?

**Averon** is a production-oriented agentic AI workflow service built for a college final-year project. It handles **Procurement, Vendor Approval, and Budget Verification** using an AI agent that reasons across multiple steps, retrieves enterprise knowledge, invokes external tools, and produces a structured decision — with human-in-the-loop approval and hallucination checks.

**Project statement satisfied:** Multi-step agentic reasoning · Enterprise RAG · Tool/API invocation · HITL approval · Hallucination verification · Evaluation metrics · Failure handling · Production deployment

---

## Stack (Final, Locked)

| Layer | Technology | Notes & Current Status |
|---|---|---|
| Language | Python 3.13.6 | `uv 0.11.6` as package manager |
| Backend | FastAPI + Uvicorn | `health`, `workflows`, `approvals` active (`documents` route is placeholder); status/results read from `workflow_runs` |
| Agent orchestration | LangGraph 1.x | Single stateful workflow agent (`nodes.py` + `graph.py` + `runner.py`); HITL pause via `interrupt()` in `approval_gate_node`; Postgres checkpointer |
| Tracing & Observability | LangSmith | Conditional `@traceable` wired on `LLMGateway.complete()` (`LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY`) |
| LLM routing | LiteLLM SDK | Unified gateway: Groq (primary + fast fallback) · Gemini (verifier) |
| Database | Neon Serverless Postgres | Relational state, `AsyncPostgresSaver` setup hook, `pgvector` + `tsvector` ($0 free tier) |
| RAG | `pgvector` HNSW + `tsvector` GIN | SQL RRF fusion, CRAG grading (`src/averon/retrieval/`) |
| Auth | Bearer API key per user | `current_user` / `reviewer` in `api/middleware.py`, attached to the routers: per-user API keys (`Authorization: Bearer <key>`, SHA-256 hashed in `users`, minimum 32 characters) on every `/api/v1` route; roles REQUESTER / MANAGER / FINANCE / ADMIN |
| Evaluation | ProcureBench-35 + ablations | 35 cases in `evals/procurebench/cases.json`; `run_eval.py` & `ablations.py` written (alignment fixes needed) |
| Frontend | React 18 + TypeScript + Vite | Plain-CSS SPA in `frontend/` (`dist/` built, Cloudflare Pages ready) |
| Packaging | `uv` + `pyproject.toml` | `src` layout, no `setup.py` |

---

## Architectural Separation: LangGraph vs. LangSmith

It is vital to keep **LangGraph** and **LangSmith** conceptually and functionally distinct:
- **LangGraph (Execution / Orchestration):** The in-process state machine orchestrating the agent. It manages `WorkflowState`, step transitions, DAG tool dispatch, deterministic verification gates, and durable human-in-the-loop pauses via dynamic `interrupt()` in the side-effect-free `approval_gate_node`.
- **LangSmith (Observability):** The external platform used for tracing LLM calls (`@traceable` on `LLMGateway.complete()`), debugging prompt outputs, and token/latency auditing when `LANGSMITH_TRACING=true`.

---

## Google GenAI SDK Note
- **Active SDK:** `google-genai` (`from google import genai` with `genai.Client` and `client.models.embed_content`) is used in `src/averon/retrieval/embedder.py`.
- **Deprecated Legacy SDK:** `google-generativeai` is not used anywhere in the repository.

---

## LLM Models (Never hardcode — use `settings.llm_tier_*`)

| Setting | Default Model | Used For |
|---|---|---|
| `llm_tier_fast` | `groq/openai/gpt-oss-20b` | Intent extraction, CRAG chunk grading |
| `llm_tier_reasoning` | `groq/openai/gpt-oss-120b` | DAG planning, final synthesis |
| `llm_tier_verifier` | `gemini/gemini-3.5-flash-lite` | Cross-family hallucination check (Gemini checks Groq) |
| `llm_tier_guard` | `groq/meta-llama/llama-prompt-guard-2-86m` | Prompt injection guard (configured in `config.py`; middleware guard pending) |

---

## Project Folder Structure

```
Incedo Project/
├── src/averon/              ← Main Python package (src layout)
│   ├── config.py            ← All env vars via Pydantic Settings — single source of truth
│   ├── logging_config.py    ← Structured JSON logging
│   ├── api/                 ← FastAPI only — ONLY module that imports fastapi
│   │   ├── main.py          ← App factory, lifespan (DB pool, checkpointed graph on app.state.graph, startup recovery), CORS, error handler
│   │   ├── middleware.py    ← API-key auth: current_user (401) and reviewer (403), attached to every business router
│   │   ├── dependencies.py  ← DBConn, AppSettings, AuthToken, Graph type aliases
│   │   └── routes/          ← health.py, workflows.py, approvals.py (implemented); documents.py (placeholder)
│   ├── schemas/             ← Pydantic v2 models
│   │   ├── errors.py        ← APIError + ErrorCode constants
│   │   ├── request.py       ← WorkflowRequest, ExtractedRequest
│   │   ├── plan.py          ← ExecutionPlan, PlanStep
│   │   ├── evidence.py      ← EvidenceChunk, CRAGGrade, RetrievalResult
│   │   ├── approval.py      ← ApprovalRequest, ApprovalDecision, RiskTier
│   │   └── decision.py      ← ProcurementDecisionPacket, ERS, VerificationReport
│   ├── llm/                 ← LiteLLM gateway + prompt templates
│   │   ├── gateway.py       ← LLMGateway class (retries, fallback, optional LangSmith @traceable)
│   │   └── prompts/         ← intake.py, planner.py, verifier.py
│   ├── db/                  ← psycopg3 pool + SQL migrations (no SQLAlchemy)
│   │   ├── pool.py          ← AsyncConnectionPool, get_connection()
│   │   ├── workflow_store.py ← Durable run records: create_run, sync_run, mark_failed (raw SQL)
│   │   ├── audit.py         ← write_audit() — append-only audit rows, same transaction as the change
│   │   └── migrations/      ← 001_initial_schema.sql (11 tables), 002_persistence.sql (PO sequence, audit trigger)
│   ├── retrieval/           ← RAG pipeline
│   │   ├── parser.py        ← PDF/MD/DOCX/CSV → text
│   │   ├── chunker.py       ← Section-aware chunks (400 tokens, 50 overlap)
│   │   ├── embedder.py      ← GeminiEmbeddingProvider (768-dim halfvec) + FakeEmbeddingProvider
│   │   ├── store.py         ← pgvector HNSW + tsvector GIN, SQL RRF
│   │   └── crag.py          ← CRAG grader + temporal conflict detection
│   ├── tools/               ← External tool integrations
│   │   ├── registry.py      ← ToolRegistry (5 tools) + bind_args() (tool arguments built in code) + is_mutating()
│   │   ├── erp_db.py        ← lookup_vendor, check_budget, create_purchase_order (MUTATING: PO + budget reservation + audit in one transaction)
│   │   ├── fx_api.py        ← FX rate API client + seeded fallback
│   │   ├── math_engine.py   ← All arithmetic in Python Decimal
│   │   └── notifier.py      ← Webhook notifications (placeholder stub)
│   ├── planner/             ← LLM-driven planning
│   │   ├── extractor.py     ← IntentExtractor (uses tier_fast)
│   │   └── dag_planner.py   ← DAGPlanner (uses tier_reasoning) + check_complete() + default_plan() fallback
│   ├── verification/        ← Hallucination checks
│   │   ├── deterministic.py ← Math + budget + schema checks (no LLM)
│   │   ├── grounding.py     ← Cross-family claim grounding (Gemini verifies Groq)
│   │   └── reliability_score.py ← ERS calculator
│   ├── approval/            ← Risk + HITL
│   │   ├── risk_engine.py   ← Pure Python risk tier (NEVER LLM)
│   │   └── approval_service.py ← ApprovalService: open request, row-locked decide(), stored decision
│   └── orchestration/       ← LangGraph only — ONLY module that imports langgraph
│       ├── state.py         ← WorkflowState TypedDict
│       ├── nodes.py         ← 10 node functions (incl. approval_gate_node, apply_edit_node)
│       ├── graph.py         ← StateGraph assembly, routing, setup_checkpointer(), resume_with_decision()
│       └── runner.py        ← run_workflow(), apply_decision(), recover_runs() — keeps DB records in step with the graph
├── tests/
│   ├── conftest.py          ← Real-Postgres fixtures (averon_test DB), FakeGateway, policy ingestion
│   ├── unit/                ← 115 tests, no external services
│   ├── integration/         ← 28 tests: schema, startup/lifespan, purchase orders + budget against real Postgres
│   ├── workflow/            ← 79 tests: the real graph end to end (execution, approval flow, persistence, budget + edits)
│   └── fault_injection/     ← Empty placeholder (__init__.py only)
├── scripts/
│   ├── migrate.py           ← Run SQL migrations against Neon DB
│   ├── ingest.py            ← Parse + embed + store policy docs (5 docs registered)
│   ├── seed_db.py           ← Seed demo ERP data (6 vendors + 6 budgets)
│   └── demo.py              ← Offline simulation + --live multi-scenario CLI runner
├── data/
│   ├── policies/            ← 6 enterprise policy/reference documents
│   └── seed/                ← Seed dir (.gitkeep)
├── evals/
│   ├── procurebench/        ← cases.json (35 benchmark cases: PB-01 through PB-35)
│   ├── reports/             ← Eval output JSON dir (.gitkeep; no reports generated yet)
│   ├── run_eval.py          ← Evaluation runner (not yet runnable — roadmap Step 11)
│   └── ablations.py         ← 2 ablation experiments (not yet runnable — roadmap Step 11)
├── frontend/                ← React 18 + TypeScript + Vite SPA (wrangler.toml, dist/ built)
├── .github/workflows/ci.yml ← GitHub Actions CI (ruff, mypy, pytest -m unit, frontend build)
├── Docs/
│   ├── context.md           ← THIS FILE — project context
│   ├── progress.md          ← Implementation progress + verified gaps/issues
│   ├── deployment.md        ← Render + Cloudflare Pages + Docker deployment guide
│   ├── demo_walkthrough.md  ← Presentation & viva walkthrough
│   ├── Project_Requirements.md
│   └── Gemini research report.md
├── pyproject.toml           ← uv project config, all deps, ruff/mypy/pytest config
├── .env.example             ← Template for all env vars
├── CLAUDE.md                ← AI assistant context + critical design rules
├── README.md                ← Project overview and quickstart
├── requirements.md          ← Concise requirements summary
├── Dockerfile               ← Multi-stage Python 3.13-slim + uv (no uvloop CLI flag)
├── .dockerignore            ← Excludes dev caches, docs, frontend build artifacts, .env
├── docker-compose.yml       ← pgvector:pg16 + API service for local dev
├── render.yaml              ← Render Free Blueprint spec
├── .neon / neon.ts          ← Neon project CLI config (project: gentle-pine-80854891)
└── package.json             ← Root npm manifest for @neon/config & @neon/env
```

---

## Critical Design Rules (Never Violate)

**Rule 0 — Simple Code:** Write simple, short, readable code. College student project — keep code easy to understand.
**Rule 1 — No hardcoded model names:** Always use `settings.llm_tier_fast`, `settings.llm_tier_reasoning`, etc.
**Rule 2 — No SQLAlchemy:** Raw psycopg3 with parameterized queries (`%s`), never f-strings in SQL.
**Rule 3 — Risk tier never by LLM:** `risk_engine.py` uses pure Python rules on verified DB data.
**Rule 4 — All math in Python Decimal:** `math_engine.py` + `deterministic.py` perform/verify arithmetic in `Decimal`.
**Rule 5 — Cross-family verification only:** Gemini verifies Groq output. Never same-model self-checking.
**Rule 6 — Mutating tools only after interrupt():** `post_approval_node` is the only node that runs mutating tools.
**Rule 7 — Module boundaries:** Only `orchestration/` imports `langgraph`. Only `api/` imports `fastapi`.
**Rule 8 — Idempotency keys:** `create_purchase_order` enforces `UNIQUE(idempotency_key)`.
**Rule 9 — No secrets in LLM context:** API keys and DB URLs stay in env vars only.
**Rule 10 — Free-tier Gemini trains on data:** Only synthetic/redacted data to Gemini free tier. UI shows "Demo Mode — Synthetic Data Only" banner.

---

## Three Demo Scenarios

| # | Scenario | Vendor | Amount | Outcome |
|---|---|---|---|---|
| 1 | **Tier 0 Auto-Approve** | CDW Corp (`PREFERRED`) | 4 mice × \$95 = \$380 | Auto-approved, PO-2026-0891, ERS ≥ 0.90 |
| 2 | **Tier 2 HITL + Edit** | EuroMetric GmbH (PII flag) | 20 seats × €450 = €9,000 | Finance edits to 15 seats → \$7,323.75, PO-2026-0892 |
| 3 | **Multi-Fault Rejection** | ShadowAI Labs (unregistered) | \$3,200 retainer | Superseded v1.8 conflict + unregistered vendor + \$50 budget → Tier 2 → human rejects, zero PO |

---

## Environment Variables (see `.env.example`)

```env
APP_ENV=development          # development | production | test
GROQ_API_KEY=gsk_...
GEMINI_API_KEY=AIza...
NEON_DATABASE_URL=postgresql://...  # direct — migrations only
NEON_POOL_URL=postgresql://...      # pooled — app runtime
DEMO_REQUESTER_API_KEY=...          # read by scripts/seed_db.py only (min 32 chars each)
DEMO_MANAGER_API_KEY=...
DEMO_FINANCE_API_KEY=...

LANGSMITH_TRACING=false
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
LANGSMITH_API_KEY=lsv2_pt_...
LANGSMITH_PROJECT=averon
```

---

## Common Commands

```bash
# Install all dependencies
uv sync

# Start dev server (Windows — uses SelectorEventLoop for psycopg3 compat)
uv run python -m averon.api.main
# OR standard uvicorn (Linux/Mac):
uv run uvicorn averon.api.main:app --reload --port 8000

# Run unit tests (92 total; add -m unit for 79 marked tests)
uv run pytest tests/unit/ -v

# Lint & type check
uv run ruff check src/ tests/ evals/ scripts/
uv run mypy src/averon/ --ignore-missing-imports

# DB migrations, policy ingestion & demo ERP seed
uv run python scripts/migrate.py
uv run python scripts/ingest.py
uv run python scripts/seed_db.py

# Demo showcase & frontend
uv run python scripts/demo.py
cd frontend && npm run dev
```

---

## Deployment (Strictly $0)

| Service | Use | Free Tier Limits |
|---|---|---|
| **Render** | FastAPI backend | 512 MB RAM, 15-min sleep |
| **Neon** | PostgreSQL + pgvector | 1 GB storage, 300-500ms cold start |
| **Cloudflare Pages** | React frontend | Unlimited bandwidth |
| **LangSmith** | Tracing (optional) | Developer / Free tier |
| **Groq** | Primary LLM | Free tier (rate limited) |
| **Gemini API** | Verifier + Embeddings | Free tier (trains on data — synthetic only!) |

---

## Knowledge Documents (`data/policies/`)

1. `procurement_policy_v2.1.md` — Active policy (Tier 0: ≤$500, Tier 1: ≤$5,000)
2. `procurement_policy_v1.8.md` — Superseded policy (old Tier 1 threshold: $3,500)
3. `it_saas_checklist.md` — IT Security checklist for SaaS purchases (PII/data handling)
4. `preferred_vendors.csv` — Approved vendor list (11 vendors)
5. `hardware_cap_schedule.md` — Per-category hardware spending caps
6. `budget_guide.md` — Cost center budget codes and allocations (present on disk; needs entry in `scripts/ingest.py` `DOCUMENT_REGISTRY` to be ingested)

---

## ERS Formula (Execution Reliability Score)

```
ERS = 0.25·S_ret + 0.25·S_tool + 0.20·S_det + 0.20·S_ground + 0.10·S_schema
```

| Component | Weight | Meaning |
|---|---|---|
| S_ret | 0.25 | CRAG-correct chunk ratio (penalized -0.1 per policy conflict) |
| S_tool | 0.25 | Tool execution success rate |
| S_det | 0.20 | Deterministic math + schema pass (0 or 1) |
| S_ground | 0.20 | Cross-family supported-claim ratio |
| S_schema | 0.10 | First-pass Pydantic schema validity (0 or 1) |

---

## Implementation Phases

| Phase | Description | Status |
|---|---|---|
| 0 | Environment & repository setup | ✅ **COMPLETE** |
| 1 | Knowledge documents & RAG retrieval pipeline | ✅ **COMPLETE** |
| 2 | LLM gateway & provider fallback chain (LiteLLM) | ✅ **COMPLETE** |
| 3 | Tool registry & external integrations (`notifier.py` still stub) | ✅ **COMPLETE** |
| 4 | Planner & intent extractor | ✅ **COMPLETE** (gateway calls fixed in hardening Step 2) |
| 5 | LangGraph orchestration | ✅ **COMPLETE** (rewired in hardening Steps 1, 3, 4) |
| 6 | Verification, risk engine & security | ✅ **COMPLETE** — `ApprovalService`, independent math check, fail-closed grounding and API-key auth with roles are implemented (hardening Steps 5–8); retrieval quality is still Step 9 |
| 7 | React frontend & FastAPI routes (`documents.py` still placeholder) | ✅ **COMPLETE** |
| 8 | LangSmith observability, ProcureBench-35, ablations & CI | ⚠️ **NEEDS FIXES** — `mypy` now clean; eval scripts and CI still pending (hardening Steps 11–12) |
| 9 | Docker, deployment configs & cold-start hardening | ✅ **COMPLETE** |
| 10 | Demo CLI, walkthrough docs & cleanup | ✅ **COMPLETE** |

> **Hardening roadmap Steps 0–6 of 17 complete (2026-12-15).** The phase table above describes the original scaffold. The current, verified state and the list of open issues are in [`progress.md`](progress.md).
