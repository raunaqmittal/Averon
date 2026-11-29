# Averon Frontend

React + Vite SPA deployed to Cloudflare Pages.

## Stack
- React 18, TypeScript, Vite
- Tailwind CSS + shadcn/ui
- Zustand for state management
- React Query for API calls

## Development

```bash
cd frontend
npm install
npm run dev        # → http://localhost:5173
```

## Deployment
Cloudflare Pages — connect GitHub repo, set build command `npm run build`,
output directory `dist`, and add `VITE_API_URL` env var pointing to the
Render API service.

## Implementation
Phase 7 completed — Full-featured Vite + React 18 + TypeScript SPA with live status polling, human-in-the-loop review/edit/approval, and transparent ERS score visualization. Cloudflare Pages ready.
