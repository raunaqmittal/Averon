# Averon — Deployment Guide

> **$0 Stack:** Render Free (backend) · Neon Free (database) · Cloudflare Pages (frontend)

---

## Architecture Overview

```
User Browser
     │
     ▼
Cloudflare Pages              ← React SPA (npm run build → dist/)
     │  VITE_API_URL
     ▼
Render Free Web Service       ← FastAPI + Uvicorn (Docker, 1 worker)
     │
     ▼
Neon Serverless PostgreSQL    ← Postgres + pgvector + LangGraph checkpoints
     │
     ├──► Groq API            ← LLM: fast + reasoning tiers (free)
     ├──► Gemini API          ← LLM: cross-family verifier + embeddings (free)
     └──► OpenRouter API      ← LLM: optional tertiary key configured
```

---

## Deployment State (checked 2026-12-15)

**Nothing is deployed.** Hardening roadmap Steps 0–15 are done locally; deployment is Step 16.

**Ready**
- The Docker image builds and is built on every push by CI (build only — never pushed or deployed).
- The container listens on Render's `$PORT` (8000 when unset), runs one worker, and stayed at about 256 MiB of the 512 MiB limit in a local read-only load test (see `Docs/progress.md`).
- Every business route needs an API key; the frontend signs in with one.
- CORS allows only `CORS_ALLOWED_ORIGINS` in production and never credentials.

**Must be done before the service can work (Step 16)**
1. **Apply migrations 002–004 to Neon** (`scripts/migrate.py`). Only 001 is applied there today.
2. **Seed vendors, budgets and the demo users** (`scripts/seed_db.py` with the three `DEMO_*_API_KEY` values). No users exist on Neon, so every API call would return 401.
3. **Re-embed the whole policy corpus** with the new embedding model — see "Embedding model change" below. This is mandatory.
4. **Make the first real LLM calls.** No real Groq, Gemini or embedding call has ever been made by the current code. The model names in `LLM_TIER_*` and `EMBEDDING_MODEL` were checked against the providers' documentation only.
5. **Set the real frontend URL** in `CORS_ALLOWED_ORIGINS` once Cloudflare Pages has assigned it.

**Known limits to expect**
- With a 0.1 CPU limit the container took about 110 seconds to answer `/health` locally. The frontend's warm-up banner waits 60 seconds, so the first load after a sleep may show "still waking up" before it works.
- Memory and latency during real LLM calls have not been measured.

### Seed and ingest are run from your own machine

`data/policies/` is deliberately **not** in the Docker image, so `seed_db.py` (which reads `preferred_vendors.csv`) and `ingest.py` cannot run inside the Render container. Run them locally with `NEON_DATABASE_URL` pointing at Neon:

```bash
uv run python scripts/migrate.py     # all migrations; safe to re-run
uv run python scripts/seed_db.py     # vendors, budgets, demo users (needs DEMO_*_API_KEY)
uv run python scripts/ingest.py      # policy documents → embeddings (needs GEMINI_API_KEY)
```

### Embedding model change — mandatory full re-ingestion

The embedding model changed from `text-embedding-004` (shut down by Google) to `gemini-embedding-001` at 768 dimensions. Vectors from two models live in different spaces: a query embedded with the new model cannot be compared with chunks embedded by the old one. **Old and new vectors must never be mixed.**

Neon held no documents or chunks when checked on 2026-12-16, so the first ingestion there needs no clearing. For any later model change: re-running `ingest.py` overwrites existing chunks one at a time, so a run that stops half way would leave old and new vectors side by side. So clear first, then ingest:

```sql
-- 1. On Neon, once, before the new model is used (removes every chunk and document row)
TRUNCATE knowledge_documents CASCADE;
```

```bash
# 2. From your machine, with EMBEDDING_MODEL=gemini-embedding-001 (the default)
uv run python scripts/ingest.py
```

```sql
-- 3. Check: six documents, every chunk has an embedding
SELECT COUNT(*) FROM knowledge_documents;                          -- 6
SELECT COUNT(*) FROM document_chunks WHERE embedding IS NULL;      -- 0
```

Do the same again whenever `EMBEDDING_MODEL` is changed. Google's deprecation page gives `gemini-embedding-001` an earliest shutdown date of 14 May 2028 and names `gemini-embedding-2` as its successor, so this procedure will be needed again for that move. Until step 2 has finished, retrieval returns nothing and every request goes to a human reviewer (it fails safe, it does not auto-approve).

---

## Step 1 — Deploy the Backend (Render)

### Option A — Render Blueprint (Recommended)

1. Push repo to GitHub.
2. Go to [render.com](https://render.com) → **New** → **Blueprint**.
3. Connect your GitHub repository.
4. Render reads `render.yaml` automatically and creates the `averon-api` Docker web service.
5. In the **Environment** tab, add these **secret** env vars (marked `sync: false` in `render.yaml`):

| Env Var | Value |
|---|---|
| `GROQ_API_KEY` | From [console.groq.com](https://console.groq.com) |
| `GEMINI_API_KEY` | From [aistudio.google.com](https://aistudio.google.com) |
| `NEON_DATABASE_URL` | Direct connection URL from Neon console |
| `NEON_POOL_URL` | Pooled connection URL from Neon console |
| `DEMO_REQUESTER_API_KEY`, `DEMO_MANAGER_API_KEY`, `DEMO_FINANCE_API_KEY` | One each: `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Read only by `scripts/seed_db.py`, which creates one demo user per key (minimum 32 characters). Not needed by the running API. |
| `CORS_ALLOWED_ORIGINS` | `https://averon.pages.dev` (update after Cloudflare deploy) |

### Public demo settings

The demo lets a visitor use the site without a key. It stays off until `DEMO_ENABLED` is `true` **and** all three caps are above zero.

| Env Var | Starting value | Meaning |
|---|---|---|
| `DEMO_ENABLED` | `true` | `false` switches the public demo off. Staff sign-in is not affected. |
| `DEMO_PROVIDER_CALLS_PER_HOUR` | `60` | AI calls per hour, shared by all visitors. One run makes about 7. |
| `DEMO_PROVIDER_CALLS_PER_DAY` | `200` | AI calls per day, shared by all visitors. |
| `DEMO_PROVIDER_TOKENS_PER_DAY` | `300000` | Tokens per day, shared by all visitors. |

Check the caps against your own Groq and Gemini limits. **Run the migrations before deploying a new backend**, and deploy the backend before the frontend: without migration 005 every sign-in fails, including staff.

### Option B — Manual Deploy

```bash
# In Render dashboard: New → Web Service → Docker
# Set:
#   Build command:  (empty — Docker handles it)
#   Dockerfile:     ./Dockerfile
#   Port:           leave unset — the container listens on Render's $PORT
#   Health check:   /health
```

### After Deployment

```bash
# Check liveness
curl https://averon-api.onrender.com/health

# Check readiness (DB connected)
curl https://averon-api.onrender.com/ready

# Run database migrations from a local machine. Applies every migration (001–005); safe to re-run.
# Re-run after every release that adds a migration file.
uv run python scripts/migrate.py

# Seed demo ERP data (one-time)
uv run python scripts/seed_db.py

# Ingest enterprise policy documents into pgvector (first read "Embedding model change" above)
uv run python scripts/ingest.py
```

> **Note:** Render Free spins down after 15 minutes of inactivity. The first request
> after sleep takes ~30–60s. The React frontend shows a connecting/warmup banner
> while polling `/ready` before allowing normal usage.

---

## Step 2 — Deploy the Frontend (Cloudflare Pages)

1. Go to [dash.cloudflare.com](https://dash.cloudflare.com) → **Pages** → **Create a project**.
2. Connect your GitHub repository.
3. Set build settings:

| Setting | Value |
|---|---|
| **Framework preset** | Vite |
| **Build command** | `npm run build` |
| **Build output directory** | `dist` |
| **Root directory** | `frontend` |

4. Add environment variable:

| Variable | Value |
|---|---|
| `VITE_API_URL` | `https://averon-api.onrender.com` |

5. Deploy. Your frontend will be live at `https://averon.pages.dev` (or a custom subdomain).

6. **Update CORS**: Go back to Render → `averon-api` → Environment → update `CORS_ALLOWED_ORIGINS` to your exact Cloudflare Pages URL.

---

## Step 3 — Local Development with Docker Compose

```bash
# Start PostgreSQL + pgvector locally (port 5432).
# If a local Postgres already uses 5432, set AVERON_DB_PORT=5433 first (the test suite expects 5433).
docker compose up db -d

# Run migrations against local DB
NEON_DATABASE_URL=postgresql://averon:averon@localhost:5432/averon_dev \
uv run python scripts/migrate.py

# Start the API (hot-reload, no Docker)
uv run python -m averon.api.main
# Or on Linux/Mac:
uv run uvicorn averon.api.main:app --reload --port 8000

# Start the frontend (separate terminal)
cd frontend
npm install
npm run dev    # → http://localhost:5173
```

Run the test suite (creates and uses a separate `averon_test` database; never touches Neon):

```bash
AVERON_DB_PORT=5433 docker compose up db -d      # PowerShell: $env:AVERON_DB_PORT = "5433"; docker compose up db -d
uv run pytest tests/ -v
```

Or run backend + DB through Docker:

```bash
# Build + start (API + DB)
docker compose up --build

# API available at: http://localhost:8000
# Frontend dev server: cd frontend && npm run dev
```

---

## Production Checklist

- [x] `mypy` clean and runtime wiring fixed (hardening Steps 1–3)
- [x] Authentication on all business routes; frontend signs in with an API key (Steps 7, 14)
- [x] Docker image builds, honours `$PORT`, fits in 512 MiB under read-only load (Step 15)
- [ ] Migrations `002`–`004` applied to Neon
- [ ] Policy corpus cleared and re-ingested with `gemini-embedding-001` (mandatory)
- [ ] `APP_ENV=production` set on Render
- [ ] All secrets set via Render dashboard (not committed to git)
- [ ] `CORS_ALLOWED_ORIGINS` matches exact Cloudflare Pages URL
- [ ] Migration `003_auth.sql` applied and demo users seeded (`seed_db.py` with the three `DEMO_*_API_KEY` values)
- [ ] `LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY` set (optional)
- [ ] Database migrations applied to Neon: `uv run python scripts/migrate.py`
- [ ] Demo data seeded: `uv run python scripts/seed_db.py`
- [ ] Policy documents ingested: `uv run python scripts/ingest.py`
- [ ] Health check passes: `curl https://averon-api.onrender.com/health`
- [ ] Readiness check passes: `curl https://averon-api.onrender.com/ready`
- [ ] Frontend `VITE_API_URL` points to Render backend URL
- [ ] Local checks verified: lint ✅ · mypy ✅ · backend tests against local Postgres ✅ · frontend tests and build ✅ · image build and load test ✅ · live LLM run ❌ not done yet

---

## Free Tier Limits Reference

| Service | Plan | Limit |
|---|---|---|
| **Render** | Free Web Service | 512 MB RAM, 0.1 CPU shared, 15-min idle sleep |
| **Neon** | Free | 1 GB storage, 300–500 ms cold start |
| **Cloudflare Pages** | Free | Unlimited bandwidth, 500 builds/month |
| **Groq** | Free | Rate-limited; check [console.groq.com/docs/rate-limits](https://console.groq.com/docs/rate-limits) |
| **Gemini API** | Free | Rate-limited on free tier (verifier + embeddings — synthetic data only!) |
