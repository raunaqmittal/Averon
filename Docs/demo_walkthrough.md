# Averon — Demo Walkthrough and Viva Guide

How to present Averon, what each example shows, and answers to likely questions.

---

## 1. The project in one minute

Averon checks purchase requests. An employee writes what they want to buy. An AI agent extracts the details, finds the company policy that applies, checks the supplier and budget, and explains its findings. Python rules then decide who must approve. Small safe purchases are approved automatically. Everything else waits for a person.

**The main idea: AI reads and explains, code decides, and people approve.**

---

## 2. Before you present

- Open [averon-7vl.pages.dev](https://averon-7vl.pages.dev) about five minutes early. The free server sleeps after 15 minutes without use and needs time to wake up.
- Keep the AI allowance free. The live demo allows about 25 purchases a day, shared by all visitors.
- No key is needed. Each session lasts 60 minutes and allows five requests and two quantity changes.
- Every session has its own budgets, so earlier demos cannot use up the money.
- Have the offline backup ready (section 4).

---

## 3. Live demo

The site opens with five short welcome screens: what Averon is, what makes it different, and the limits of free hosting. Press **Next** to reach the request editor. A refresh does not show them again. The same information is on the **About** page, which opens from the menu or the Averon logo.

Results come from real models and live exchange rates, so wording and converted amounts vary slightly.

### Example 1 — Design team monitors (manager approval)

*"Buy 3 monitors at $400 each from Dell Technologies for the design team. Cost center MARKETING."*

1. Press **Run purchase checks** and point out the live steps.
2. The total is $1,200, which is over $500, so a manager must decide. No order exists yet.
3. Open the evidence panel: checks, verified claims, policy sources and timeline. To prove a source is real, open **Policies → Procurement Policy v2.1 → View document** and show the same rule.
4. Choose **Review as Manager**. The same request stays open.
5. Change the quantity to 2. The server shows the new total, $800.
6. Approve. The checks run again and one $800 order is created.

**It shows:** a pause before spending, an edit that is re-checked, and evidence the reviewer can inspect.

### Example 2 — Wireless mice (automatic approval)

*"Order 4 wireless mice at $95 each from CDW Corp. Cost center IT-HARDWARE."*

The total is $380, the supplier is preferred and the budget is sufficient. If every check passes, the order is created without a person.

If it goes to a manager instead, open Verification. It usually means the second AI did not confirm a claim. That is the safe behaviour, and worth pointing out.

### Example 3 — Analytics licenses (finance approval)

*"Buy 20 analytics licenses from EuroMetric at €450 per seat. The software handles employee data. Cost center SAAS-EU."*

- €9,000 is converted to US dollars at the live rate.
- Finance must approve, for three reasons: the total is over $5,000, it handles personal data, and it is a foreign-currency purchase over $2,000.
- As Finance, change 20 seats to 15. The recorded exchange rate is used again, so the amounts can be compared.

### Example 4 — AI advisory retainer (reject)

*"Buy one advisory retainer at $3,200 from ShadowAI Labs. Cost center RESEARCH-AI."*

- The supplier is not registered, and the cost center has only $50 left.
- The request goes to Finance with both reasons shown. Reject it with a reason. No order is created.
- Approving would not help: no order can be created for an unregistered supplier.

**Optional:** add "as allowed by policy v1.8" to a request. Averon reports a policy conflict, because v1.8 has been replaced by v2.1.

---

## 4. Offline backup

```bash
uv run python scripts/demo.py               # three scenarios
uv run python scripts/demo.py --scenario 1  # one scenario
```

This prints a **scripted simulation** for use when there is no internet. Its scores and order numbers are fixed text, not measurements. Say so if you show it.

---

## 5. Results you can quote

| Measurement | Result | What it means |
|---|---|---|
| Benchmark, real models, full run | 31 of 35 | Full system with real AI (2026-12-17) |
| Benchmark, real models, after fixes | 33 of 35 | 8 cases rerun the same day, the other 27 results kept |
| Orders wrongly created or withheld | 0 of 35 | Before and after the fixes |
| Benchmark, offline | 33 of 35 | AI answers are scripted, so it tests the code only |
| Claims confirmed by the second AI | 119 of 128 | Most of the other 9 look correct on reading, so the checker is strict |
| Automated tests | 511 backend, 31 frontend, 32 browser | AI services are faked |

**Verification ablation (offline).** Three faults were planted in real workflows:

| Verification used | Faults approved automatically |
|---|---|
| None | 3 of 3 |
| Math checks only | 1 of 3 |
| Math checks and claim checks | 0 of 3 |

**Be open about these:**

- The 31 of 35 run led to several fixes. The two cases they targeted now pass, but 33 of 35 is not independent proof, because the same cases guided the fixes.
- One policy document contained the expected answer for the mice example during the full run. It was removed, and that case still passed when it was rerun.
- No benchmark case contains a false claim, so it does not measure how often the second AI catches one.

---

## 6. Likely questions

**Why is this an agent and not a fixed script?**
The model reads free text, plans which tools to run and in what order, and writes the explanation. Code checks the plan against an allowed list of tools. If the plan is invalid or incomplete, a default plan is used.

**Why LangGraph?**
It can pause a workflow, save its state in PostgreSQL and continue later, even after a restart. Human approval needs exactly that.

**How do you stop the AI from getting numbers wrong?**
It never calculates. Python `Decimal` computes the total, a separate check computes it again, and a mismatch blocks the order.

**Who decides the risk tier?**
Plain Python rules in `risk_engine.py`, based on the procurement policy and database records. The AI has no say.

**Why use a second AI model?**
Models tend to favour their own output. Groq `gpt-oss` models write the explanation, and Google Gemini checks every claim against the tool results and policy text. If Gemini is unavailable or rejects a claim, automatic approval is blocked.

**What is retrieval here, and what is CRAG?**
Policy documents are split into sections. A search combines meaning (`pgvector`) and keywords (PostgreSQL full-text search), and merges both rankings. CRAG is the next step: a model grades each section, and only relevant ones count as evidence.

**What is the Execution Reliability Score?**
A weighted score of how well the run itself went:

`ERS = 0.25 retrieval + 0.25 tools + 0.20 math checks + 0.20 confirmed claims + 0.10 complete details`

It is not the probability that the decision is right. A correct rejection can score high.

**How do you prevent duplicate orders?**
Each workflow has one order key, and the database accepts each key once. A repeated call returns the existing order.

**What if two people approve at the same time, or the budget runs out?**
The decision is made under a database row lock, so only one counts. The order and the budget reservation are saved in one transaction, so a budget cannot be overspent.

**What about prompt injection?**
A guard model screens every request first, and only a clean result allows automatic approval. Even if text misleads the model, it cannot set amounts, supplier IDs or the risk tier.

**One visitor plays requester and manager. Isn't that self-approval?**
It is a demo convenience. Each role is a separate account on the server, and an account can never approve its own request.

**What would you improve next?**
Enforce price caps per hardware category, release budget when an order is cancelled, and add benchmark cases with false claims.

**How does it run for free?**
Render, Neon and Cloudflare Pages host it on free plans, with free AI allowances from Groq and Google. The trade-offs are slow first loads and a daily limit.

---

## 7. Where each requirement is implemented

Paths are inside `src/averon/` unless they start with another folder.

| Requirement | File |
|---|---|
| Understand the request | `planner/extractor.py` |
| Multi-step planning | `planner/dag_planner.py` |
| Agent workflow | `orchestration/graph.py`, `nodes.py`, `runner.py` |
| Policy search and grading | `retrieval/store.py`, `retrieval/crag.py` |
| Tools and their arguments | `tools/registry.py`, `tools/erp_db.py`, `tools/fx_api.py` |
| Calculations | `tools/math_engine.py` |
| Human approval | `approval/approval_service.py`, `api/routes/approvals.py` |
| Risk rules | `approval/risk_engine.py` |
| Hallucination checks | `verification/deterministic.py`, `verification/grounding.py` |
| Reliability score | `verification/reliability_score.py` |
| Failure handling | `llm/gateway.py` (retries, fallback), `orchestration/runner.py` (restart recovery) |
| Sign-in and roles | `api/middleware.py`, `db/users.py` |
| Private demo sessions | `api/routes/demo.py`, `db/demo.py` |
| Audit trail | `db/audit.py`, `db/workflow_store.py` |
| Evaluation | `evals/run_eval.py`, `evals/ablations.py` |
| Deployment | `Dockerfile`, `render.yaml`, `frontend/wrangler.toml` |
| Web app | `frontend/src/` |
