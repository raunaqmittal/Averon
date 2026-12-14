"""
Approval service — durable records of approval requests and reviewer decisions.

  open_request()  called when a Tier 1/2 workflow pauses (inside the caller's transaction)
  decide()        records the reviewer's decision under a row lock, so two people
                  approving at the same moment cannot both succeed
  decided()       the stored decision, used to finish a workflow after a crash

Every state change is recorded in audit_logs (append-only).
"""

from psycopg import AsyncCursor
from psycopg.types.json import Jsonb

from averon.config import get_settings
from averon.db.audit import write_audit
from averon.db.pool import get_connection

# Who must sign off — decided by the risk tier, which comes from RiskEngine (never an LLM)
REQUIRED_ROLE = {"TIER_1": "MANAGER", "TIER_2": "FINANCE"}


class NotAwaitingApprovalError(Exception):
    """Raised when someone tries to approve/reject a workflow that is not waiting for it."""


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

    async def decide(self, workflow_id: str, decision: dict) -> None:
        """
        Record the reviewer's decision. Only a PENDING request can be decided.

        SELECT ... FOR UPDATE locks the row: a second request for the same workflow
        waits here, then sees the status is no longer PENDING and is refused.
        """
        async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
            await cur.execute(
                "SELECT status FROM approval_requests WHERE workflow_id = %s FOR UPDATE",
                (workflow_id,),
            )
            row = await cur.fetchone()
            if row is None or row[0] != "PENDING":
                raise NotAwaitingApprovalError(f"Workflow {workflow_id} is not awaiting approval")

            await cur.execute(
                """
                UPDATE approval_requests
                SET status = %s, reviewer_note = %s, edited_args = %s, decided_at = NOW()
                WHERE workflow_id = %s
                """,
                (
                    decision["decision"],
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
                {"decision": decision["decision"], "reviewer_note": decision.get("reviewer_note"),
                 "edited_args": decision.get("edited_args") or {}},
            )

    async def decided(self, workflow_id: str) -> dict | None:
        """Return the stored decision, or None if there is no decision yet."""
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT status, reviewer_note, edited_args FROM approval_requests
                WHERE workflow_id = %s AND status IN ('APPROVED', 'EDITED', 'REJECTED')
                """,
                (workflow_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return {"decision": row[0], "reviewer_note": row[1], "edited_args": row[2]}
