# Averon — Project Requirements Specification

## 1. Executive Mandate

> "Build an agentic AI workflow that interprets a business request, reasons across multiple steps, retrieves enterprise knowledge, invokes external tools/APIs, and generates a structured response — with human-in-the-loop approval, hallucination checks, evaluation metrics, failure handling, and deployment as a production-ready service."

**Product Application:** **ProcureGuard Ops** — a production-grade agentic workflow service for enterprise Procurement, Vendor Approval, and Budget Verification.

---

## 2. Locked Technology Stack & Architectural Roles

| Subsystem | Technology | Architectural Role & Scope |
|---|---|---|
| **Runtime & Language** | Python 3.13.6 · uv | Core application runtime using src layout (`src/averon/`). |
| **API Backend** | FastAPI + Uvicorn | Single asynchronous worker on Render Free. Asynchronous workflow submission (`HTTP 202 Accepted`) and RFC 7807 error handling. |
| **Agent Orchestration** | **LangGraph 1.x** | **In-process stateful agent execution.** Orchestrates the Directed Acyclic Graph (DAG), manages state transitions across nodes, executes conditional routing, enforces recursion limits, and drives durable Human-in-the-Loop pauses via `interrupt()` and PostgreSQL checkpointing. |
| **Observability & Evaluation** | **LangSmith** *(PLANNED)* | **External tracing, observability, and evaluation (Scheduled for Phase 8; replaces Langfuse).** Captures nested execution spans (planning, retrieval, tool calls, verification), token accounting, latency, and executes offline benchmark evaluation datasets (ProcureBench-35) with consistency scoring (pass^k). |
| **LLM Gateway** | **LiteLLM SDK** | **Unified provider-agnostic routing gateway.** Handles model aliases (`settings.llm_tier_*`), retry/exponential backoff on rate limits (429/503), provider failover (Groq → Gemini → OpenRouter), and structured JSON outputs. |
| **Database & Vector Search** | **Neon Serverless Postgres** | **Unified operational and retrieval persistence.** Stores relational application state, LangGraph `AsyncPostgresSaver` checkpoints, enterprise mock ERP data, and pgvector embeddings (`halfvec(768)`) paired with `tsvector` full-text search. |
| **Document Retrieval (RAG)** | Hybrid pgvector + tsvector | Reciprocal Rank Fusion (SQL RRF) combining cosine vector distance and BM25 full-text rank, gated by Corrective RAG (CRAG) grading. |
| **Frontend** | React + Vite | Single-page application hosted on Cloudflare Pages ($0), polling FastAPI endpoints. |

---

## 3. Strict Separation of Concerns: LangGraph vs. LangSmith

To maintain clean modular boundaries:
- **LangGraph is execution only:** LangGraph builds and executes the state graph (`StateGraph`), holds the active `WorkflowState`, coordinates tool invocations, and pauses execution at HITL approval gates. It does **not** handle dashboard metrics, evaluation scoring, or telemetry collection.
- **LangSmith is observability and evaluation only:** LangSmith captures background telemetry spans, provides execution trace visibility for debugging, and powers the offline test harness (ProcureBench-35). LangSmith integration is strictly **planned** for Phase 8 and does not affect the core agent control flow.

---

## 4. Google GenAI SDK Architectural Requirement

- **Modern Recommended SDK:** **`google-genai`** (the official Google Gen AI SDK, using `from google import genai`), providing native support for Gemini 2.0+, embeddings (`text-embedding-004`), and unified client access.
- **Deprecated Legacy SDK:** `google-generativeai` has been officially deprecated by Google and should not be used in production code.
- *Implementation Directive:* Existing prototype retrieval modules that reference `google.generativeai` are designated for modernization to `google-genai` when dependencies are updated.

---

## 5. Functional Requirements

### 5.1 Business Request Intake & Extraction
- Ingest natural-language purchase requests (with optional PDF, CSV, or Markdown attachments).
- Extract structured entities using `llm_tier_fast`: vendor name, line-item description, quantity, unit price, currency (ISO 4217), cost center, and PII flag.
- Enforce clarification as a first-class action: if mandatory parameters are missing, halt with `AWAITING_CLARIFICATION` rather than hallucinating defaults.

### 5.2 Dynamic Planning (DAG Reasoning)
- Decompose complex requests into a Directed Acyclic Graph (DAG) of subtasks using `llm_tier_reasoning` (Plan-and-Solve / LLMCompiler pattern).
- Enforce hard safety bounds: maximum 8 execution steps, cycle detection, and a limit of 2 replanning iterations.
- Segregate read-only steps (eligible for concurrent dispatch via `asyncio.gather`) from mutating steps (strictly serialized).

### 5.3 Enterprise Policy Retrieval (Hybrid RAG & CRAG)
- Ingest and index versioned enterprise policies (e.g., active Procurement Policy v2.1 vs. superseded v1.8, IT SaaS Security Checklist, Hardware Cap Schedule).
- Hybrid search fusing pgvector `halfvec(768)` cosine distance and PostgreSQL `tsvector` BM25 ranking via SQL Reciprocal Rank Fusion (RRF).
- Corrective RAG (CRAG) relevance grading: classify retrieved passages as `CORRECT`, `AMBIGUOUS`, or `INCORRECT`.
- Deterministic temporal conflict detection: flag discrepancies between active and superseded policy thresholds.

### 5.4 External Tool Integrations (Mock Enterprise ERP)
- **Vendor Registry Tool:** Verify vendor status (`PREFERRED`, `APPROVED`, `UNAPPROVED`, `BLACKLISTED`) and security certifications (SOC 2, DPA).
- **Budget Verification Tool:** Query department cost centers in live SQL tables to verify remaining allocated funds.
- **FX Rate Client:** Fetch live foreign exchange rates with graceful fallback to seeded static rates.
- **Deterministic Math Engine:** Perform all arithmetic (quantities, FX conversion, taxes, budget subtraction) using Python `Decimal` (28-digit precision). LLMs are strictly prohibited from performing arithmetic calculations.
- **Purchase Order Creation Tool:** Mutating database operation strictly enforced with `UNIQUE(idempotency_key)` to guarantee idempotency across retries and resumes.

### 5.5 Human-in-the-Loop (HITL) Governance & Security
- **Risk Tier Classification:** Pure Python deterministic risk engine (LLM never determines risk tier):
  - **Tier 0 (Auto-Approve):** Spend ≤ $500 USD, preferred vendor, no PII, within budget.
  - **Tier 1 (Manager Approval):** Spend > $500 and ≤ $5,000 USD, approved vendor, no PII.
  - **Tier 2 (Finance Sign-Off):** Spend > $5,000 USD, unapproved vendor, PII/data processing flag, or policy contradictions.
- **Durable Checkpointing:** For Tier 1 and Tier 2, physically halt execution *prior* to invoking any mutating tool using LangGraph `interrupt()`. Save state to Neon PostgreSQL via `AsyncPostgresSaver`.
- **Reviewer Actions:** Support human approve, reject, or edit. On edit (e.g., modified quantities), trigger deterministic recalculation, re-verification, and risk reassessment before PO generation.

### 5.6 Two-Layer Hallucination Verification
- **Layer 1 — Deterministic Verification:** Pure Python symbolic checks verifying math totals, budget sufficiency, Pydantic schema conformance, and existence of cited policy chunk IDs.
- **Layer 2 — Cross-Family Grounding Judge:** Use an independent model family (`llm_tier_verifier`, Gemini) to audit factual policy claims generated by the primary model (`llm_tier_reasoning`, Groq), eliminating same-model self-preference bias.
- **Execution Reliability Score (ERS):** Calculate an auditable composite metric:
  $$\text{ERS} = 0.25 \cdot S_{\text{ret}} + 0.25 \cdot S_{\text{tool}} + 0.20 \cdot S_{\text{det}} + 0.20 \cdot S_{\text{ground}} + 0.10 \cdot S_{\text{schema}}$$
  All sub-scores must be exposed alongside the composite. A failure in $S_{\text{det}}$ must hard-block approval.

### 5.7 Structured Output Decision Packet
- Every workflow run must terminate by returning a strictly validated `ProcurementDecisionPacket` JSON envelope containing status, extracted details, risk classification, policy citations with page/section anchors, verification reports, ERS breakdown, and issued PO numbers (or rejection rationale).

---

## 6. Non-Functional & Production Constraints

1. **Strict $0 Infrastructure Budget:**
   - FastAPI backend on Render Free (512 MB RAM ceiling, 15-minute sleep cycle).
   - Relational & vector database on Neon Serverless Postgres (1 GB storage, 300–500 ms cold start).
   - Frontend on Cloudflare Pages (unlimited bandwidth).
   - LLMs on Groq and Google AI Studio free tiers.
2. **Memory Efficiency:** Peak backend RAM footprint must remain under 350 MB to prevent OOM kills on Render Free (zero heavy in-memory ML models).
3. **Resilience & State Recovery:** Interrupted or suspended workflows must persist reliably across Render container restarts using external PostgreSQL checkpoints.
4. **Security & Containment:** Never inject credentials or secrets into LLM prompts. Enforce server-side Bearer authentication and role-based permissions (`REQUESTER`, `MANAGER`, `FINANCE`, `ADMIN`).
5. **Evaluation Target:** ProcureBench-35 benchmark suite achieving pass^3 consistency across key procurement scenarios.
