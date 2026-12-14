# Averon Frontend

React 18 + TypeScript + Vite SPA configured for Cloudflare Pages.

## Stack
- React 18 (`^18.3.1`), React DOM (`^18.3.1`)
- TypeScript (`^5.5.3`)
- Vite (`^5.4.1`)
- Plain CSS styling (`src/App.css`, `src/index.css`)
- Native browser `fetch()` API client (`src/api/client.ts`)

## Features Implemented
- **`src/App.tsx`** — Demo mode banner, Render Free cold-start `/ready` polling warmup banner, and 3-view navigation (`Submit Request`, `Status`, `Approval Queue`).
- **`src/pages/SubmitPage.tsx`** — Purchase request form + 3 demo scenario quick-load buttons.
- **`src/pages/StatusPage.tsx`** — Live workflow status polling every 2.5s (`RUNNING`, `AWAITING_APPROVAL`, `COMPLETED`, `REJECTED`, `FAILED`), risk badges, and decision packet rendering.
- **`src/pages/ApprovalPage.tsx`** — Human-in-the-loop review with reviewer notes, optional quantity override, approve, and reject actions.
- **`src/components/DecisionPacket.tsx`** — Structured breakdown of purchase details, decision metadata, and Execution Reliability Score (ERS) sub-score bars.

## Development

```bash
cd frontend
npm install
npm run dev        # → http://localhost:5173
```

## Build Verification

```bash
cd frontend
npm run build      # tsc && vite build → dist/ (0 errors)
```

## Deployment
Configured in [`wrangler.toml`](wrangler.toml) and [`public/_redirects`](public/_redirects) for Cloudflare Pages — connect GitHub repo, set root directory `frontend`, build command `npm run build`, output directory `dist`, and add `VITE_API_URL` pointing to the Render API service.
