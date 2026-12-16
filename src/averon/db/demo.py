"""Server-owned demo sessions and transaction-scoped admission limits."""

import secrets
import uuid
from contextvars import ContextVar

from psycopg import AsyncCursor

from averon.config import get_settings
from averon.db.audit import write_audit
from averon.db.budgets import STARTING_BUDGETS
from averon.db.pool import get_connection
from averon.db.users import hash_api_key, new_key_hash

ROLES = ("REQUESTER", "MANAGER", "FINANCE")
current_demo_run: ContextVar[str | None] = ContextVar("current_demo_run", default=None)


class UsageLimit(Exception):
    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class SessionEnded(Exception):
    """The bearer expired, was revoked or rotated while the operation was in flight."""


def configured() -> bool:
    s = get_settings()
    return bool(
        s.demo_enabled
        and s.demo_provider_calls_per_day
        and s.demo_provider_calls_per_hour
        and s.demo_provider_tokens_per_day
        and s.max_tokens_per_workflow > 0
    )


async def lock_admission(cur: AsyncCursor) -> None:
    # Serialize only short demo admission transactions, across every API process.
    # Never hold this lock across an external call or graph invocation.
    await cur.execute("SELECT pg_advisory_xact_lock(712432, 1)")


async def create_session(source: str) -> dict:
    s = get_settings()
    sid, token = str(uuid.uuid4()), secrets.token_urlsafe(32)
    source_hash = hash_api_key(source)
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await lock_admission(cur)
        await cur.execute(
            """
            SELECT count(*), count(*) FILTER (WHERE created_at > now() - interval '1 hour'),
                   count(*) FILTER (WHERE created_at > now() - interval '1 hour'
                                      AND source_hash = %s)
            FROM demo_sessions
            """,
            (source_hash,),
        )
        counts = await cur.fetchone()
        assert counts is not None  # Aggregate query without GROUP BY
        total, hourly, peer = counts
        if total >= s.demo_max_stored_sessions:
            raise UsageLimit("Demo storage is full.")
        if hourly >= s.demo_sessions_per_hour or peer >= s.demo_sessions_per_source_hour:
            raise UsageLimit("Demo session creation limit reached.", 3600)
        await cur.execute(
            """
            INSERT INTO demo_sessions (id, token_hash, source_hash, expires_at)
            VALUES (%s,%s,%s,now()+make_interval(mins => %s))
            """,
            (sid, new_key_hash(token), source_hash, s.demo_session_minutes),
        )
        # Demo users have no usable staff key. Only the session owns a credential.
        await cur.executemany(
            """INSERT INTO users (email, role, demo_session_id, hashed_key)
               VALUES (%s,%s,%s,%s)""",
            [
                (f"{role.lower()}.{sid}@demo.invalid", role, sid, f"demo:{sid}:{role}")
                for role in ROLES
            ],
        )
        await cur.executemany(
            """INSERT INTO demo_budgets
               (demo_session_id,cost_center,department,allocated_usd,spent_usd,reserved_usd)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            [(sid, *row) for row in STARTING_BUDGETS],
        )
        return {"token": token, **await session_info(cur, sid)}


async def session_info(cur: AsyncCursor, sid: str, generation: int | None = None) -> dict:
    await cur.execute(
        """
        SELECT s.active_role, s.expires_at, s.runs, s.edits, u.id
        FROM demo_sessions s JOIN users u
          ON u.demo_session_id=s.id AND u.role=s.active_role AND u.is_active
        WHERE s.id=%s AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp()
          AND (%s::int IS NULL OR s.generation=%s)
        """,
        (sid, generation, generation),
    )
    row = await cur.fetchone()
    if not row:
        raise SessionEnded
    s = get_settings()
    role, expires_at, runs, edits, uid = row
    return {
        "is_demo": True,
        "role": role,
        "user_id": str(uid),
        "label": role.title(),
        "roles": ROLES,
        "expires_at": expires_at,
        "can_submit": role == "REQUESTER",
        "can_review": role != "REQUESTER",
        "runs_remaining": max(0, s.demo_max_runs - runs),
        "edits_remaining": max(0, s.demo_max_edits - edits),
    }


async def change_session(sid: str, generation: int, role: str | None) -> dict:
    """Compare-and-swap the credential. A concurrent switch cannot revive an old token."""
    token = secrets.token_urlsafe(32) if role else None
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await cur.execute(
            """
            UPDATE demo_sessions SET active_role=COALESCE(%s,active_role),
                token_hash=%s, generation=generation+1,
                revoked_at=CASE WHEN %s THEN NULL ELSE now() END
            WHERE id=%s AND generation=%s AND revoked_at IS NULL
              AND expires_at>clock_timestamp()
            RETURNING id
            """,
            (role, new_key_hash(token) if token else None, bool(role), sid, generation),
        )
        if not await cur.fetchone():
            raise SessionEnded
        if not role:
            return {}
        info = await session_info(cur, sid)
        await write_audit(cur, None, "USER", "DEMO_ROLE_SELECTED", {"role": role}, info["user_id"])
        return {"token": token, **info}


async def check_actor(cur: AsyncCursor, sid: str, user_id: str, generation: int) -> None:
    await cur.execute(
        """
        SELECT 1 FROM demo_sessions s JOIN users u ON u.demo_session_id=s.id
        WHERE s.id=%s AND s.generation=%s AND s.revoked_at IS NULL
          AND s.expires_at>clock_timestamp() AND u.id=%s AND u.is_active
          AND u.role=s.active_role FOR UPDATE OF s
        """,
        (sid, generation, user_id),
    )
    if not await cur.fetchone():
        raise SessionEnded


async def check_provider_capacity(cur: AsyncCursor, tokens: int, workflow_id: str | None) -> None:
    s = get_settings()
    if not configured():
        raise UsageLimit("Demo AI usage is disabled.")
    await cur.execute(
        """SELECT count(*) FILTER (WHERE attempted_at>now()-interval '1 hour'),
                  count(*), COALESCE(sum(tokens),0)
           FROM demo_provider_usage WHERE attempted_at>now()-interval '1 day'"""
    )
    counts = await cur.fetchone()
    assert counts is not None
    hour, day, used = counts
    if (
        hour >= s.demo_provider_calls_per_hour
        or day >= s.demo_provider_calls_per_day
        or used + tokens > s.demo_provider_tokens_per_day
    ):
        raise UsageLimit("Shared demo AI allowance reached.")
    consumed = 0
    if workflow_id:
        await cur.execute(
            "SELECT COALESCE(sum(tokens),0) FROM demo_provider_usage WHERE workflow_id=%s",
            (workflow_id,),
        )
        row = await cur.fetchone()
        assert row is not None
        consumed = row[0]
    if consumed + tokens > s.max_tokens_per_workflow:
        raise UsageLimit("Demo workflow token allowance reached.")


async def check_execution_slot(cur: AsyncCursor, sid: str) -> None:
    await cur.execute(
        """SELECT count(*),count(*) FILTER (WHERE demo_session_id=%s)
           FROM workflow_runs WHERE status='RUNNING' AND demo_session_id IS NOT NULL""",
        (sid,),
    )
    counts = await cur.fetchone()
    assert counts is not None
    active, own = counts
    if own or active >= get_settings().demo_max_concurrent:
        raise UsageLimit("Another demo execution is in progress.", 5)


async def admit(cur: AsyncCursor, sid: str, *, edit_workflow: str | None = None) -> None:
    """Caller holds the admission and session locks. Roll back with the run or decision."""
    s = get_settings()
    await check_execution_slot(cur, sid)
    # A model call always reserves at least the output allowance plus envelope.
    # The actual prompt is metered at dispatch, including on retries.
    await check_provider_capacity(cur, s.demo_max_output_tokens + 128, edit_workflow)
    if edit_workflow:
        await cur.execute(
            "UPDATE demo_sessions SET edits=edits+1 WHERE id=%s AND edits<%s RETURNING id",
            (sid, s.demo_max_edits),
        )
    else:
        await cur.execute(
            "UPDATE demo_sessions SET runs=runs+1 WHERE id=%s AND runs<%s RETURNING id",
            (sid, s.demo_max_runs),
        )
    if not await cur.fetchone():
        raise UsageLimit("No edit rechecks left." if edit_workflow else "No demo runs left.")


async def reserve_attempt(tokens: int) -> int | None:
    """Charge before dispatch. Unknown usage (including timeouts) keeps the full charge."""
    wf = current_demo_run.get()
    if wf is None:
        return None
    async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
        await lock_admission(cur)
        await check_provider_capacity(cur, tokens, wf)
        await cur.execute(
            """INSERT INTO demo_provider_usage(workflow_id,tokens)
               SELECT w.id,%s FROM workflow_runs w JOIN demo_sessions s ON s.id=w.demo_session_id
               WHERE w.id=%s AND w.status='RUNNING' AND s.revoked_at IS NULL
                 AND s.expires_at>clock_timestamp()
               RETURNING id""",
            (tokens, wf),
        )
        row = await cur.fetchone()
        if not row:
            raise UsageLimit("This demo execution is no longer active.")
        return row[0]


async def settle_attempt(charge_id: int, tokens: int) -> None:
    if tokens > 0:
        async with get_connection() as conn, conn.transaction(), conn.cursor() as cur:
            await cur.execute(
                "UPDATE demo_provider_usage SET tokens=%s WHERE id=%s", (tokens, charge_id)
            )
