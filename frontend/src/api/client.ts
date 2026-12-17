// All API calls to the FastAPI backend go through send() below, which adds the
// Bearer key and turns error responses into ApiError with a safe message.
//
// VITE_API_URL is set at build time for production (Cloudflare Pages env var).
// In dev (npm run dev) leave it unset — the Vite proxy forwards to localhost:8000.
const BASE = import.meta.env.VITE_API_URL ?? "";

// ---------------------------------------------------------------------------
// API key — kept in sessionStorage only (gone when the tab closes), never logged
// ---------------------------------------------------------------------------
const KEY_NAME = "averon_api_key";

const PENDING = "averon_pending";
let requests = new AbortController();

export function getKey(): string | null {
  return sessionStorage.getItem(KEY_NAME);
}

function useKey(key: string | null) {
  requests.abort();
  requests = new AbortController();
  if (key) sessionStorage.setItem(KEY_NAME, key);
  else sessionStorage.removeItem(KEY_NAME);
}

export function clearKey(): void {
  useKey(null);
  sessionStorage.removeItem(PENDING);
}

// Called whenever the server answers 401, so the app can return to the sign-in page.
let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler;
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

/** status 0 = the server could not be reached at all. */
export class ApiError extends Error {
  constructor(public status: number, message: string, public retryAfter?: number) {
    super(message);
  }
}

/** The text to show a user for any thrown value. */
export function errorMessage(err: unknown): string {
  return err instanceof ApiError ? err.message : "Something went wrong. Please try again.";
}

// The backend's error body: {error_code, message, details, trace_id}.
// For a validation error, details lists {field, problem}.
function messageFrom(status: number, body: unknown): string {
  const b = (body ?? {}) as { message?: unknown; details?: unknown };
  let message = typeof b.message === "string" ? b.message : `Request failed (${status}).`;
  if (status === 422 && Array.isArray(b.details)) {
    const problems = b.details.map((d) => `${d.field}: ${d.problem}`).join("; ");
    if (problems) message = `${message} ${problems}`;
  }
  return message;
}

// ---------------------------------------------------------------------------
// The one place that talks to the network
// ---------------------------------------------------------------------------

interface SendOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  key?: string | null; // only sign-in passes a key that is not stored yet
}

async function send(path: string, options: SendOptions = {}) {
  const key = options.key === undefined ? getKey() : options.key;
  const current = requests.signal;
  const headers: Record<string, string> = { ...options.headers };
  if (key) headers["Authorization"] = `Bearer ${key}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: options.method ?? "GET",
      signal: AbortSignal.any([current, AbortSignal.timeout(options.method ? 120000 : 30000)]),
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    // Network failure — NOT a credentials problem, so the key is kept
    throw new ApiError(0, "Cannot reach the server. Check your connection and try again.");
  }

  const body = await res.json().catch(() => null);

  if (current.aborted) throw new ApiError(0, "Session changed.");
  if (res.status === 401) {
    if (key && key === getKey()) {
      clearKey();
      onUnauthorized();
    }
    throw new ApiError(401, "Your credentials have expired or are invalid. Please sign in again.");
  }
  if (!res.ok) {
    const retry = Number(res.headers?.get("Retry-After"));
    throw new ApiError(res.status, messageFrom(res.status, body), retry > 0 ? retry : undefined);
  }
  if (body === null && res.status !== 204) {
    throw new ApiError(0, "No confirmation received. Reconnect and try again.");
  }

  return { status: res.status, body };
}

async function get<T>(path: string): Promise<T> {
  return (await send(path)).body as T;
}

// ---------------------------------------------------------------------------
// Sign-in
// ---------------------------------------------------------------------------

export type DemoRole = "REQUESTER" | "MANAGER" | "FINANCE";

export interface Identity {
  is_demo: boolean;
  role: DemoRole | "ADMIN";
  user_id: string;
  label: string;
  roles: DemoRole[];
  can_submit: boolean;
  can_review: boolean;
  expires_at?: string;
  runs_remaining?: number;
  edits_remaining?: number;
}

export async function getIdentity(key?: string): Promise<Identity> {
  return (await send("/api/v1/me", { key })).body;
}

export async function signIn(key: string): Promise<Identity> {
  const user = await getIdentity(key.trim());
  if (user.is_demo) throw new ApiError(403, "Use a staff API key to sign in here.");
  useKey(key.trim());
  return user;
}

function acceptDemo({ token, ...user }: Identity & { token: string }): Identity {
  if (!token || !user.is_demo) throw new ApiError(0, "Demo access could not be confirmed.");
  useKey(token);
  return user;
}

export async function startDemo() {
  try {
    return acceptDemo((await send("/demo/sessions", { method: "POST", key: null })).body);
  } catch (err) {
    // Our own 503 means the demo is off. A sleeping host's 503 has no message of ours.
    if (err instanceof ApiError && err.message === "Demo sessions are disabled.") {
      throw new ApiError(403, "The public demo is switched off at the moment. Your draft is kept. Staff can still sign in.");
    }
    throw err;
  }
}

export async function switchRole(role: DemoRole) {
  const { body } = await send("/api/v1/demo/role", { method: "POST", body: { role } });
  return acceptDemo(body);
}

export async function endDemo() {
  await send("/api/v1/demo/session", { method: "DELETE" });
  clearKey();
}

/** Replace the demo with a fresh one. If none can be started, the current one is kept. */
export async function restartDemo() {
  const old = getKey();
  const user = await startDemo();
  sessionStorage.removeItem(PENDING);
  // If this fails, the old demo simply expires
  await send("/api/v1/demo/session", { method: "DELETE", key: old }).catch(() => {});
  return user;
}

// ---------------------------------------------------------------------------
// Health
// ---------------------------------------------------------------------------

/** Ping /ready until the backend wakes up from Render's 15-min sleep. */
export async function checkReady(): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/ready`, { signal: AbortSignal.timeout(5000) });
    return res.ok && res.headers.get("content-type")?.includes("application/json") === true;
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------------------
// Submitting a request
// ---------------------------------------------------------------------------

// One Idempotency-Key per logical submission: the same text + department keeps the
// same key, so a retry or a double click returns the original workflow. A changed
// form, or a finished submission, gets a new key.
export function pendingRequest(): { form: string; key: string } | null {
  return JSON.parse(sessionStorage.getItem(PENDING) ?? "null");
}

export function idempotencyKeyFor(text: string, department: string): string {
  const form = JSON.stringify([text, department]);
  const pending = pendingRequest();
  if (pending?.form === form) return pending.key;
  const key = crypto.randomUUID();
  sessionStorage.setItem(PENDING, JSON.stringify({ form, key }));
  return key;
}

export async function submitWorkflow(text: string, department?: string): Promise<string> {
  const key = idempotencyKeyFor(text, department ?? "");
  const { body } = await send("/api/v1/workflows", {
    method: "POST",
    headers: { "Idempotency-Key": key },
    body: { request_text: text, department: department || null },
  });
  if (!body.workflow_id) throw new ApiError(0, "No confirmation received. Retry this request.");
  if (pendingRequest()?.key === key) sessionStorage.removeItem(PENDING);
  return body.workflow_id; // the original workflow if this key was already used
}

// ---------------------------------------------------------------------------
// Reading workflows
// ---------------------------------------------------------------------------

export interface WorkflowSummary {
  workflow_id: string;
  status: string;
  risk_tier: string | null;
  vendor_name: string | null;
  total_usd: string | null;
  ers: number | null;
  created_at: string;
  item_description: string | null;
  cost_center: string | null;
  po_number: string | null;
}

export interface WorkflowPage {
  total: number;
  limit: number;
  offset: number;
  items: WorkflowSummary[];
}

export function listWorkflows(status: string, limit: number, offset: number) {
  const filter = status ? `&status=${encodeURIComponent(status)}` : "";
  return get<WorkflowPage>(`/api/v1/workflows?limit=${limit}&offset=${offset}${filter}`);
}

export type Stage = "READ" | "PLAN" | "POLICY" | "CHECKS" | "VERIFY" | "DECIDE";

export interface WorkflowStatus {
  workflow_id: string;
  status: string;
  risk_tier: string | null;
  risk_reasons: string[];
  // The final values, or the extracted request while there is no packet yet.
  summary: {
    item_description: string | null;
    vendor_name: string | null;
    quantity: number | null;
    unit_price: number | null;
    currency: string | null;
    cost_center: string | null;
    total_usd: string | null;
  };
  // Set while a decision is open. `revision` goes back with a preview or decision.
  approval: { required_role: string; due_at: string; revision: string; can_review: boolean } | null;
  decision: { decision: "APPROVED" | "EDITED" | "REJECTED" | "EXPIRED"; reviewer_role: string | null } | null;
  po_number: string | null;
  has_packet: boolean;
  running_for_s: number | null;
  stage: Stage | null; // the step running now, or null when it is not known
  request_text: string | null; // only for the person who wrote it
}

export function getWorkflowStatus(id: string) {
  return get<WorkflowStatus>(`/api/v1/workflows/${id}/status`);
}

/** The final decision packet, or null while there is none (running or awaiting approval). */
export async function getWorkflowResult(id: string): Promise<Record<string, unknown> | null> {
  const { status, body } = await send(`/api/v1/workflows/${id}`);
  return status === 202 ? null : body;
}

export interface TraceStep {
  step_id: string;
  tool_name: string;
  status: string;
  attempt: number;
  args: Record<string, unknown>;
  result: Record<string, unknown>;
  error: string | null;
}

export interface TraceEvent {
  event: string;
  actor: string;
  details: Record<string, unknown>;
  at: string;
}

export interface Trace {
  workflow_id: string;
  status: string;
  failure_reason: string | null;
  steps: TraceStep[];
  events: TraceEvent[];
}

export function getWorkflowTrace(id: string) {
  return get<Trace>(`/api/v1/workflows/${id}/trace`);
}

/** What was verified and which policy passages were used. Available before a decision. */
export interface Evidence {
  claims: string[];
  verification: {
    math_verified: boolean;
    budget_sufficient: boolean | null;
    schema_valid: boolean;
    all_citations_valid: boolean; // every claim confirmed and none contradicts the checks
    total_claims: number;
    supported_claims: number;
    unsupported_claims: string[];
    flags: string[];
  } | null;
  policy_citations: { doc_key: string; doc_version: string; section_heading: string | null; excerpt: string }[];
}

export function getEvidence(id: string) {
  return get<Evidence>(`/api/v1/workflows/${id}/evidence`);
}

export interface Stats {
  total_runs: number;
  by_status: Record<string, number>;
  by_risk_tier: Record<string, number>;
  ers: { average: number | null; runs_measured: number };
  latency_ms: { average: number | null; runs_measured: number };
  tokens: { total: number | null; runs_measured: number };
}

export function getStats() {
  return get<Stats>("/api/v1/workflows/stats");
}

export interface PolicyDocument {
  doc_key: string;
  title: string;
  doc_type: string;
  version: string;
  status: string;
  effective_date: string | null;
  chunks: number;
}

export async function listDocuments() {
  return (await get<{ documents: PolicyDocument[] }>("/api/v1/documents")).documents;
}

/** The stored sections of one policy, as the agent searches them. */
export async function readDocument(doc: PolicyDocument) {
  return (await get<{ sections: string[] }>(`/api/v1/documents/${doc.doc_key}/${doc.version}/text`)).sections;
}

/** Names a requester can use. No contact details or balances. */
export interface Directory {
  suppliers: { name: string; status: string }[];
  cost_centers: { code: string; department: string }[];
}

export function getDirectory() {
  return get<Directory>("/api/v1/documents/directory");
}

// ---------------------------------------------------------------------------
// Approvals (reviewers)
// ---------------------------------------------------------------------------

export interface PendingApproval {
  workflow_id: string;
  required_role: string;
  risk_tier: string | null;
  vendor_name: string | null;
  cost_center: string | null;
  amount_usd: string | null;
  risk_reasons: string[];
  item_description: string | null;
  quantity: number | null;
  unit_price: number | null;
  currency: string | null;
  requested_at: string;
  expires_at: string;
}

export async function listPendingApprovals() {
  return (await get<{ pending: PendingApproval[] }>("/api/v1/approvals/pending")).pending;
}

/** Totals for another quantity, calculated by the server. Writes nothing. */
export interface Preview {
  original: { quantity: number | null; total_usd: string | null };
  proposed: { quantity: number; total_usd: string | null };
  fx_rate: number | null;
  needs_new_approval: boolean;
  warnings: string[];
}

export async function previewQuantity(id: string, quantity: number, revision: string): Promise<Preview> {
  return (await send(`/api/v1/approvals/${id}/preview`, {
    method: "POST", body: { quantity, revision },
  })).body;
}

/** What happened after a decision: an approval does not always create an order. */
export interface Decided {
  decision: string;
  workflow_status: string;
}

export async function approveWorkflow(
  id: string, quantity?: number, note?: string, revision?: string,
): Promise<Decided> {
  return (await send(`/api/v1/approvals/${id}/approve`, {
    method: "POST",
    body: {
      edited_args: quantity === undefined ? null : { quantity },
      reviewer_note: note || null,
      revision,
    },
  })).body;
}

export async function rejectWorkflow(id: string, reason: string, revision?: string): Promise<Decided> {
  return (await send(`/api/v1/approvals/${id}/reject`, {
    method: "POST",
    body: { rejection_reason: reason, revision },
  })).body;
}
