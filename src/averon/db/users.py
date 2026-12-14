"""
User lookup for API-key authentication (users table) — raw psycopg3 SQL.

Only the SHA-256 hash of an API key is stored. Keys are long random strings
(secrets.token_urlsafe), so a plain fast hash is enough — there is nothing to brute-force.
"""

import hashlib

from averon.db.pool import get_connection


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


async def find_user_by_key(api_key: str) -> dict | None:
    """Return {"id", "email", "role"} for an active user with this key, else None."""
    async with get_connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT id, email, role FROM users WHERE hashed_key = %s AND is_active",
            (hash_api_key(api_key),),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "email": row[1], "role": row[2]}
