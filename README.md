# Averon

> **Production-Ready Agentic AI Procurement, Vendor Approval & Budget Verification Service**

Averon is a stateful agentic AI workflow service engineered to automate enterprise procurement intake, vendor compliance, and budget verification with multi-step reasoning, deterministic arithmetic verification, hybrid enterprise retrieval, and durable human-in-the-loop (HITL) approval gates.

---

## Architecture & Technology Stack

| Component | Technology | Responsibility |
|---|---|---|
| **Language & Environment** | Python 3.13.6 · uv | Modern Python runtime with strict typing and src layout (`src/averon/`). |
| **Backend API** | FastAPI + Uvicorn | Async REST API running on Render Free (512 MB RAM ceiling), supporting async job submission and RFC 7807 error envelopes. |
| **Agent Orchestration** | **LangGraph 1.x** | **In-process stateful agent execution.** Orchestrates the DAG workflow graph, conditional routing, recursion limits, and durable HITL pause/resume via `interrupt()`. |
| **LLM Gateway** | **LiteLLM SDK** | **Unified provider routing.** Routes model calls across Groq (primary reasoning), Gemini (cross-family verification), and OpenRouter (fallback) with exponential backoff retries. |
| **Database & Vector Search** | **Neon Serverless Postgres** | **Unified operational & retrieval persistence.** Stores application state, LangGraph `AsyncPostgresSaver` checkpoints, mock ERP tables, and pgvector embeddings (`halfvec(768)`) with `tsvector` full-text search. |
| **Retrieval Engine (RAG)** | Hybrid pgvector + tsvector | Reciprocal Rank Fusion (SQL RRF) combining semantic vector similarity and BM25 lexical rank, validated by Corrective RAG (CRAG) grading. |
| **Tracing & Evaluation** | **LangSmith** *(Planned)* | **External observability and evaluation (Scheduled for Phase 8; replaces Langfuse).** End-to-end execution span tracing, latency/token tracking, and benchmark evaluation (ProcureBench-35). |
| **Frontend UI** | React + Vite | Single-page application hosted on Cloudflare Pages ($0). |

---

## Core Invariants & Safety Rules

1. **Strict LangGraph vs. LangSmith separation:** LangGraph is the active in-process agent execution framework; LangSmith is the planned external telemetry and evaluation harness.
2. **Deterministic arithmetic:** All financial calculations, currency conversions, and budget verifications are executed in Python `Decimal`. LLMs are never trusted for mathematical calculation.
3. **Deterministic risk classification:** Risk tiers (Tier 0: Auto-approve ≤ $500; Tier 1: Manager approval ≤ $5,000; Tier 2: Finance sign-off) are computed in pure Python rules over verified database records—never by an LLM.
4. **Cross-family verification:** Primary planning and recommendations (Groq LLaMA models) are verified by an independent model family (Gemini) to eliminate same-model self-preference bias.
5. **Durable HITL governance:** Mutating tools (e.g., purchase order creation) are strictly invoked *after* durable human approval and are protected by `UNIQUE(idempotency_key)` constraints.
6. **Modern Google SDK:** Google officially deprecated `google-generativeai` in favor of the unified `google-genai` SDK (`from google import genai`).

---

## Quickstart

```bash
# 1. Install dependencies
uv sync

# 2. Run unit tests
uv run pytest tests/unit/ -v -m unit

# 3. Check linting and formatting
uv run ruff check src/ tests/

# 4. Start local development server
uv run uvicorn averon.api.main:app --reload --port 8000
```

---

## Documentation

Detailed architectural specifications and development progress are maintained in:
- [`Docs/Project_Requirements.md`](Docs/Project_Requirements.md) — Comprehensive functional and operational requirements specification.
- [`Docs/context.md`](Docs/context.md) — Single source of truth for architectural context, configuration, and design rules.
- [`Docs/progress.md`](Docs/progress.md) — Phase-by-phase implementation progress and milestones.
- [`CLAUDE.md`](CLAUDE.md) — Developer context and critical design rules.
