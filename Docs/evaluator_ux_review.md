# Averon evaluator experience and API review

> **This is the plan, written before the work.** It was carried out in Phases 1 to 4, so "today" below means the old version of the site. For the result, see [progress.md](progress.md).

17 December 2026 · Source revision `b647a23` · Confirmed experience goals · Proposed design and delivery plan

**The evaluator should be able to open one link, understand a real procurement decision and inspect the evidence without help.** Today the link opens a password field. Even after sign-in, the most convincing evidence of the agent's work stays inside the API response.

**Updated direction** — Build one live workspace with editable requests, optional guidance, separate demo actors and private synthetic budgets. [Walk through the proposed experience](#recommended-experience-for-submission) · [API and isolation plan](#live-demo-architecture-and-api-changes) · [Delivery and acceptance tests](#delivery-plan-and-acceptance-criteria) · [Independent reviews](#independent-review-of-the-existing-ui)

## What I checked

- Read the eight React pages, shared components, styles, API client, all 12 application routes, workflow persistence, risk and approval logic, policies, test coverage and deployment notes.
- The [public page](https://averon-7vl.pages.dev/) and its JS and CSS returned HTTP 200. The deployed script contained the expected Render URL and screen text. Its bundle hash differs from the local build. The stylesheet filename matched.
- Exercised the existing local production frontend in headless Chrome with synthetic API replies. Checked desktop at 1366 × 840, selected tablet views at 768 × 840 and mobile at 390 × 844. Tested navigation, submission, polling, a reviewer editing quantity, reload and a failed trace request. These checks measure frontend behavior only. They do not validate live authentication, cloud latency or a real approval.
- Live outcomes below come from [the December 16 deployment record](progress.md#step-16-phase-3--deployed-and-verified-2026-12-16). No production workflow, budget change or model call was made for this review. No usability study or full accessibility audit was performed.

## What the evaluator sees today

![Desktop entry screen with an API key field as the only way forward](evaluator-review/entry1366.png)

The first paragraph explains where a key is stored. The evaluator still needs to know what Averon does, how to get access, which request to try, and what a successful run looks like. All three examples sit behind the key.

| Moment | Current behavior and consequence | Recommended change |
|---|---|---|
| Open the link | The warning, two product names and API connection banner precede any explanation. The sign-in form occupies most of the content width. | Lead with Averon, one sentence and one worked purchase. Make the first example editable and runnable immediately. Keep staff access secondary. Keep a concise synthetic-data notice. |
| Sign in | A requester signs in through an expected 403 from the reviewer inbox. A manager and finance user both appear as “reviewer”. Everyone lands on Submit. | Return exact role and capabilities. Show the current identity and a relevant first action. Keep the selected request in view when switching demo roles. |
| Write a request | The form asks for optional department. The required cost center must be embedded in prose. The two fields have zero associated labels in Chrome. A one-character request can reach the API. | Connect labels, trim and validate 10–4,000 characters, and show a short example and approved center codes. Explain vendor, item, quantity, unit price, currency and center in the form. |
| Choose a demo | “Tier 2 HITL” assumes prior knowledge. “Multi-Fault Rejection” sounds automatic even though Finance decides. No manager example. | Use outcome-oriented names, expected checks and one recommended start. Describe live outcomes as conditional. |
| Wait for the agent | A UUID and “checks again every 2.5s” dominate. The deployment record shows a 27-second automatic run. Tool history is saved when the graph stops. | Show the request summary, elapsed time, and what the service is checking. Use a real stage only when the server supplies it. Never advance a fake progress bar. |
| Clarify | Missing fields and questions appear, but the original form is gone. Re-entry uses another submission. | Offer **Complete missing details** with the user's draft prefilled. Explain that submitting creates a new request. Preserve the earlier record. |
| Wait for approval | The requester sees no next action beyond Refresh. A reviewer may be sent to an empty inbox for their own request or the wrong tier. | State who must act, why, and whether an order exists. Offer the authorized demo role switch on the current request. Refresh on focus and periodically while visible. |
| Review | Quantity 20 can change to 15, but the previous dollar total remains on screen. Approve and Reject both say “Processing…” during either action. | Separate actions. Show a server-calculated comparison and any need for renewed approval. Keep the rejection reason with Reject. Reconcile an uncertain response before accepting a retry. |
| Read a result | Status, tier and sometimes reasons repeat. The PO sits below technical identifiers. Policy excerpts, verification flags and the original quantity are absent. | Lead with outcome, amount and PO or reason. Show the evidence and edits next. Place detailed trace, identifiers and score formula in expandable sections. |
| Return later | Reloading an open request returned to Submit. View, filter, offset and selected review exist only in React state. | Give each view a URL. Preserve filters, support Back and restore the authorized request after sign-in. Keep credentials and raw prompts out of URLs. |

### Browser evidence

| Screen at 390px | Document width | Effect |
|---|---:|---|
| Signed out | 390px | Fits |
| Submit, running, paused and completed | 466px | Navigation falls outside the viewport |
| My requests | 570px | Status and actions require horizontal travel |
| Approval inbox | 596px | The Review control is off-screen |
| Reviewer decision, statistics and policies | 460px | Header and some content overflow |

![The reviewer header occupies 316px on a phone and the inbox action falls outside the viewport](evaluator-review/inbox390.png)

The reviewer header alone took **316px** of 844px. The title cannot wrap, the header remains a row and the navigation wraps inside the remaining space. Seven-column tables have no phone layout. See [App.css](../frontend/src/App.css#L14), [InboxPage](../frontend/src/pages/InboxPage.tsx#L26) and [RequestsPage](../frontend/src/pages/RequestsPage.tsx#L46).

Use a compact mobile header with a labeled menu. Render request and approval rows as stacked summaries with a visible action. Stack field labels and values. Wrap long IDs and policy excerpts. On desktop, keep the tables and right-align amounts using tabular numerals.

Current white button text has calculated contrast ratios of 4.47 to 1 for Submit, 2.54 to 1 for Approve and 3.76 to 1 for Reject. Target at least 4.5 to 1 for normal text. Add visible keyboard focus, descriptive row actions, status announcements and field-linked errors. Verify keyboard operation, narrow layouts and zoom.

### Most valuable evidence currently hidden

![Desktop result with duplicated status and score bars, without the supplied policy evidence](evaluator-review/result1366.png)

In the local check, a completed packet included a policy excerpt and a rationale. Neither appeared. The [packet schema](../src/averon/schemas/decision.py#L82) already carries enough data to improve [DecisionPacket](../frontend/src/components/DecisionPacket.tsx#L65).

| Existing information | Present it as |
|---|---|
| `approval_mode`, `po_number`, `total_usd` | “Approved automatically · $380.00 · Order PO-…” or “Rejected by Finance · No order created” when the role is known |
| `verification.math_verified`, `budget_sufficient`, `schema_valid` | A check list with passed, failed and unavailable states. Show the calculated line and explicit currency. |
| `policy_citations` | Document title, version, section and expandable excerpt. Label retrieved passages as evidence. They do not prove every policy rule was enforced. |
| `verification.supported_claims`, `total_claims`, `unsupported_claims`, `flags` | “4 of 5 claims supported” with the exception visible. Keep unchecked or disputed statements separate from the decision. Do not present a raw model rationale as verified fact. |
| `human_edited`, `original_quantity`, `original_total_usd`, `reviewer_note` | “Finance changed 20 seats to 15” with both amounts, when confirmed by the audit record. |
| Trace steps, events and actors | “Vendor found”, “Budget checked”, “Finance approved”, “Budget reserved”. Show FX source and fallback status. Keep technical step IDs available on demand. |
| `ers` and component scores | Explain the execution checks behind the score. A high score can accompany a correct rejection. Avoid interpreting it as a probability of approval or factual accuracy. |

## Endpoint review

Paths below use the `/api/v1` prefix except the two health probes. Retain the existing routes and preserve their access checks. The smallest useful changes are additive.

| Current endpoint | Finding | Proposed change |
|---|---|---|
| `GET /health` | Liveness only. | Keep for hosting. No need to show infrastructure details to visitors. |
| `GET /ready` | Verifies the database. The UI starts sign-in independently. After 20 failed checks it says to wait but stops retrying. | Show a retry button, let the example work immediately, and clear stale banners on recovery. Use a real deadline since each probe can also take five seconds. |
| `POST /workflows` | Accepts a request and returns 202. The rate check runs before duplicate lookup. A lost response at the limit can produce 429 on safe retry. The ID key is held in memory. | Resolve same-user retries before charging new work. Preserve the pending key through uncertain delivery. Return a safe retry time on 429. Validate inputs server-side. |
| `GET /workflows` | Paged with status filter. Rows lack an item summary and PO. Multiple similar demos are hard to distinguish. | Add a short item description, cost center and PO number when present. Preserve current owner filtering. |
| `GET /workflows/{id}/status` | Only status, tier and reasons. Reasons are read from the approval row, which can describe the pre-edit request. | Include a safe summary, required role, actor eligibility, due time and whether a packet exists. Prefer final reasons when available. Keep this poll cheap. |
| `GET /workflows/{id}` | Returns the final packet or 202 whenever absent. A crashed workflow can be FAILED forever without a packet. | Treat status as authoritative. Distinguish terminal failure without a packet from ongoing work. Type the packet in TypeScript and document the response in the API schema. |
| `GET /workflows/{id}/trace` | Useful redacted tool and audit data, no live stage stream. In Chrome a simulated trace 500 hid a valid completed packet and status. | Render status immediately. Load packet and trace independently, each with its own retry. Preserve field allowlists. Report a successful lookup with no matching vendor as “Vendor not found”. |
| `GET /workflows/stats` | Global reviewer totals. Time includes human waiting for resumed requests. Token accounting omits verification calls. | Label elapsed time and partial token counts honestly. Keep workspace metrics separate from benchmark scores and private sessions. |
| `GET /approvals/pending` | Returns only eligible work. Also used to discover role, downloading the queue unnecessarily. The decision screen requires an in-memory inbox item. | Use a dedicated identity endpoint. Restore a review by ID from the eligible inbox initially. Add a dedicated review read only if needed. |
| `POST /approvals/{id}/approve` | Records APPROVED or EDITED. A recheck can require a second reviewer or fail to create an order. | Keep legacy decision status. Return explicit `decision` and resulting `workflow_status`. Link through to the true outcome and reconcile timeouts or 409s. |
| `POST /approvals/{id}/reject` | A reason is required. The frontend trims for emptiness, the server only checks length. | Trim on the server and enforce 1–1,000 characters. Show the recorded reason, next action and absence of a PO. |
| `GET /documents` | Metadata only. No readable policy text from this page. | Link packet excerpts to the matching document version first. Add a protected version-specific section read only if full policy browsing is needed. |

Source references include the [client](../frontend/src/api/client.ts), [status page](../frontend/src/pages/StatusPage.tsx#L23), [workflow routes](../src/averon/api/routes/workflows.py), [approval routes](../src/averon/api/routes/approvals.py), [workflow storage](../src/averon/db/workflow_store.py) and [approval service](../src/averon/approval/approval_service.py).

## Recommended experience for submission

**Confirmed brief** — The evaluator receives only the public link. They can enter without a supplied key, edit examples, submit their own synthetic purchase, act as demo reviewers, and inspect real AI execution and outcomes. One visitor can play several roles inside one isolated workspace. Provider usage must be bounded. Guidance must be optional.

**Recommendation** — Put the evaluator directly into the purchase workspace. One composer, one workflow engine, one set of screens. “Guide me” adds hints to the real workflow. Turning it off keeps the same draft, request ID, role and history. Never precompute an answer from a selected example. A separate read-only sample may help during downtime, but it must be labeled as a sample and never replace a failed live result.

### First minute

| Moment | What the evaluator sees | What Averon does |
|---|---|---|
| Open the link | **Averon** · Purchase requests. “See how a purchase gets checked and approved.” An editable request is already visible, with **Start blank**, **Examples** and a small **Guide me** toggle. | Serve the editor immediately from static assets. Warm the backend separately. No model calls on load. No key prompt. |
| Edit or explore | “Buy 3 monitors at $400 each from Dell Technologies for the design team. Cost center MARKETING.” Show the vendor, unit, currency and center tips. Allow replacement of every word. | This is a draft. Keep it intact across warm-up and retry. Changing examples asks before discarding edits. Only explicit submission runs AI. |
| Run | **Submit for review** with synthetic-data notice, remaining runs and honest service status. | Establish or resume a private session, apply limits and create the real workflow with one retry key. Use the regular authenticated workflow API. |
| Inspect progress | The purchase stays in view. A compact activity list explains what is known and what is pending. | Report actual saved milestones. Until available, show elapsed time and “Checking your request”. Allow navigation away and return. |
| Decide | Normally “Manager review needed · $1,200 · No order yet”. A single action **Review as Manager** stays on this request. | Read the required role from the server. Switch to a separate demo manager identity, reload the authorized record and show the actual findings, including warnings. |
| Compare and act | **Approve**, **Change quantity** or **Reject**. Changing three to two shows $1,200 original and $800 proposed. Rejection asks for a reason. | Preview uses existing server math. Actual approval rechecks the workflow. Handle a new approval requirement or a failed reservation honestly. |
| Inspect proof | Outcome, amount, order reference or reason, verification exceptions and policy sources. Secondary actions **View activity**, **Back to requester** and **Try another request**. | Display recorded data. Show the reviewer action separately from the final order. An approval does not guarantee issuance. |

The monitor example extends [ProcureBench PB-16](../evals/procurebench/cases.json#L154). Both amounts are within the [$1,500 monitor cap](../data/policies/hardware_cap_schedule.md#L17) and normally require manager review. The earlier $570 mouse example exceeds the $500 peripherals cap. Keep it out of the recommended path. Real model or policy outcomes can vary. If a visitor edits the scenario, guidance follows the returned state.

### Screen hierarchy

- **New request** opens first. Compact wordmark, current demo role, usage and help at the top. Primary navigation includes Requests, Review and Policies. Put statistics and technical explanations under a secondary menu. Keep staff key sign-in separate.
- **Desktop** uses a wide editable request alongside a narrow “What will be checked” column. After submission the side column becomes the real checks. Anchor the result in one purchase summary with a clear decision, tabular amounts and a visually distinct before/after comparison.
- **Phone** uses a short, collapsible header. Show the request, current action and status before optional details. Stack the review comparison and convert rows into labeled summaries. Keep the primary action reachable without horizontal scrolling.
- **Visual language** keeps navy headings, a warm neutral canvas, one high-contrast action color and small, consistent icons. Reserve green, amber and red for outcomes with text labels. Use one type family and restrained motion only when actual state changes. Avoid a full-screen tour, dashboard of empty counters or generic AI illustration.
- **Explain in context** — “Why a manager?” expands the rule, vendor status and total. “What did the AI do?” distinguishes model extraction and verification from Python arithmetic, risk rules and the human decision. Provide safe plan summaries and citations. Keep private prompts, model internals and credentials out of the activity view.

### Editable examples

| Example | What it demonstrates | Useful next action |
|---|---|---|
| **Manager review** · 3 Dell monitors × $400 · MARKETING | Human approval and changes on the same screen | Try 2 units, preview, then approve or reject freely |
| **Small office purchase** · 4 mice from CDW Corp × $95 · IT-HARDWARE | $380 may qualify for automatic approval when all checks pass | Inspect the matched vendor and evidence |
| **Finance review** · 20 EuroMetric seats × €450 · SAAS-EU · handles employee personal data | Recorded FX rate, data sensitivity and Finance authority | Compare 20 and 15 seats at the same rate |
| **Unregistered supplier** · $3,200 ShadowAI Labs retainer · RESEARCH-AI | Unknown vendor and insufficient budget | Review the blockers and enter an independent rejection reason. Claim an obsolete-policy conflict only if detected |
| **Custom request** · blank editor | Real extraction, missing details, custom amounts and alternative outcomes | Offer vendor and center suggestions without forcing a template |

Show three examples initially, with more in the examples menu. The guide never clicks an approval, pretends a stage completed, overrides input or consumes runs automatically. Offer the same review actions for a custom request. An unknown vendor may be reviewed, but approval cannot register that vendor or guarantee a PO.

## Live demo architecture and API changes

### One workspace per visitor

Use the current FastAPI, LangGraph, PostgreSQL and React application. Isolate demo activity with a durable session ID on the server. A workspace is the data visible to one demo session. Ordinary API-key users remain in their existing environment. Avoid a separate demo workflow engine or a new database per visitor.

- **Create on intent.** Opening the page displays the editor. Start a session on the first deliberate entry into live work. A submit made during startup keeps the draft and waits for session confirmation. Never auto-run sample text on page load.
- **Three synthetic actors.** Each session owns a distinct Requester, Manager and Finance identity. Only its Requester submits. Manager and Finance decide only requests their existing role can handle. A role change selects a different server-bound identity, never upgrades the requester or accepts an arbitrary user ID. No demo Admin. One visitor plays both sides for evaluation. This demonstrates the approval mechanics without claiming two different humans signed off.
- **Scope every read and write.** Add nullable demo ownership to users and workflows in an additive migration. Derive scope from the authenticated actor. Match it before requester ownership or reviewer privileges, including for staff. Lists, stats, detail, status, traces, approval reads, preview and decisions must agree. Apply the same condition inside the decision lock. Use generic not-found responses across workspaces. Follow [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html).
- **Isolate money and orders.** Share the synthetic vendor directory and public policy corpus read-only. Create a private budget ledger keyed by demo session and cost center using the original seed allocations, spent amounts and starting reservations. Never clone the current depleted balances or reset shared tables. Existing order rows may be scoped through their owning workflow. Keep insertion, private reservation and audit atomic. Clearly identify demo receipts. No external purchase is placed.
- **Carry identity through background execution.** [The runner](../src/averon/orchestration/runner.py#L35) currently initializes the graph user ID to null. Bind scope from the persisted workflow at start, resume and restart. Use it for both budget lookup and final reservation. Never take scope from a model or request text. Missing scope on a demo run must stop the operation. A pooled connection or expired browser cannot change which budget it uses.
- **End access cleanly.** Use a short-lived opaque credential, hashed server-side, held only for this tab and never placed in links or logs. Revoke it on explicit exit and enforce expiry on the server. Cancel stale UI requests on role change and load the same authorized route again. An expired demo never inherits staff access. See [OWASP's session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html).
- **Be honest about retention.** Expiry stops access. It cannot delete the [append-only audit](../src/averon/db/migrations/002_persistence.sql#L21). Minimize demo audit payloads before writing, disable raw demo tracing, and define bounded retention for drafts, checkpoints, orders and personal inputs before public launch. Avoid promising instant erasure. Set a storage ceiling and fail closed on new sessions when capacity runs out.

### Minimum contract to add

| Proposed operation | Behavior | Checks |
|---|---|---|
| `POST /demo/sessions` | Public bootstrap only. Return short-lived demo token, expiry, requester identity and remaining capacity. Never return permanent keys. | Explicitly register this single exception alongside health in [the route inventory](../tests/security/test_auth.py#L67). Bound issuance. No role, user or workspace supplied by caller. No LLM calls. |
| `GET /api/v1/me` | Active role, safe label, permitted actions, demo roles, expiry and quota summary. | Replace [inbox probing](../frontend/src/api/client.ts#L111). Refresh usage after a submission or rate limit. Staff receive no demo switch. |
| `POST /api/v1/demo/role` | Select an allowed role within this demo. Return the new identity and invalidate the previous active credential. | Demo-only. Audit the switch, clear stale responses and recheck request access. A switch never records an approval. |
| `DELETE /api/v1/demo/session` | End the demo session and clear local session state. | Revoke access for all its actors. Leave historical records isolated. |
| `POST /api/v1/approvals/{id}/preview` | Quantity only. Return original and proposed totals, original currency, recorded FX and warnings. | Same scope, authority and input bounds as approval. No writes, live model calls or second FX fetch. Revalidate on commit. |

Extend existing endpoints instead of adding separate demo copies. Return `required_role`, `can_review`, `due_at`, `has_packet`, safe summary and observed `stage` in status. Distinguish permission to switch from permission to decide. Store a small review summary when paused. Show citations and verification findings before approval. Return both the decision and resulting workflow status after approval or rejection. Use a safe, read-only list of synthetic vendor names and center codes for the editor, without contact addresses or global balances.

Keep the current polling architecture initially. The [workflow store](../src/averon/db/workflow_store.py#L61) records details at pause or completion. If specific live stages are shown, persist a small stage marker only at real transitions. During rechecks distinguish first pass from the repeat. Expose only safe plan step names and dependencies. Never expose raw checkpoints, prompts or private model reasoning.

### Suggested usage policy for the first deployment

These numbers are proposed defaults for a short evaluation. Confirm against actual model quotas and test traffic before enabling the public link.

| Control | Initial proposal |
|---|---|
| Visitor access | 60-minute session. Show remaining time and warn before expiry. Keep a server-side limit on session creation and a separate limit per network source, with care for shared campus networks. |
| Live work | Five new runs and two edit rechecks per session across all roles. One active run at a time per session. Paused requests release their execution slot. Preserve the existing staff limits separately. |
| Shared capacity | Start with two active demo executions across the deployment. Set deployment-wide hourly and daily ceilings based on the lowest available model and embedding capacity. Keep headroom for resumes. Disable new demo work if caps are unset or reached. |
| Accounting | Admit work atomically with quota reservation and idempotency. Count retries, schema re-asks, fallbacks, embeddings and edit verification against provider ceilings. Show user-facing runs separately from provider requests. Enforce the configured token budget rather than relying on the incomplete reporting counter. |
| Exhaustion | Return 429 with retry time when known. Preserve the draft, history and read access. Permit rejection and other actions needing no provider work. Check recheck capacity before recording an edit. Never replay a decision blindly. |

The three-role demo must share a single allowance. Creating another session cannot reset deployment limits. Reuse the existing request key on uncertain retries, including after reload. The [live record](progress.md#step-16-phase-1b2--neon-set-up-and-first-live-validation-2026-12-16) estimates 6,000–7,000 tokens for a typical completed run. Five such submissions could consume roughly 30,000–35,000 tokens before edits and retries. The allowance limits exposure and does not guarantee that many runs at all times. See [OWASP API resource limits](https://owasp.org/API-Security/editions/2023/en/0xa4-unrestricted-resource-consumption/).

## Backend issues that can undermine the demo

| Priority | Observed or inferred from source | Decision before implementation |
|---|---|---|
| Critical for live testing | [Last deployment](progress.md#step-16-phase-3--deployed-and-verified-2026-12-16) recorded about $482 remaining in SAAS-EU. [Seeding](../scripts/seed_db.py#L85) overwrites reservations across centers while prior orders remain. | Verify private capacity before a live edit. Use isolated demo funds for every public run. Do not reset shared budgets between visits. |
| Critical for access | Reviewers see all requests and global metrics. Actor identity and same-user restrictions are applied server-side. | Preserve authorization and row locks. A public reviewer role requires real data isolation. |
| High | An unregistered vendor can reach Finance, but [order binding](../src/averon/tools/registry.py#L125) cannot create its PO. An approval can still fail if funds have changed. | Surface blocking reasons before confirmation. Never imply that Finance can override missing vendor records. Keep the transactional budget and vendor checks at order time. |
| High | A [vendor lookup](../src/averon/tools/erp_db.py#L74) selects one substring match. Missing and ambiguous matches deserve different treatment. The intake model permits non-positive numeric fields. | Prefer an exact normalized match, clarify ambiguous inputs and require valid positive amounts before planning. An unknown currency must stay unknown in the UI. |
| High | [Approval expiry](../src/averon/approval/approval_service.py#L80) is displayed but not enforced. The [risk engine](../src/averon/approval/risk_engine.py) lacks hardware category and foreign currency inputs for two published rules. | Reconcile the rule set and tests with policy. Until then label deadlines as targets and state the limits of rule coverage. |
| Medium | [Tool scoring](../src/averon/orchestration/nodes.py#L560) counts successful fallback tools as successes, while the scoring description specifies a penalty. The schema component uses the completeness check. | Define what each score actually measures, align tests and labels, and surface degraded FX separately. Never claim “100% accurate”. |
| Medium | [Request schema](../src/averon/schemas/request.py#L33) accepts an attachment but submission forwards only text and department. Policy Q&A and vendor onboarding are not complete separate flows. | Keep the demo explicitly about a single purchase. Reject unsupported attachments clearly or remove that advertised input until implemented. |
| Medium | The synthetic-data warning is not a filter. Requests are recorded in an append-only audit, model processing and tracing are enabled in the deployment configuration. | State the data boundary before typing. Avoid raw traces or arbitrary text in public examples. Restrict free-text length and minimize stored drafts. |

## Delivery plan and acceptance criteria

Sequence by demonstrable behavior. The public demo stays disabled until isolation, quotas and the full requester-to-reviewer path work together. Keep authenticated staff access and existing tests throughout.

| Phase | Deliverable and code areas | Acceptance test |
|---|---|---|
| 1 · Isolated workflow | Add session, actor and budget scope to migrations, [authentication](../src/averon/api/middleware.py), [workflow storage](../src/averon/db/workflow_store.py), [approvals](../src/averon/approval/approval_service.py), [runner](../src/averon/orchestration/runner.py), [tool binding](../src/averon/tools/registry.py) and [ERP](../src/averon/tools/erp_db.py). Enforce provider limits before exposure. | Two sessions plus a staff user submit the same scenario. Only the owning session sees its result and budget change. Cross-session ID reads, decisions, previews, traces, list totals and stats reveal nothing. Recheck after restart. |
| 2 · Link to first request | Add the public entry, role-aware navigation, identity, usage and expiry in [App](../frontend/src/App.tsx), [client](../frontend/src/api/client.ts), [Submit](../frontend/src/pages/SubmitPage.tsx) and [styles](../frontend/src/App.css). Associate labels and errors. Use a stable request URL. | Fresh tab needs no key. Edit the suggested purchase, browse policies and return with the draft intact. Start blank and submit a different request. A slow submit preserves its exact payload and key. No model calls before explicit submission. |
| 3 · Decision and handoff | Extend [status](../frontend/src/pages/StatusPage.tsx), [inbox](../frontend/src/pages/InboxPage.tsx) and [review](../frontend/src/pages/ApprovalPage.tsx). Implement same-request role switch, scoped quantity preview, clear outcomes and recovery. | Submit three monitors, switch to Manager, preview two, approve and return as Requester. Exactly one $800 synthetic order and one $800 reservation when checks pass. A separate rejection creates neither. A manager cannot decide Finance work. |
| 4 · Evidence and guidance | Improve [DecisionPacket](../frontend/src/components/DecisionPacket.tsx), [TraceView](../frontend/src/components/TraceView.tsx) and [policies](../frontend/src/pages/PoliciesPage.tsx). Add real stage markers, check explanations, disputed claims, edit history and a dismissible guide driven by server state. | A new visitor can say what changed, why, who decided, which policy informed it and whether an order exists. The same experience works on an unexpected route such as clarification or a failed verifier. |
| 5 · Submission sign-off | Extend [auth coverage](../tests/security/test_auth.py), [read isolation](../tests/security/test_read_endpoints.py), [workflow tests](../tests/workflow/test_budget_and_edits.py) and [client tests](../frontend/src/api/client.test.ts). Add offline browser tests. Update the README and demo instructions after deployed validation. | Check in a fresh browser and on a phone. Run a controlled live smoke test with synthetic data and record date, outcomes and actual provider usage. Run the full benchmark separately. |

### Release checks for failures that evaluators will notice

- [ ] Signed-out, cold start and offline. The editor stays usable. A stalled connection offers Retry. A labeled sample is optional. Never claim a live run finished without confirmation.
- [ ] No credential handout or raw key in the bundle. End the session and verify the old credential fails. Refresh restores the same authorized view. No old records appear in a new workspace.
- [ ] A requester cannot approve as themselves. Switching demo actor retains the selected request and visibly identifies the new role. Regular users have no demo role override. Switch attempts never change the decision.
- [ ] A quantity edit that raises the tier waits for the correct reviewer. The preview itself creates no order or audit decision. A stale review after another decision cannot approve a newly reopened revision. Use a matching approval revision on preview and decision.
- [ ] If status, packet or trace fails independently, keep the known workflow ID and valid sections. Avoid claiming that polling continues after it stops. On 409 re-read the outcome and disable stale actions. Use 429 retry timing and preserve edits.
- [ ] A lost response followed by reload and retry creates at most one run, order and reservation. Clarification opens a prefilled correction and explains when it consumes another run.
- [ ] Changing roles never restores capacity. Opening several tabs cannot bypass global limits. Disabled or exhausted AI still permits access to prior results and appropriate non-AI actions.
- [ ] Keyboard and zoom work. At 360, 390, 768 and 1366px the current actor, amount and primary action are reachable. No page-wide horizontal scroll. Screen readers receive status and error updates.
- [ ] Record separately what ran with synthetic responses, real providers and the offline benchmark. Never present the 32/35 offline result as live model accuracy.

### Deliberate scope limits

Keep the current stack, poll with bounded retries and reuse the existing decision packet. Defer streaming, a new dashboard, a new UI framework, document uploads and a full policy browser until the core experience passes. The first milestone is one private, live, end-to-end request, including an edit and independently inspectable evidence.

## Independent review of the existing UI

Two independent reviewers examined the current frontend. The design reviewer assessed source and 15 screenshots. The browser reviewer exercised the local build using synthetic API responses in Chrome. The manual heuristic assessment totals **19/40** for a first-time evaluator. This is a design judgment about the current screens, separate from model accuracy and measured task success.

**Keep** the plain-language editor, editable examples, clear “No purchase order exists yet” message and inspectable audit history. The review actions are recognizably about procurement. The opening key form could belong to any API console.

**Where people lose the thread.** A newcomer stops at the key. A phone user can miss Review completely. A keyboard user encounters fields without associated labels and no announced updates. A reviewer must interpret six navigation actions, seven table columns and nine purchase fields before making a decision. The strongest teaching moment is watching a quantity edit change the cost and rerun the checks. End with the decision and its evidence while the purchase is still in view.

| Heuristic | Score / 4 | Most useful improvement |
|---|---:|---|
| Visibility of status | 2 | Show capacity, actual activity and recovery when checking stops |
| Match to real work | 2 | Use familiar purchase names and conditional outcomes |
| User control | 1 | Keep the same request through role switching, Back and refresh |
| Consistency | 3 | Associate labels, announce updates and distinguish risk from rejection |
| Error prevention | 2 | Isolate sessions, preview changes, explain live data use and validate input |
| Recognition | 2 | Expose navigation, policy evidence and original values |
| Flexibility | 2 | Support one-link access, editable examples and independent use |
| Visual hierarchy | 2 | Lead with the purchase, decision and order consequence |
| Recovery | 2 | Preserve drafts and separate packet errors from trace errors |
| Contextual help | 1 | Explain missing details and what evidence means at the point of use |

### Additional browser findings

| Test | Reproduced behavior | Release consequence |
|---|---|---|
| Edited example | The changed text reached the synthetic API. Selecting another example during a pending POST changed the displayed draft. Navigating to Policies lost edits. | Keep the submitted snapshot distinct from any new draft. Protect edited text when changing examples. |
| Mobile action locations | On a 390px viewport navigation began at x367, Open at x526 and Review at x541. The policy table reached x454. | Check the positions of actual actions, even when a card appears to fit. |
| Trace error after completion | A trace 500 left the earlier RUNNING label and polling promise visible. No further poll arrived in the next 2.7 seconds. Refresh recovered the result. | Render status and packet independently. Keep the accepted ID visible even if the first status request fails. |
| Throttled submission | A 429 with a 27-second retry header re-enabled Submit immediately. The error remained after choosing another example. | Display a session-wide retry time from a response field accessible to the browser. Separate quota notices from form errors. |
| Conflicting decisions | A 409 re-enabled both decision buttons. Approval remained available when the checks failed to load. | Reconcile the latest review revision before allowing action. Make unavailable evidence explicit. Block approval if required checks cannot be confirmed. |

The Impeccable detector and history utilities were unavailable. The findings use direct inspection, layout measurements and injected API failures. The independent browser review saw no uncaught page exceptions. The tested larger layouts did not exhibit the phone overflow.
