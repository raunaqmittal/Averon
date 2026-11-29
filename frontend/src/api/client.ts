// All API calls to the FastAPI backend.
// VITE_API_URL is set at build time for production (Cloudflare Pages env var).
// In dev (npm run dev), leave it unset — Vite proxy or direct localhost:8000 is used.
const BASE = import.meta.env.VITE_API_URL ?? "";

/** Ping /ready until the backend wakes up from Render's 15-min sleep. */
export async function checkReady(): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/ready`, { signal: AbortSignal.timeout(5000) });
    return res.ok;
  } catch {
    return false;
  }
}

export async function submitWorkflow(text: string, department?: string) {
  const res = await fetch(`${BASE}/api/v1/workflows`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ request_text: text, department: department || null }),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function getWorkflowStatus(id: string) {
  const res = await fetch(`${BASE}/api/v1/workflows/${id}/status`);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function getWorkflowResult(id: string) {
  const res = await fetch(`${BASE}/api/v1/workflows/${id}`);
  if (res.status === 202) return null; // still running
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function approveWorkflow(id: string, edited_args?: object, note?: string) {
  const res = await fetch(`${BASE}/api/v1/approvals/${id}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ edited_args: edited_args ?? null, reviewer_note: note ?? null }),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

export async function rejectWorkflow(id: string, reason: string) {
  const res = await fetch(`${BASE}/api/v1/approvals/${id}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rejection_reason: reason }),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

