# Averon — Project Requirements Specification

## 1. Executive Mandate

> "Build an agentic AI workflow that interprets a business request, reasons across multiple steps, retrieves enterprise knowledge, invokes external tools/APIs, and generates a structured response — with human-in-the-loop approval, hallucination checks, evaluation metrics, failure handling, and deployment as a production-ready service."

**Product Application:** **ProcureGuard Ops** — an agentic workflow service for enterprise Procurement, Vendor Approval, and Budget Verification.

---

## 2. Locked Technology Stack & Architectural Roles

| Subsystem | Technology | Architectural Role & Implementation Status |
|---|---|---|
| **Runtime & Language** | Python 3.13.6 · uv | Core application runtime using src layout (`src/averon/`). |
| **API Backend** | FastAPI + Uvicorn | Single async worker for Render Free. Routes for demo sessions, workflows, approvals, documents and health. Status and results are served from `workflow_runs`. |
| **Agent Orchestration** | **LangGraph 1.x** | **In-process stateful agent execution.** Orchestrates the DAG workflow, conditional routing, recursion limits, and HITL pauses via dynamic `interrupt()` in the side-effect-free `approval_gate_node`, with a Postgres checkpointer. Deployed and running end to end. |
| **Observability & Evaluation** | **LangSmith** | **External tracing and evaluation.** `@traceable` span wrapper wired in `LLMGateway.complete()`; `evals/` hosts ProcureBench-35 and the ablations. |
| **LLM Gateway** | **LiteLLM SDK** | **Unified provider-agnostic routing gateway.** Handles model aliases (`settings.llm_tier_*`), exponential backoff retries, fallback (`tier_reasoning` → `tier_fast`), and structured JSON outputs. |
| **Database & Vector Search** | **Neon Serverless Postgres** | **Unified operational and retrieval persistence.** Relational schema, enterprise mock ERP data, and `pgvector` embeddings (`halfvec(768)`) paired with `tsvector` full-text search. |
| **Document Retrieval (RAG)** | Hybrid `pgvector` + `tsvector` | Reciprocal Rank Fusion (SQL RRF) combining cosine vector distance and BM25 full-text rank, gated by Corrective RAG (CRAG) grading. |
| **Frontend** | React 18 + TypeScript + Vite | Plain-CSS single-page application configured for Cloudflare Pages ($0), polling FastAPI endpoints. |

---

## 3. Strict Separation of Concerns: LangGraph vs. LangSmith

To maintain clean modular boundaries:
- **LangGraph is execution only:** LangGraph builds and executes the state graph (`StateGraph`), holds the active `WorkflowState`, coordinates tool invocations, and pauses execution at HITL approval gates. It does **not** handle external dashboard metrics or telemetry storage.
- **LangSmith is observability only:** LangSmith captures optional background telemetry spans (`@traceable` when `LANGSMITH_TRACING=true`) for execution visibility and debugging without affecting core agent control flow.

---

## 4. Google GenAI SDK Architectural Requirement

- **Active SDK:** **`google-genai`** (`from google import genai`), used in `src/averon/retrieval/embedder.py` (model from `settings.embedding_model`, default `gemini-embedding-001`, 768-dim `halfvec`).
- **Deprecated Legacy SDK:** `google-generativeai` is officially deprecated by Google and is completely absent from project dependencies and source code.

---

## 5. Functional Requirements

### 5.1 Business Request Intake & Extraction
- Ingest natural-language purchase requests as text (attachments are not supported).
- Extract structured entities using `llm_tier_fast`: vendor name, line-item description, quantity, unit price, currency (ISO 4217), cost center, and PII flag.
- Enforce clarification as a first-class action: if mandatory parameters (`vendor_name`, `quantity`, `unit_price`, `cost_center`) are missing, populate `missing_fields` and `clarification_questions`.

### 5.2 Dynamic Planning (DAG Reasoning)
- Decompose requests into a Directed Acyclic Graph (DAG) of subtasks using `llm_tier_reasoning` (Plan-and-Solve / LLMCompiler pattern).
- Enforce hard safety bounds: maximum 8 execution steps, tool registry allowlist, dependency validation, and read-only steps strictly preceding mutating steps.
- Run independent `READ_ONLY` steps concurrently via `asyncio.gather`.

### 5.3 Enterprise Policy Retrieval (Hybrid RAG & CRAG)
- Ingest and index versioned enterprise policies (active Procurement Policy v2.1 vs. superseded v1.8, IT SaaS Security Checklist, Hardware Cap Schedule, Preferred Vendor List, Budget Guide).
- Hybrid search fusing `pgvector` `halfvec(768)` cosine distance and PostgreSQL `tsvector` BM25 ranking via SQL Reciprocal Rank Fusion (RRF).
- Corrective RAG (CRAG) relevance grading: classify retrieved passages as `CORRECT`, `AMBIGUOUS`, or `INCORRECT`.
- Deterministic temporal conflict detection: flag discrepancies between active and superseded policy versions and dollar thresholds that a request cites.

### 5.4 External Tool Integrations (Mock Enterprise ERP)
- **Vendor Registry Tool:** Verify vendor status (`PREFERRED`, `APPROVED`, `UNAPPROVED`, `BLACKLISTED`) and security certifications (`soc2_verified`, `dpa_on_file`).
- **Budget Verification Tool:** Query department cost centers in live SQL tables to verify remaining allocated funds.
- **FX Rate Client:** Fetch live foreign exchange rates (`get_fx_rate`) with graceful fallback to seeded static rates (`degraded=True`).
- **Deterministic Math Engine:** Perform arithmetic (quantities, FX conversion, taxes, budget subtraction) using Python `Decimal`.
- **Purchase Order Creation Tool:** Mutating database operation strictly enforced with `UNIQUE(idempotency_key)` to guarantee idempotency across retries and resumes.

### 5.5 Human-in-the-Loop (HITL) Governance & Security
- **Risk Tier Classification:** Pure Python deterministic risk engine (`RiskEngine`, LLM never determines risk tier):
  - **Tier 0 (Auto-Approve):** Spend ≤ $500 USD, `PREFERRED` vendor, no PII, within budget, no policy conflicts.
  - **Tier 1 (Manager Approval):** Spend > $500 and ≤ $5,000 USD from a preferred/approved vendor, or any spend ≤ $5,000 USD from an `APPROVED` (not preferred) vendor; no PII, within budget, no conflicts. (Procurement Policy v2.1 §2 is authoritative.)
  - **Tier 2 (Finance Sign-Off):** Spend > $5,000 USD, unapproved/blacklisted vendor, PII/data processing flag, insufficient budget, a policy conflict, or a foreign-currency purchase over $2,000 USD. A `BLACKLISTED` vendor is refused outright.
- **Durable Checkpointing:** For Tier 1 and Tier 2, halt execution *prior* to invoking any mutating tool. The workflow pauses in `approval_gate_node`, which calls LangGraph's dynamic `interrupt()` and has no side effects. Tier 0 routes directly to `post_approval_node`.
- **Reviewer Actions:** Support human approve, reject, or edit. Only the quantity may be edited; the total is recomputed server-side in `Decimal` with the recorded FX rate, and vendor, budget, verification and risk checks run again. An edit that raises the tier requires a new approval. Decisions are recorded under a row lock by `ApprovalService`, so simultaneous approvals cannot both succeed.
- **Expiry:** A request not decided within 48 hours is rejected automatically.
- **Not enforced:** The per-category price caps in the Hardware Cap Schedule, because a request has no item category.
- **Clarification:** A request missing a mandatory field (or with a quantity or price of zero or less) ends as `AWAITING_CLARIFICATION` without running any tool; the requester submits a new, complete request.
- **Hard Blocks:** A `BLACKLISTED` vendor never receives a purchase order, regardless of reviewer approval.
- **Budget Reservation:** The purchase order insert, the budget reservation and their audit rows commit in one transaction; concurrent purchases cannot exceed the available budget.
- **Audit Trail:** `audit_logs` is append-only (enforced by a database trigger) and records submissions, tool executions, approval requests and decisions, edits, reservations and PO creation.

### 5.6 Two-Layer Hallucination Verification
- **Layer 1 — Deterministic Verification:** Pure Python checks verifying math totals (`Decimal` ±$0.01 tolerance), budget sufficiency, and mandatory field completeness.
- **Layer 2 — Cross-Family Grounding Judge:** Use an independent model family (`llm_tier_verifier`, Gemini) to audit factual policy claims against retrieved context.
- **Execution Reliability Score (ERS):** Calculate an auditable composite metric:
  $$\text{ERS} = 0.25 \cdot S_{\text{ret}} + 0.25 \cdot S_{\text{tool}} + 0.20 \cdot S_{\text{det}} + 0.20 \cdot S_{\text{ground}} + 0.10 \cdot S_{\text{schema}}$$
  All sub-scores are exposed alongside the composite. A failure in $S_{\text{det}}$ hard-blocks Tier 0 auto-approval in `risk_node`.

### 5.7 Structured Output Decision Packet
- Every workflow run terminates by emitting a validated `ProcurementDecisionPacket` JSON envelope containing status, extracted details, risk classification, verification status, ERS breakdown, and issued PO number (or rejection rationale).

---

## 6. Non-Functional & Production Constraints

1. **Strict $0 Infrastructure Budget:**
   - FastAPI backend on Render Free (512 MB RAM ceiling, 15-minute sleep cycle).
   - Relational & vector database on Neon Serverless Postgres (1 GB storage, 300–500 ms cold start).
   - Frontend on Cloudflare Pages (unlimited bandwidth).
   - LLMs on Groq and Google AI Studio free tiers.
2. **Memory Efficiency:** Peak backend RAM target under 350 MB to prevent OOM kills on Render Free (zero heavy in-memory ML models).
3. **Resilience & State Recovery:** Interrupted workflows persist across container restarts using PostgreSQL checkpoints. At startup `recover_runs()` finishes or fails any run a crash left as `RUNNING`.
4. **Security & Containment:** Never inject credentials or secrets into LLM prompts. Tool arguments (vendor IDs, amounts, FX rates, idempotency keys) are built in code, never taken from the LLM. Every `/api/v1` route requires a staff API key or a short-lived demo session token (`current_user` / `reviewer` dependencies on the routers); approvals additionally check the reviewer's role against the request and refuse self-approval.
5. **Evaluation Target:** ProcureBench-35 benchmark suite (`evals/procurebench/cases.json`) and 2 ablation experiments (`evals/ablations.py`). Results are in the [README](../README.md#test-results-2026-12-17).
