# Averon — Implementation Progress

> Last updated: 2026-12-14

---

## Phase 0 — Environment & Repository Setup ✅ COMPLETE

### What was done

**Root config files:**
- [x] `pyproject.toml` — uv project, requires-python=">=3.13", deps: `google-genai>=0.8.0`, `langsmith>=0.2.0` (Langfuse removed)
- [x] `.env.example` — full env var template
- [x] `.gitignore` — comprehensive Python gitignore
- [x] `CLAUDE.md` — AI assistant context + 11 critical design rules
- [x] `Dockerfile` — multi-stage Python 3.13-slim + uv
- [x] `docker-compose.yml` — pgvector:pg16 + API service
- [x] `.github/workflows/ci.yml` — GitHub Actions CI (moved from `deploy/.github/` to repo root)

**`src/averon/` package:**
- [x] `config.py` — Pydantic Settings, all env vars, tier thresholds (500/5000), model aliases, LangSmith fields, `cors_allowed_origins`
- [x] `logging_config.py` — JSON structured logging
- [x] `db/__init__.py`, `db/pool.py` — AsyncConnectionPool (psycopg3), `get_connection()` context manager
- [x] `db/migrations/001_initial_schema.sql` — 11 tables: users, workflow_runs, tool_invocations, approval_requests, audit_logs, knowledge_documents, document_chunks (halfvec(768) + tsvector), enterprise_budgets, enterprise_vendors, purchase_orders, evaluation_runs

**`src/averon/api/`:**
- [x] `main.py` — FastAPI app factory, lifespan, CORS (env-driven `cors_allowed_origins`), RFC 7807 error handler
- [x] `middleware.py` — `verify_api_key()` Bearer auth dependency
- [x] `dependencies.py` — `DBConn`, `AppSettings`, `AuthToken` type aliases
- [x] `routes/health.py` — `GET /health` (liveness), `GET /ready` (readiness + DB check)
- [x] `routes/workflows.py`, `routes/approvals.py`, `routes/documents.py` — initial placeholders registered (workflows & approvals implemented in Phase 7; `documents.py` remains placeholder)

**`src/averon/schemas/`:** All Pydantic v2 models — `errors.py`, `request.py`, `plan.py`, `evidence.py`, `approval.py`, `decision.py`

**Other:**
- [x] `src/averon/tools/math_engine.py` — **FULLY IMPLEMENTED** (all arithmetic in Python Decimal)
- [x] `src/averon/verification/reliability_score.py` — **FULLY IMPLEMENTED** (`calculate_ers()`)

**`tests/unit/`:** `test_config.py` (4), `test_ers.py` (5), `test_health.py` (2), `test_math_engine.py` (9) — **20/20 passing**

### Verification results (Phase 0 sign-off)

```
uv sync                        ✅  177 packages resolved
uv run pytest tests/unit/      ✅  20 passed in 2.11s
uv run ruff check src/ tests/  ✅  All checks passed
GET /health                    ✅  {"status":"ok","service":"Averon","version":"0.1.0"}
```

---

## Phase 1 — Knowledge Documents & RAG Pipeline ✅ COMPLETE

### What was done

**Policy documents** in `data/policies/`:
- [x] `procurement_policy_v2.1.md` — ACTIVE policy (Tier 0: ≤$500, Tier 1: ≤$5,000, Tier 2: >$5,000 or PII)
- [x] `procurement_policy_v1.8.md` — SUPERSEDED (old Tier 1 threshold: $3,500) — triggers temporal conflict in Scenario 3
- [x] `it_saas_checklist.md` — IT Security checklist for SaaS/PII purchases
- [x] `preferred_vendors.csv` — 11 vendors (CDW Corp, Dell, MS, Google, AWS = PREFERRED; EuroMetric, Zoom, Slack, Adobe = APPROVED)
- [x] `hardware_cap_schedule.md` — Per-category caps (Peripherals $500, Monitors $1,500, Laptops $3,000, etc.)

**Retrieval pipeline** in `src/averon/retrieval/`:
- [x] `parser.py` — `DocumentParser.parse()` dispatches on extension: .md, .pdf (pymupdf4llm), .docx (python-docx), .csv (DictReader → text table)
- [x] `chunker.py` — `TextChunker.chunk()`: splits on ## headings, then word-window (max 400 tokens, 50 overlap)
- [x] `embedder.py` — `GeminiEmbeddingProvider.embed()` async batching via **`google-genai` SDK** (`from google import genai`, `genai.Client`, `client.models.embed_content`). `FakeEmbeddingProvider` for unit tests.
- [x] `store.py` — `HybridSearchStore`: upsert + SQL RRF hybrid search (pgvector HNSW + tsvector GIN). Uses psycopg3 cursor API (`async with conn.cursor() as cur`) and static SQL constants (no f-strings).
- [x] `crag.py` — `CRAGGrader.grade()`: LLM grades CORRECT/AMBIGUOUS/INCORRECT + regex temporal conflict detector

**Migration:** Added `UNIQUE INDEX document_chunks_doc_chunk_uniq` for ON CONFLICT upsert in `store.py`.

**`scripts/ingest.py`:** Full parse → chunk → embed → store pipeline, idempotent (registers the 5 initial policy files).

### Verification results (Phase 1 sign-off)

```
uv run ruff check src/averon/retrieval/ scripts/ingest.py  ✅  All checks passed
uv run pytest tests/unit/ -v -m unit                       ✅  20 passed
```

---

## Phase 2 — LLM Gateway & Provider Fallback ✅ COMPLETE

### What was done

**`src/averon/llm/gateway.py`** — `LLMGateway` class (full implementation):
- [x] `LLMGateway.complete()` — async call with LiteLLM `acompletion()`
- [x] Exponential backoff retries: 1s → 2s → 4s on `RateLimitError`, `ServiceUnavailableError`, `APIConnectionError`
- [x] Provider fallback: reasoning model exhausts retries → retry once on fast model. Verifier model (Gemini) is **never** used as a fallback.
- [x] Structured output: pass a Pydantic `BaseModel` class → get back a validated instance (JSON mode + `model_validate`)
- [x] Token accounting: returns `(result, prompt_tokens, completion_tokens)` tuple
- [x] `GatewayError` custom exception — raised when all retries and fallbacks exhausted
- [x] LangSmith tracing wrapper (`_trace`) activated in Phase 8 when `LANGSMITH_TRACING=true`

**`tests/unit/test_gateway.py`** — 8 unit tests (all LLM calls mocked):
- Plain text success, structured output success, retry on transient then success
- Fallback to fast after reasoning exhausted, verifier never as fallback
- GatewayError when all exhausted, non-JSON raises GatewayError, token counts returned

### Verification results (Phase 2 sign-off)

```
uv run pytest tests/unit/ -v -m unit  ✅  28 passed (8 new + 20 prior)
uv run ruff check src/ tests/         ✅  All checks passed
```

---

## Phase 3 — Tool Registry & External Integrations ✅ COMPLETE

### What was done

**`src/averon/tools/erp_db.py`** — `ERPDatabaseTools` class:
- [x] `lookup_vendor(vendor_name)` → `VendorRecord` dataclass (or `None` if not found)
- [x] `check_budget(cost_center)` → `BudgetRecord` dataclass with `available_usd` computed
- [x] `create_purchase_order(...)` — idempotent via `UNIQUE(idempotency_key)`; returns existing PO number if already exists
- [x] All SQL uses psycopg3 cursor API (`async with conn.cursor() as cur`), parameterized `%s` queries, no f-strings

**`src/averon/tools/fx_api.py`** — `FXAPIClient` class:
- [x] `get_rate(from_currency, to_currency)` — tries live `open.er-api.com` API first
- [x] Falls back to `SEEDED_FX_RATES` dict on API error; sets `degraded=True` in result
- [x] Same-currency (USD→USD) returns 1.0, no API call
- [x] Re-raises exception for unknown pairs with no seeded fallback

**`src/averon/tools/registry.py`** — `ToolRegistry` class:
- [x] `TOOL_CATALOG` — 5 tools: `lookup_vendor`, `check_budget`, `get_fx_rate`, `compute_total`, `create_purchase_order`
- [x] `catalog()` → list of `{name, description, risk_tier, args}` dicts (injected into planner prompt)
- [x] `is_mutating(name)` → `True` only for `create_purchase_order`
- [x] `call(tool_name, args, workflow_id="")` → `{"ok": bool, "data": ..., "degraded": bool}` dispatcher

**`src/averon/tools/notifier.py`** — Placeholder stub (`WebhookNotifier` not yet implemented).

**`scripts/seed_db.py`** — Seed demo ERP data:
- [x] 6 vendors: CDW Corp (PREFERRED), EuroMetric Software GmbH (APPROVED), Dell Technologies (PREFERRED), Microsoft Corporation (PREFERRED), Amazon Web Services (APPROVED), ShadowTech Industries (BLACKLISTED)
- [x] 6 budget cost centers: IT-HARDWARE ($28,000 available), SAAS-EU ($15,000 available), RESEARCH-AI ($50 available — intentionally tight), MARKETING, OPERATIONS, LEGAL
- [x] Idempotent: `ON CONFLICT DO UPDATE` — safe to re-run
- [x] **Verified live against Neon** (`gentle-pine-80854891`)

**Neon DB setup (live):**
- [x] Project: `gentle-pine-80854891`, org: `org-falling-recipe-60784980`, branch: `production`
- [x] pgvector, uuid-ossp, 11 tables applied via `scripts/migrate.py`
- [x] `.env` contains `NEON_DATABASE_URL` (direct) + `NEON_POOL_URL` (pooler)

**`tests/unit/test_tools.py`** — 13 unit tests (all DB/HTTP calls mocked):
- `test_lookup_vendor_found`, `test_lookup_vendor_not_found`
- `test_check_budget_available_usd`, `test_create_purchase_order_new`, `test_create_purchase_order_idempotent`
- `test_fx_same_currency`, `test_fx_live_rate_success`, `test_fx_fallback_on_api_error`, `test_fx_unknown_pair_raises`
- `test_registry_catalog_contains_all_tools`, `test_registry_is_mutating`, `test_registry_call_compute_total`, `test_registry_call_unknown_tool`

### Verification results (Phase 3 sign-off)

```
uv run pytest tests/unit/ -v -m unit  ✅  41 passed (13 new + 28 prior)
uv run ruff check src/ tests/         ✅  All checks passed
```

**Three demo scenarios seeded:**
- Scenario 1: `vendor='CDW Corp'`, `cost_center='IT-HARDWARE'` — $28,000 available, vendor PREFERRED
- Scenario 2: `vendor='EuroMetric Software GmbH'`, `cost_center='SAAS-EU'` — $15,000 available, DPA on file
- Scenario 3: `vendor='ShadowAI Labs'` — not in registry → lookup returns `None` → Tier 2 risk

---

## Phase 4 — Planner & Intent Extractor ⚠️ WIRING FIX NEEDED

### What was done

**`src/averon/planner/extractor.py`** — `IntentExtractor` class:
- [x] `extract(request: WorkflowRequest) → ExtractedRequest`
- [x] Prepends `[Department: X]` to user message when `request.department` is set
- [x] Post-extraction mandatory-field enforcement: checks `vendor_name`, `quantity`, `unit_price`, `cost_center`; appends missing ones to `missing_fields` and generates `clarification_questions` without duplicating what the LLM already flagged
- [ ] **Known mismatch:** Calls `self._gw.complete(model=..., system_prompt=..., user_message=..., response_model=...)` and assigns directly to `ExtractedRequest`, whereas `LLMGateway.complete()` takes `(model, messages, response_model)` and returns `(result, prompt_tokens, completion_tokens)`.

**`src/averon/planner/dag_planner.py`** — `DAGPlanner` class:
- [x] `plan(request: ExtractedRequest) → ExecutionPlan`
- [x] Injects full tool catalog into user message (`TOOL CATALOG:` block + `PURCHASE REQUEST:` JSON)
- [x] Resets all step statuses to `PENDING` after LLM response
- [x] `_validate()` enforces: max 8 steps, allowlisted tools, valid `depends_on` refs, READ_ONLY before MUTATING (`PlannerError`)
- [ ] **Known mismatch:** Calls `self._gw.complete(model=..., system_prompt=..., user_message=..., response_model=...)` and assigns directly to `ExecutionPlan` (same signature mismatch with `LLMGateway.complete()`).

**`tests/unit/test_planner.py`** — 12 unit tests (all pass with mocked `LLMGateway`):
- *IntentExtractor (5 tests):* happy path, missing fields auto-populated, no double-add, department prepended, `tier_fast` used
- *DAGPlanner (7 tests):* happy path, `tier_reasoning` used, tool catalog in message, unknown tool, bad dependency, >8 steps, READ_ONLY after MUTATING

---

## Phase 5 — LangGraph Orchestration ⚠️ WIRING FIX NEEDED

### What was done

**`src/averon/orchestration/state.py`** — `WorkflowState` TypedDict:
- [x] All shared state: `workflow_id`, `thread_id`, `raw_request`, `extracted_request`, `execution_plan`, `retrieval_results`, `tool_results`, `verification_report`, `risk_tier`, `risk_reasons`, `approval_id/decision/edited_args/reviewer_note`, `final_packet`, `terminal_status`, `total_tokens`, `error`

**`src/averon/orchestration/nodes.py`** — 8 node functions:
- [x] `intake_node`, `planner_node`, `retrieval_node`, `executor_node`, `verification_node`, `risk_node`, `post_approval_node`, `finalize_node`
- [ ] **Known mismatches:**
  - `retrieval_node` passes wrong args to `GeminiEmbeddingProvider(_settings)`, `HybridSearchStore(conn, embedder)`, `store.hybrid_search(query, top_k=5)`, and `CRAGGrader(_settings)`.
  - `executor_node` and `post_approval_node` call `_registry.call(step.tool_name, **step.args)` while `ToolRegistry.call()` expects `(tool_name, args: dict, workflow_id="")`.

**`src/averon/orchestration/graph.py`** — StateGraph assembly:
- [x] Conditional edge after `risk_node`: Tier 0 → `finalize_node`; Tier 1/2 → `interrupt_before=["post_approval_node"]`
- [x] `setup_checkpointer()` — `AsyncPostgresSaver` helper

**`src/averon/approval/risk_engine.py`** — `RiskEngine.classify()` implemented (Tier 0/1/2 pure Python rules)

**`tests/unit/test_orchestration.py`** — 18 tests total (13 unmarked in `TestRiskEngine` + `TestRouting`, 5 marked `@pytest.mark.unit` for nodes)

---

## Phase 6 — Verification, Risk Engine & Security ✅ CORE / ⚠️ STUBS

### What was done

**`src/averon/verification/deterministic.py`** — `DeterministicVerifier`:
- [x] `verify_arithmetic(qty, price, fx_rate, reported_total)` — Decimal precision, ±0.01 tolerance
- [x] `verify_budget(available_usd, total_usd)` — Decimal comparison
- [x] `verify_schema(extracted)` — checks all 4 mandatory fields (`vendor_name`, `quantity`, `unit_price`, `cost_center`)
- [x] `run(extracted, tool_results, fx_rate)` — returns `DeterministicResult` (`math_ok`, `budget_ok`, `schema_ok`, `flags`, `all_pass`)

**`src/averon/verification/grounding.py`** — `GroundingVerifier`:
- [x] Calls `tier_verifier` (Gemini) to verify claims — cross-family only (Rule 5)
- [x] `_extract_claims_from_summary()` caps claims at 10
- [x] `verify(summary, policy_context)` returns `(supported_ratio, unsupported_claims)`; falls back to `(1.0, [])` on LLM error

**`src/averon/orchestration/nodes.py` & `graph.py`** — `verification_node` & hard-block:
- [x] Edge: `executor_node` → `verification_node` → `risk_node`
- [x] `risk_node` hard-blocks Tier 0 when `det_all_pass=False`
- [x] `finalize_node` feeds `det_all_pass` & `supported_claim_ratio` into `calculate_ers()`

**`src/averon/approval/approval_service.py`** — Stub (`pass`); approval/rejection currently handled in `api/routes/approvals.py`.

**`tests/unit/test_verification.py`** — 21 unit tests (all pass)

---

## Phase 7 — React Frontend + FastAPI Routes ✅ COMPLETE

### What was done

**FastAPI routes:**
- [x] `src/averon/api/routes/workflows.py` — `POST /api/v1/workflows`, `GET /api/v1/workflows/{workflow_id}/status`, `GET /api/v1/workflows/{workflow_id}`
- [x] `src/averon/api/routes/approvals.py` — `POST /api/v1/approvals/{workflow_id}/approve`, `POST /api/v1/approvals/{workflow_id}/reject`, `GET /api/v1/approvals/pending` (placeholder returning `pending: []`)
- [ ] `src/averon/api/routes/documents.py` — Placeholder router only (0 endpoints implemented)

**React frontend** (`frontend/`):
- [x] `src/api/client.ts` — native `fetch()` client for workflow/approval/readiness endpoints
- [x] `src/App.tsx` — 3-view router + plain CSS styling (`App.css`, `index.css`)
- [x] `src/pages/SubmitPage.tsx` — form + 3 demo quick-load buttons
- [x] `src/pages/StatusPage.tsx` — polls every 2.5s, shows status/risk chip
- [x] `src/pages/ApprovalPage.tsx` — approve/edit quantity/reject with notes
- [x] `src/components/DecisionPacket.tsx` — packet display with ERS bars
- [x] `public/_redirects` — Cloudflare Pages SPA routing

---

## Phase 8 — Evaluation, Observability & CI ⚠️ CODE WRITTEN (FIXES NEEDED)

### What was done

- [x] **`evals/procurebench/cases.json`** — 35 benchmark cases (`PB-01` through `PB-35`) using `input` & top-level `expected_*` schema keys
- [x] **`evals/run_eval.py`** & **`evals/ablations.py`** — Written & `ruff`-clean, but need field/import alignment before live execution (`evals/reports/` currently has no generated reports)
- [x] **`src/averon/llm/gateway.py`** — LangSmith `@traceable` wired conditionally via `LANGSMITH_TRACING=true`
- [x] **`src/averon/api/main.py`** — Calls `setup_checkpointer()` in lifespan
- [x] **`.github/workflows/ci.yml`** — Runs `ruff`, `mypy`, `pytest tests/unit/ -v -m unit`, and `npm run build` (`frontend/`) — note `mypy` currently fails CI without `continue-on-error: true`
- [x] **`.env.example`** — Added `LANGSMITH_*` variables

---

## Phase 9 — Docker, Deployment & Production Hardening ✅ READY TO DEPLOY

### What was done

- [x] **`Dockerfile`** — Multi-stage Python 3.13-slim image using `uv`, `--no-dev`, non-root `averon`, single Uvicorn worker
- [x] **`.dockerignore`** — Excludes `.venv`, caches, tests, docs, `frontend/` build artifacts, `.env`
- [x] **`docker-compose.yml`** — Local PostgreSQL 16 + `pgvector` and hot-reload API service
- [x] **`render.yaml`** — Render Blueprint specification (`free` plan, `oregon`, `/health`)
- [x] **`frontend/wrangler.toml`** — Cloudflare Pages config + SPA redirects
- [x] **`Docs/deployment.md`** — Production deployment runbook
- [x] **`frontend/src/api/client.ts` & `App.tsx`** — Cold-start `/ready` polling warmup banner

---

## Phase 10 — Demo Polish & Final Documentation ✅ COMPLETE

### What was done

- [x] **`scripts/demo.py`** — Colored CLI showcasing all 3 demo scenarios (`--scenario 1|2|3|all` works offline today; `--live` awaits Phase 4/5/8 wiring fixes)
- [x] **`Docs/demo_walkthrough.md`** — Presentation walkthrough, 3 scenario traces, examiner Q&A, code mapping
- [x] **`data/policies/budget_guide.md`** — Cost center budget management guide v2.1 (needs entry in `scripts/ingest.py` `DOCUMENT_REGISTRY` for ingestion)
- [x] **`frontend/src/pages/ApprovalPage.tsx`** — Added quantity modification input for Scenario 2 HITL edit flow
- [x] **Repo cleanup & Neon config:** Removed legacy empty files/dirs (`exceptions.py`, `logger.py`, `components/`, `configs/`, `pipelines/`); added Neon CLI config (`.neon`, `neon.ts`, root `package.json`)

---

## Live Verification Snapshot (2026-12-14)

```
uv run ruff check src/ tests/ evals/ scripts/   ✅  All checks passed (exit 0)
uv run pytest tests/unit/ -v                    ✅  92 passed in 5.49s
uv run pytest tests/unit/ -v -m unit            ✅  79 passed, 13 deselected in 9.11s
cd frontend && npm run build                    ✅  tsc && vite build in 463ms (0 errors)
uv run python scripts/demo.py --scenario 1      ✅  Offline simulation ran cleanly
uv run mypy src/averon/ --ignore-missing-imports ❌  14 errors across 5 files
```

---

## Known Issues / Pending Fixes (Verified 2026-12-14)

| Area | Verified Issue | File(s) |
|---|---|---|
| **Planner ↔ Gateway Mismatch** | `extractor.py:44` & `dag_planner.py:95` pass `system_prompt=` / `user_message=` kwargs and expect a single model object back, whereas `LLMGateway.complete(model, messages, response_model)` takes `messages` and returns `(result, prompt_tokens, completion_tokens)`. (`test_planner.py` mocks `gw.complete`, masking this at unit-test time.) | `src/averon/planner/extractor.py`, `src/averon/planner/dag_planner.py` |
| **Orchestration Node Wiring** | `nodes.py:95-99` calls `GeminiEmbeddingProvider(_settings)` (expects `api_key: str`), `HybridSearchStore(conn, embedder)` (takes 0 args), `store.hybrid_search(query, top_k=5)` (missing `query_embedding`), and `CRAGGrader(_settings)` (takes 0 args). Lines `137` & `298` call `_registry.call(step.tool_name, **step.args)` instead of `(tool_name, args_dict, workflow_id)`. | `src/averon/orchestration/nodes.py` |
| **Mypy Type Errors (CI Blocker)** | 14 errors across 5 files (`store.py:243` `sql_params` tuple type, `embedder.py:72` unguarded `Optional`, `extractor.py:44`, `dag_planner.py:95`, `nodes.py:95-99,146`). CI fails on `mypy` until resolved. | `src/averon/retrieval/`, `planner/`, `orchestration/` |
| **Eval Scripts Alignment** | `run_eval.py` reads `case["request_text"]`, `case["expected"]`, calls `GET .../result` & sends `approver_id`/`notes`; `cases.json` uses `input` & `expected_*` keys and API uses `GET /api/v1/workflows/{id}` + `ApproveBody(edited_args, reviewer_note)`. `ablations.py:70` imports nonexistent `averon.rag.pipeline.RAGPipeline` and `line 159` accesses `.arithmetic_ok` instead of `.math_ok`. | `evals/run_eval.py`, `evals/ablations.py` |
| **Stubs & Unwired Endpoints** | `documents.py` has 0 routes; `approval_service.py` & `notifier.py` are `pass` stubs; `approvals.py` `/pending` returns `[]`; `verify_api_key` middleware isn't wired onto business routes; `setup_checkpointer()` return graph in `main.py` isn't bound back to `orchestration.graph.graph`. | `api/`, `approval/`, `tools/` |
| **Operational / Test Gaps** | 13 tests (`TestRiskEngine`, `TestRouting`) in `test_orchestration.py` lack `@pytest.mark.unit`; `tests/integration/`, `tests/workflow/`, `tests/fault_injection/` contain `__init__.py` only; `budget_guide.md` is not yet registered in `scripts/ingest.py` `DOCUMENT_REGISTRY`; `.env.example` retains old `LANGFUSE_*` vars and omits `CORS_ALLOWED_ORIGINS`. | `tests/`, `scripts/ingest.py`, `.env.example` |

---

## Windows Dev Notes

- **psycopg3 async on Windows:** Requires `SelectorEventLoop` (not default `ProactorEventLoop`). `averon.api.main`, `scripts/migrate.py`, and `scripts/seed_db.py` set this policy on `win32`.
- **PowerShell:** Use `;` instead of `&&` to chain commands.
- **psycopg3 cursor API:** Always use `async with conn.cursor() as cur:`.

---

## Test Count Summary (`tests/unit/`)

| Test File | Tests | Marker Status |
|---|---|---|
| `test_config.py` | 4 | `@pytest.mark.unit` |
| `test_ers.py` | 5 | `@pytest.mark.unit` |
| `test_gateway.py` | 8 | `@pytest.mark.unit` |
| `test_health.py` | 2 | `@pytest.mark.unit` |
| `test_math_engine.py` | 9 | `@pytest.mark.unit` |
| `test_orchestration.py` | 18 | 5 marked `@pytest.mark.unit`; 13 unmarked (`TestRiskEngine`, `TestRouting`) |
| `test_planner.py` | 12 | `@pytest.mark.unit` |
| `test_tools.py` | 13 | `@pytest.mark.unit` |
| `test_verification.py` | 21 | `@pytest.mark.unit` |
| **Total** | **92** | **79 run under `-m unit` · 92/92 pass without filter** |
