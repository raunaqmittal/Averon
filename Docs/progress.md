# Averon — Implementation Progress

> Last updated: 2026-11-20

---

## Phase 0 — Environment & Repository Setup ✅ COMPLETE

### What was done

**Root config files:**
- [x] `pyproject.toml` — uv project, requires-python=">=3.13", all deps including langgraph, fastapi, psycopg[binary,pool], litellm, pymupdf4llm, langfuse
- [x] `.env.example` — full env var template
- [x] `.gitignore` — comprehensive Python gitignore
- [x] `CLAUDE.md` — AI assistant context + 10 critical design rules
- [x] `Dockerfile` — multi-stage Python 3.13-slim + uv
- [x] `docker-compose.yml` — pgvector:pg16 + API service

**`src/averon/` package:**
- [x] `config.py` — Pydantic Settings, all env vars, tier thresholds (500/5000), model aliases
- [x] `logging_config.py` — JSON structured logging, `setup_logging()`, `get_logger()`
- [x] `db/__init__.py`, `db/pool.py` — AsyncConnectionPool (psycopg3), `get_connection()` context manager
- [x] `db/migrations/001_initial_schema.sql` — Full schema: users, workflow_runs, tool_invocations, approval_requests, audit_logs, knowledge_documents, document_chunks (halfvec(768) + tsvector), enterprise_budgets, enterprise_vendors, purchase_orders, evaluation_runs

**`src/averon/api/`:**
- [x] `main.py` — FastAPI app factory, lifespan (create_pool/close_pool), CORS, RFC 7807 error handler
- [x] `middleware.py` — `verify_api_key()` Bearer auth dependency
- [x] `dependencies.py` — `DBConn`, `AppSettings`, `AuthToken` type aliases
- [x] `routes/health.py` — `GET /health` (liveness), `GET /ready` (readiness + DB check)
- [x] `routes/workflows.py`, `routes/approvals.py`, `routes/documents.py` — empty placeholders registered

**`src/averon/schemas/`:**
- [x] `errors.py` — `APIError` + `ErrorCode` constants
- [x] `request.py` — `WorkflowRequest`, `ExtractedRequest`, `IntentType`, `ComplexityLevel`
- [x] `plan.py` — `ExecutionPlan`, `PlanStep`, `StepStatus`, `RiskTier`
- [x] `evidence.py` — `EvidenceChunk`, `CRAGGrade`, `RetrievalResult`
- [x] `approval.py` — `ApprovalRequest`, `ApprovalDecision`, `RiskTier`, `ApprovalStatus`
- [x] `decision.py` — `ProcurementDecisionPacket`, `ERS`, `VerificationReport`, `WorkflowStatus`

**`src/averon/llm/`:**
- [x] `gateway.py` — stub `LLMGateway` class
- [x] `prompts/intake.py`, `prompts/planner.py`, `prompts/verifier.py` — prompt template strings

**`src/averon/retrieval/`:** `parser.py`, `chunker.py`, `embedder.py`, `store.py`, `crag.py` — stubs with design docs

**`src/averon/tools/`:**
- [x] `registry.py` — `ToolRiskTier` enum + stub
- [x] `erp_db.py`, `fx_api.py`, `notifier.py` — stubs with design docs
- [x] `math_engine.py` — **FULLY IMPLEMENTED** (compute_line_total, apply_fx_conversion, compute_grand_total, verify_budget_sufficiency — all Python Decimal)
- [x] `fx_api.py` — SEEDED_FX_RATES dict (EUR 1.085, GBP 1.270, etc.)

**`src/averon/planner/`:** `extractor.py`, `dag_planner.py` — stubs

**`src/averon/verification/`:**
- [x] `deterministic.py` — stub with working `verify_arithmetic()` using Decimal
- [x] `grounding.py` — stub
- [x] `reliability_score.py` — **FULLY IMPLEMENTED** (`calculate_ers()` with 5-component ERS formula)

**`src/averon/approval/`:** `risk_engine.py` — `RiskAssessment` dataclass + stub `RiskEngine`; `approval_service.py` — stub

**`src/averon/orchestration/`:** `state.py` — `WorkflowState` TypedDict; `nodes.py`, `graph.py` — documented stubs

**`tests/unit/`:**
- [x] `test_config.py` — 4 tests
- [x] `test_ers.py` — 5 tests
- [x] `test_health.py` — 2 tests
- [x] `test_math_engine.py` — 9 tests
- **Total: 20/20 passing ✅**

**Other:**
- [x] `scripts/migrate.py` — full async psycopg3 migration runner
- [x] `scripts/ingest.py`, `scripts/seed_db.py` — placeholders
- [x] `evals/run_eval.py`, `evals/ablations.py` — placeholders
- [x] `deploy/.github/workflows/ci.yml` — GitHub Actions CI
- [x] `frontend/README.md` — placeholder
- [x] `data/policies/.gitkeep`, `data/seed/.gitkeep`

### Verification results (Phase 0 sign-off)

```
uv sync                    ✅  177 packages resolved
uv run pytest tests/unit/  ✅  20 passed in 2.11s
uv run ruff check src/ tests/  ✅  No errors (after auto-fix)
GET /health                ✅  {"status":"ok","service":"Averon","version":"0.1.0"}
```

**Known Windows dev issue:** psycopg3 AsyncConnectionPool requires `SelectorEventLoop` on Windows (Uvicorn default is `ProactorEventLoop`). Fixed in `main.py` with `if __name__ == "__main__"` block. No issue on Linux/Render production.

---

## Phase 1 — Knowledge Documents & RAG Pipeline 🔜 NEXT

### What needs to be done

**1. Write enterprise policy documents** in `data/policies/`:
- `procurement_policy_v2.1.md` — active policy (Tier 0: ≤\$500, Tier 1: ≤\$5,000)
- `procurement_policy_v1.8.md` — superseded (old threshold: \$3,500) — to test temporal conflict
- `it_saas_checklist.md` — SaaS/PII security checklist
- `preferred_vendors.csv` — approved vendor list
- `hardware_cap_schedule.md` — per-category caps
- *(optional)* `budget_guide.md` — cost center codes

**2. Implement retrieval pipeline:**
- `retrieval/parser.py` — PyMuPDF4LLM for PDF, python-docx for DOCX, stdlib csv, plain text for MD
- `retrieval/chunker.py` — section-aware splitting at `##` headings, 400-token max, 50-token overlap
- `retrieval/embedder.py` — GeminiEmbeddingProvider (`models/text-embedding-004`, 768-dim)
- `retrieval/store.py` — `upsert_chunk()`, `hybrid_search()` (pgvector HNSW + tsvector GIN, SQL RRF)
- `retrieval/crag.py` — 3-way grader (CORRECT/AMBIGUOUS/INCORRECT) + temporal conflict detection

**3. Implement `scripts/ingest.py`** — parse → chunk → embed → store pipeline

**4. Create HNSW index** after first data load:
```sql
CREATE INDEX document_chunks_hnsw ON document_chunks
USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);
```

**5. Retrieval eval** — 15 hand-labeled queries, target Recall@5 ≥ 0.85

---

## Phases 2–10 — Upcoming

| Phase | Key work |
|---|---|
| 2 | LLM gateway (LiteLLM routing, retry/backoff, structured output, token accounting) |
| 3 | Tool registry, ERP DB tools (lookup_vendor, check_budget, create_purchase_order), FX API client |
| 4 | IntentExtractor (tier_fast), DAGPlanner (tier_reasoning), cycle detection, validation |
| 5 | Full LangGraph StateGraph: nodes, conditional edges, interrupt(), AsyncPostgresSaver |
| 6 | DeterministicVerifier, GroundingVerifier (Gemini), RiskEngine, ApprovalService, API routes |
| 7 | React + Vite frontend, Cloudflare Pages deployment |
| 8 | ProcureBench-35 eval suite, Langfuse OTel integration, 2 ablation experiments |
| 9 | Render deployment, Dockerfile tuning, production env config |
| 10 | Demo polish, README, project report |

---

## Known Issues / Notes

- `src/exceptions.py` and `src/logger.py` (0 bytes, leftover from old structure) — superseded by `src/averon/schemas/errors.py` and `src/averon/logging_config.py`. Can be deleted manually.
- `src/components/`, `src/configs/`, `src/pipelines/` — empty leftover directories from old structure. Can be deleted.
- Neon DB not provisioned yet — need to set `NEON_DATABASE_URL` and run `scripts/migrate.py` before Phase 1.
- API keys not set in `.env` yet — need `GROQ_API_KEY` and `GEMINI_API_KEY` before Phase 2.
