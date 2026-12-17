// Tests for the API client: authentication, role detection, error handling and
// idempotent submission. fetch and sessionStorage are replaced — nothing leaves this process.
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiError, approveWorkflow, clearKey, errorMessage, getKey, getWorkflowResult,
  getWorkflowStatus, idempotencyKeyFor, listWorkflows, getIdentity, previewQuantity, rejectWorkflow,
  setUnauthorizedHandler, signIn, submitWorkflow, startDemo, switchRole, endDemo,
} from "./client";

const KEY = "test-key-finance-xxxxxxxxxxxxxxxxxxxxxxxx";

const stored = new Map<string, string>();
vi.stubGlobal("sessionStorage", {
  getItem: (name: string) => stored.get(name) ?? null,
  setItem: (name: string, value: string) => stored.set(name, value),
  removeItem: (name: string) => stored.delete(name),
});

const fetchMock = vi.fn();
vi.stubGlobal("fetch", fetchMock);
const onUnauthorized = vi.fn();

/** A server response with a JSON body. */
function reply(status: number, body: unknown) {
  return { status, ok: status >= 200 && status < 300, json: async () => body };
}

/** The backend's standard error body. */
function errorReply(status: number, message: string, details: unknown = null) {
  return reply(status, { error_code: "X", message, details, trace_id: null });
}

/** The (url, options) of the n-th fetch call. */
function call(n = 0): { url: string; method: string; headers: Record<string, string>; body: any } {
  const [url, init] = fetchMock.mock.calls[n];
  return { url, method: init.method, headers: init.headers,
           body: init.body === undefined ? undefined : JSON.parse(init.body) };
}

async function failure(promise: Promise<unknown>): Promise<ApiError> {
  const err = await promise.then(() => null, (e) => e);
  expect(err).toBeInstanceOf(ApiError);
  return err;
}

beforeEach(() => {
  stored.clear();
  fetchMock.mockReset();
  onUnauthorized.mockReset();
  setUnauthorizedHandler(onUnauthorized);
});

describe("authentication", () => {
  it("sends the stored key as a Bearer header, and nowhere else", async () => {
    stored.set("averon_api_key", KEY);
    fetchMock.mockResolvedValue(reply(200, { status: "RUNNING" }));

    await getWorkflowStatus("abc");

    expect(call().headers["Authorization"]).toBe(`Bearer ${KEY}`);
    expect(call().url).toBe("/api/v1/workflows/abc/status");
    expect(JSON.stringify(fetchMock.mock.calls[0]).split(KEY).length).toBe(2); // exactly once
  });

  it("sends no Authorization header when there is no key", async () => {
    fetchMock.mockResolvedValue(reply(200, {}));
    await getWorkflowStatus("abc");
    expect(call().headers).not.toHaveProperty("Authorization");
  });

  it("a 401 removes the key and tells the app to show sign-in", async () => {
    stored.set("averon_api_key", KEY);
    fetchMock.mockResolvedValue(errorReply(401, "Invalid or missing API key."));

    const err = await failure(getWorkflowStatus("abc"));

    expect(err.status).toBe(401);
    expect(getKey()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("a 403 keeps the session and shows the server's message", async () => {
    stored.set("averon_api_key", KEY);
    fetchMock.mockResolvedValue(errorReply(403, "This request needs FINANCE approval."));

    const err = await failure(approveWorkflow("abc"));

    expect(err.status).toBe(403);
    expect(err.message).toBe("This request needs FINANCE approval.");
    expect(getKey()).toBe(KEY);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("clearKey signs out", () => {
    stored.set("averon_api_key", KEY);
    clearKey();
    expect(getKey()).toBeNull();
  });
});

describe("sign-in and role detection", () => {
  const staff = { role: "FINANCE", is_demo: false, user_id: "staff", can_review: true };
  const demo = { is_demo: true, user_id: "one", token: "first", role: "REQUESTER" };

  it("checks a trimmed staff key with /me without probing the inbox", async () => {
    fetchMock.mockResolvedValue(reply(200, staff));
    expect(await signIn(`  ${KEY}  `)).toEqual(staff);
    expect(call().url).toBe("/api/v1/me");
    expect(call().headers["Authorization"]).toBe(`Bearer ${KEY}`);
    expect(getKey()).toBe(KEY);
  });

  it("bootstraps without a key, rotates the bearer on switch and revokes it on exit", async () => {
    fetchMock.mockResolvedValueOnce(reply(201, demo))
      .mockResolvedValueOnce(reply(200, { ...demo, token: "second", user_id: "two", role: "MANAGER" }))
      .mockResolvedValueOnce(reply(204, null));
    const me = await startDemo();
    expect(me).not.toHaveProperty("token");
    expect(call()).toMatchObject({ url: "/demo/sessions", method: "POST", headers: {} });
    expect((await switchRole("MANAGER")).user_id).toBe("two");
    expect(call(1)).toMatchObject({ url: "/api/v1/demo/role", method: "POST",
      body: { role: "MANAGER" }, headers: { Authorization: "Bearer first" } });
    await endDemo();
    expect(call(2)).toMatchObject({ url: "/api/v1/demo/session", method: "DELETE",
      headers: { Authorization: "Bearer second" } });
    expect(getKey()).toBeNull();
  });

  it("says the demo is switched off instead of reporting a lost connection", async () => {
    fetchMock.mockResolvedValueOnce(errorReply(503, "Demo sessions are disabled."));
    const err = await failure(startDemo());
    expect(err.status).toBe(403);                       // not a connection problem
    expect(err.message).toContain("switched off");
    expect(getKey()).toBeNull();
  });

  it("never logs out the new actor on a stale 401", async () => {
    fetchMock.mockResolvedValueOnce(reply(201, demo));
    await startDemo();
    let finish!: (r: unknown) => void;
    fetchMock.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce(reply(200, { ...demo, role: "FINANCE", token: "next" }));
    const old = getIdentity().catch(() => null);
    await switchRole("FINANCE");
    finish(errorReply(401, "Stale"));
    await old;
    expect(getKey()).toBe("next");
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("keeps an active session on failed rotation and reports retry timing", async () => {
    fetchMock.mockResolvedValueOnce(reply(201, demo)).mockResolvedValueOnce({
      ...errorReply(429, "Busy"), headers: new Headers({ "Retry-After": "5" }),
    });
    await startDemo();
    expect(await failure(switchRole("MANAGER"))).toMatchObject({ status: 429, retryAfter: 5 });
    expect(getKey()).toBe("first");
  });

  it("401 means a bad key: nothing is stored", async () => {
    fetchMock.mockResolvedValue(errorReply(401, "Invalid or missing API key."));

    expect((await failure(signIn("wrong-key"))).status).toBe(401);
    expect(getKey()).toBeNull();
  });

  it.each([500, 502, 503])("a %i server error is not treated as a role or a bad key", async (status) => {
    fetchMock.mockResolvedValue(errorReply(status, "An unexpected error occurred."));

    const err = await failure(signIn(KEY));

    expect(err.status).toBe(status);
    expect(getKey()).toBeNull();          // not stored, because it was never confirmed
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("a network failure during a re-check keeps the stored key", async () => {
    stored.set("averon_api_key", KEY);
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));

    const err = await failure(getIdentity());

    expect(err.status).toBe(0);
    expect(err.message).toMatch(/Cannot reach the server/);
    expect(getKey()).toBe(KEY);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});

describe("error messages", () => {
  it("uses the server's safe message, never the raw body", async () => {
    fetchMock.mockResolvedValue(errorReply(429, "Rate limit reached (5 requests per hour, 20 per day). Try again later."));

    const err = await failure(submitWorkflow("Order 4 mice at $95 each", "IT"));

    expect(err.status).toBe(429);
    expect(err.message).toBe("Rate limit reached (5 requests per hour, 20 per day). Try again later.");
    expect(err.message).not.toContain("error_code");
  });

  it("adds the field problems of a validation error", async () => {
    fetchMock.mockResolvedValue(errorReply(422, "Request validation failed.", [
      { field: "body.request_text", problem: "String should have at least 10 characters" },
    ]));

    const err = await failure(submitWorkflow("short"));

    expect(err.message).toBe(
      "Request validation failed. body.request_text: String should have at least 10 characters"
    );
  });

  it("copes with an error that is not JSON", async () => {
    fetchMock.mockResolvedValue({
      status: 502, ok: false, json: async () => { throw new SyntaxError("not json"); },
    });

    const err = await failure(getWorkflowStatus("abc"));

    expect(err.status).toBe(502);
    expect(err.message).toBe("Request failed (502).");
  });

  it("gives a plain message for anything that is not an ApiError", () => {
    expect(errorMessage(new TypeError("x is undefined"))).toBe("Something went wrong. Please try again.");
    expect(errorMessage(new ApiError(409, "Workflow is not awaiting approval."))).toBe(
      "Workflow is not awaiting approval."
    );
  });
});

describe("submitting a request", () => {
  const text = "Order 4 Logitech mice at $95 each from CDW Corp.";

  it("reuses one Idempotency-Key when the same form is retried after a failure", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    fetchMock.mockResolvedValueOnce(reply(202, { workflow_id: "wf-1", status: "RUNNING" }));

    await failure(submitWorkflow(text, "IT"));
    expect(await submitWorkflow(text, "IT")).toBe("wf-1");

    const first = call(0).headers["Idempotency-Key"];
    expect(first).toMatch(/^[0-9a-f-]{36}$/);
    expect(call(1).headers["Idempotency-Key"]).toBe(first);
    expect(call(1).body).toEqual({ request_text: text, department: "IT" });
  });

  it("persists an uncertain request across reload and clears it at logout", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await failure(submitWorkflow(text, "IT"));
    vi.resetModules();
    const reloaded = await import("./client");
    const first = call().headers["Idempotency-Key"];
    expect(reloaded.idempotencyKeyFor(text, "IT")).toBe(first);
    reloaded.clearKey();
    expect(reloaded.idempotencyKeyFor(text, "IT")).not.toBe(first);
  });

  it("uses a new key after a successful submission, and when the form changes", async () => {
    fetchMock.mockResolvedValue(reply(202, { workflow_id: "wf-1", status: "RUNNING" }));

    await submitWorkflow(text, "IT");
    await submitWorkflow(text, "IT");                 // a second, separate submission
    expect(call(1).headers["Idempotency-Key"]).not.toBe(call(0).headers["Idempotency-Key"]);

    const before = idempotencyKeyFor(text, "IT");
    expect(idempotencyKeyFor(text, "IT")).toBe(before);           // unchanged form
    expect(idempotencyKeyFor(text + " Urgent.", "IT")).not.toBe(before);
    expect(idempotencyKeyFor(text, "Finance")).not.toBe(before);
  });

  it("returns the original workflow when the server reports a duplicate", async () => {
    fetchMock.mockResolvedValue(reply(202, { workflow_id: "wf-original", status: "DUPLICATE" }));
    expect(await submitWorkflow(text)).toBe("wf-original");
    expect(call().body.department).toBeNull();
  });
});

describe("reading and deciding", () => {
  it("a 202 from the detail route means there is no packet yet", async () => {
    fetchMock.mockResolvedValueOnce(errorReply(202, "Workflow has not finished yet."));
    expect(await getWorkflowResult("abc")).toBeNull();

    fetchMock.mockResolvedValueOnce(reply(200, { status: "COMPLETED", po_number: "PO-2026-0891" }));
    expect(await getWorkflowResult("abc")).toEqual({ status: "COMPLETED", po_number: "PO-2026-0891" });
  });

  it("builds the list query with paging and an encoded status", async () => {
    fetchMock.mockResolvedValue(reply(200, { total: 0, limit: 20, offset: 40, items: [] }));

    await listWorkflows("AWAITING_APPROVAL", 20, 40);
    await listWorkflows("", 20, 0);

    expect(call(0).url).toBe("/api/v1/workflows?limit=20&offset=40&status=AWAITING_APPROVAL");
    expect(call(1).url).toBe("/api/v1/workflows?limit=20&offset=0");
  });

  it("sends only a quantity edit, a note or a reason when deciding", async () => {
    fetchMock.mockResolvedValue(reply(200, { status: "APPROVED" }));

    await approveWorkflow("abc");
    await approveWorkflow("abc", 15, "reduced to 15 seats");
    await rejectWorkflow("abc", "not needed");

    expect(call(0).body).toEqual({ edited_args: null, reviewer_note: null });
    expect(call(1).body).toEqual({ edited_args: { quantity: 15 }, reviewer_note: "reduced to 15 seats" });
    expect(call(2).url).toBe("/api/v1/approvals/abc/reject");
    expect(call(2).body).toEqual({ rejection_reason: "not needed" });
  });

  it("ties a preview and a decision to the revision on screen, and returns the real outcome", async () => {
    fetchMock.mockResolvedValue(reply(200, { decision: "EDITED", workflow_status: "AWAITING_APPROVAL" }));

    await previewQuantity("abc", 2, "rev-1");
    const done = await approveWorkflow("abc", 60, "", "rev-1");
    await rejectWorkflow("abc", "no", "rev-1");

    expect(call(0)).toMatchObject({ url: "/api/v1/approvals/abc/preview", method: "POST",
                                    body: { quantity: 2, revision: "rev-1" } });
    expect(call(1).body).toMatchObject({ edited_args: { quantity: 60 }, revision: "rev-1" });
    expect(call(2).body).toMatchObject({ revision: "rev-1" });
    expect(done.workflow_status).toBe("AWAITING_APPROVAL"); // approved, yet no order
  });
});
