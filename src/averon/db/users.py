"""
User lookup for API-key authentication (users table) — raw psycopg3 SQL.

Only the SHA-256 hash of an API key is stored. Keys are long random strings
(secrets.token_urlsafe), so a plain fast hash is enough — there is nothing to brute-force.
"""

import hashlib

from averon.config import get_settings
from averon.db.pool import get_connection

MIN_API_KEY_LENGTH = 32   # secrets.token_urlsafe(32) gives 43 characters


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


def new_key_hash(api_key: str) -> str:
    """
    Hash a key that is about to be STORED. Every code path that creates or changes a
    user's key must go through this, so a short (guessable) key can never be saved.
    """
    if len(api_key) < MIN_API_KEY_LENGTH:
        raise ValueError(f"API key must be at least {MIN_API_KEY_LENGTH} characters long")
    return hash_api_key(api_key)


async def find_user_by_key(api_key: str) -> dict | None:
    """Return {"id", "email", "role"} for an active user with this key, else None."""
    if len(api_key) < MIN_API_KEY_LENGTH:
        return None   # too short to be a real key (also covers rows inserted by hand)

    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            """
            SELECT id, email, role, NULL::uuid, 0 FROM users
            WHERE hashed_key=%s AND is_active AND demo_session_id IS NULL
            UNION ALL
            SELECT u.id, u.email, u.role, s.id, s.generation
            FROM demo_sessions s JOIN users u ON u.demo_session_id=s.id
            WHERE %s AND s.token_hash=%s AND u.is_active AND u.role=s.active_role
              AND s.revoked_at IS NULL AND s.expires_at>clock_timestamp()
            """,
            (hash_api_key(api_key), get_settings().demo_enabled, hash_api_key(api_key)),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "email": row[1], "role": row[2],
            "demo_session_id": str(row[3]) if row[3] else None, "generation": row[4]}
