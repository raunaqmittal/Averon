# Averon — Deployment Guide

Everything runs on free plans.

| Part | Host | Address |
|---|---|---|
| Web app | Cloudflare Pages | https://averon-7vl.pages.dev |
| API | Render (Docker, one worker) | https://averon-api-dxgg.onrender.com |
| Database | Neon PostgreSQL with `pgvector` | private |
| AI models | Groq and Gemini | — |

Deployed since 2026-12-16. Render and Cloudflare Pages deploy from GitHub.

---

## Order matters

1. Database: migrations, then data, then policies
2. API on Render
3. Web app on Cloudflare Pages

A new API needs its migrations first, and a new web app needs the new API. Without migration 005, every sign-in fails.

---

## 1. Database (Neon)

Run these from your own machine, because the policy files are not in the Docker image. Set `NEON_DATABASE_URL` (direct) and `NEON_POOL_URL` (pooled) in `.env` first.

```bash
uv run python scripts/migrate.py     # migrations 001–005, safe to repeat
uv run python scripts/seed_db.py     # suppliers, budgets, staff users
uv run python scripts/ingest.py      # policy documents (needs GEMINI_API_KEY)
```

- **Staff users** are created from `DEMO_REQUESTER_API_KEY`, `DEMO_MANAGER_API_KEY` and `DEMO_FINANCE_API_KEY`. Make each one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. The minimum is 32 characters.
- **Seeding again** resets the shared staff budgets. Demo visitors have private budgets and are not affected.

### After changing a policy file

```bash
uv run python scripts/ingest.py --file data/policies/<file>
```

After changing `preferred_vendors.csv`, also run `seed_db.py`. The live site uses the new text immediately.

### After changing the embedding model

Vectors from two models must never be mixed. Clear everything, then load it again:

```sql
TRUNCATE knowledge_documents CASCADE;
```

```bash
uv run python scripts/ingest.py
```

```sql
SELECT COUNT(*) FROM knowledge_documents;                       -- 6
SELECT COUNT(*) FROM document_chunks WHERE embedding IS NULL;   -- 0
```

Until this finishes, searches find nothing and every request goes to a person.

---

## 2. API (Render)

1. In Render, choose **New → Blueprint** and connect the repository. Render reads [render.yaml](../render.yaml).
2. Add the secrets in the **Environment** tab: `GROQ_API_KEY`, `GEMINI_API_KEY`, `NEON_DATABASE_URL`, `NEON_POOL_URL`, and `LANGSMITH_API_KEY` if you use tracing.
3. Set `CORS_ALLOWED_ORIGINS` in `render.yaml` to the exact address of the web app.

### Public demo settings

The demo works only when `DEMO_ENABLED` is `true` **and** all three caps are above zero. All visitors share the caps.

| Setting | Value | Meaning |
|---|---|---|
| `DEMO_ENABLED` | `true` | `false` turns the demo off. Staff sign-in still works. |
| `DEMO_PROVIDER_CALLS_PER_HOUR` | `60` | AI calls per hour. One purchase uses about 7. |
| `DEMO_PROVIDER_CALLS_PER_DAY` | `200` | AI calls per day |
| `DEMO_PROVIDER_TOKENS_PER_DAY` | `300000` | Tokens per day |

Session limits have defaults in [config.py](../src/averon/config.py): 60 minutes, five requests and two quantity changes per demo, and 30 new demos an hour per network address (60 in total). New demos stop after 1,000 stored sessions.

---

## 3. Web app (Cloudflare Pages)

Create a Pages project from the repository with these settings:

| Setting | Value |
|---|---|
| Root directory | `frontend` |
| Build command | `npm run build` |
| Output directory | `dist` |
| `VITE_API_URL` | The Render address, with no slash at the end |

---

## 4. Check it

```bash
curl https://averon-api-dxgg.onrender.com/health   # the API is running
curl https://averon-api-dxgg.onrender.com/ready    # the database is connected
```

Then open the web app and submit one example.

---

## Limits of the free plans

| Service | Limit | Effect |
|---|---|---|
| Groq | 100 requests a day for the fast model | About 50 purchases a day, including benchmark runs. The demo caps above stop visitors at about 28. |
| Render | 512 MB memory, sleeps after 15 minutes | The first visit waits for a cold start, up to about two minutes |
| Neon | Limited storage, sleeps when idle | A short extra delay |
| Gemini | Free-plan data may be used for training | Use made-up data only |

Memory peaked at 256 MiB in a local load test without AI calls. Memory during AI calls was not measured.

## If something goes wrong

| Symptom | Likely cause |
|---|---|
| "The public demo is switched off" | `DEMO_ENABLED` is not `true`, or a cap is zero |
| The web app cannot reach the API | The API is waking up, or `CORS_ALLOWED_ORIGINS` does not match the web app's address |
| "Demo session creation limit reached" | Too many new demos in the last hour. Wait, or raise `DEMO_SESSIONS_PER_SOURCE_HOUR`. |
| Every sign-in fails | Migration 005 is missing |
| Purchases fail or ask you to wait | The daily Groq allowance or a demo cap is used up |
| Every small purchase needs a manager | Policies are not loaded, or the Gemini checker is unavailable |

## Run it locally

See [README](../README.md#run-it-locally). To run the API in Docker too, use `docker compose up --build`.
