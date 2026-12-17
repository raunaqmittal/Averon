"""
Approval service — durable records of approval requests and reviewer decisions.

  open_request()  called when a Tier 1/2 workflow pauses (inside the caller's transaction)
  decide()        records the reviewer's decision under a row lock, so two people
                  approving at the same moment cannot both succeed. Also checks WHO is
                  deciding: their role must cover the request, and it may not be their own.
  check()         the same checks without deciding anything (used by the quantity preview)
  decided()       the stored decision, used to finish a workflow after a crash
  expire_overdue() close requests nobody decided in time (policy v2.1: auto-rejected)
  pending_for()   the reviewer inbox: open requests this reviewer may decide

Every state change is recorded in audit_logs (append-only).
"""

from datetime import datetime

from psycopg import AsyncCursor
from psycopg.types.json import Jsonb

from averon.config import get_settings
from averon.db import demo
from averon.db.audit import write_audit
from averon.db.pool import get_connection

# Who must sign off — decided by the risk tier, which comes from RiskEngine (never an LLM)
REQUIRED_ROLE = {"TIER_1": "MANAGER", "TIER_2": "FINANCE"}


# Which reviewer roles may decide a request that requires a given role
ALLOWED_REVIEWERS = {
    "MANAGER": ("MANAGER", "FINANCE", "ADMIN"),
    "FINANCE": ("FINANCE", "ADMIN"),
    "ADMIN": ("ADMIN",),
}


class NotAwaitingApprovalError(Exception):
    """Raised when someone tries to approve/reject a workflow that is not waiting for it."""


class RevisionChangedError(NotAwaitingApprovalError):
    """The request was decided and re-opened since this reviewer loaded it."""


class ApprovalExpiredError(NotAwaitingApprovalError):
    """The time to decide this request has passed."""


class NotAuthorizedError(Exception):
    """Raised when this reviewer is not allowed to decide this request."""


class UnknownDemoWorkflow(Exception):
    """Missing or out-of-scope demo request."""


def refusal(
    reviewer_id: str, role: str, required_role: str, requester_id: str | None
) -> str | None:
    """Why this user may not decide this request, or None if they may."""
    if role not in ALLOWED_REVIEWERS[required_role]:
        return f"This request needs {required_role} approval."
    if requester_id is not None and requester_id == reviewer_id:
        return "You cannot decide a request you submitted yourself."
    return None


class ApprovalService:
    async def open_request(self, cur: AsyncCursor, workflow_id: str, state: dict) -> None:
        """
        Open the PENDING approval request for a paused workflow.
        If the workflow pauses again after an edit raised its tier, the same row is
        re-opened with the new required role and amounts (history stays in audit_logs).
        """
        extracted = state.get("extracted_request") or {}
        proposed = {
            "vendor_name": extracted.get("vendor_name"),
            "cost_center": extracted.get("cost_center"),
            "amount_usd": state.get("total_usd"),
        }
        await cur.execute(
            """
            INSERT INTO approval_requests
                (workflow_id, required_role, action_name, proposed_args, risk_reasons, expires_at)
            VALUES (%s, %s, 'create_purchase_order', %s, %s, NOW() + make_interval(hours => %s))
            ON CONFLICT (workflow_id) DO UPDATE
                SET status = 'PENDING', required_role = EXCLUDED.required_role,
                    proposed_args = EXCLUDED.proposed_args, risk_reasons = EXCLUDED.risk_reasons,
                    expires_at = EXCLUDED.expires_at, decided_at = NULL
                WHERE approval_requests.status <> 'PENDING'
            RETURNING id
            """,
            (
                workflow_id,
                REQUIRED_ROLE[state["risk_tier"]],
                Jsonb(proposed),
                Jsonb(state.get("risk_reasons") or []),
                get_settings().approval_sla_hours,
            ),
        )
        if await cur.fetchone():
            await write_audit(
                cur, workflow_id, "SYSTEM", "APPROVAL_REQUESTED",
                {**proposed, "required_role": REQUIRED_ROLE[state["risk_tier"]]},
            )

    async def _lock_pending(self, cur: AsyncCursor, workflow_id: str, reviewer: dict,
                            revision: datetime | None) -> None:
        """
        Lock a request this reviewer may decide right now, or raise.

        SELECT ... FOR UPDATE: a second request for the same workflow waits here, then
        sees the status is no longer PENDING and is refused.

        revision is the expires_at the reviewer was shown. Re-opening a request always
        writes a new one, so a page opened before an edit cannot decide the new amount.
        """
        sid = reviewer.get("demo_session_id")
        await cur.execute(
            """
            SELECT w.user_id::text, w.status FROM workflow_runs w
            WHERE w.id=%s AND w.demo_session_id IS NOT DISTINCT FROM %s::uuid
            FOR UPDATE OF w
            """,
            (workflow_id, sid),
        )
        run = await cur.fetchone()
        if not run and sid:
            raise UnknownDemoWorkflow
        if not run or run[1] != "AWAITING_APPROVAL":
            raise NotAwaitingApprovalError("Workflow is not awaiting approval")
        await cur.execute(
            """SELECT status, required_role, expires_at, expires_at <= NOW() FROM approval_requests
               WHERE workflow_id=%s FOR UPDATE""", (workflow_id,),
        )
        row = await cur.fetchone()
        if row is None or row[0] != "PENDING":
            raise NotAwaitingApprovalError(f"Workflow {workflow_id} is not awaiting approval")

        reason = refusal(reviewer["id"], reviewer["role"], row[1], run[0])
        if reason:
            raise NotAuthorizedError(reason)
        if revision is not None and revision != row[2]:
            raise RevisionChangedError(f"Workflow {workflow_id} was re-opened")
        if row[3]:
            raise ApprovalExpiredError(f"Approval for workflow {workflow_id} has expired")

    async def check(self, workflow_id: str, reviewer: dict, revision: datetime | None) -> None:
        """Raise unless this reviewer could decide this request now. Writes nothing."""
        async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
            await self._lock_pending(cur, workflow_id, reviewer, revision)

    async def decide(self, workflow_id: str, decision: dict, reviewer: dict,
                     revision: datetime | None = None) -> None:
        """
        Record the reviewer's decision. Only a PENDING request can be decided.

        reviewer: {"id", "email", "role"} of the authenticated user.

        Raises NotAwaitingApprovalError (not pending, or changed since it was loaded) or
        NotAuthorizedError (wrong role, or the reviewer submitted the request). Nothing
        is written in either case.
        """
        sid = reviewer.get("demo_session_id")
        async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
            if sid:
                await demo.lock_admission(cur)
                await demo.check_actor(cur, sid, reviewer["id"], reviewer["generation"])
            await self._lock_pending(cur, workflow_id, reviewer, revision)

            if sid and decision["decision"] == "EDITED":
                await demo.admit(cur, sid, edit_workflow=workflow_id)
            elif sid and decision["decision"] == "APPROVED":
                await demo.check_execution_slot(cur, sid)

            await cur.execute(
                """
                UPDATE approval_requests
                SET status = %s, reviewer_id = %s, reviewer_note = %s, edited_args = %s,
                    decided_at = NOW()
                WHERE workflow_id = %s
                """,
                (
                    decision["decision"],
                    reviewer["id"],
                    decision.get("reviewer_note"),
                    Jsonb(decision.get("edited_args") or {}),
                    workflow_id,
                ),
            )
            await cur.execute(
                "UPDATE workflow_runs SET status = 'RUNNING', updated_at = NOW() WHERE id = %s",
                (workflow_id,),
            )
            await write_audit(
                cur, workflow_id, "REVIEWER", "APPROVAL_DECIDED",
                {"decision": decision["decision"],
                 **({} if sid else {"reviewer_note": decision.get("reviewer_note"),
                                    "reviewer_email": reviewer["email"]}),
                 "edited_args": decision.get("edited_args") or {},
                 "reviewer_role": reviewer["role"]},
                actor_id=reviewer["id"],
            )

    async def expire_overdue(self) -> None:
        """
        Close every request whose decision time has passed: EXPIRED approval, REJECTED
        workflow, no purchase order. Called before reads, because there is no scheduler
        (the free host sleeps). decide() refuses an expired request on its own.
        """
        async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
            # SKIP LOCKED: a decision being recorded right now wins
            await cur.execute(
                """
                UPDATE workflow_runs SET status = 'REJECTED', updated_at = NOW()
                WHERE id IN (
                    SELECT w.id FROM workflow_runs w
                    JOIN approval_requests a ON a.workflow_id = w.id
                    WHERE a.status = 'PENDING' AND a.expires_at <= NOW()
                      AND w.status = 'AWAITING_APPROVAL'
                    FOR UPDATE OF w SKIP LOCKED
                )
                RETURNING id
                """
            )
            for (workflow_id,) in await cur.fetchall():
                await cur.execute(
                    "UPDATE approval_requests SET status = 'EXPIRED', decided_at = NOW() "
                    "WHERE workflow_id = %s RETURNING required_role",
                    (workflow_id,),
                )
                row = await cur.fetchone()
                await write_audit(cur, str(workflow_id), "SYSTEM", "APPROVAL_EXPIRED",
                                  {"required_role": row[0]})  # type: ignore[index]

    async def decided(self, workflow_id: str) -> dict | None:
        """Return the stored decision, or None if there is no decision yet."""
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT status, reviewer_note, edited_args, reviewer_id FROM approval_requests
                WHERE workflow_id = %s AND status IN ('APPROVED', 'EDITED', 'REJECTED')
                """,
                (workflow_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return {"decision": row[0], "reviewer_note": row[1], "edited_args": row[2],
                "reviewer_id": str(row[3]) if row[3] else None}

    async def pending_for(self, reviewer: dict) -> list[dict]:
        """
        Open requests this reviewer may decide, oldest first — the same two rules as
        decide(): their role must cover the request, and it may not be their own.

        What is being bought comes from the stored structured extraction (never the raw
        request text). The item description is extracted text, so it is cut to 200 characters.
        """
        roles = [need for need, allowed in ALLOWED_REVIEWERS.items() if reviewer["role"] in allowed]
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT a.workflow_id, a.required_role, w.risk_tier, a.proposed_args,
                       a.risk_reasons, a.created_at, a.expires_at,
                       left(w.extracted_json->>'item_description', 200),
                       w.extracted_json->'quantity', w.extracted_json->'unit_price',
                       w.extracted_json->>'currency'
                FROM approval_requests a
                JOIN workflow_runs w ON w.id = a.workflow_id
                WHERE a.status = 'PENDING' AND w.status = 'AWAITING_APPROVAL'
                  AND a.required_role = ANY(%s)
                  AND w.user_id IS DISTINCT FROM %s::uuid
                  AND w.demo_session_id IS NOT DISTINCT FROM %s::uuid
                ORDER BY a.created_at, a.id
                """,
                (roles, reviewer["id"], reviewer.get("demo_session_id")),
            )
            rows = await cur.fetchall()
        return [
            {"workflow_id": str(r[0]), "required_role": r[1], "risk_tier": r[2],
             "vendor_name": r[3].get("vendor_name"), "cost_center": r[3].get("cost_center"),
             "amount_usd": r[3].get("amount_usd"), "risk_reasons": r[4] or [],
             "item_description": r[7], "quantity": r[8], "unit_price": r[9], "currency": r[10],
             "requested_at": r[5].isoformat(), "expires_at": r[6].isoformat()}
            for r in rows
        ]
