# Averon Frontend

React 18 + TypeScript + Vite single-page app for the ProcureGuard Ops workflow, configured for Cloudflare Pages.

## Stack
- React 18 (`^18.3.1`), React DOM (`^18.3.1`)
- TypeScript (`^5.5.3`)
- Vite 7.3.8 (build and dev server)
- Vitest 4.1.12 (tests)
- Plain CSS (`src/App.css`, `src/index.css`); state-based navigation, no router
- One `fetch()` API client (`src/api/client.ts`)

## Pages

| Page | Who | What it does |
|---|---|---|
| Sign in | Everyone | Enter an API key; the app works out whether it belongs to a requester or a reviewer |
| Submit | Everyone | Purchase request form with three demo scenarios |
| Requests | Everyone | "My requests" for a requester, "All requests" for a reviewer; status filter and paging |
| Request detail | Owner or reviewer | Status, decision packet, checks run by the system and the audit timeline |
| Approval inbox | Reviewers | Requests this reviewer's role may decide |
| Decision | Reviewers | Purchase details and checks, then approve, change the quantity, or reject |
| Statistics | Reviewers | Counts by status and tier, average ERS and time, tokens |
| Policies | Everyone | The policy documents the agent retrieves from |

The backend enforces who may see and do what; the UI only hides what a role cannot use.

## API key and session
- The key is sent as a `Bearer` header by `src/api/client.ts` and kept only in `sessionStorage`: it survives a page refresh and is removed on sign-out or when the tab closes.
- A `401` removes the key and returns to the sign-in page. A `403` keeps the session.
- A network or server error is shown as such and never treated as a bad key.
- The key is never logged and is not part of the build.

## Development

```bash
cd frontend
npm install
npm run dev        # → http://localhost:5173 (proxies /api, /ready and /health to localhost:8000)
```

## Tests and build

```bash
cd frontend
npm test           # Vitest: API client (auth, role detection, errors, idempotency)
npm run build      # tsc && vite build → dist/
```

GitHub Actions runs `npm ci`, `npm test` and `npm run build` on Node 24.

The tests cover the API client only. The pages have not been run against a live backend.

## Deployment
Configured in [`wrangler.toml`](wrangler.toml) and [`public/_redirects`](public/_redirects) for Cloudflare Pages — connect GitHub repo, set root directory `frontend`, build command `npm run build`, output directory `dist`, and add `VITE_API_URL` pointing to the Render API service.
