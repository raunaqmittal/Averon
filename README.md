# Averon

**An AI agent that checks company purchases, and knows when to ask a human.**

### [Try the live demo →](https://averon-7vl.pages.dev)

No account needed. All data is made up and nothing is really bought. The first load can take a minute or two, because the free server sleeps when nobody is using it.

![The Averon request page, with an example purchase of three monitors](Docs/averon-home.png)

## The problem

Before a company buys something, someone has to check the supplier, the budget and the company policy, then find the right person to approve it. This is slow, and mistakes cost money.

AI can do this checking quickly. But AI also makes things up and gets numbers wrong, so it can't be trusted with money on its own.

**Averon lets AI do the reading and checking, while code and people stay in control of the spending.**

## What makes it different

- **AI never does the math.** Normal Python code calculates every total and decides who must approve.
- **A second AI checks the first.** Groq models explain the purchase, and Google's Gemini checks every claim they make. If a claim can't be confirmed, the purchase is not approved automatically.
- **People approve anything that matters.** Only small purchases that pass every check are approved automatically. Everything else waits for a manager or finance.
- **You can see the proof.** Every decision shows its checks, the policy text it used and a timeline. You can also open the full policies.
- **No double orders and no overspending.** Each request can create only one order, and its budget is reserved in the same step.

## An example

You write:

> Buy 3 monitors at $400 each from Dell Technologies for the design team. Cost center MARKETING.

1. **Averon reads it** and picks out the supplier, quantity, price and cost center.
2. **It finds the company rules** that apply to this purchase.
3. **It checks** that Dell is a preferred supplier, that MARKETING has enough budget, and that the total is $1,200.
4. **It verifies its own explanation** with the second AI.
5. **It stops and asks a manager**, because the total is over $500. No order exists yet.
6. **The manager changes 3 to 2 and approves.** Averon runs the checks again and creates one $800 order.

In the demo, you can play both the requester and the manager.

## Who approves what

| Purchase | Approved by |
|---|---|
| Up to $500 from a preferred supplier, with every check passed | Automatic |
| Anything else up to $5,000 from a registered supplier | Manager |
| Over $5,000, or anything risky (see below) | Finance |

**Risky** means it involves personal data, an unknown supplier, too little budget, an outdated policy, or more than $2,000 in a foreign currency.

If details are missing, Averon asks for them. Blacklisted suppliers are always refused.

## How it works

```mermaid
flowchart LR
    A[Request] --> B[Read and plan]
    B --> C[Find policy]
    C --> D[Check supplier,<br/>budget and total]
    D --> E[Verify]
    E --> F{Small and safe?}
    F -- Yes --> H[Create order]
    F -- No --> G[Person decides]
    G -- Approve --> H
    G -- Change quantity --> D
    G -- Reject --> I[No order]
```

| Part | What happens |
|---|---|
| **Workflow** | LangGraph runs the steps. It can pause for a person and continue later, even after a restart. |
| **Finding policy** | Hybrid RAG searches the policies by meaning and by exact words. A grading step keeps only the useful results. |
| **Tools** | Code looks up the supplier, the budget and the live exchange rate. |
| **Failures** | Averon retries when an AI service fails. If something stays uncertain, a person decides. |

## Test results

| Test | Result |
|---|---|
| 35 purchase cases with real AI, first full run | **31 passed** |
| The same cases after fixes | **33 passed** (8 cases rerun, 27 results kept) |
| Orders wrongly created or wrongly missed | **0 of 35** |
| Automated tests, with the AI simulated | 511 backend, 31 frontend and 32 browser tests pass |

**The two cases that still fail:** in one (PB-29), Averon follows the policy instead of the expected answer. The other (PB-34) is a question about policy, which Averon doesn't answer.

**Keep in mind:** the same cases guided the fixes, so 33 is not an independent score. They also contain no false claims, so they don't show how often the second AI would catch one.

## Known limits

- The live demo handles about 25 purchases a day for all visitors, because it uses free AI plans. Each visitor gets five requests in 60 minutes.
- The policies set price limits for each type of hardware, but Averon doesn't enforce them yet.
- Orders can't be cancelled, and reserved budget isn't released.

See the [full list](Docs/progress.md#known-limits).

## Built with

| Part | Technology |
|---|---|
| Backend | Python 3.13, FastAPI, LangGraph, LiteLLM |
| AI | Groq `gpt-oss` models, Google Gemini |
| Database and search | PostgreSQL on Neon, with `pgvector` and full-text search |
| Frontend | React 18, TypeScript, Vite |
| Hosting | Render, Neon and Cloudflare Pages, all on free plans |

## Run it locally

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Docker and Node 24. The commands below are for PowerShell.

### Try it without API keys

The AI answers are simulated here. The workflow, approvals, budgets and orders are real. Write requests in the same style as the examples on the page.

```powershell
# Terminal 1: database and API
uv sync
$env:AVERON_DB_PORT = "5433"
docker compose up db -d
uv run python evals/e2e_server.py
```

```powershell
# Terminal 2: website, then open http://localhost:5174
cd frontend
npm install
$env:VITE_API_URL = "http://127.0.0.1:8011"
npx vite --port 5174 --strictPort
```

### Run it with real AI

Copy `.env.example` to `.env` and add your Groq key, Gemini key and database addresses. To use the site without a staff key, also turn on the public demo with the `DEMO_` settings in that file. Then:

```powershell
# Terminal 1: set up the database once, then start the API
uv run python scripts/migrate.py
uv run python scripts/seed_db.py
uv run python scripts/ingest.py
uv run python -m averon.api.main
```

```powershell
# Terminal 2: website, then open http://localhost:5173
cd frontend
npm install
npm run dev
```

### Run the tests

These need the local database from "Try it without API keys". Stop that API first, because the tests clear the same database.

```powershell
uv run pytest tests/ -v              # backend
uv run python evals/run_eval.py      # the 35 cases, with simulated AI
cd frontend
npm test
```

## Project folders

| Folder | What's inside |
|---|---|
| `src/averon/` | Backend and AI workflow |
| `frontend/` | Website |
| `data/policies/` | The company policies the AI reads |
| `evals/` | The 35 test cases and the benchmark |
| `tests/` | Backend tests |
| `Docs/` | Documentation |

## Learn more

- [Demo walkthrough](Docs/demo_walkthrough.md): what to try, and answers to common questions
- [Requirements](Docs/Project_Requirements.md): what the project had to do
- [Deployment guide](Docs/deployment.md): how to host it
- [Progress](Docs/progress.md): full history and test evidence
- [Frontend guide](frontend/README.md): how the website is built
