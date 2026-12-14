"""
Durable workflow records (workflow_runs, tool_invocations) — raw psycopg3 SQL.

The LangGraph checkpoint holds the full working state of a workflow.
workflow_runs is its durable summary: what the API, the reviewer inbox and
purchase_orders (foreign key) rely on.

  create_run()   before the graph starts — every later insert needs this row
  sync_run()     after the graph stops — ONE transaction for status, tools,
                 approval request and audit rows (all or nothing)
  mark_failed()  when the graph raised
"""

from psycopg.types.json import Jsonb

from averon.approval.approval_service import ApprovalService
from averon.db.audit import write_audit
from averon.db.pool import get_connection

_approvals = ApprovalService()


async def create_run(
    workflow_id: str, raw_request: str, idempotency_key: str, user_id: str | None = None
) -> str:
    """
    Insert the workflow_runs row (status RUNNING).
    Returns the id of the workflow that owns this idempotency key — a different id
    than `workflow_id` means this was a duplicate submit and nothing was inserted.
    """
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await cur.execute(
            """
            INSERT INTO workflow_runs (id, thread_id, idempotency_key, raw_request, user_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING id
            """,
            (workflow_id, workflow_id, idempotency_key, raw_request, user_id),
        )
        if await cur.fetchone() is None:
            await cur.execute(
                "SELECT id FROM workflow_runs WHERE idempotency_key = %s", (idempotency_key,)
            )
            existing = await cur.fetchone()
            return str(existing[0])  # type: ignore[index]

        await write_audit(
            cur, workflow_id, "USER", "WORKFLOW_SUBMITTED", {"request": raw_request},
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


async def mark_failed(workflow_id: str, error: str) -> None:
    """Record that the workflow crashed, and why."""
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await cur.execute(
            "UPDATE workflow_runs SET status = 'FAILED', error = %s, updated_at = NOW() "
            "WHERE id = %s",
            (error[:1000], workflow_id),
        )
        await write_audit(cur, workflow_id, "SYSTEM", "WORKFLOW_FAILED", {"error": error[:1000]})


async def get_run(workflow_id: str) -> dict | None:
    """Status summary for the API, or None if the workflow does not exist."""
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
            SELECT w.status, w.risk_tier, w.final_packet_json, a.risk_reasons, w.user_id
            FROM workflow_runs w
            LEFT JOIN approval_requests a ON a.workflow_id = w.id
            WHERE w.id = %s
            """,
            (workflow_id,),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return {"status": row[0], "risk_tier": row[1], "final_packet": row[2],
            "risk_reasons": row[3] or [], "user_id": str(row[4]) if row[4] else None}


async def running_ids() -> list[str]:
    """Workflows still marked RUNNING (used at startup to repair after a crash)."""
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT id FROM workflow_runs WHERE status = 'RUNNING' ORDER BY created_at"
        )
        return [str(r[0]) for r in await cur.fetchall()]


async def count_recent_runs(user_id: str) -> tuple[int, int]:
    """How many workflows this user submitted in the last hour and the last 24 hours."""
    async with get_connection() as conn, conn.cursor() as cur:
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
