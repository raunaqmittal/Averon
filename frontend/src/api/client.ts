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

export function getKey(): string | null {
  return sessionStorage.getItem(KEY_NAME);
}

export function clearKey(): void {
  sessionStorage.removeItem(KEY_NAME);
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
  constructor(public status: number, message: string) {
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
  const key = options.key ?? getKey();
  const headers: Record<string, string> = { ...options.headers };
  if (key) headers["Authorization"] = `Bearer ${key}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    // Network failure — NOT a credentials problem, so the key is kept
    throw new ApiError(0, "Cannot reach the server. Check your connection and try again.");
  }

  const body = await res.json().catch(() => null);

  if (res.status === 401) {
    clearKey();
    onUnauthorized();
    throw new ApiError(401, "Your API key is missing or no longer valid. Please sign in again.");
  }
  if (!res.ok) throw new ApiError(res.status, messageFrom(res.status, body));

  return { status: res.status, body };
}

async function get<T>(path: string): Promise<T> {
  return (await send(path)).body as T;
}

// ---------------------------------------------------------------------------
// Sign-in
// ---------------------------------------------------------------------------

export type Role = "REQUESTER" | "REVIEWER";

/**
 * Which kind of user this key belongs to, found by asking for the reviewer inbox:
 * 200 → reviewer, 403 → signed in but not a reviewer. A 401 or a network/server
 * error is thrown, so a server problem is never mistaken for a requester or a bad key.
 */
export async function probeRole(key?: string): Promise<Role> {
  try {
    await send("/api/v1/approvals/pending", { key });
    return "REVIEWER";
  } catch (err) {
    if (err instanceof ApiError && err.status === 403) return "REQUESTER";
    throw err;
  }
}

/** Check the key with the server; store it only if the server accepts it. */
export async function signIn(key: string): Promise<Role> {
  const role = await probeRole(key.trim());
  sessionStorage.setItem(KEY_NAME, key.trim());
  return role;
}

// ---------------------------------------------------------------------------
// Health
// ---------------------------------------------------------------------------

/** Ping /ready until the backend wakes up from Render's 15-min sleep. */
export async function checkReady(): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/ready`, { signal: AbortSignal.timeout(5000) });
    return res.ok;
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
let pending: { form: string; key: string } | null = null;

export function idempotencyKeyFor(text: string, department: string): string {
  const form = JSON.stringify([text, department]);
  if (pending?.form !== form) pending = { form, key: crypto.randomUUID() };
  return pending.key;
}

export async function submitWorkflow(text: string, department?: string): Promise<string> {
  const key = idempotencyKeyFor(text, department ?? "");
  const { body } = await send("/api/v1/workflows", {
    method: "POST",
    headers: { "Idempotency-Key": key },
    body: { request_text: text, department: department || null },
  });
  pending = null; // accepted — the next submission is a new one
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

export interface WorkflowStatus {
  workflow_id: string;
  status: string;
  risk_tier: string | null;
  risk_reasons: string[];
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

export async function approveWorkflow(id: string, quantity?: number, note?: string) {
  await send(`/api/v1/approvals/${id}/approve`, {
    method: "POST",
    body: {
      edited_args: quantity === undefined ? null : { quantity },
      reviewer_note: note || null,
    },
  });
}

export async function rejectWorkflow(id: string, reason: string) {
  await send(`/api/v1/approvals/${id}/reject`, {
    method: "POST",
    body: { rejection_reason: reason },
  });
}
