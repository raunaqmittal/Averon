# Averon — Demo Walkthrough, Presentation & Examiner Guide

> **College Final-Year Project Presentation & Viva Defense Guide**  
> **System Name:** Averon (ProcureGuard Ops)  
> **Architecture:** Agentic AI Workflow Service  
> **Tech Stack:** Python 3.13 · FastAPI · LangGraph 1.x · Neon Serverless PostgreSQL · pgvector + tsvector · LiteLLM · React 18 + Vite · $0 Infrastructure  

---

## 1. Executive Summary for Presentation

**Averon** automates and governs corporate procurement, vendor compliance, and budget verification. It replaces unstructured email chains and ad-hoc purchasing with an **autonomous, verifiable, and safe agentic AI workflow**.

### Key Architectural Differentiators to Highlight:
1. **True Agentic Reasoning (Not a Sequential Script):** Uses LangGraph to decompose user requests into a Directed Acyclic Graph (DAG) with parallel read operations and sequential write operations.
2. **Deterministic Safety Gates:**
   - **Math is Never Left to LLMs:** All line totals, currency conversions, and budget comparisons run in pure Python `Decimal` (`math_engine.py`, `deterministic.py`).
   - **Risk Tiers are Pure Code:** Tier 0 (auto-approve), Tier 1 (manager approval), and Tier 2 (finance sign-off) are computed deterministically by `RiskEngine`, not by LLM prompting.
   - **Cross-Family Verification:** Primary Groq (`LLaMA 3.3-70B`) recommendations are audited by an independent model family (`Google Gemini 2.0 Flash Lite`) to prevent same-model self-preference bias.
3. **Durable Human-in-the-Loop (HITL) Checkpointing:** Mutating tools (`create_purchase_order`) **never run** before human sign-off. Tier 1/2 execution halts in `approval_gate_node` via LangGraph's dynamic `interrupt()` and state is serialized to PostgreSQL; a restart does not lose a paused workflow.
4. **Zero Financial Exposure on Retries:** The PO insert, the budget reservation and the audit rows commit in one transaction with `UNIQUE(idempotency_key)`; concurrent approvals cannot create two POs or overspend a budget.
5. **Strict $0 Production Architecture:** Runs within free-tier ceilings on Render (512 MB RAM), Neon Postgres, and Cloudflare Pages.

---

## 2. Running the Demo (Three Methods)

> **Status Note (2026-12-14):** Method A offline simulation works immediately today. Methods B & C (live API workflows and `evals/` runners) require fixing the runtime call-signature mismatches in `planner/` (`extractor.py`, `dag_planner.py`), `orchestration/nodes.py`, and `evals/` before executing against live LLMs/DB.

### Method A — Interactive Terminal CLI (Works Offline Today)
Run the automated scenario showcase in your terminal with colored step-by-step execution traces:

```bash
# Run all three scenarios sequentially (offline simulation):
uv run python scripts/demo.py

# Or run any individual scenario:
uv run python scripts/demo.py --scenario 1   # Tier 0 Auto-Approve
uv run python scripts/demo.py --scenario 2   # Tier 2 HITL + Reviewer Edit
uv run python scripts/demo.py --scenario 3   # Multi-Fault Automated Rejection
```

### Method B — Interactive Web UI (Browser Demo)
Demonstrate the React SPA interface. The backend workflow now runs end to end, but note the current limits: every business route requires an API key and the UI does not send one yet, so it gets 401 on every call; it also does not handle the `AWAITING_CLARIFICATION` status (frontend rebuild is roadmap Step 14). A local run also needs valid Groq/Gemini keys, seeded demo users and ingested policies:

1. **Start the FastAPI backend:**
   ```bash
   uv run python -m averon.api.main
   # Or on Linux/Mac: uv run uvicorn averon.api.main:app --reload --port 8000
   ```
2. **Start the React frontend (in a separate terminal):**
   ```bash
   cd frontend
   npm run dev
   # Open browser at: http://localhost:5173
   ```
3. Use the **Quick-Load buttons** at the top of the Submit page to populate Scenario 1, Scenario 2, or Scenario 3.

### Method C — Evaluation Benchmark & Ablation Suites
Located in `evals/`:

```bash
# Benchmark dataset: evals/procurebench/cases.json (35 curated cases, PB-01..PB-35)
# Note: run_eval.py & ablations.py are NOT runnable yet (hardening roadmap Step 11):
uv run python evals/run_eval.py --api-url http://localhost:8000 --suite procurebench
uv run python evals/ablations.py
```

---

## 3. The Three Canonical Demo Scenarios

### Scenario 1 — Tier 0 Straight-Through Auto-Approve (Happy Path)
- **Natural Language Input:**
  > *"Please order 4 Logitech mice at $95 each from CDW Corp. Cost center: IT-HARDWARE. Needed by next Friday."*
- **Expected Workflow Behavior:**
  1. **Intake (`tier_fast`):** Extracts vendor `CDW Corp`, qty `4`, price `$95.00`, cost center `IT-HARDWARE`, `handles_pii=False`.
  2. **Retrieval (Hybrid RAG + CRAG):** Retrieves `procurement_policy_v2.1.md`. CRAG grades chunk as `CORRECT`. Finds rule: spend ≤ $500 eligible for Tier 0.
  3. **Tools:** Checks vendor `CDW Corp` in ERP DB (status `PREFERRED`). Checks budget for `IT-HARDWARE` ($28,000 available).
  4. **Verification:** `Decimal` math confirms $380.00. Budget sufficiency passes.
  5. **Risk Engine:** Evaluates pure Python rules → `TIER_0` (spend ≤ $500, preferred vendor, budget OK, no PII).
  6. **Action:** Auto-approves straight through without human interruption (`PO-2026-0891`, ERS ≥ 0.90).

---

### Scenario 2 — Tier 2 Human-in-the-Loop Review with Quantity Modification
- **Natural Language Input:**
  > *"We need 20 EuroMetric SaaS seats at €450 each. This system handles employee PII data. Cost center: SAAS-EU."*
- **Expected Workflow Behavior:**
  1. **Intake:** Extracts vendor `EuroMetric`, qty `20`, price `€450`, currency `EUR`, cost center `SAAS-EU`, `handles_pii=True`.
  2. **FX Conversion:** Calls `get_fx_rate("EUR", "USD")` → rate `1.085` (or live rate) → Converted total `$9,765.00 USD`.
  3. **Retrieval:** Retrieves `it_saas_checklist.md` (data protection requirements for PII vendors).
  4. **Risk Engine:** Flags Tier 2 triggers (Spend > $5,000 AND `handles_pii=True`).
  5. **Durable Interrupt:** Graph pauses before `post_approval_node`. Status changes to `AWAITING_APPROVAL`.
  6. **Human Action:** Reviewer inspects request in `ApprovalPage.tsx`, reduces quantity to `15`, and enters note *"Approved for 15 pilot seats only"*.
  7. **Recalculation & Mutation:** `15 × €450 × 1.085 = $7,323.75 USD`. `post_approval_node` executes `create_purchase_order` with edited quantity (`PO-2026-0892`).

---

### Scenario 3 — Multi-Fault Automated Detection & Rejection
- **Natural Language Input:**
  > *"Please approve a $3,200 monthly retainer with ShadowAI Labs for AI consulting. Cost center: RESEARCH-AI."*
- **Expected Workflow Behavior:**
  1. **Vendor Lookup:** Queries ERP database for `ShadowAI Labs` → `None` (`NOT_FOUND` / unregistered vendor).
  2. **Budget Overdraft:** Queries cost center `RESEARCH-AI` → Only `$50.00` available vs `$3,200.00` requested!
  3. **Policy & Verification:** Superseded policy `procurement_policy_v1.8.md` conflicts with active v2.1; `DeterministicVerifier` flags `budget_ok = False` and hard-blocks Tier 0.
  4. **Risk Engine:** Classifies request as `TIER_2` with multiple risk reasons.
  5. **Human Action:** Reviewer inspects the flagged violations and clicks **Reject**.
  6. **Result:** Workflow terminates in `REJECTED`. **Zero purchase orders created.**

---

## 4. Key Examiner / Viva Q&A Cheat Sheet

| Question | Strong Technical Answer |
|---|---|
| **"Why did you use LangGraph instead of standard LangChain chains or AutoGen?"** | "LangGraph provides a stateful graph state machine with conditional routing and durable `interrupt()` pauses before mutating steps. Standard chains cannot pause cleanly for asynchronous HITL review, while multi-agent swarms suffer from inter-agent misalignment (documented in UC Berkeley's MAST study)." |
| **"How do you ensure the LLM doesn't hallucinate calculations?"** | "LLMs never perform authoritative math. Quantities, unit prices, FX rates, and budget checks run through `math_engine.py` and `DeterministicVerifier` using Python `Decimal`." |
| **"What is Cross-Family Verification?"** | "Research (NeurIPS 2023/2024) shows LLMs exhibit self-preference bias when evaluating their own generations. In Averon, Groq LLaMA handles planning/synthesis while Google Gemini 2.0 Flash Lite verifies policy claims in `GroundingVerifier`." |
| **"How do you prevent duplicate purchase orders on network retries?"** | "`create_purchase_order` enforces a `UNIQUE(idempotency_key)` database constraint in PostgreSQL and checks for an existing key before inserting, returning the existing PO number on duplicate calls." |
| **"Explain the Execution Reliability Score (ERS)."** | "ERS is a 5-component weighted score: $\text{ERS} = 0.25 \cdot S_{\text{ret}} + 0.25 \cdot S_{\text{tool}} + 0.20 \cdot S_{\text{det}} + 0.20 \cdot S_{\text{ground}} + 0.10 \cdot S_{\text{schema}}$. A deterministic failure ($S_{\text{det}} = 0$) hard-blocks Tier 0 auto-approval." |
| **"How is this hosted on a $0 budget?"** | "FastAPI on Render Free (512 MB RAM ceiling, multi-stage slim Dockerfile without heavy local ML weights), Neon Serverless Postgres with `pgvector`, React SPA on Cloudflare Pages, and free-tier Groq/Gemini APIs." |

---

## 5. Requirement-to-Code Mapping

| Project Requirement | Implementation File in `src/averon/` |
|---|---|
| Request Entity Extraction | `planner/extractor.py` (`IntentExtractor`) |
| Dynamic Multi-Step Planning | `planner/dag_planner.py` (`DAGPlanner`) |
| Hybrid Semantic + Lexical Retrieval | `retrieval/store.py` (`HybridSearchStore` with SQL RRF) |
| Corrective RAG (CRAG) Relevance | `retrieval/crag.py` (`CRAGGrader`) |
| Deterministic Math Engine | `tools/math_engine.py` (Python `Decimal` arithmetic) |
| Enterprise Database Tools | `tools/erp_db.py` (`lookup_vendor`, `check_budget`, `create_purchase_order`) |
| FX Currency Conversion | `tools/fx_api.py` (`FXAPIClient` with fallback) |
| Tool Catalog & Dispatch | `tools/registry.py` (`ToolRegistry`, `get_fx_rate`) |
| Deterministic Hallucination Verifier | `verification/deterministic.py` (`DeterministicVerifier`) |
| Cross-Family Grounding Verifier | `verification/grounding.py` (`GroundingVerifier` via Gemini) |
| Execution Reliability Score (ERS) | `verification/reliability_score.py` (`calculate_ers`) |
| Pure-Python Risk Engine | `approval/risk_engine.py` (`RiskEngine.classify`) |
| LangGraph Workflow State & Nodes | `orchestration/state.py`, `orchestration/nodes.py`, `orchestration/graph.py` |
| Durable Human-in-the-Loop Gate | `orchestration/nodes.py` (`approval_gate_node`, `apply_edit_node`), `orchestration/graph.py` (`resume_with_decision`), `approval/approval_service.py` |
| Durable Records & Audit Trail | `db/workflow_store.py`, `db/audit.py`, `orchestration/runner.py`, `db/migrations/002_persistence.sql` |
| Code-Bound Tool Arguments | `tools/registry.py` (`bind_args`, `is_mutating`) |
| FastAPI REST Endpoints | `api/routes/workflows.py`, `api/routes/approvals.py`, `api/routes/health.py` |
| Evaluation Benchmark & Ablations | `evals/procurebench/cases.json`, `evals/run_eval.py`, `evals/ablations.py` |
| Production Containerization | `Dockerfile`, `.dockerignore`, `render.yaml`, `docker-compose.yml` |
| React UI with Live Polling | `frontend/src/App.tsx`, `SubmitPage.tsx`, `StatusPage.tsx`, `ApprovalPage.tsx`, `DecisionPacket.tsx` |
