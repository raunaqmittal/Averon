# Averon — Project Context

> **Read this first whenever you start a new chat.** This file is the single source of truth for the project.

---

## What is Averon?

**Averon** is a production-grade agentic AI workflow service built for a college final-year project. It handles **Procurement, Vendor Approval, and Budget Verification** using an AI agent that reasons across multiple steps, retrieves enterprise knowledge, invokes external tools, and produces a structured decision — with human-in-the-loop approval and hallucination checks.

**Project statement satisfied:** Multi-step agentic reasoning · Enterprise RAG · Tool/API invocation · HITL approval · Hallucination verification · Evaluation metrics · Failure handling · Production deployment

---

## Stack (Final, Locked)

| Layer | Technology | Notes |
|---|---|---|
| Language | Python 3.13.6 | uv 0.11.6 as package manager |
| Backend | FastAPI + Uvicorn | 1 async worker on Render Free |
| Agent orchestration | LangGraph 1.x | Single stateful workflow agent (nodes, conditional edges, durable interrupt/resume) |
| Tracing & Observability | LangSmith | Activated in Phase 8 — `@traceable` on `LLMGateway.complete()`. Set `LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY` in `.env`. |
| LLM routing | LiteLLM SDK | Unified gateway: Groq (primary) → Gemini (verifier) → OpenRouter (fallback) |
| Database | Neon Serverless Postgres | Relational state, AsyncPostgresSaver checkpoints, pgvector + tsvector ($0 free tier) |
| RAG | pgvector HNSW + tsvector GIN | SQL RRF fusion, CRAG grading |
| Auth | Bearer API key | env-configured, dev bypass when empty |
| Evaluation | ProcureBench-35 + LangSmith | 35 benchmark cases, 2 ablation experiments, eval runner + ablation scripts in `evals/` |
| Frontend | React + Vite | Cloudflare Pages, $0 |
| Packaging | uv + pyproject.toml | src layout, no setup.py |

---

## Architectural Separation: LangGraph vs. LangSmith

It is vital to keep **LangGraph** and **LangSmith** conceptually and functionally distinct:
- **LangGraph (Execution / Orchestration):** The in-process state machine orchestrating the agent. It manages `WorkflowState`, step transitions, DAG tool dispatch, deterministic verification gates, and durable human-in-the-loop pauses via `interrupt()` and `AsyncPostgresSaver`.
- **LangSmith (Observability & Evaluation — Planned):** The external platform used for monitoring, tracing execution steps/spans, debugging prompt outputs, latency/token auditing, and executing automated evaluation datasets (ProcureBench-35) and ablations. LangSmith integration is scheduled for **Phase 8 (planned, not yet implemented)**.

---

## Google GenAI SDK Verification Note
- **Modern Recommended SDK:** `google-genai` (the official Google Gen AI SDK, using `from google import genai`), unified across Gemini Developer API and Vertex AI.
- **Legacy SDK:** `google-generativeai` is officially deprecated by Google.
- *Architecture Note:* `google-genai` is already the active SDK — `embedder.py` uses `from google import genai` with `genai.Client` and `client.models.embed_content`. Migration from deprecated `google-generativeai` is complete.

---

## LLM Models (Never hardcode — use settings.llm_tier_*)

| Setting | Default Model | Used For |
|---|---|---|
| `llm_tier_fast` | `groq/llama-3.1-8b-instant` | Intent extraction, quick classification |
| `llm_tier_reasoning` | `groq/llama-3.3-70b-versatile` | DAG planning, final synthesis |
| `llm_tier_verifier` | `gemini/gemini-2.0-flash-lite` | Cross-family hallucination check (Gemini checks Groq) |
| `llm_tier_guard` | `groq/llama-prompt-guard-2-86m` | Prompt injection guard |

---

## Project Folder Structure

```
Incedo Project/
├── src/averon/              ← Main Python package (src layout)
│   ├── config.py            ← All env vars via Pydantic Settings — single source of truth
│   ├── logging_config.py    ← Structured JSON logging
│   ├── api/                 ← FastAPI only — ONLY module that imports fastapi
│   │   ├── main.py          ← App factory, lifespan, CORS, error handler
│   │   ├── middleware.py     ← Bearer auth dependency
│   │   ├── dependencies.py  ← DBConn, AppSettings, AuthToken type aliases
│   │   └── routes/          ← health.py, workflows.py, approvals.py, documents.py
│   ├── schemas/             ← Pydantic v2 models — zero external deps
│   │   ├── errors.py        ← APIError + ErrorCode constants
│   │   ├── request.py       ← WorkflowRequest, ExtractedRequest
│   │   ├── plan.py          ← ExecutionPlan, PlanStep
│   │   ├── evidence.py      ← EvidenceChunk, CRAGGrade, RetrievalResult
│   │   ├── approval.py      ← ApprovalRequest, ApprovalDecision, RiskTier
│   │   └── decision.py      ← ProcurementDecisionPacket, ERS, VerificationReport
│   ├── llm/                 ← LiteLLM gateway + prompt templates
│   │   ├── gateway.py       ← LLMGateway class (provider-agnostic routing + fallback)
│   │   └── prompts/         ← intake.py, planner.py, verifier.py
│   ├── db/                  ← psycopg3 pool + SQL migrations (no SQLAlchemy)
│   │   ├── pool.py          ← AsyncConnectionPool, get_connection()
│   │   └── migrations/      ← 001_initial_schema.sql
│   ├── retrieval/           ← RAG pipeline
│   │   ├── parser.py        ← PDF/MD/DOCX/CSV → text
│   │   ├── chunker.py       ← Section-aware chunks (400 tokens, 50 overlap)
│   │   ├── embedder.py      ← GeminiEmbeddingProvider (768-dim halfvec)
│   │   ├── store.py         ← pgvector HNSW + tsvector GIN, SQL RRF
│   │   └── crag.py          ← CRAG grader + temporal conflict detection
│   ├── tools/               ← External tool integrations
│   │   ├── registry.py      ← ToolRegistry + ToolRiskTier enum
│   │   ├── erp_db.py        ← lookup_vendor, check_budget, create_purchase_order (MUTATING)
│   │   ├── fx_api.py        ← FX rate API client + seeded fallback
│   │   ├── math_engine.py   ← All arithmetic in Python Decimal (FULLY IMPLEMENTED)
│   │   └── notifier.py      ← Webhook notifications (fire-and-forget)
│   ├── planner/             ← LLM-driven planning
│   │   ├── extractor.py     ← IntentExtractor (uses tier_fast)
│   │   └── dag_planner.py   ← DAGPlanner (uses tier_reasoning)
│   ├── verification/        ← Hallucination checks
│   │   ├── deterministic.py ← Math + schema checks (no LLM)
│   │   ├── grounding.py     ← Cross-family claim grounding (Gemini verifies Groq)
│   │   └── reliability_score.py ← ERS calculator (FULLY IMPLEMENTED)
│   ├── approval/            ← Risk + HITL
│   │   ├── risk_engine.py   ← Pure Python risk tier (NEVER LLM)
│   │   └── approval_service.py ← Approve/edit/reject lifecycle
│   └── orchestration/       ← LangGraph only — ONLY module that imports langgraph
│       ├── state.py         ← WorkflowState TypedDict
│       ├── nodes.py         ← LangGraph node adapters
│       └── graph.py         ← StateGraph assembly + compile
├── tests/
│   ├── unit/                ← Pure Python, no external services (53 passing ✅)
│   ├── integration/         ← Requires live Postgres
│   ├── workflow/            ← Full LangGraph tests (mocked LLM)
│   └── fault_injection/     ← Fault injection tests
├── scripts/
│   ├── migrate.py           ← Run SQL migrations against Neon DB
│   ├── ingest.py            ← Parse + embed + store policy docs (Phase 1)
│   └── seed_db.py           ← Seed demo ERP data (Phase 3 — 6 vendors + 6 budgets live)
├── data/
│   ├── policies/            ← 4–6 enterprise policy documents (Phase 1)
│   └── seed/                ← Mock ERP seed data JSONs (Phase 2)
├── evals/
│   ├── procurebench/        ← 30–40 benchmark cases
│   ├── reports/             ← Eval output JSONs
│   ├── run_eval.py          ← Evaluation runner
│   └── ablations.py         ← 2 ablation experiments
├── frontend/                ← React + Vite (Phase 7)
├── deploy/
│   └── .github/workflows/ci.yml  ← GitHub Actions CI
├── Docs/
│   ├── context.md           ← THIS FILE — full project context for new chats
│   ├── progress.md          ← Current implementation progress
│   ├── Project_Requirements.md
│   └── Gemini research report.md
├── pyproject.toml           ← uv project config, all deps, ruff/mypy/pytest config
├── .env.example             ← Template for all env vars
├── CLAUDE.md                ← AI assistant context + critical design rules
├── Dockerfile               ← Multi-stage Python 3.13-slim + uv
└── docker-compose.yml       ← pgvector + API service for local dev
```

---

## Critical Design Rules (Never Violate)

> These are enforced across all code. Violating any rule breaks the system or its security guarantees.

**Rule 0 — Simple Code:** Write simple, short, readable code. No unnecessary abstraction or complex patterns. This is a college student project — code must be easy to understand.

**Rule 1 — No hardcoded model names:** Always use `settings.llm_tier_fast`, `settings.llm_tier_reasoning`, etc. Never write `"llama-3.3-70b"` directly in code.

**Rule 2 — No SQLAlchemy:** Raw psycopg3 with parameterized queries only. `%s` placeholders, never f-strings in SQL.

**Rule 3 — Risk tier never by LLM:** `risk_engine.py` uses pure Python rules on verified DB data. LLM cannot decide Tier 0/1/2.

**Rule 4 — All math in Python Decimal:** `math_engine.py` does all arithmetic. LLM totals are never trusted.

**Rule 5 — Cross-family verification only:** Gemini verifies Groq output. Never same-model self-checking.

**Rule 6 — Mutating tools only after interrupt():** `post_approval_node` is the only place that writes to DB or external APIs. Before `interrupt()` = read-only.

**Rule 7 — Module boundaries:** Only `orchestration/` imports `langgraph`. Only `api/` imports `fastapi`. Everything else is pure Python.

**Rule 8 — Idempotency keys:** `create_purchase_order` has `UNIQUE(idempotency_key)`. Duplicate calls return existing PO, never duplicate.

**Rule 9 — No secrets in LLM context:** API keys and DB URLs never go into prompts.

**Rule 10 — Free-tier Gemini trains on data:** Only synthetic/redacted data to Gemini free tier. UI shows "Demo Mode — Synthetic Data Only" notice.

---

## Business Use Case — ProcureGuard Ops

Employee submits a natural-language purchase request. Averon:

1. Extracts entities (vendor, qty, price, cost center, deadline, PII flag)
2. Plans a DAG of steps (parallel reads → sequential dependents → mutating writes)
3. Retrieves enterprise policies via hybrid RAG + CRAG grading
4. Checks live budget and vendor status via SQL tools
5. Fetches FX rate if multi-currency (EUR/GBP/etc.)
6. Verifies arithmetic deterministically + policy claims via Gemini judge
7. Classifies risk tier (Tier 0: auto-approve; Tier 1/2: human approval required)
8. Pauses for human reviewer (approve / edit & approve / reject)
9. Creates PO idempotently if approved
10. Returns `ProcurementDecisionPacket` with citations, ERS score, full trace

---

## Three Demo Scenarios

| # | Scenario | Vendor | Amount | Outcome |
|---|---|---|---|---|
| 1 | **Tier 0 Auto-Approve** | CDW Corp (preferred) | 4 mice × \$95 = \$380 | Auto-approved, PO-2026-0891, ERS ≥ 0.90 |
| 2 | **Tier 2 HITL + Edit** | EuroMetric GmbH (PII flag) | 20 seats × €450 = €9,000 | Finance edits to 15 seats → \$7,323.75, PO-2026-0892 |
| 3 | **Multi-Fault Rejection** | ShadowAI Labs (unregistered) | \$3,200 retainer | Superseded policy + HTTP 504 + NOT_FOUND → Tier 2 → human rejects, zero PO |

---

## Environment Variables (see `.env.example`)

```env
# App
APP_ENV=development          # development | production | test

# LLM API Keys
GROQ_API_KEY=gsk_...
GEMINI_API_KEY=AIza...

# Database (Neon Serverless Postgres)
NEON_DATABASE_URL=postgresql://...  # direct — migrations only
NEON_POOL_URL=postgresql://...      # pooled — app runtime

# API Auth (leave empty in dev to bypass)
API_KEY=

# Observability & Evaluation (LangSmith — Planned for Phase 8)
# Replaces legacy Langfuse setup
LANGSMITH_TRACING=true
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

# Run database migrations
uv run python scripts/migrate.py

# Run unit tests (no live APIs needed)
uv run pytest tests/unit/ -v -m unit

# Lint
uv run ruff check src/ tests/
uv run ruff format src/ tests/

# Ingest policy documents (Phase 1)
uv run python scripts/ingest.py

# Seed demo ERP data (Phase 2)
uv run python scripts/seed_db.py
```

---

## Deployment (Strictly $0)

| Service | Use | Free Tier Limits |
|---|---|---|
| **Render** | FastAPI backend | 512 MB RAM, 15-min sleep |
| **Neon** | PostgreSQL + pgvector | 1 GB storage, 300-500ms cold start |
| **Cloudflare Pages** | React frontend | Unlimited bandwidth |
| **LangSmith** | Tracing & Evaluation (Planned) | Developer / Free tier |
| **Groq** | Primary LLM | Free tier (rate limited) |
| **Gemini API** | Verifier LLM | Free tier (trains on data — synthetic only!) |

---

## Knowledge Documents (Phase 1 — created in `data/policies/`)

1. `procurement_policy_v2.1.md` — Current active policy (Tier 0: ≤$500, Tier 1: ≤$5,000)
2. `procurement_policy_v1.8.md` — Superseded policy (old threshold: $3,500) — status=SUPERSEDED in DB
3. `it_saas_checklist.md` — IT Security checklist for SaaS purchases (PII/data handling)
4. `preferred_vendors.csv` — Approved vendor list (CDW Corp, etc.)
5. `hardware_cap_schedule.md` — Per-category hardware spending caps
6. `budget_guide.md` — Cost center budget codes and owner contacts (optional/planned)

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
| 3 | Tool registry & external integrations | ✅ **COMPLETE** |
| 4 | Planner & intent extractor | ✅ **COMPLETE** |
| 5 | LangGraph orchestration (full stateful workflow) | ✅ **COMPLETE** |
| 6 | Verification, risk engine & security | ✅ **COMPLETE** |
| 7 | React frontend (Cloudflare Pages) | ✅ **COMPLETE** |
| 8 | LangSmith observability, ProcureBench-35 eval suite & CI | ✅ **COMPLETE** |
| 9 | Docker, deployment & production hardening | ← **CURRENT** |
| 10 | Demo polish & documentation | ⬜ |
