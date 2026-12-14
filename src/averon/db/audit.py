"""
Append-only audit trail (audit_logs table).

write_audit() takes the caller's cursor on purpose: the audit row is written in the
SAME transaction as the change it describes, so they commit or roll back together.
"""

from psycopg import AsyncCursor
from psycopg.types.json import Jsonb


async def write_audit(
    cur: AsyncCursor,
    workflow_id: str | None,
    actor_type: str,          # USER | SYSTEM | AGENT | REVIEWER
    event_type: str,          # e.g. WORKFLOW_SUBMITTED, PO_CREATED, APPROVAL_DECIDED
    payload: dict | None = None,
    actor_id: str | None = None,
) -> None:
    await cur.execute(
        """
        INSERT INTO audit_logs (workflow_id, actor_type, actor_id, event_type, payload_json)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (workflow_id, actor_type, actor_id, event_type, Jsonb(payload or {})),
    )
