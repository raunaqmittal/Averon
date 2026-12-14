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

## Pre-Deployment Code Note (Checked 2026-12-15)

**Hardening roadmap Steps 0–6 of 17 complete (2026-12-15).** **The application is not ready to deploy yet.**

- **Verified locally:** 222 tests pass against a pgvector Postgres (LLM, embedding API and FX call faked); `ruff` clean; `mypy` 0 errors; the workflow runs end to end including approvals, edits, budget reservation and restart recovery.
- **Blocking before any deployment:**
  1. **The frontend sends no API key.** Every business route now requires one (roadmap Step 7 is done), so the current UI gets 401 on every call until the frontend step (Step 14).
  2. **Migration `002_persistence.sql` is not applied to Neon.** The app will fail on PO creation without it (it adds the PO number sequence).
  3. **`scripts/migrate.py` prints the database password** in its "Target:" line. Do not run it where the console is logged or shared until Step 7 fixes the redaction.
  4. No real LLM call has been made by the current code paths; model IDs in `LLM_TIER_*` and the embedding model have not been re-confirmed.
  5. `Dockerfile` listens on a fixed port 8000 rather than Render's `$PORT`; `.env.example` lacks `CORS_ALLOWED_ORIGINS` (Step 15).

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

### Option B — Manual Deploy

```bash
# In Render dashboard: New → Web Service → Docker
# Set:
#   Build command:  (empty — Docker handles it)
#   Dockerfile:     ./Dockerfile
#   Port:           8000
#   Health check:   /health
```

### After Deployment

```bash
# Check liveness
curl https://averon-api.onrender.com/health

# Check readiness (DB connected)
curl https://averon-api.onrender.com/ready

# Run database migrations from a local machine. Applies 001 AND 002; both are safe to re-run.
# Re-run after every release that adds a migration file.
uv run python scripts/migrate.py

# Seed demo ERP data (one-time)
uv run python scripts/seed_db.py

# Ingest enterprise policy documents into pgvector (one-time)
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
- [ ] Authentication wired on all business routes (Step 7)
- [ ] Migration `002_persistence.sql` applied to Neon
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
- [ ] Local checks verified: lint ✅ · mypy ✅ · 222 tests against local Postgres ✅ · frontend build ✅ · live LLM run ❌ not done yet

---

## Free Tier Limits Reference

| Service | Plan | Limit |
|---|---|---|
| **Render** | Free Web Service | 512 MB RAM, 0.1 CPU shared, 15-min idle sleep |
| **Neon** | Free | 1 GB storage, 300–500 ms cold start |
| **Cloudflare Pages** | Free | Unlimited bandwidth, 500 builds/month |
| **Groq** | Free | Rate-limited; check [console.groq.com/docs/rate-limits](https://console.groq.com/docs/rate-limits) |
| **Gemini API** | Free | Rate-limited on free tier (verifier + embeddings — synthetic data only!) |
