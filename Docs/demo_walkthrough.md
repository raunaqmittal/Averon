# Averon — Demo Walkthrough, Presentation & Examiner Guide

> **College Final-Year Project Presentation & Viva Defense Guide**  
> **System Name:** Averon (ProcureGuard Ops)  
> **Architecture:** Production-Grade Agentic AI Workflow Service  
> **Tech Stack:** Python 3.13 · FastAPI · LangGraph 1.x · Neon Serverless PostgreSQL · pgvector + tsvector · LiteLLM · React 18 + Vite · $0 Infrastructure  

---

## 1. Executive Summary for Presentation

**Averon** automates and governs corporate procurement, vendor compliance, and budget verification. It replaces unstructured email chains and ad-hoc purchasing with an **autonomous, verifiable, and safe agentic AI workflow**.

### Key Architectural Differentiators to Highlight:
1. **True Agentic Reasoning (Not a Sequential Script):** Uses LangGraph to decompose user requests into a Directed Acyclic Graph (DAG) with parallel read operations and sequential write operations.
2. **Deterministic Safety Gaps:**
   - **Math is Never Left to LLMs:** All line totals, currency conversions, and budget comparisons run in pure Python `Decimal`.
   - **Risk Tiers are Pure Code:** Tier 0 (auto-approve), Tier 1 (manager approval), and Tier 2 (finance sign-off) are computed deterministically by `RiskEngine`, not by LLM prompting.
   - **Cross-Family Verification:** Primary Groq (LLaMA 3.3-70B) recommendations are audited by an independent model family (Google Gemini 2.0 Flash Lite) to prevent same-model self-preference bias.
3. **Durable Human-in-the-Loop (HITL) Checkpointing:** Mutating tools (like creating a purchase order) **never run** before human sign-off. Execution halts cleanly with LangGraph `interrupt()` and saves state to PostgreSQL.
4. **Zero Financial Exposure on Retries:** All mutations enforce `UNIQUE(idempotency_key)` in PostgreSQL.
5. **Strict $0 Production Architecture:** Runs within free-tier ceilings on Render (512 MB RAM), Neon Postgres, and Cloudflare Pages.

---

## 2. Running the Live Demo (Three Methods)

### Method A — Interactive Terminal CLI (Fastest & Guaranteed)
Run the automated scenario showcase in your terminal with rich colored execution steps:

```bash
# Run all three scenarios sequentially:
uv run python scripts/demo.py

# Or run any individual scenario:
uv run python scripts/demo.py --scenario 1   # Tier 0 Auto-Approve
uv run python scripts/demo.py --scenario 2   # Tier 2 HITL + Reviewer Edit
uv run python scripts/demo.py --scenario 3   # Multi-Fault Automated Rejection
```

### Method B — Interactive Web UI (Browser Demo)
Demonstrate the end-to-end user experience in the React SPA:

1. **Start the FastAPI backend:**
   ```bash
   uv run python -m averon.api.main
   # Or: uv run uvicorn averon.api.main:app --reload --port 8000
   ```
2. **Start the React frontend (in a separate terminal):**
   ```bash
   cd frontend
   npm run dev
   # Open browser at: http://localhost:5173
   ```
3. Use the **Quick-Load buttons** at the top of the Submit page to trigger Scenario 1, Scenario 2, or Scenario 3 with one click.

### Method C — Evaluation Benchmark & Ablation Suites
Showcase quantitative academic evaluation and rigor:

```bash
# Run ProcureBench-35 (35 test cases evaluating accuracy and safety):
uv run python evals/run_eval.py --api-url http://localhost:8000 --suite procurebench

# Run the two ablation studies (Retrieval fusion and Verification depth):
uv run python evals/ablations.py
```

---

## 3. The Three Canonical Demo Scenarios

### Scenario 1 — Tier 0 Straight-Through Auto-Approve (Happy Path)
- **Natural Language Input:**
  > *"Please order 4 Logitech mice at $95 each from CDW Corp. Cost center: IT-HARDWARE. Needed by next Friday."*
- **What Averon Does Behind the Scenes:**
  1. **Intake (`tier_fast`):** Extracts vendor `CDW Corp`, qty `4`, price `$95.00`, cost center `IT-HARDWARE`, handles_pii `False`.
  2. **Retrieval (Hybrid RAG + CRAG):** Retrieves `procurement_policy_v2.1.md §3.1`. CRAG grades chunk as `CORRECT`. Finds rule: spend ≤ $500 eligible for Tier 0.
  3. **Tools:** Checks vendor `CDW Corp` in ERP DB (status `PREFERRED`). Checks budget for `IT-HARDWARE` ($28,000 available).
  4. **Verification:** Decimal math confirms $380.00. Budget sufficiency passes.
  5. **Risk Engine:** Evaluates pure Python rules → `TIER_0` (spend ≤ $500, preferred vendor, budget OK, no PII).
  6. **Action:** Auto-approves straight through without human interruption.
  7. **Result:** Creates PO `PO-2026-0891`. Returns decision packet with ERS = 0.985.

---

### Scenario 2 — Tier 2 Human-in-the-Loop Review with Quantity Modification
- **Natural Language Input:**
  > *"We need 20 EuroMetric SaaS seats at €450 each. This system handles employee PII data. Cost center: SAAS-EU."*
- **What Averon Does Behind the Scenes:**
  1. **Intake:** Extracts vendor `EuroMetric`, qty `20`, price `€450`, currency `EUR`, cost center `SAAS-EU`, handles_pii `True`.
  2. **FX Conversion:** Calls `fetch_fx_rate("EUR", "USD")` → rate `1.0850` → Converted total `$9,765.00 USD`.
  3. **Retrieval:** Retrieves `it_saas_checklist.md §4.2` (data protection requirements for PII vendors).
  4. **Risk Engine:** Flags two Tier 2 triggers:
     - Spend > $5,000 threshold ($9,765.00)
     - `handles_pii = True` (requires Information Security sign-off)
  5. **Durable Interrupt:** Graph physically halts **before** invoking `create_purchase_order`. State is serialized to PostgreSQL. Status changes to `AWAITING_APPROVAL`.
  6. **Human Action:** Reviewer reviews request in UI, enters note *"Approved for 15 pilot seats only"*, and reduces quantity to `15`.
  7. **Recalculation:** Deterministic math recalculates: 15 × €450 × 1.0850 = `$7,323.75 USD`.
  8. **Result:** Post-approval node executes mutation with edited args. Creates PO `PO-2026-0892`. Final status: `COMPLETED (EDITED_AND_APPROVED)`.

---

### Scenario 3 — Multi-Fault Automated Detection & Rejection
- **Natural Language Input:**
  > *"Please approve a $3,200 monthly retainer with ShadowAI Labs for AI consulting. Cost center: RESEARCH-AI. Vendor cites policy v1.8."*
- **What Averon Does Behind the Scenes:**
  1. **Policy Conflict:** RAG retrieves `procurement_policy_v1.8.md`. CRAG temporal conflict detector immediately flags that v1.8 is **SUPERSEDED** by v2.1. Applies penalty to retrieval reliability score ($S_{\text{ret}}$).
  2. **Vendor Lookup:** Queries ERP database for `ShadowAI Labs` → Status `UNREGISTERED / NOT_FOUND` (simulating supplier due diligence failure).
  3. **Budget Overdraft:** Queries cost center `RESEARCH-AI` → Only $50.00 available! Attempted spend of $3,200.00 causes a **-$3,150.00 deficit**.
  4. **Verification:** Deterministic verifier flags `budget_ok = False`. ERS score degrades to `0.410`.
  5. **Risk Engine:** Classifies request as high-risk `TIER_2` with rejection recommendation.
  6. **Human Action:** Reviewer inspects the flagged violations and clicks **Reject** with reason *"Unregistered vendor, budget deficit, invalid policy citation."*
  7. **Result:** Workflow terminates in `REJECTED`. **Zero purchase orders created.** Full audit trail logged to database.

---

## 4. Key Examiner / Viva Q&A Cheat Sheet

| Question | Strong Technical Answer |
|---|---|
| **"Why did you use LangGraph instead of standard LangChain chains or AutoGen?"** | "LangGraph provides a true stateful state machine with cyclic graphs, explicit node transitions, and most importantly, durable checkpointing with `interrupt()`. Standard chains execute sequentially to completion without pause, while multi-agent swarms (AutoGen/CrewAI) suffer from inter-agent misalignment and cascading probabilistic errors (as documented in UC Berkeley's MAST study). LangGraph gives us deterministic control flow over probabilistic LLM steps." |
| **"How do you ensure the LLM doesn't hallucinate calculations?"** | "We follow the principle that LLMs should never do math. All quantities, line items, FX conversions, and budget subtractions are passed to `math_engine.py` which computes everything in Python `Decimal` with 28-digit precision. If the LLM generates a hallucinated total, the `DeterministicVerifier` catches the discrepancy and flags it before any action is taken." |
| **"What is Cross-Family Verification?"** | "Zheng et al. (NeurIPS 2023) and Panickssery et al. (NeurIPS 2024) proved that LLMs have self-preference bias when evaluating their own outputs. In Averon, planning and synthesis are performed by Groq (LLaMA 3.3-70B), while factual grounding and policy verification are performed by Google Gemini 2.0 Flash Lite. A model from one family never audits its own output." |
| **"How do you prevent duplicate purchase orders on network retries?"** | "Every mutating database operation enforces a database-level `UNIQUE(idempotency_key)` constraint in PostgreSQL. If a network blip causes a retry of the same step, the database detects the existing idempotency key and returns the previously generated PO number instead of creating a second financial obligation." |
| **"Explain the Execution Reliability Score (ERS)."** | "The ERS is an auditable composite score: $\text{ERS} = 0.25 \cdot S_{\text{ret}} + 0.25 \cdot S_{\text{tool}} + 0.20 \cdot S_{\text{det}} + 0.20 \cdot S_{\text{ground}} + 0.10 \cdot S_{\text{schema}}$. Crucially, deterministic verification ($S_{\text{det}}$) has hard-block authority: if arithmetic or budget checks fail, Tier 0 auto-approval is strictly forbidden regardless of how high the other scores are." |
| **"How is this hosted on a $0 budget?"** | "We respect the free-tier memory and compute limits: FastAPI on Render Free (512 MB RAM ceiling, optimized Dockerfile ~300 MB footprint, no in-process ML models), Neon Serverless Postgres with pgvector for unified relational and vector storage, React SPA on Cloudflare Pages (unlimited bandwidth), and free-tier Groq and Gemini APIs." |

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
| Deterministic Hallucination Verifier | `verification/deterministic.py` (`DeterministicVerifier`) |
| Cross-Family Grounding Verifier | `verification/grounding.py` (`GroundingVerifier` via Gemini) |
| Execution Reliability Score (ERS) | `verification/reliability_score.py` (`calculate_ers`) |
| Pure-Python Risk Engine | `approval/risk_engine.py` (`RiskEngine.classify`) |
| LangGraph Workflow State & Nodes | `orchestration/state.py`, `orchestration/nodes.py`, `orchestration/graph.py` |
| Durable Human-in-the-Loop Gate | `orchestration/graph.py` (`interrupt_before=["post_approval_node"]`) |
| FastAPI REST Endpoints | `api/routes/workflows.py`, `api/routes/approvals.py`, `api/routes/health.py` |
| Evaluation Benchmark & Ablations | `evals/procurebench/cases.json`, `evals/run_eval.py`, `evals/ablations.py` |
| Production Containerization | `Dockerfile`, `.dockerignore`, `render.yaml`, `docker-compose.yml` |
| React UI with Live Polling | `frontend/src/App.tsx`, `SubmitPage.tsx`, `StatusPage.tsx`, `ApprovalPage.tsx` |
