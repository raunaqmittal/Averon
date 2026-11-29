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
     ├──► Gemini API          ← LLM: cross-family verifier (free)
     └──► OpenRouter API      ← LLM: tertiary fallback (optional)
```

---

## Step 1 — Deploy the Backend (Render)

### Option A — Render Blueprint (Recommended)

1. Push repo to GitHub.
2. Go to [render.com](https://render.com) → **New** → **Blueprint**.
3. Connect your GitHub repository.
4. Render reads `render.yaml` automatically and creates the `averon-api` web service.
5. In the **Environment** tab, add these **secret** env vars (not in `render.yaml`):

| Env Var | Value |
|---|---|
| `GROQ_API_KEY` | From [console.groq.com](https://console.groq.com) |
| `GEMINI_API_KEY` | From [aistudio.google.com](https://aistudio.google.com) |
| `NEON_DATABASE_URL` | Direct connection URL from Neon console |
| `NEON_POOL_URL` | Pooled connection URL from Neon console |
| `API_KEY` | Run: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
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

# Run database migrations (one-time, from local machine)
uv run python scripts/migrate.py

# Seed demo ERP data (one-time)
uv run python scripts/seed_db.py
```

> **Note:** Render Free spins down after 15 minutes of inactivity. The first request
> after sleep takes ~30–60s. The React frontend shows a "waking up" banner
> while polling `/ready` before allowing form submission.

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

6. **Update CORS**: Go back to Render → `averon-api` → Environment → update `CORS_ALLOWED_ORIGINS` to your Cloudflare Pages URL.

---

## Step 3 — Local Development with Docker Compose

```bash
# Start PostgreSQL + pgvector locally (port 5432)
docker compose up db -d

# Run migrations against local DB
NEON_DATABASE_URL=postgresql://averon:averon@localhost:5432/averon_dev \
uv run python scripts/migrate.py

# Start the API (hot-reload, no Docker)
uv run uvicorn averon.api.main:app --reload --port 8000

# Start the frontend (separate terminal)
cd frontend
npm install
npm run dev    # → http://localhost:5173
```

Or run everything through Docker:

```bash
# Build + start (API + DB)
docker compose up --build

# API available at: http://localhost:8000
# Frontend dev server: cd frontend && npm run dev
```

---

## Production Checklist

- [ ] `APP_ENV=production` set on Render
- [ ] All secrets set via Render dashboard (not committed to git)
- [ ] `CORS_ALLOWED_ORIGINS` matches exact Cloudflare Pages URL
- [ ] `API_KEY` set to a strong random token
- [ ] `LANGSMITH_TRACING=true` + `LANGSMITH_API_KEY` set (optional but recommended)
- [ ] Database migrations applied to Neon: `uv run python scripts/migrate.py`
- [ ] Demo data seeded: `uv run python scripts/seed_db.py`
- [ ] Health check passes: `curl https://averon-api.onrender.com/health`
- [ ] Readiness check passes: `curl https://averon-api.onrender.com/ready`
- [ ] Frontend `VITE_API_URL` points to Render backend URL
- [ ] CI pipeline green: lint ✅ · mypy ✅ · 79 unit tests ✅ · frontend build ✅

---

## Free Tier Limits Reference

| Service | Plan | Limit |
|---|---|---|
| **Render** | Free Web Service | 512 MB RAM, 0.1 CPU shared, 15-min idle sleep |
| **Neon** | Free | 1 GB storage, 300–500 ms cold start |
| **Cloudflare Pages** | Free | Unlimited bandwidth, 500 builds/month |
| **Groq** | Free | Rate-limited; check [console.groq.com/docs/rate-limits](https://console.groq.com/docs/rate-limits) |
| **Gemini API** | Free | 15 req/min on free tier (verifier only — used sparingly) |
