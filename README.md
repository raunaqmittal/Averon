# Averon

**An AI agent that checks purchase requests, and asks a person before it spends money.**

Write a purchase in plain English. Averon extracts the details, finds the policy rules that apply, checks the supplier and the budget, verifies its own reasoning, and either approves a small safe purchase or pauses for a manager or finance reviewer.

**Try it:** [averon-7vl.pages.dev](https://averon-7vl.pages.dev) (no account or key needed)

- Use made-up data only. Nothing is really bought.
- The first visit can take a minute or two, because the free server sleeps when idle.
- Each visitor gets a private workspace with its own budgets: 60 minutes, five requests.
- The policies the AI follows can be read in full on the **Policies** page.

---

## How it works

```
request → extract → plan → find policy → run tools → verify → risk tier
                                                                  │
               small and safe (Tier 0) ───────────────────────────┤
                                                                  ▼
               Tier 1 / Tier 2 → a person decides ──────→ purchase order
```

| Tier | When | Who decides |
|---|---|---|
| 0 | Up to $500, preferred supplier, all checks pass | Automatic |
| 1 | Up to $5,000, or an approved (not preferred) supplier | Manager |
| 2 | Over $5,000, personal data, unknown supplier, not enough budget, a policy conflict, or foreign currency over $2,000 | Finance |

A request with missing details is sent back with questions. A blacklisted supplier is always refused.

## What keeps it safe

- **AI never does the math or picks the tier.** Totals use Python `Decimal`, and the tier comes from plain Python rules.
- **AI never fills in tool arguments.** Supplier IDs, amounts, exchange rates and order keys are set in code.
- **No order before approval.** The workflow pauses, saves its state in PostgreSQL and survives a restart.
- **A second AI checks the first.** Gemini checks the claims written by the Groq models. If that check fails or is unavailable, nothing is approved automatically.
- **One request, one order.** The order, the budget reservation and the audit entry are saved together or not at all.
- **Every business route needs a credential**, and nobody can approve their own request.

## Test results (2026-12-17)

| Check | Result |
|---|---|
| Backend tests | 511 pass, against a real PostgreSQL with the AI services faked |
| Frontend tests | 31 unit and 32 browser tests pass |
| ProcureBench-35, real models, full run | **31 of 35** |
| ProcureBench-35, real models, after fixes | **33 of 35** (8 cases rerun, 27 results kept) |
| ProcureBench-35, offline (scripted AI) | 33 of 35 |

How to read the benchmark:

- No order was wrongly created or wrongly withheld in any of the 35 cases.
- Two misses remain. In PB-29 the app follows the policy rather than the expected answer, and PB-34 is a policy question, which Averon does not answer.
- The other two (PB-32, PB-35) were fixed after the full run and then passed with real models. The fixes were guided by these cases, so 33 of 35 is not an independent measurement.
- The offline score tests everything after extraction. It says nothing about AI quality.

## Known limits

- The live demo allows about 25 purchases a day for all visitors. It runs on free AI plans.
- Price caps per hardware category are in the policy documents but not enforced, because a request has no category.
- The benchmark has no false claims in it, so it does not show how often the second AI would catch one.
- Orders cannot be cancelled, and reserved budget is never released.

The full list is in [Docs/progress.md](Docs/progress.md).

---

## Technology

| Part | Built with |
|---|---|
| Backend | Python 3.13, FastAPI, LangGraph |
| AI models | Groq `gpt-oss` (extract, plan, explain), Gemini (verify, embeddings), through LiteLLM |
| Data and search | Neon PostgreSQL with `pgvector` and full-text search |
| Frontend | React 18, TypeScript, Vite |
| Hosting | Render, Neon and Cloudflare Pages, all on free plans |
| Tracing | LangSmith (optional, never for demo visitors) |

## Run it locally

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Docker and Node 24.

**Tests** need no API keys:

```powershell
uv sync
$env:AVERON_DB_PORT = "5433"; docker compose up db -d     # bash: AVERON_DB_PORT=5433 docker compose up db -d
uv run pytest tests/ -v
uv run python evals/run_eval.py                           # offline benchmark
cd frontend; npm install; npm test
```

**The app** needs Groq and Gemini keys. Copy `.env.example` to `.env`, fill it in, then:

```powershell
uv run python scripts/migrate.py      # tables
uv run python scripts/seed_db.py      # suppliers, budgets, staff users
uv run python scripts/ingest.py       # policy documents
uv run python -m averon.api.main      # API on http://localhost:8000

cd frontend; npm run dev              # in a second terminal, http://localhost:5173
```

## Documentation

| Document | Read it for |
|---|---|
| [Demo walkthrough](Docs/demo_walkthrough.md) | Presenting the project, and likely questions |
| [Requirements](Docs/Project_Requirements.md) | What was asked for |
| [Deployment](Docs/deployment.md) | Hosting it |
| [Progress](Docs/progress.md) | Full history, test evidence and open issues |
| [Frontend](frontend/README.md) | The web app |
