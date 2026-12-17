# Averon Frontend

The Averon web app: React 18, TypeScript and Vite, with plain CSS. It has no router or UI library. Live at [averon-7vl.pages.dev](https://averon-7vl.pages.dev).

## Screens

| Screen | What it does |
|---|---|
| Welcome | Five full-screen slides, shown once per browser tab and after ending a demo, not after a refresh |
| New request | Editable purchase request with examples and an optional guide. No sign-in. |
| Requests | The visitor's requests, with status filters |
| Request page | One page from the first check to the outcome: live steps, review, decision, and an evidence panel (checks, verification, sources, timeline) |
| Approval inbox | Requests the current role may decide |
| Statistics | Counts by status and tier, average score and time |
| Policies | The policy documents the agent uses, with their full text |
| About | The welcome information on one page, for every role. Opens from the menu or the logo. |
| Staff sign-in | For users with an API key |

Every view has its own URL (`#/requests/<id>`), so reload and Back work. The server decides who may see and do what. The app only hides what a role cannot use.

## Sessions

- The first submit or navigation starts a private demo session. A visitor can switch between Requester, Manager and Finance.
- The session token or staff key is kept in `sessionStorage` only. It survives a reload and is gone when the tab closes.
- The draft and the pending request key are kept too, so retrying after a lost connection does not create a second request.

## Development

Needs Node 24 and the API on port 8000.

```bash
npm install
npm run dev        # http://localhost:5173, sends /api to localhost:8000
npm run build      # type check and production build into dist/
```

## Tests

```bash
npm test           # 31 unit tests: API client and display helpers
npm run test:e2e   # 32 browser tests: 21 desktop, 11 phone
```

The browser tests run the real app with faked AI. They need an installed Chrome and the local test database (see the [main README](../README.md)).

## Deployment

Cloudflare Pages builds this folder. The settings are in [the deployment guide](../Docs/deployment.md).
