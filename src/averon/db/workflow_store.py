"""
Durable workflow records (workflow_runs, tool_invocations) — raw psycopg3 SQL.

The LangGraph checkpoint holds the full working state of a workflow.
workflow_runs is its durable summary: what the API, the reviewer inbox and
purchase_orders (foreign key) rely on.

  create_run()   before the graph starts — every later insert needs this row
  sync_run()     after the graph stops — ONE transaction for status, tools,
                 approval request and audit rows (all or nothing)
  mark_failed()  when the graph raised

Read side (for the UI): list_runs(), get_trace(), get_stats(). These never return the
stored `error` column or a tool's raw error text (safe_tool_error), and a trace shows
only allow-listed fields (_pick).
"""

import re

from psycopg import AsyncCursor
from psycopg.types.json import Jsonb

from averon.approval.approval_service import ApprovalService
from averon.config import get_settings
from averon.db import demo
from averon.db.audit import write_audit
from averon.db.pool import get_connection

_approvals = ApprovalService()


async def workflow_owner(cur: AsyncCursor, workflow_id: str) -> tuple[str | None, str | None]:
    """Resolve the scope from the persisted run, including after a checkpoint resume."""
    await cur.execute(
        """SELECT w.user_id::text, w.demo_session_id::text, u.demo_session_id::text
           FROM workflow_runs w LEFT JOIN users u ON u.id=w.user_id
           WHERE w.id=%s FOR SHARE OF w""", (workflow_id,),
    )
    row = await cur.fetchone()
    if not row:
        raise LookupError("Missing workflow")
    if row[1] != row[2]:
        raise ValueError("Inconsistent workflow ownership")
    return row[0], row[1]


async def create_run(
    workflow_id: str, raw_request: str, idempotency_key: str, user_id: str | None = None,
    demo_session_id: str | None = None, generation: int = 0,
) -> str:
    """
    Insert the workflow_runs row (status RUNNING).
    Returns the id of the workflow that owns this idempotency key — a different id
    than `workflow_id` means this was a duplicate submit and nothing was inserted.
    """
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        if user_id:
            if demo_session_id:
                await demo.lock_admission(cur)
                await demo.check_actor(cur, demo_session_id, user_id, generation)
            # Serialize retries and staff rate checks even across API processes.
            await cur.execute(
                """SELECT role FROM users WHERE id=%s AND is_active
                   AND demo_session_id IS NOT DISTINCT FROM %s::uuid FOR UPDATE""",
                (user_id, demo_session_id),
            )
            actor = await cur.fetchone()
            if not actor or (demo_session_id and actor[0] != "REQUESTER"):
                raise demo.SessionEnded
            await cur.execute(
                """SELECT id FROM workflow_runs WHERE idempotency_key=%s AND user_id=%s
                   AND demo_session_id IS NOT DISTINCT FROM %s::uuid""",
                (idempotency_key, user_id, demo_session_id),
            )
            previous = await cur.fetchone()
            if previous:
                return str(previous[0])
            if demo_session_id:
                await demo.admit(cur, demo_session_id)
            else:
                settings = get_settings()
                hour, day = await count_recent_runs(cur, user_id)
                if hour >= settings.max_workflows_per_hour or day >= settings.max_workflows_per_day:
                    raise demo.UsageLimit(
                        f"Rate limit reached ({settings.max_workflows_per_hour} requests per hour, "
                        f"{settings.max_workflows_per_day} per day). Try again later."
                    )
        await cur.execute(
            """
            INSERT INTO workflow_runs
                (id, thread_id, idempotency_key, raw_request, user_id, demo_session_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING id
            """,
            (workflow_id, workflow_id, idempotency_key, raw_request, user_id, demo_session_id),
        )
        if await cur.fetchone() is None:
            await cur.execute(
                """SELECT id FROM workflow_runs WHERE idempotency_key=%s
                   AND user_id IS NOT DISTINCT FROM %s::uuid
                   AND demo_session_id IS NOT DISTINCT FROM %s::uuid""",
                (idempotency_key, user_id, demo_session_id),
            )
            existing = await cur.fetchone()
            if not existing:
                raise ValueError("Idempotency key belongs to another owner")
            return str(existing[0])

        await write_audit(
            cur, workflow_id, "USER", "WORKFLOW_SUBMITTED",
            {} if demo_session_id else {"request": raw_request},
            actor_id=user_id,
        )
        return workflow_id


async def sync_run(workflow_id: str, state: dict, paused: bool) -> str:
    """
    Copy the outcome of a stopped workflow into the database. Returns the new status.
    Safe to call twice: if the status is already recorded, nothing is written.
    """
    status = "AWAITING_APPROVAL" if paused else state.get("terminal_status")
    if status is None:
        raise ValueError(f"Workflow {workflow_id} has not stopped — nothing to record")

    packet = state.get("final_packet") or {}
    results = state.get("tool_results") or {}
    errors = [r["error"] for r in results.values() if not r.get("ok") and r.get("error")]

    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await cur.execute(
            "SELECT status FROM workflow_runs WHERE id = %s FOR UPDATE", (workflow_id,)
        )
        row = await cur.fetchone()
        if row is None:
            raise LookupError(f"No workflow_runs row for workflow {workflow_id}")
        if row[0] == status:
            return status

        await cur.execute(
            """
            UPDATE workflow_runs
            SET status = %s, risk_tier = %s, extracted_json = %s, plan_json = %s,
                final_packet_json = %s, ers_score = %s, total_tokens = %s, error = %s,
                latency_ms = (EXTRACT(EPOCH FROM (NOW() - created_at)) * 1000)::int,
                updated_at = NOW()
            WHERE id = %s
            """,
            (
                status,
                state.get("risk_tier"),
                Jsonb(state.get("extracted_request")),
                Jsonb(state.get("execution_plan")),
                Jsonb(packet or None),
                (packet.get("ers") or {}).get("composite"),
                state.get("total_tokens"),
                "; ".join(errors)[:1000] if status == "FAILED" else None,
                workflow_id,
            ),
        )

        # One row per tool step. A step already recorded is only touched (and audited
        # again) if its result changed — i.e. it was re-run after a reviewer edit.
        for step in (state.get("execution_plan") or {}).get("steps", []):
            result = results.get(step["step_id"])
            if result is None:
                continue
            if not result.get("ok"):
                tool_status = "FAILED"
            else:
                tool_status = "DEGRADED" if result.get("degraded") else "SUCCESS"
            await cur.execute(
                """
                INSERT INTO tool_invocations
                    (workflow_id, step_id, tool_name, args_json, result_json, status)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (workflow_id, step_id) DO UPDATE
                    SET args_json = EXCLUDED.args_json, result_json = EXCLUDED.result_json,
                        status = EXCLUDED.status, attempt_num = tool_invocations.attempt_num + 1
                    WHERE tool_invocations.result_json IS DISTINCT FROM EXCLUDED.result_json
                RETURNING id
                """,
                (workflow_id, step["step_id"], step["tool_name"],
                 Jsonb(result.get("args")), Jsonb(result), tool_status),
            )
            if await cur.fetchone():
                await write_audit(
                    cur, workflow_id, "AGENT", "TOOL_EXECUTED",
                    {"tool": step["tool_name"], "step_id": step["step_id"], "status": tool_status},
                )

        # Reviewer edit applied in this resume: original → edited values and the outcome
        if state.get("last_edit"):
            await write_audit(
                cur, workflow_id, "REVIEWER", "REQUEST_EDITED", state["last_edit"],
                actor_id=state.get("reviewer_id"),
            )

        if paused:
            await _approvals.open_request(cur, workflow_id, state)

        await write_audit(
            cur, workflow_id, "SYSTEM", f"WORKFLOW_{status}",
            {"risk_tier": state.get("risk_tier"), "po_number": packet.get("po_number")},
        )
    return status


async def has_order(workflow_id: str) -> bool:
    """True if this workflow's purchase order was committed, whatever happened next."""
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute("SELECT 1 FROM purchase_orders WHERE workflow_id = %s", (workflow_id,))
        return await cur.fetchone() is not None


async def mark_failed(workflow_id: str, error: str) -> None:
    """Record that the workflow crashed, and why."""
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await cur.execute(
            "UPDATE workflow_runs SET status = 'FAILED', error = %s, updated_at = NOW() "
            "WHERE id = %s RETURNING demo_session_id",
            (error[:1000], workflow_id),
        )
        row = await cur.fetchone()
        await write_audit(cur, workflow_id, "SYSTEM", "WORKFLOW_FAILED",
                          {} if row and row[0] else {"error": error[:1000]})


async def get_run(workflow_id: str, demo_session_id: str | None = None) -> dict | None:
    """Status summary for the API, or None if the workflow does not exist."""
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
            SELECT w.status, w.risk_tier, w.final_packet_json, a.risk_reasons, w.user_id,
                   w.raw_request, w.extracted_json, a.proposed_args->>'amount_usd',
                   a.status, a.required_role, a.expires_at, r.role,
                   EXTRACT(EPOCH FROM NOW() - w.updated_at)::int
            FROM workflow_runs w
            LEFT JOIN approval_requests a ON a.workflow_id = w.id
            LEFT JOIN users r ON r.id = a.reviewer_id
            WHERE w.id = %s AND w.demo_session_id IS NOT DISTINCT FROM %s::uuid
            """,
            (workflow_id, demo_session_id),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    packet = row[2] or {}
    bought = packet or row[6] or {}   # the final values, or the extraction while there is no packet
    total = packet.get("total_usd") or row[7]
    open_now = row[0] == "AWAITING_APPROVAL" and row[8] == "PENDING"
    return {
        "status": row[0], "risk_tier": row[1], "final_packet": row[2],
        "risk_reasons": packet.get("risk_reasons") or row[3] or [],
        "user_id": str(row[4]) if row[4] else None, "raw_request": row[5],
        "summary": {
            "item_description": (bought.get("item_description") or "")[:200] or None,
            **{k: bought.get(k) for k in
               ("vendor_name", "quantity", "unit_price", "currency", "cost_center")},
            "total_usd": None if total is None else f"{float(total):.2f}",
        },
        "po_number": packet.get("po_number"),
        "approval": {"required_role": row[9], "due_at": row[10].isoformat()} if open_now else None,
        "decision": {"decision": row[8], "reviewer_role": row[11]}
        if row[8] in ("APPROVED", "EDITED", "REJECTED", "EXPIRED") else None,
        "running_for_s": max(0, row[12]) if row[0] == "RUNNING" else None,
    }


async def running_ids() -> list[str]:
    """Workflows still marked RUNNING (used at startup to repair after a crash)."""
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT id FROM workflow_runs WHERE status = 'RUNNING' ORDER BY created_at"
        )
        return [str(r[0]) for r in await cur.fetchall()]


async def count_recent_runs(cur: AsyncCursor, user_id: str) -> tuple[int, int]:
    """How many workflows this user submitted in the last hour and the last 24 hours."""
    await cur.execute(
        """
        SELECT COUNT(*) FILTER (WHERE created_at > NOW() - INTERVAL '1 hour'),
               COUNT(*)
        FROM workflow_runs
        WHERE user_id = %s AND created_at > NOW() - INTERVAL '24 hours'
        """,
        (user_id,),
    )
    row = await cur.fetchone()
    return row[0], row[1]  # type: ignore[index]


# ---------------------------------------------------------------------------
# Read side — lists, trace and statistics for the UI
# ---------------------------------------------------------------------------

GENERIC_FAILURE = "This step failed. The details are in the server log."

# Tool errors written by OUR code (bind_args, erp_db) and safe to show. A tool's error
# text can also be a raw exception (SQL, connection details), so anything that does not
# match one of these exactly is replaced by GENERIC_FAILURE.
_SAFE_TOOL_ERROR = re.compile(
    r"Insufficient budget in [\w-]+ for \$[\d,]+\.\d\d"
    r"|Vendor [\w-]+ is blacklisted — no PO allowed"
    r"|Vendor is blacklisted — purchase orders are not allowed"
    r"|Vendor is not in the registry — cannot create a purchase order"
    r"|Total was not computed — cannot create a purchase order"
    r"|No FX rate available for currency '[A-Za-z]{1,5}'"
    r"|(Vendor name|Cost center|Currency|Quantity or unit price) is missing"
)

# What a trace may show: field → kind of value. Everything else is dropped, and an
# unknown tool or event shows no details at all. Text written by people (the request,
# reviewer notes, item descriptions) is deliberately not listed — it can hold anything.
_TOOL_ARGS = {
    "lookup_vendor": {"vendor_name": "text"},
    "check_budget": {"cost_center": "text"},
    "get_fx_rate": {"from_currency": "text"},
    "compute_total": {"quantity": "number", "unit_price": "number", "fx_rate": "number"},
    "create_purchase_order": {"vendor_id": "text", "cost_center": "text", "amount_usd": "amount"},
}
_TOOL_RESULTS = {
    "lookup_vendor": {"vendor_id": "text", "name": "text", "status": "text",
                      "risk_level": "text", "soc2_verified": "flag", "dpa_on_file": "flag"},
    "check_budget": {"cost_center": "text", "available_usd": "number"},
    "get_fx_rate": {"rate": "number"},
    "compute_total": {"line_total_usd": "number", "grand_total_usd": "number"},
    "create_purchase_order": {"po_number": "text"},
}
_OUTCOME = {"risk_tier": "text", "po_number": "text"}
_EVENT_DETAILS = {
    "TOOL_EXECUTED": {"tool": "text", "step_id": "text", "status": "text"},
    "APPROVAL_REQUESTED": {"vendor_name": "text", "cost_center": "text", "amount_usd": "amount",
                           "required_role": "text"},
    "APPROVAL_DECIDED": {"decision": "text", "reviewer_role": "text",
                         "edited_args": {"quantity": "number"}},
    "APPROVAL_EXPIRED": {"required_role": "text"},
    "REQUEST_EDITED": {"from_quantity": "number", "to_quantity": "number",
                       "old_total_usd": "amount", "new_total_usd": "amount",
                       "approved_tier": "text", "new_tier": "text",
                       "reapproval_required": "flag"},
    "BUDGET_RESERVED": {"cost_center": "text", "amount_usd": "amount"},
    "PO_CREATED": {"po_number": "text", "vendor_id": "text", "cost_center": "text",
                   "amount_usd": "amount"},
    "WORKFLOW_COMPLETED": _OUTCOME,
    "WORKFLOW_REJECTED": _OUTCOME,
    "WORKFLOW_FAILED": _OUTCOME,
    "WORKFLOW_AWAITING_APPROVAL": _OUTCOME,
    "WORKFLOW_AWAITING_CLARIFICATION": _OUTCOME,
}
# Extra fields for reviewers only: the cost center's budget figures
_REVIEWER_ONLY = {
    "check_budget": {"department": "text", "allocated_usd": "number", "spent_usd": "number",
                     "reserved_usd": "number"},
    "BUDGET_RESERVED": {"reserved_after_usd": "amount", "available_after_usd": "amount"},
}

_AMOUNT = re.compile(r"-?\d+(\.\d+)?")
_VALID = {
    "text": lambda v: isinstance(v, str) and len(v) <= 100,   # a name or code, not prose
    "number": lambda v: type(v) in (int, float),
    "flag": lambda v: type(v) is bool,
    "amount": lambda v: type(v) in (int, float) or (isinstance(v, str) and _AMOUNT.fullmatch(v)),
}


def safe_tool_error(error: str | None) -> str:
    """The tool's own message if it is one of ours, otherwise a generic one."""
    if error and _SAFE_TOOL_ERROR.fullmatch(error):
        return error
    return GENERIC_FAILURE


def _pick(stored, allowed: dict) -> dict:  # noqa: ANN001
    """The allowed fields of a stored JSON object whose values have the expected kind."""
    if not isinstance(stored, dict):
        return {}
    shown = {}
    for name, kind in allowed.items():
        if name not in stored:
            continue
        value = stored[name]
        if isinstance(kind, dict):
            shown[name] = _pick(value, kind)
        elif value is None or _VALID[kind](value):
            shown[name] = value
    return shown


async def list_runs(user_id: str | None, status: str | None, limit: int, offset: int,
                    demo_session_id: str | None = None) -> dict:
    """
    One page of workflows, newest first. user_id=None means every user's (reviewers).
    The total comes from the PO / approval request, so it is None until one exists.
    """
    filters = (demo_session_id, user_id, user_id, status, status)
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
            SELECT COUNT(*) FROM workflow_runs w
            WHERE w.demo_session_id IS NOT DISTINCT FROM %s::uuid
              AND (%s::uuid IS NULL OR w.user_id = %s::uuid)
              AND (%s::text IS NULL OR w.status = %s)
            """,
            filters,
        )
        total = (await cur.fetchone())[0]  # type: ignore[index]
        await cur.execute(
            """
            SELECT w.id, w.status, w.risk_tier, w.extracted_json->>'vendor_name',
                   COALESCE(w.final_packet_json->>'total_usd', a.proposed_args->>'amount_usd'),
                   w.ers_score, w.created_at, left(w.extracted_json->>'item_description', 200),
                   w.extracted_json->>'cost_center', w.final_packet_json->>'po_number'
            FROM workflow_runs w
            LEFT JOIN approval_requests a ON a.workflow_id = w.id
            WHERE w.demo_session_id IS NOT DISTINCT FROM %s::uuid
              AND (%s::uuid IS NULL OR w.user_id = %s::uuid)
              AND (%s::text IS NULL OR w.status = %s)
            ORDER BY w.created_at DESC, w.id
            LIMIT %s OFFSET %s
            """,
            (*filters, limit, offset),
        )
        rows = await cur.fetchall()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {"workflow_id": str(r[0]), "status": r[1], "risk_tier": r[2], "vendor_name": r[3],
             "total_usd": None if r[4] is None else f"{float(r[4]):.2f}",
             "ers": None if r[5] is None else float(r[5]),
             "created_at": r[6].isoformat(), "item_description": r[7], "cost_center": r[8],
             "po_number": r[9]}
            for r in rows
        ],
    }


async def get_trace(workflow_id: str, status: str, reviewer: bool) -> dict:
    """
    What happened in one workflow: its tool steps and its audit timeline, oldest first.
    Only allow-listed fields are returned (reviewers also get the budget figures);
    errors are safe messages only.
    """
    def allowed(fields: dict, name: str) -> dict:
        extra = _REVIEWER_ONLY.get(name, {}) if reviewer else {}
        return {**fields.get(name, {}), **extra}

    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
            SELECT step_id, tool_name, status, attempt_num, args_json, result_json
            FROM tool_invocations WHERE workflow_id = %s
            ORDER BY created_at, step_id
            """,
            (workflow_id,),
        )
        steps = [
            {"step_id": r[0], "tool_name": r[1], "status": r[2], "attempt": r[3],
             "args": _pick(r[4], _TOOL_ARGS.get(r[1], {})),
             "result": _pick((r[5] or {}).get("data"), allowed(_TOOL_RESULTS, r[1])),
             "error": safe_tool_error((r[5] or {}).get("error")) if r[2] == "FAILED" else None}
            for r in await cur.fetchall()
        ]
        await cur.execute(
            """
            SELECT event_type, actor_type, payload_json, created_at
            FROM audit_logs WHERE workflow_id = %s
            ORDER BY id
            """,
            (workflow_id,),
        )
        events = [
            {"event": r[0], "actor": r[1], "details": _pick(r[2], allowed(_EVENT_DETAILS, r[0])),
             "at": r[3].isoformat()}
            for r in await cur.fetchall()
        ]

    failure = None
    if status == "FAILED":   # the failed step's safe message, never workflow_runs.error
        failure = next((s["error"] for s in steps if s["error"]), GENERIC_FAILURE)
    return {"workflow_id": workflow_id, "status": status, "failure_reason": failure,
            "steps": steps, "events": events}


async def get_stats(demo_session_id: str | None = None) -> dict:
    """
    Counts and averages over all workflows. A value that was never recorded is NOT
    counted as zero: each average says how many runs it was measured on, and is None
    when that number is 0.
    """
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """SELECT status, COUNT(*) FROM workflow_runs
               WHERE demo_session_id IS NOT DISTINCT FROM %s::uuid GROUP BY status""",
            (demo_session_id,),
        )
        by_status = dict(await cur.fetchall())
        await cur.execute(
            """SELECT COALESCE(risk_tier, 'NOT_CLASSIFIED'), COUNT(*) FROM workflow_runs
               WHERE demo_session_id IS NOT DISTINCT FROM %s::uuid GROUP BY 1""",
            (demo_session_id,),
        )
        by_tier = dict(await cur.fetchall())
        await cur.execute(
            """
            SELECT AVG(ers_score), COUNT(ers_score), AVG(latency_ms), COUNT(latency_ms),
                   SUM(total_tokens), COUNT(total_tokens)
            FROM workflow_runs
            WHERE demo_session_id IS NOT DISTINCT FROM %s::uuid
            """, (demo_session_id,),
        )
        ers, ers_n, latency, latency_n, tokens, tokens_n = await cur.fetchone()  # type: ignore[misc]
    return {
        "total_runs": sum(by_status.values()),
        "by_status": by_status,
        "by_risk_tier": by_tier,
        "ers": {"average": None if ers is None else round(float(ers), 3),
                "runs_measured": ers_n},
        "latency_ms": {"average": None if latency is None else round(float(latency)),
                       "runs_measured": latency_n},
        "tokens": {"total": None if tokens is None else int(tokens), "runs_measured": tokens_n},
    }
