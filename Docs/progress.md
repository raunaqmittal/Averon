# Averon — Implementation Progress

> Last updated: 2026-12-17

---

## Evaluator experience — Phase 1, isolated workflows (2026-12-17)

The [evaluator plan](evaluator_ux_review.md) now has a local backend for Direction C. The public demo defaults to disabled. The deployed frontend, Neon and Git remotes are unchanged.

### API contract for Phase 2

| Operation | Behavior |
|---|---|
| `POST /demo/sessions` | Public, no input required. Returns 201 with a short-lived bearer token, Requester identity, expiry and remaining runs and edits. Makes no AI calls. Returns 503 when disabled and 429 at issuance or storage limits. |
| `GET /api/v1/me` | Returns the current identity, role, allowed actions and available roles. Demo identities also receive expiry and usage. Staff keep their existing key and have no demo roles. |
| `POST /api/v1/demo/role` | Accepts only a role from `REQUESTER`, `MANAGER` or `FINANCE`. Returns a new bearer for a separate identity in the same session. The previous token immediately stops working. |
| `DELETE /api/v1/demo/session` | Returns 204 and revokes access across the session. Expired, revoked and superseded credentials return 401. |

Only the demo Requester submits. Existing reviewer permissions and self-approval checks still apply. The same session owns its requests, inbox, decisions, traces, statistics and six private budget balances. A restart recovers scope from the stored workflow. Synthetic orders use a `DEMO-` prefix. The transaction writes the order, reservation and audit together. A missing private balance cannot charge staff funds.

### Configuration and limits

- Apply [migration 005](../src/averon/db/migrations/005_demo_sessions.sql) before running this backend against an existing database. It was exercised locally only. Demo balances come from the original seed values. No shared budget reset is needed.
- Bootstrap requires `DEMO_ENABLED=true` and positive `DEMO_PROVIDER_CALLS_PER_HOUR`, `DEMO_PROVIDER_CALLS_PER_DAY` and `DEMO_PROVIDER_TOKENS_PER_DAY`. The provider ceilings default to zero.
- [Defaults](../src/averon/config.py) give each session 60 minutes, five runs, two edit rechecks and one active execution. Two demo executions can run across the deployment. Issuance is limited to 30 per source and 60 total per hour (raised from 10, because visitors behind the hosting proxy may share one address), with 1,000 retained sessions.
- A repeated submission key returns the existing workflow without consuming quota. Edit admission checks capacity before committing the decision. Provider attempts are charged before dispatch, including retries, schema re-asks, fallbacks and embedding batches. Model usage is reconciled when reported. Embeddings and unknown usage keep conservative estimates. A run can still encounter a cap during execution. The default per-workflow limit is 25,000 tokens and the demo output cap is 1,536 per call.
- Demo tracing is disabled. The append-only audit omits raw submissions, free-text reviewer notes and failure text for demos. Expiry stops access. It leaves stored workflow and checkpoint data in place, and expired sessions count toward the storage ceiling.

### Local verification and next steps

- **485 tests passed** with 15 dependency warnings. Ruff passed across source, tests, evaluations and scripts. Mypy passed across 62 source files.
- The [14 demo tests](../tests/workflow/test_demo.py) exercised the real API, PostgreSQL 16 with pgvector and LangGraph checkpoints with simulated AI, embeddings and FX. Coverage includes two isolated sessions plus staff, rotation races, expiry, quota exhaustion, duplicate submissions and decisions, recovery, concurrent reservations and rollback. Six more auth cases exercise invalid credentials and deactivated accounts.
- Applied migration 005 twice over populated schema 004 in a temporary local schema. Staff ownership, key hash, order, reservation and audit entry were unchanged.
- Phase 2 (tab-scoped access, the editor and role-aware navigation) is recorded below. Quantity preview belongs to Phase 3. Before public access, confirm live provider limits, trusted proxy handling for source limits and retention for expired data. No live model test or remote migration was performed.

---

## Evaluator experience — Phase 2, link to first request (2026-12-17)

The frontend now follows Direction C of the [approved mockup](averon-mockups/averon.html) and uses the Phase 1 API. Nothing was pushed or deployed, and Neon was not touched.

### What changed

- **Entry without a key.** The link opens the editable purchase request. No call is made except `/ready` until the visitor acts. The first submit or navigation starts a private demo session. Staff sign-in is in the footer and the role menu.
- **Shell.** Header navigation, a menu dialog below 1020px, the Guide me switch, the role switcher, the usage chip, the three-step progress path and the footer notice. Each view has a URL (`#/requests/<id>`), so reload and Back work.
- **Submit page.** Editable examples, Start blank, a replace-draft confirmation, the estimate slip and the optional guide. The draft and the pending Idempotency-Key are kept in `sessionStorage`.
- **List pages.** Requests, approval inbox, policies and statistics use the mockup's rows, filters, empty states and status badges. A demo requester who opens the inbox or statistics is offered the Manager and Finance roles on that page. Policies open a details dialog.
- **Recovery.** A wake-up notice while the backend starts, Reconnect when it cannot be reached, "No new runs left" at the session allowance, and a countdown on 429.
- **Backend, one line.** CORS now exposes `Retry-After`. Without it the deployed frontend (a different origin) could not read the wait time.
- No new dependency. The request detail, review and decision packet screens still use the earlier layout inside the new shell. They belong to Phases 3 and 4.

### Local verification

- Chrome, driven by a script, at 1366 × 840, 768 × 1024 and 390 × 844, against the real local API (auth, demo sessions, Postgres, checkpoints, tools) with the LLM, embeddings and FX faked and the network guard on.
- Full journey passed at all three sizes: open with no key, edit the draft, browse and return, reload, submit, manager review as a demo role, approve, automatic approval of a second request, end the demo. No page was wider than its viewport.
- Also passed: submit while the backend is down and again after it returns, Reconnect with the draft kept, run allowance used up, session limit with countdown, staff sign-in with a wrong and a valid key, reload as staff, sign out.
- Screenshots were compared with the mockup. The home page and dialogs match it at all three sizes. List pages match its layout; their text and filters follow what the API returns.
- 485 backend tests, `ruff`, `mypy`, 25 Vitest tests, `tsc` and the production build pass.

### Limits

- No real model call was made and the deployed stack is unchanged. Deploy the backend (with migration 005) before the frontend: the new frontend needs `/api/v1/me`.
- `localhost` resolves to IPv6 first on this machine, so a test Postgres published only on `127.0.0.1` needs `TEST_DATABASE_URL` with `127.0.0.1`.
- Request rows show the vendor name, because the list API has no item description yet (planned for Phase 3).
- A direct link to a page in a fresh tab shows the submit page until a session starts.

---

## Evaluator experience — Phase 3, decision and handoff (2026-12-17)

One request now stays on one page from the first check to its outcome, whoever is looking at it. Not deployed. Neon was not touched. No migration is needed.

### API changes (additive)

| Operation | Behavior |
|---|---|
| `POST /api/v1/approvals/{id}/preview` | Body `quantity`, optional `revision`. Returns original and proposed totals, the recorded FX rate, warnings and `needs_new_approval`. Same access rules as approving. Writes nothing and makes no model or FX call. It runs the existing total and risk code on the paused state, so it is an estimate: the real edit runs every check again. |
| `GET /workflows/{id}/status` | Adds `summary`, `approval` (`required_role`, `due_at`, `revision`, `can_review`), `decision`, `po_number`, `has_packet`, `running_for_s` and, for the author only, `request_text`. |
| `POST .../approve` and `.../reject` | Accept `revision`. A request that was re-opened after an edit answers 409 to a page opened before it. Add `decision` and `workflow_status`, because an approval does not always create an order. A blank rejection reason is refused (422). |
| `GET /workflows` | Rows add `item_description`, `cost_center` and `po_number`. |

`revision` is the approval's `expires_at`, which is rewritten every time a request is re-opened. It is optional, so older clients keep working.

### Frontend

- **Same-request role switch.** "Review as Manager" or "Review as Finance" keeps the URL and opens the review. "Back to Requester" returns to the same request. A role that may not decide sees who can.
- **Review.** Quantity stepper, server-calculated comparison, warnings, separate Approve and Reject with a confirmation. Approval is locked until the server has confirmed the total for the quantity on screen.
- **Outcomes.** "Approved by Manager", "Rejected by Finance", "Approved, but no order was created", with the order or the reason first, then the original and final amounts.
- **Recovery.** After a lost reply the recorded status is read again before anything can be retried. A 409 loads the real outcome. A 429 keeps the edited quantity. Status, decision details and activity fail and retry separately. A request with missing details reopens as a draft.

### Local verification

- **492 backend tests**, 26 Vitest tests, `ruff`, `mypy`, `tsc` and the production build pass.
- Chrome at 1366, 768, 390 and 360 px against the local API with the LLM, embeddings and FX faked: submit three monitors, switch to Manager, preview two, approve, return as Requester. One $800 order and one $800 reservation. A separate rejection creates neither, and a Manager cannot decide Finance work. No page was wider than its viewport.
- Failure cases driven in the browser: lost reply, request that never arrived, stale review, 429 during a decision, failed preview, failed activity log, an edit that raises the tier, clarification, staff requester and staff manager.
- [Screenshots beside the mockup](evaluator-review/phase3/).

### Limits

- The evidence drawer, verification report, policy citations and plain-language rule explanations are Phase 4. The timeline and execution score are in expandable sections until then.
- Approval deadlines are shown as targets. The server still does not enforce them.
- Preview uses the budget from the last check. The order step checks it again.

---

## Evaluator experience — Phase 4, evidence and remaining rules (2026-12-17)

Feature work is complete with this phase. Next are testing (Phase 5 and roadmap Step 16) and the final documentation (Step 17). No migration and no new dependency.

### Evidence and guidance

- `GET /api/v1/workflows/{id}/evidence` returns the claims, the verification report and the cited policy passages. It works while a request waits for approval, so a reviewer sees disputed claims before deciding. It reads the saved checkpoint with the same code that fills the final packet. Access rules are those of the request itself.
- The request page has an evidence panel with Checks, Verification, Sources and Timeline. The reviewer gets a warning when a claim has no proof.
- `stage` in the status response names the step that is running. It is read from the latest checkpoint, so it is never guessed. It is null when unknown, and the page then shows only the elapsed time.
- Risk reasons are shown in plain words. An unknown reason is shown unchanged.

### Policy rules now enforced

| Rule | Behaviour |
|---|---|
| Approval within 48 hours (policy v2.1 §2) | An undecided request becomes `REJECTED` with approval status `EXPIRED`. There is no scheduler: overdue requests are closed whenever requests are read, and a late decision is refused (409). **Old pending staff requests close the first time anyone opens a list.** |
| Foreign currency over $2,000 (§2) | Needs Finance. Applies to any non-USD request, whatever the supplier status. |
| Quantity or price of zero or less | The requester is asked for the value. Before, the run was rejected. |

Not enforced, on purpose: the hardware price caps per category. The request has no item category.

### Smaller changes

- The editor offers a list of suppliers and cost centers (`GET /api/v1/documents/directory`, names only, blocked suppliers left out).
- A link to an inner page in a new tab opens that page after a session is started.
- "The public demo is switched off" replaces a misleading connection error.
- Demo mode capped every model at 1,536 output tokens, which the guard model refuses, so no demo purchase could be approved automatically. The guard now has its own limit. Confirmed on the deployed site.
- A rationale that calls an unregistered supplier "NOT FOUND" is no longer reported as contradicting the registry.
- `render.yaml`, `.env.example` and the deployment guide include the demo settings.

### Verification

- **502 backend tests**, 31 Vitest tests, `ruff`, `mypy`, `tsc` and the production build pass. Offline ProcureBench is now **33 of 35** (PB-28 passes; PB-29 and PB-34 remain documented mismatches).
- Chrome at 1366, 768, 390 and 360 px with the LLM, embeddings and FX faked: evidence before and after a decision, live steps, the Phase 3 journeys and failure cases, an expired request, and inner links. [Screenshots](evaluator-review/phase4/).
- Phase 4 itself has not run against real models or on the deployed site.

---

## Stage B — testing and fixes (started 2026-12-17)

Features are frozen. Only tests and fixes from here.

### Bugs fixed, each with a regression test

| Bug | Effect | Fix |
|---|---|---|
| A restart could replay an edit that needed Finance | If the process died after a manager's edit paused for Finance and before that was recorded, startup applied the old decision again and created a $5,040 order without Finance approval. | Recovery recognises an edit that was already applied and records the new pause instead. |
| An error after the order was created | The run showed `FAILED` although the order and reservation existed. | The graph is finished from its last checkpoint. Creating an order is idempotent, so nothing is bought twice. |
| Very short or two-sentence claims | They were dropped or split before verification, so the evidence panel showed them as "Supported". | Claims are verified exactly as they are shown. |
| Rejection reason reused as approval note | Text typed in one dialog appeared in the other. | Each dialog keeps its own text. |
| Draft stayed on screen after "End demo" | Private text remained visible. | The editor is reset. |
| A budget problem was shown as a wrong AI explanation | Reviewers were told that confirmed claims did not match the checks. Found in the real-model run. | The warning uses the claim result only. |
| Keyboard focus lost after closing a dialog | Focus went to the start of the page. | Focus returns to the button that opened it. |

### Browser tests

`cd frontend; npm run test:e2e` runs 21 Playwright tests (15 desktop, 6 phone) against the real app with faked AI ([evals/e2e_server.py](../evals/e2e_server.py)). They need the local test Postgres and an installed Chrome. CI has a `browser-tests` job for them; it has not run on GitHub yet. `@playwright/test` is a development-only dependency.

### Accessibility (automated and keyboard)

axe-core found no WCAG 2.2 A/AA violations on 15 screens and dialogs, each at 1366 px, 200% and 400% zoom, with no sideways scrolling. A purchase can be requested, reviewed and approved with the keyboard only. A screen reader has not been tried.

### Real-model benchmark (ProcureBench-35, 2026-12-17)

**31 of 35 passed** with real Groq and Gemini models, real embeddings and live FX, against a local database. No purchase order was created or withheld wrongly in any case (35 of 35). PB-29 and PB-34 are the documented mismatches. This score is kept separate from the offline 33 of 35.

| Found by the real models | Fix |
|---|---|
| About three purchases in one minute hit Groq's 8,000 tokens-per-minute limit, and some runs failed after 1, 2 and 4 second retries (7 of 20 in the first attempt). | The gateway waits as long as the provider says, up to 30 seconds. A longer limit fails at once. |
| Groq refused its own malformed JSON and the run failed. | It is asked again once, like any bad JSON. |
| The policy search returned title pages and missed "Approval Tiers". Grading was inconsistent. | The query names the approval rules, and the grader is told that policies are general rules. |
| PB-35: the model called the optional delivery date missing, so a complete request was stopped. | Code alone decides what is missing. |
| PB-32: "a server rack component" was asked for a quantity. | The prompt says "a", "an" or "one" means quantity 1. |

The last two fixes were made **after** the 31 of 35 run and confirmed by the rerun below. The prompt, query and grader changes were guided by these same cases, so a later score is not an independent measurement.

- 118 claims were written and 7 were not confirmed (PB-05, 06, 16, 22, 30, 31, 33). All seven restate policy and look correct, so the verifier is strict rather than wrong. Those requests needed a reviewer anyway. No case contained a false claim, so this does not show that false claims are caught.
- A full run used 172 chat-model calls and about 211,000 tokens.
- **Capacity:** the free Groq plan allows 100 requests a day for `gpt-oss-20b`, and a purchase uses 2. That is about 50 purchases a day for the live site and the benchmark together.
- `run_eval.py --api-url` takes `--cases`, merges partial runs and keeps what the models extracted and claimed.

### Rerun after the fixes (2026-12-17, 22:20)

**33 of 35** when the new results replace the old ones. Eight cases were rerun with real models and the corrected policy text, and all passed: PB-32 and PB-35 (the two failures), PB-10, 11, 12, 13 and 28 (still ask when details are missing), and PB-01 (still approved automatically without the demo answer in the policy). The other 27 results are from the full run, with the old policy text. No retries or provider errors occurred.

Across all current results, 119 of 128 claims were confirmed. The two new unconfirmed claims are in PB-32 (a rack component counts as "Servers", which is debatable) and PB-35 (the seats handle personal data, which the request states).

### Policy text changed after the benchmark

`hardware_cap_schedule.md` contained a "Demo Scenario Reference" section with the expected answer of the mice example. It was removed, so the full run used the old text. `scripts/ingest.py` now also deletes the chunks left over when a document gets shorter. The file was ingested again on Neon the same day.

### Welcome screens and About page (2026-12-17)

Added on request after the feature freeze. The site opens with five welcome slides, once per browser tab and again after a demo is ended. An About page with the same text is in the menu for every role, and the Averon logo opens it. The text lives in one list in `AboutPage.tsx`. The server wake-up starts behind the welcome. The account menu offers Switch role and Demo mode controls, which can start a new demo or end it. A new demo is created before the old one is ended, so a refused start loses nothing. Nine browser tests were added (30 in total, all passing). Checked at 1366, 768, 390 and 360 px. No API or database change.

### Still to do

Manual test on the deployed site and a phone, and a screen reader check.

---

## Earlier hardening roadmap and deployment history

The Phase 0–10 sections further down record how the scaffold was built. An audit on 2026-12-14 found that the scaffold **could not start or complete a single workflow**, and that the 92 unit tests passed only because they mocked every place where it was broken. A 17-step hardening roadmap is fixing this, one step at a time, with tests against a real Postgres.

### Verified now (2026-12-15)

```
uv run pytest tests/ -q                           ✅  465 passed  (154 unit · 28 integration · 172 workflow · 111 security)
uv run ruff check src/ tests/ evals/ scripts/     ✅  All checks passed
uv run mypy src/averon/ --ignore-missing-imports  ✅  Success: no issues found in 59 source files
```

Integration, workflow and security tests run the real app, graph, checkpointer, tools and SQL against a local `pgvector/pgvector:pg16` database (`averon_test`, port 5433). Only three external services are faked: the LLM (`FakeGateway`), the embedding API (`FakeEmbeddingProvider`) and the FX HTTP call (pinned rate).

A network guard (`evals/network_guard.py`, installed by `tests/conftest.py` and by the offline eval scripts) allows connections to this machine only. It blocks name lookups, Python socket connects and the Windows proactor path, and fails the test on any attempt — including one the application swallowed. It is not a full sandbox: subprocesses and native libraries that open connections without Python sockets are not covered (here only the Postgres driver, which the local-only database check covers). Verified on Windows and on Linux (GitHub Actions run #16).

**Not verified:** any real LLM call, anything on Neon, the deployed stack, the frontend against the new API.

### Completed steps

| Step | Delivered | Key evidence |
|---|---|---|
| 0 | Real-Postgres test fixtures (`tests/conftest.py`), `FakeGateway`, configurable DB port | Fixtures refuse any DB that is not local and named `averon_test` |
| 1 | App starts; `AsyncPostgresSaver` built on a pool and attached; graph on `app.state.graph` | State written by one app instance is read by a freshly started one |
| 2 | Extractor and planner call `LLMGateway.complete(model, messages, response_model)` correctly and return tokens; gateway adds the JSON schema, re-asks once on bad output, has a 30 s timeout and `temperature=0`, wraps provider errors | Planner tests use a real gateway with only the network call faked |
| 3 | Retrieval, executor and risk nodes rewired; `bind_args()` builds every tool argument in code; one `Decimal` total with FX; `check_complete()` + `default_plan()` fallback; mutating tools identified from the catalog, not the LLM's label | A plan stuffed with attacker-style args is ignored; €9,000 at 1.085 → `9765.00` |
| 4 | `approval_gate_node` (dynamic `interrupt()`, no side effects); Tier 0 → `post_approval_node`; missing mandatory fields → `AWAITING_CLARIFICATION`; `resume_with_decision()` | Node sequences read back from checkpoints; paused workflow survives restart |
| 5 | `workflow_runs` written before the graph starts; `sync_run()` records status, tools, approval request and audit rows in one transaction; `ApprovalService.decide()` under `SELECT … FOR UPDATE`; atomic `INSERT … ON CONFLICT` PO with a sequence; append-only `audit_logs` trigger; `recover_runs()` at startup | Five simultaneous approvals → one PO; ten concurrent PO inserts with one key → one row |
| 6 | Budget reserved inside the PO transaction; reviewer quantity edit re-runs vendor, budget, total, verification and risk; an edit that raises the tier pauses for a new approval; `BLACKLISTED` vendors blocked at risk node, binding and PO transaction | Ten $1,000 POs against $6,000 → six POs, available $0; 20 → 15 seats at €450 → `7323.75` |
| 7 | API-key auth on every business route (`users` table, SHA-256 hashed keys, no bypass mode); `REQUESTER` / `MANAGER` / `FINANCE` / `ADMIN` roles; reviewer authority and no-self-approval enforced inside the row-locked decision; reviewer identity in `approval_requests.reviewer_id` and audit `actor_id`; one safe error body for every error; credentials removed from `migrate.py` / `seed_db.py` output; migration `003_auth.sql` | Route inventory test: every business route returns 401 without a valid key; manager refused on a FINANCE-level request |
| 8 | Deterministic verifier recomputes the total independently in `Decimal` and compares it with the tool total, the workflow total and any total stated in the request; synthesis step (`tier_reasoning`) writes the rationale as claims; code checks its stated facts against tool results; `tier_verifier` checks every claim against tool results + policy excerpts; all of it fails closed | Tool total of $38 for 4 × $95 → no PO, no approval offered; unsupported claim or verifier outage → no auto-approval |
| 9 | Full-text leg matches any query word (`websearch_to_tsquery` with OR); CRAG grades all chunks in one LLM call; policy-conflict rule in pure Python (a request citing a version or amount found only in superseded policy); query embeddings use the query task type; `policy_citations` filled; migration `004_hnsw_index.sql` | A $380 request citing `v1.8` or `$3,500` → conflict, Tier 2; Scenarios 1–2 not flagged; one grading call per workflow |
| 10 | Vendor registry seeded from `preferred_vendors.csv` (one source for the database and the retrieved policy); `budget_guide.md` ingested; per-user rate limit (5/hour, 20/day → 429); prompt-injection screening with the guard model before extraction | Sixth submit in an hour → 429, other users unaffected; flagged or unscreened request is never Tier 0 |
| 11 | `evals/run_eval.py` rewritten (real case schema and routes, never approves, ERS `NOT_CHECKED` at the pause, duplicate case reuses the Idempotency-Key); `evals/ablations.py` rewritten (text / vector / hybrid retrieval; none / deterministic / full verification on planted faults, each on a fresh database); shared `evals/offline.py` + `evals/network_guard.py`; Tier 0 restricted to `PREFERRED` vendors | Offline ProcureBench 32/35 (PB-28, PB-29, PB-34 documented); verification ablation — **measured:** 3 real-workflow faults, all auto-approved with no verification, 1 with deterministic-only, 0 with full; **wiring only:** 2 checks (scripted verdict, simulated outage) pass, blocked only with full verification |
| 12 | CI: `pgvector` Postgres service on `localhost:5433`, every suite with `-m "not live"`, lint of `evals/` and `scripts/`, offline ProcureBench gate, report uploaded as an artifact | GitHub Actions run #16 on commit `1e344b3`: both jobs green, one artifact; local Linux container 419 passed, 3 Windows-only skips |
| 13 | Read endpoints: `GET /workflows` (paged, status filter; requesters see only their own), `GET /workflows/stats` (reviewers), `GET /workflows/{id}/trace` (tool steps + audit timeline; only allow-listed fields of the expected type, no free text; budget figures for reviewers only), real `GET /approvals/pending` (same authority rules as deciding), `GET /documents` (metadata only) | A late budget failure shows "Insufficient budget in IT-HARDWARE for $504.00"; a planted raw exception, an unlisted field, an unknown tool and an unknown event all come back empty or generic; a requester sees only `cost_center` and `available_usd` of a budget check; a manager's inbox omits finance-level and own requests |
| 14 | Frontend rebuild: API-key sign-in (`sessionStorage`), role-based navigation, submit with one Idempotency-Key per form, request list and detail with trace, reviewer inbox and decision page, statistics, policies; polling only while `RUNNING`; safe error messages. Reviewer inbox also returns item, quantity, unit price and currency. Vite 7.3.8, Vitest 4.1.12; CI frontend job on Node 24 with `npm ci`, `npm test`, `npm run build` | 22 Vitest tests of the API client pass; production build passes; `npm audit` 0 vulnerabilities; a requester gets 403 on the inbox. Not yet run against a live backend |
| 15 | Container listens on `$PORT`; `uv` pinned to 0.11.6; application pool no longer uses server-side prepared statements (PgBouncer); CORS never allows credentials; embedding model moved to `settings.embedding_model`; defaults updated to `gemini/gemini-3.5-flash-lite` and `gemini-embedding-001` (768 dimensions requested, each vector L2-normalised and size-checked); `.env.example` and `render.yaml` cleaned; `frontend/.nvmrc` pins Node 24 for Cloudflare Pages; build-only Docker job in CI; `scripts/load_test.py` | Image builds (1.04 GB). Read-only load test of the production image, 1 worker, 512 MiB limit, internal network with no route to any provider: idle 251 MiB, peak 256 MiB, 0 OOM events, 0 non-200 responses in 35,149 requests (no CPU limit: p95 9 ms at 5 clients, 98 ms at 50) and 2,317 requests (0.1 CPU: p95 197 ms at 5 clients, 2.2 s at 50). Memory during real LLM calls not measured |

### Step 16 Phase 1a — Neon read-only preflight (2026-12-16)

Run from a one-off script in a read-only transaction; nothing on Neon was changed.

- Target: database `neondb`, PostgreSQL 18.7, pgvector 0.8.7 (migration 004 needs 0.7+).
- Data: 6 vendors and 6 budgets from the old seed; every other table is empty (no users, no workflows, no documents or chunks).
- Schema: no drift. The only differences from a clean build of migrations 001–004 are the 8 objects that 002–004 add. No duplicates that would break the new unique indexes.
- Seed will add 5 vendors (the file has 11); none on Neon is stale.
- Not ready yet: the three `DEMO_*_API_KEY` values are not set locally, so seeding would create no users. `LANGSMITH_TRACING` is `true` in the local environment, so live runs would send traces to LangSmith.

### Step 16 Phase 1b–2 — Neon set up and first live validation (2026-12-16)

**Neon:** migrations 002–004 applied (run twice, repeatable); schema now identical to a clean build of 001–004. Seeded twice: 11 vendors, 6 budgets, 3 demo users. Policies ingested with `gemini-embedding-001`: 6 documents, 33 chunks, every vector 768 values with length 1.

**Live run** (local API against Neon, real Groq and Gemini calls, LangSmith tracing on):

| Scenario | Result |
|---|---|
| 1. Four mice from CDW Corp | Tier 0, auto-approved, `PO-2026-0891`, $380.00, ERS 1.00, verifier supported 5 of 5 claims, 16 s |
| 2. Twenty EuroMetric seats at €450, PII | Tier 2 pause; finance edited the quantity to 15; `PO-2026-0892`, $7,258.90 at the live FX rate, ERS 0.91, verifier refused 1 of 5 claims |
| 3. ShadowAI Labs retainer | Tier 2 pause (unregistered vendor, $50 budget); finance rejected; no PO |

**Fixed on the way** (each found by a real call):
- Groq no longer serves the Llama models. Defaults are now `groq/openai/gpt-oss-20b` (fast), `groq/openai/gpt-oss-120b` (reasoning) and `groq/meta-llama/llama-prompt-guard-2-86m` (guard). The verifier is still Gemini, so verification stays cross-family.
- The Gemini verifier refuses `temperature`; the gateway now drops parameters a model does not support.
- The model wrote the vendor as "CDW Corp." (sentence full stop), which matched no vendor. The extractor strips trailing punctuation from the vendor name.
- The intake prompt now says a single-amount purchase is quantity 1 and a brand-named item names its vendor; before, scenarios 2 and 3 ended as clarifications.
- `python -m averon.api.main` crashed on Windows before starting (an event loop was passed as a policy); `scripts/ingest.py` used the wrong event loop on Windows. Both fixed.

**Known after the live run:** Neon now holds 11 validation workflows and two purchase orders, so the next PO is `PO-2026-0893` and two budgets carry reservations. For an unregistered vendor the reviewer sees a spurious flag ("Rationale says vendor status is NOT FOUND, registry says UNKNOWN"); it only blocks auto-approval, which an unregistered vendor never gets. One guard, one extraction, one plan, one grading, one synthesis and one verifier call per run: about 6,000–7,000 tokens.

### Step 16 Phase 3 — deployed and verified (2026-12-16)

- Backend: Render Free, `https://averon-api-dxgg.onrender.com`. Frontend: Cloudflare Pages, `https://averon-7vl.pages.dev`. GitHub Actions green.
- Checked on the deployed backend: `/health` and `/ready` 200 (database connected), `/docs` hidden, 401 without or with a wrong key, 403 for a requester on the inbox and stats, 6 policy documents.
- CORS: the backend refused the real Pages origin until `render.yaml` was updated; now it allows exactly that origin and sends no credentials header. LangSmith tracing is on (synthetic data only).
- The three demo scenarios passed end to end on the deployed backend with real models: `PO-2026-0893` (Tier 0, ERS 1.00, 27 s), `PO-2026-0894` after a finance edit to 15 seats (ERS 0.95), and a rejected ShadowAI Labs request with no PO.
- The per-user rate limit (5 per hour) worked as designed and delayed the deployed run by about 25 minutes.
- Not done: the frontend has not been clicked through in a browser; ProcureBench has not been run against real models.
- Validation data is still on Neon (14 workflows, 4 purchase orders). `SAAS-EU` has about $482 left, so scenario 2 cannot complete again until the budgets are re-seeded.

### Step 11 results (offline — 2026-12-15)

Run with `uv run python evals/run_eval.py` and `uv run python evals/ablations.py`. Both use the local test Postgres, a scripted LLM, word-hash embeddings, the seeded FX table and the network guard (0 blocked attempts). Reports are written to `evals/reports/` and are identical from run to run.

**Measured** (real app, graph, tools, risk rules and SQL, given a hand-written extraction per case):
- ProcureBench-35: 32 pass, 3 fail. Status 33/35, risk tier 33/35, PO creation 35/35, duplicate returns the original workflow 1/1.
- Verification ablation, faults caught by real code: wrong tool total and wrong stated total are auto-approved with no verification and stopped by the deterministic layer; a rationale that contradicts the tool results is stopped only with full verification. The clean control is auto-approved in all three configurations.
- Retrieval, text leg only (real Postgres full-text search, 10 hand-labelled queries): hit@5 1.0, MRR 1.0. The set is small and keyword-friendly, so this is a floor check, not a quality claim.

**Wiring only** (not quality measurements):
- ERS: 7 cases produced a packet and all met their minimum, but the grader and verifier answers are scripted.
- Vector / hybrid retrieval: hit@5 0.8 / 0.9 with word-hash embeddings.
- Unsupported claim and verifier outage block auto-approval — with a scripted verdict and a simulated outage.

**Known failures** (expectations preserved, reasons in `evals/procurebench/known_mismatches.json`): PB-28 (quantity 0 is rejected by the math check instead of asking for clarification), PB-29 (`CDW Corp UK division` is not a registered vendor name → Tier 2), PB-34 (policy-question answering does not exist).

**Not measured:** LLM extraction, planning, CRAG grading, grounding judgment, the injection guard, semantic retrieval, live FX, latency and tokens, and ERS at the approval pause (28 cases — the API returns ERS only in the final packet).

### Behaviour changes worth knowing

- **Tier 0 now creates a PO.** It used to finish as `COMPLETED` with no PO.
- **A run is `COMPLETED` only if a PO number exists.** Approved runs whose PO fails end `FAILED` with the reason in `workflow_runs.error`.
- **Unknown workflow IDs return 404** (they used to report `RUNNING`); malformed IDs return 422.
- **Missing currency is not assumed to be USD.** No total → Tier 2 / human review.
- **Retrieval failure does not stop the workflow** but blocks Tier 0; empty retrieval scores `s_ret = 0`.
- **Budget is reserved at PO time, not while waiting for approval.** An approved request can therefore fail at the last step if another purchase took the money first.
- **Reviewer edits reuse the FX rate recorded for the workflow** rather than fetching a new one.
- **`audit_logs` rows can never be updated or deleted**, so a workflow with audit rows cannot be deleted either.
- **Every business route needs `Authorization: Bearer <key>`.** There is no "auth disabled" mode; the old single `API_KEY` setting is gone. Demo users are created by `scripts/seed_db.py` from `DEMO_REQUESTER_API_KEY`, `DEMO_MANAGER_API_KEY`, `DEMO_FINANCE_API_KEY`.
- **A requester sees only their own workflows** (others get 404); reviewers see all. Idempotency keys are scoped per user.
- **Who may decide:** a MANAGER-level request by MANAGER, FINANCE or ADMIN; a FINANCE-level request by FINANCE or ADMIN; never the person who submitted it.
- **Error bodies are always** `{"error_code", "message", "details", "trace_id"}`. Exception text is logged, never returned.
- **Grounding fails closed.** A verifier error, timeout, malformed reply, missing verdict, empty rationale or any unsupported claim scores `s_ground = 0` (previously 1.0) and blocks Tier 0.
- **A computed total that fails the independent check blocks the PO outright** (`REJECTED`, `approval_mode = VERIFICATION_BLOCKED`); no approval is offered. A wrong total *stated by the requester* goes to human review instead, and any PO uses the computed total.
- **Each workflow makes one more LLM call** (synthesis) than before, and again after each reviewer edit.
- **Submissions are rate limited per user** (5 per hour, 20 per day → 429 `RATE_LIMIT_EXCEEDED`).
- **Every request is screened by the guard model first.** Only a clean verdict allows auto-approval; the request is otherwise processed normally.
- **A request that cites superseded policy** (a version or amount found only there) is a policy conflict → Tier 2.
- **Only a `PREFERRED` vendor can be auto-approved.** An `APPROVED` vendor at or under $500 is now Tier 1 (manager), as Procurement Policy v2.1 §2 says; `Project_Requirements.md` and `budget_guide.md` were corrected to match.
- **The vendor registry comes from `data/policies/preferred_vendors.csv`.** Edit that file, then re-run `seed_db.py` and `ingest.py`. ShadowAI Labs is intentionally not listed (Scenario 3: unregistered vendor); the file now has 11 vendors.

### Open issues (verified 2026-12-15)

| Severity | Issue | Roadmap step |
|---|---|---|
| 🔴 | Migrations `002_persistence.sql` and `003_auth.sql` are not applied to Neon, and no users are seeded there. | 16 (before deploy) |
| 🟠 | The rebuilt frontend (Step 14) has been built and its API client unit-tested (22 Vitest tests), but it has never been run against a live backend: page rendering, navigation and polling are unverified by any test. | 14 / 16 |
| 🟡 | Frontend tooling is Vite 7.3.8 and Vitest 4.1.12 (`npm audit`: 0 vulnerabilities). npm 10.9.3 crashes with an internal error when ADDING Vitest 4 to the lockfile, so the lockfile was written once with npm 11.21.3; `npm ci` and `npm install` from that lockfile work with npm 10.9.3. A future dependency change may hit the same npm bug. | not scheduled |
| 🟠 | Retrieval is tested with word-hash embeddings and a scripted grader only (also in the Step 11 ablation): real embedding quality and real CRAG grades are unmeasured. The HNSW index exists but the search SQL ranks every chunk, so Postgres will not use it until the query is restructured (irrelevant at ~60 chunks). | 16 |
| 🟠 | The conflict rule matches text exactly: a request amount that happens to appear only in a superseded document (not a threshold) would also be flagged, and a reworded reference ("the old policy") is not caught. | not scheduled |
| 🟠 | The guard model's real reply format is unverified. Replies are read conservatively (`BENIGN`/`SAFE` or a score below 0.5 = clean; anything not understood = unscreened → human review), so a format mismatch would send every small purchase to a human rather than let anything through. | 16 |
| 🟠 | `max_tokens_per_workflow` is configured but unused. The rate limit is checked before the idempotency key, so a retry at the limit gets 429 instead of the original workflow. | not scheduled |
| 🟠 | Verification has only been exercised with a scripted LLM (also in the Step 11 ablation). How often a real model writes unsupported claims, or how often the real verifier is unavailable (each sends a small purchase to a human), is unmeasured. | 16 |
| 🟠 | No API-key management: keys are created only by `seed_db.py` (minimum 32 characters, enforced by `new_key_hash()`); there is no rotation, expiry or revocation endpoint (deactivate a user in SQL). No lockout or throttling of failed key attempts. | not scheduled |
| 🟠 | ProcureBench has three documented offline failures: PB-28 (a quantity of 0 is not treated as missing — rejected by the math check instead of a clarification), PB-29 (`CDW Corp UK division` is not a registered name → Tier 2; no alias added on purpose), PB-34 (no policy-question answering). | not scheduled |
| 🟠 | **Zero quantity is rejected, not clarified (PB-28).** The extractor only treats an absent quantity as missing, so a quantity of 0 runs on and ends `REJECTED` by the math check. No PO is created, but the requester gets a rejection instead of a question. | not scheduled |
| 🟠 | **Hardware cap schedule is not enforced.** The request has no item category, so the per-category caps and the "Tier 1 minimum" / "over cap → Tier 2" rules in `hardware_cap_schedule.md` cannot be applied. A monitor under $500 from a preferred vendor is auto-approved, and a $3,200 laptop (cap $3,000) is Tier 1 instead of Tier 2 (PB-23 expects Tier 1). | not scheduled |
| 🟠 | **Multi-currency purchases over $2,000 are not sent to Tier 2.** Procurement Policy v2.1 §2 requires it; the risk engine takes no currency input, so a foreign-currency purchase between $2,000 and $5,000 from a registered vendor needs only a manager. PB-29's Tier 1 expectation conflicts with this rule. | not scheduled |
| 🟠 | ProcureBench and the ablations have run offline only; the `--api-url` mode of `run_eval.py` is written but not exercised. ERS cannot be checked for workflows paused for approval (no API field). | 13 / 16 |
| 🟡 | `evals/reports/*.json` is git-ignored, so the generated reports are local files. `enterprise_vendors.max_auto_usd` is stored but not used by the risk engine. | not scheduled |
| 🟡 | The CI benchmark gate runs `run_eval.py` only; `ablations.py` is not run in CI (about three minutes; one path is covered by a test). | not scheduled |
| 🟡 | `tools/notifier.py` is a stub, and documents can only be ingested with `scripts/ingest.py` (no upload route). The trace shows a tool's failure message only if it matches the allow-list in `workflow_store.py`; a test produces every real tool message, so a reworded one fails that test. A new tool or audit event shows no details in the trace until it is added to the field allow-lists there. The requester's detail packet can still show the available budget amount in a verification flag. | not scheduled |
| 🟡 | Frontend limits: the user's role is detected by probing the reviewer inbox (no "who am I" endpoint), so the UI cannot show the e-mail or tell manager from finance; a clarification cannot be answered in place (submit a new request); the API key lives in `sessionStorage` for the tab's lifetime. | not scheduled |
| 🟡 | Budget reservations are never released or converted to spend (no PO cancel/fulfil flow). | not scheduled |
| 🟠 | **Approval expiry is not enforced.** `expires_at` (48 hours) is stored and shown in the reviewer inbox, but a request can still be approved after it, the inbox does not hide it, and nothing sets `EXPIRED`. Procurement Policy v2.1 §2 says such a request is auto-rejected. The PO step still re-checks budget and vendor status, so the gap is a late approval, not an unchecked purchase. | not scheduled |
| 🟡 | Token count excludes the grounding verifier call. Each workflow now makes up to six LLM calls (guard, extraction, plan, grading, synthesis, verification). | 16 |
| 🟡 | `recover_runs()` assumes a single app instance (correct for Render's one worker). | not scheduled |
| 🟠 | **Neon holds no policy documents yet** (preflight 2026-12-16: 0 documents, 0 chunks), so there are no old `text-embedding-004` vectors to clear — a plain `ingest.py` run with `gemini-embedding-001` is enough. The clear-then-ingest procedure in `Docs/deployment.md` applies to any later model change. | 16 |
| 🟠 | The new model defaults (`gemini/gemini-3.5-flash-lite` for the verifier, `gemini-embedding-001` for embeddings) were checked against Google's documentation only; no call has been made. `gemini-embedding-001` has an official earliest shutdown date of 14 May 2028 on Google's deprecation page, with `gemini-embedding-2` named as its successor; moving to it later means another full clear and re-ingestion of the policy corpus. All model names were exercised by real calls on 2026-12-16. | — |
| 🟠 | Cold start: with a 0.1 CPU limit the production container took about 110 s to answer `/health` locally (9 s with no CPU limit). The frontend warm-up banner gives up after 60 s. Render's shared CPU may behave differently. | 16 |
| 🟡 | `data/policies/` is not in the Docker image, so `seed_db.py` and `ingest.py` must be run from a developer machine against Neon. | — |
| 🟡 | The raw request text is stored in `audit_logs` — acceptable for synthetic data only. | — |

### Remaining steps

| Step | Work |
|---|---|
| 16 | Deploy, smoke test, live ProcureBench |
| 17 | Final documentation pass |

### How to run the tests

```bash
# Local pgvector Postgres on port 5433 (5432 is often taken by a native Postgres)
AVERON_DB_PORT=5433 docker compose up db -d     # PowerShell: $env:AVERON_DB_PORT = "5433"; docker compose up db -d
uv run pytest tests/ -v                          # all suites
uv run pytest tests/unit/ -v                     # unit only — no database needed
```

---

> The sections below are the original build log. Where they describe a mismatch or stub, check the roadmap tables above for the current state.

## Phase 0 — Environment & Repository Setup ✅ COMPLETE

### What was done

**Root config files:**
- [x] `pyproject.toml` — uv project, requires-python=">=3.13", deps: `google-genai>=0.8.0`, `langsmith>=0.2.0` (Langfuse removed)
- [x] `.env.example` — full env var template
- [x] `.gitignore` — comprehensive Python gitignore
- [x] `CLAUDE.md` — AI assistant context + 11 critical design rules
- [x] `Dockerfile` — multi-stage Python 3.13-slim + uv
- [x] `docker-compose.yml` — pgvector:pg16 + API service
- [x] `.github/workflows/ci.yml` — GitHub Actions CI (moved from `deploy/.github/` to repo root)

**`src/averon/` package:**
- [x] `config.py` — Pydantic Settings, all env vars, tier thresholds (500/5000), model aliases, LangSmith fields, `cors_allowed_origins`
- [x] `logging_config.py` — JSON structured logging
- [x] `db/__init__.py`, `db/pool.py` — AsyncConnectionPool (psycopg3), `get_connection()` context manager
- [x] `db/migrations/001_initial_schema.sql` — 11 tables: users, workflow_runs, tool_invocations, approval_requests, audit_logs, knowledge_documents, document_chunks (halfvec(768) + tsvector), enterprise_budgets, enterprise_vendors, purchase_orders, evaluation_runs

**`src/averon/api/`:**
- [x] `main.py` — FastAPI app factory, lifespan, CORS (env-driven `cors_allowed_origins`), RFC 7807 error handler
- [x] `middleware.py` — `verify_api_key()` Bearer auth dependency
- [x] `dependencies.py` — `DBConn`, `AppSettings`, `AuthToken` type aliases
- [x] `routes/health.py` — `GET /health` (liveness), `GET /ready` (readiness + DB check)
- [x] `routes/workflows.py`, `routes/approvals.py`, `routes/documents.py` — initial placeholders registered (workflows & approvals implemented in Phase 7; `documents.py` remains placeholder)

**`src/averon/schemas/`:** All Pydantic v2 models — `errors.py`, `request.py`, `plan.py`, `evidence.py`, `approval.py`, `decision.py`

**Other:**
- [x] `src/averon/tools/math_engine.py` — **FULLY IMPLEMENTED** (all arithmetic in Python Decimal)
- [x] `src/averon/verification/reliability_score.py` — **FULLY IMPLEMENTED** (`calculate_ers()`)

**`tests/unit/`:** `test_config.py` (4), `test_ers.py` (5), `test_health.py` (2), `test_math_engine.py` (9) — **20/20 passing**

### Verification results (Phase 0 sign-off)

```
uv sync                        ✅  177 packages resolved
uv run pytest tests/unit/      ✅  20 passed in 2.11s
uv run ruff check src/ tests/  ✅  All checks passed
GET /health                    ✅  {"status":"ok","service":"Averon","version":"0.1.0"}
```

---

## Phase 1 — Knowledge Documents & RAG Pipeline ✅ COMPLETE

### What was done

**Policy documents** in `data/policies/`:
- [x] `procurement_policy_v2.1.md` — ACTIVE policy (Tier 0: ≤$500, Tier 1: ≤$5,000, Tier 2: >$5,000 or PII)
- [x] `procurement_policy_v1.8.md` — SUPERSEDED (old Tier 1 threshold: $3,500) — triggers temporal conflict in Scenario 3
- [x] `it_saas_checklist.md` — IT Security checklist for SaaS/PII purchases
- [x] `preferred_vendors.csv` — 11 vendors (CDW Corp, Dell, MS, Google, AWS = PREFERRED; EuroMetric, Zoom, Slack, Adobe = APPROVED)
- [x] `hardware_cap_schedule.md` — Per-category caps (Peripherals $500, Monitors $1,500, Laptops $3,000, etc.)

**Retrieval pipeline** in `src/averon/retrieval/`:
- [x] `parser.py` — `DocumentParser.parse()` dispatches on extension: .md, .pdf (pymupdf4llm), .docx (python-docx), .csv (DictReader → text table)
- [x] `chunker.py` — `TextChunker.chunk()`: splits on ## headings, then word-window (max 400 tokens, 50 overlap)
- [x] `embedder.py` — `GeminiEmbeddingProvider.embed()` async batching via **`google-genai` SDK** (`from google import genai`, `genai.Client`, `client.models.embed_content`). `FakeEmbeddingProvider` for unit tests.
- [x] `store.py` — `HybridSearchStore`: upsert + SQL RRF hybrid search (pgvector HNSW + tsvector GIN). Uses psycopg3 cursor API (`async with conn.cursor() as cur`) and static SQL constants (no f-strings).
- [x] `crag.py` — `CRAGGrader.grade()`: LLM grades CORRECT/AMBIGUOUS/INCORRECT + regex temporal conflict detector

**Migration:** Added `UNIQUE INDEX document_chunks_doc_chunk_uniq` for ON CONFLICT upsert in `store.py`.

**`scripts/ingest.py`:** Full parse → chunk → embed → store pipeline, idempotent (registers the 5 initial policy files).

### Verification results (Phase 1 sign-off)

```
uv run ruff check src/averon/retrieval/ scripts/ingest.py  ✅  All checks passed
uv run pytest tests/unit/ -v -m unit                       ✅  20 passed
```

---

## Phase 2 — LLM Gateway & Provider Fallback ✅ COMPLETE

### What was done

**`src/averon/llm/gateway.py`** — `LLMGateway` class (full implementation):
- [x] `LLMGateway.complete()` — async call with LiteLLM `acompletion()`
- [x] Exponential backoff retries: 1s → 2s → 4s on `RateLimitError`, `ServiceUnavailableError`, `APIConnectionError`
- [x] Provider fallback: reasoning model exhausts retries → retry once on fast model. Verifier model (Gemini) is **never** used as a fallback.
- [x] Structured output: pass a Pydantic `BaseModel` class → get back a validated instance (JSON mode + `model_validate`)
- [x] Token accounting: returns `(result, prompt_tokens, completion_tokens)` tuple
- [x] `GatewayError` custom exception — raised when all retries and fallbacks exhausted
- [x] LangSmith tracing wrapper (`_trace`) activated in Phase 8 when `LANGSMITH_TRACING=true`

**`tests/unit/test_gateway.py`** — 8 unit tests (all LLM calls mocked):
- Plain text success, structured output success, retry on transient then success
- Fallback to fast after reasoning exhausted, verifier never as fallback
- GatewayError when all exhausted, non-JSON raises GatewayError, token counts returned

### Verification results (Phase 2 sign-off)

```
uv run pytest tests/unit/ -v -m unit  ✅  28 passed (8 new + 20 prior)
uv run ruff check src/ tests/         ✅  All checks passed
```

---

## Phase 3 — Tool Registry & External Integrations ✅ COMPLETE

### What was done

**`src/averon/tools/erp_db.py`** — `ERPDatabaseTools` class:
- [x] `lookup_vendor(vendor_name)` → `VendorRecord` dataclass (or `None` if not found)
- [x] `check_budget(cost_center)` → `BudgetRecord` dataclass with `available_usd` computed
- [x] `create_purchase_order(...)` — idempotent via `UNIQUE(idempotency_key)`; returns existing PO number if already exists
- [x] All SQL uses psycopg3 cursor API (`async with conn.cursor() as cur`), parameterized `%s` queries, no f-strings

**`src/averon/tools/fx_api.py`** — `FXAPIClient` class:
- [x] `get_rate(from_currency, to_currency)` — tries live `open.er-api.com` API first
- [x] Falls back to `SEEDED_FX_RATES` dict on API error; sets `degraded=True` in result
- [x] Same-currency (USD→USD) returns 1.0, no API call
- [x] Re-raises exception for unknown pairs with no seeded fallback

**`src/averon/tools/registry.py`** — `ToolRegistry` class:
- [x] `TOOL_CATALOG` — 5 tools: `lookup_vendor`, `check_budget`, `get_fx_rate`, `compute_total`, `create_purchase_order`
- [x] `catalog()` → list of `{name, description, risk_tier, args}` dicts (injected into planner prompt)
- [x] `is_mutating(name)` → `True` only for `create_purchase_order`
- [x] `call(tool_name, args, workflow_id="")` → `{"ok": bool, "data": ..., "degraded": bool}` dispatcher

**`src/averon/tools/notifier.py`** — Placeholder stub (`WebhookNotifier` not yet implemented).

**`scripts/seed_db.py`** — Seed demo ERP data:
- [x] 6 vendors: CDW Corp (PREFERRED), EuroMetric Software GmbH (APPROVED), Dell Technologies (PREFERRED), Microsoft Corporation (PREFERRED), Amazon Web Services (APPROVED), ShadowTech Industries (BLACKLISTED)
- [x] 6 budget cost centers: IT-HARDWARE ($28,000 available), SAAS-EU ($15,000 available), RESEARCH-AI ($50 available — intentionally tight), MARKETING, OPERATIONS, LEGAL
- [x] Idempotent: `ON CONFLICT DO UPDATE` — safe to re-run
- [x] **Verified live against Neon** (`gentle-pine-80854891`)

**Neon DB setup (live):**
- [x] Project: `gentle-pine-80854891`, org: `org-falling-recipe-60784980`, branch: `production`
- [x] pgvector, uuid-ossp, 11 tables applied via `scripts/migrate.py`
- [x] `.env` contains `NEON_DATABASE_URL` (direct) + `NEON_POOL_URL` (pooler)

**`tests/unit/test_tools.py`** — 13 unit tests (all DB/HTTP calls mocked):
- `test_lookup_vendor_found`, `test_lookup_vendor_not_found`
- `test_check_budget_available_usd`, `test_create_purchase_order_new`, `test_create_purchase_order_idempotent`
- `test_fx_same_currency`, `test_fx_live_rate_success`, `test_fx_fallback_on_api_error`, `test_fx_unknown_pair_raises`
- `test_registry_catalog_contains_all_tools`, `test_registry_is_mutating`, `test_registry_call_compute_total`, `test_registry_call_unknown_tool`

### Verification results (Phase 3 sign-off)

```
uv run pytest tests/unit/ -v -m unit  ✅  41 passed (13 new + 28 prior)
uv run ruff check src/ tests/         ✅  All checks passed
```

**Three demo scenarios seeded:**
- Scenario 1: `vendor='CDW Corp'`, `cost_center='IT-HARDWARE'` — $28,000 available, vendor PREFERRED
- Scenario 2: `vendor='EuroMetric Software GmbH'`, `cost_center='SAAS-EU'` — $15,000 available, DPA on file
- Scenario 3: `vendor='ShadowAI Labs'` — not in registry → lookup returns `None` → Tier 2 risk

---

## Phase 4 — Planner & Intent Extractor ⚠️ WIRING FIX NEEDED

### What was done

**`src/averon/planner/extractor.py`** — `IntentExtractor` class:
- [x] `extract(request: WorkflowRequest) → ExtractedRequest`
- [x] Prepends `[Department: X]` to user message when `request.department` is set
- [x] Post-extraction mandatory-field enforcement: checks `vendor_name`, `quantity`, `unit_price`, `cost_center`; appends missing ones to `missing_fields` and generates `clarification_questions` without duplicating what the LLM already flagged
- [x] ~~Known mismatch with `LLMGateway.complete()`~~ — **fixed in hardening Step 2**; `extract()` now returns `(ExtractedRequest, tokens)`.

**`src/averon/planner/dag_planner.py`** — `DAGPlanner` class:
- [x] `plan(request: ExtractedRequest) → ExecutionPlan`
- [x] Injects full tool catalog into user message (`TOOL CATALOG:` block + `PURCHASE REQUEST:` JSON)
- [x] Resets all step statuses to `PENDING` after LLM response
- [x] `_validate()` enforces: max 8 steps, allowlisted tools, valid `depends_on` refs, READ_ONLY before MUTATING (`PlannerError`)
- [x] ~~Known mismatch with `LLMGateway.complete()`~~ — **fixed in hardening Step 2**; `plan()` now returns `(ExecutionPlan, tokens)`. Step 3 added `check_complete()` and `default_plan()`.

**`tests/unit/test_planner.py`** — 12 unit tests (all pass with mocked `LLMGateway`):
- *IntentExtractor (5 tests):* happy path, missing fields auto-populated, no double-add, department prepended, `tier_fast` used
- *DAGPlanner (7 tests):* happy path, `tier_reasoning` used, tool catalog in message, unknown tool, bad dependency, >8 steps, READ_ONLY after MUTATING

---

## Phase 5 — LangGraph Orchestration ⚠️ WIRING FIX NEEDED

### What was done

**`src/averon/orchestration/state.py`** — `WorkflowState` TypedDict:
- [x] All shared state: `workflow_id`, `thread_id`, `raw_request`, `extracted_request`, `execution_plan`, `retrieval_results`, `tool_results`, `verification_report`, `risk_tier`, `risk_reasons`, `approval_id/decision/edited_args/reviewer_note`, `final_packet`, `terminal_status`, `total_tokens`, `error`

**`src/averon/orchestration/nodes.py`** — 8 node functions:
- [x] `intake_node`, `planner_node`, `retrieval_node`, `executor_node`, `verification_node`, `risk_node`, `post_approval_node`, `finalize_node`
- [x] ~~Known mismatches in `retrieval_node`, `executor_node` and `post_approval_node`~~ — **fixed in hardening Step 3**; Step 4 added `approval_gate_node`, Step 6 added `apply_edit_node`:
  - `retrieval_node` passes wrong args to `GeminiEmbeddingProvider(_settings)`, `HybridSearchStore(conn, embedder)`, `store.hybrid_search(query, top_k=5)`, and `CRAGGrader(_settings)`.
  - `executor_node` and `post_approval_node` call `_registry.call(step.tool_name, **step.args)` while `ToolRegistry.call()` expects `(tool_name, args: dict, workflow_id="")`.

**`src/averon/orchestration/graph.py`** — StateGraph assembly:
- [x] Conditional edge after `risk_node` — **now** Tier 0 → `post_approval_node`; Tier 1/2 → `approval_gate_node` (dynamic `interrupt()`); blacklisted vendor → `finalize_node`
- [x] `setup_checkpointer()` — rebuilt in hardening Step 1 (the original never attached the checkpointer and crashed at startup)

**`src/averon/approval/risk_engine.py`** — `RiskEngine.classify()` implemented (Tier 0/1/2 pure Python rules)

**`tests/unit/test_orchestration.py`** — 18 tests total (13 unmarked in `TestRiskEngine` + `TestRouting`, 5 marked `@pytest.mark.unit` for nodes)

---

## Phase 6 — Verification, Risk Engine & Security ✅ CORE / ⚠️ STUBS

### What was done

**`src/averon/verification/deterministic.py`** — `DeterministicVerifier`:
- [x] `verify_arithmetic(qty, price, fx_rate, reported_total)` — Decimal precision, ±0.01 tolerance
- [x] `verify_budget(available_usd, total_usd)` — Decimal comparison
- [x] `verify_schema(extracted)` — checks all 4 mandatory fields (`vendor_name`, `quantity`, `unit_price`, `cost_center`)
- [x] `run(extracted, tool_results, fx_rate)` — returns `DeterministicResult` (`math_ok`, `budget_ok`, `schema_ok`, `flags`, `all_pass`)

**`src/averon/verification/grounding.py`** — `GroundingVerifier`:
- [x] Calls `tier_verifier` (Gemini) to verify claims — cross-family only (Rule 5)
- [x] `_extract_claims_from_summary()` caps claims at 10
- [x] `verify(summary, policy_context)` returns `(supported_ratio, unsupported_claims)`; falls back to `(1.0, [])` on LLM error

**`src/averon/orchestration/nodes.py` & `graph.py`** — `verification_node` & hard-block:
- [x] Edge: `executor_node` → `verification_node` → `risk_node`
- [x] `risk_node` hard-blocks Tier 0 when `det_all_pass=False`
- [x] `finalize_node` feeds `det_all_pass` & `supported_claim_ratio` into `calculate_ers()`

**`src/averon/approval/approval_service.py`** — implemented in hardening Steps 5–6 (`open_request`, row-locked `decide`, `decided`).

**`tests/unit/test_verification.py`** — 21 unit tests (all pass)

---

## Phase 7 — React Frontend + FastAPI Routes ✅ COMPLETE

### What was done

**FastAPI routes:**
- [x] `src/averon/api/routes/workflows.py` — `POST /api/v1/workflows`, `GET /api/v1/workflows/{workflow_id}/status`, `GET /api/v1/workflows/{workflow_id}`
- [x] `src/averon/api/routes/approvals.py` — `POST /api/v1/approvals/{workflow_id}/approve` (optional `edited_args: {quantity}`), `POST /api/v1/approvals/{workflow_id}/reject`, `GET /api/v1/approvals/pending` (still a placeholder returning `pending: []`). Returns 409 when the workflow is not awaiting approval.
- [ ] `src/averon/api/routes/documents.py` — Placeholder router only (0 endpoints implemented)

**React frontend** (`frontend/`):
- [x] `src/api/client.ts` — native `fetch()` client for workflow/approval/readiness endpoints
- [x] `src/App.tsx` — 3-view router + plain CSS styling (`App.css`, `index.css`)
- [x] `src/pages/SubmitPage.tsx` — form + 3 demo quick-load buttons
- [x] `src/pages/StatusPage.tsx` — polls every 2.5s, shows status/risk chip
- [x] `src/pages/ApprovalPage.tsx` — approve/edit quantity/reject with notes
- [x] `src/components/DecisionPacket.tsx` — packet display with ERS bars
- [x] `public/_redirects` — Cloudflare Pages SPA routing

---

## Phase 8 — Evaluation, Observability & CI ⚠️ CODE WRITTEN (FIXES NEEDED)

### What was done

- [x] **`evals/procurebench/cases.json`** — 35 benchmark cases (`PB-01` through `PB-35`) using `input` & top-level `expected_*` schema keys
- [x] **`evals/run_eval.py`** & **`evals/ablations.py`** — Written & `ruff`-clean, but need field/import alignment before live execution (`evals/reports/` currently has no generated reports)
- [x] **`src/averon/llm/gateway.py`** — LangSmith `@traceable` wired conditionally via `LANGSMITH_TRACING=true`
- [x] **`src/averon/api/main.py`** — Calls `setup_checkpointer()` in lifespan
- [x] **`.github/workflows/ci.yml`** — Runs `ruff`, `mypy`, `pytest tests/unit/ -v -m unit`, and `npm run build` (`frontend/`) — note `mypy` currently fails CI without `continue-on-error: true`
- [x] **`.env.example`** — Added `LANGSMITH_*` variables

---

## Phase 9 — Docker, Deployment & Production Hardening ✅ READY TO DEPLOY

### What was done

- [x] **`Dockerfile`** — Multi-stage Python 3.13-slim image using `uv`, `--no-dev`, non-root `averon`, single Uvicorn worker
- [x] **`.dockerignore`** — Excludes `.venv`, caches, tests, docs, `frontend/` build artifacts, `.env`
- [x] **`docker-compose.yml`** — Local PostgreSQL 16 + `pgvector` and hot-reload API service
- [x] **`render.yaml`** — Render Blueprint specification (`free` plan, `oregon`, `/health`)
- [x] **`frontend/wrangler.toml`** — Cloudflare Pages config + SPA redirects
- [x] **`Docs/deployment.md`** — Production deployment runbook
- [x] **`frontend/src/api/client.ts` & `App.tsx`** — Cold-start `/ready` polling warmup banner

---

## Phase 10 — Demo Polish & Final Documentation ✅ COMPLETE

### What was done

- [x] **`scripts/demo.py`** — Colored CLI showcasing all 3 demo scenarios (`--scenario 1|2|3|all` works offline today; `--live` awaits Phase 4/5/8 wiring fixes)
- [x] **`Docs/demo_walkthrough.md`** — Presentation walkthrough, 3 scenario traces, examiner Q&A, code mapping
- [x] **`data/policies/budget_guide.md`** — Cost center budget management guide v2.1 (needs entry in `scripts/ingest.py` `DOCUMENT_REGISTRY` for ingestion)
- [x] **`frontend/src/pages/ApprovalPage.tsx`** — Added quantity modification input for Scenario 2 HITL edit flow
- [x] **Repo cleanup & Neon config:** Removed legacy empty files/dirs (`exceptions.py`, `logger.py`, `components/`, `configs/`, `pipelines/`); added Neon CLI config (`.neon`, `neon.ts`, root `package.json`)

---

## Original Verification Snapshot (2026-12-14, before hardening)

```
uv run ruff check src/ tests/ evals/ scripts/   ✅  All checks passed
uv run pytest tests/unit/ -v                    ✅  92 passed (every external seam mocked)
uv run mypy src/averon/ --ignore-missing-imports ❌  14 errors across 5 files
```

These numbers are kept for the record. The current snapshot and the open issue list are at the top of this file.

---

## Windows Dev Notes

- **psycopg3 async on Windows:** Requires `SelectorEventLoop` (not default `ProactorEventLoop`). `averon.api.main`, `scripts/migrate.py`, and `scripts/seed_db.py` set this policy on `win32`.
- **PowerShell:** Use `;` instead of `&&` to chain commands.
- **psycopg3 cursor API:** Always use `async with conn.cursor() as cur:`.

---

## Test Count Summary (2026-12-15)

| Suite | Files | Tests | Needs |
|---|---|---|---|
| `tests/unit/` | `test_binding`, `test_config`, `test_ers`, `test_gateway`, `test_health`, `test_math_engine`, `test_orchestration`, `test_planner`, `test_tools`, `test_verification`, `test_verification_step8` | 154 | nothing |
| `tests/integration/` | `test_db_setup`, `test_startup`, `test_purchase_orders` | 28 | local Postgres |
| `tests/workflow/` | `test_graph_execution`, `test_approval_flow`, `test_persistence`, `test_budget_and_edits`, `test_verification_flow`, `test_retrieval`, `test_limits_and_guard`, `test_evals` | 172 | local Postgres |
| `tests/security/` | `test_auth`, `test_network_guard`, `test_read_endpoints` | 111 | local Postgres |
| `tests/fault_injection/` | — | 0 | (planned) |
| **Total** | | **465** | |

Existing tests changed during hardening (none were loosened):
- `test_planner.py` — all tests now build a real `LLMGateway` and fake only the network call.
- `test_orchestration.py` — two node tests given realistic input; `test_tier_0_routes_to_finalize` → `test_tier_0_routes_to_po_node`; `test_edited_routes_to_post_approval` → `test_edited_routes_to_recheck`.
- `test_tools.py` — two mock-cursor PO tests removed and replaced by real-database tests in `tests/integration/test_purchase_orders.py`.
- `test_verification.py` (Step 8) — `test_verify_llm_error_returns_perfect_score` → `test_verify_llm_error_fails_closed` and `test_verify_empty_summary_skips_llm` now expect 0.0 instead of 1.0 (the fail-open behaviour was removed on purpose); `test_verification_node_happy_path` fakes the new synthesis step and asserts more.
- Workflow tests (Step 7) — decisions are applied as an authenticated test reviewer; the HTTP test client signs in as the FINANCE test user.
- `test_auth.py` (pre-Step-9 cleanup) — the hard-coded `test_route_inventory_is_exactly_what_we_protect` was replaced by `test_every_api_operation_requires_a_key`, which reads the operations from the running app, after auth moved onto the routers.
