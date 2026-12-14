"""
User lookup for API-key authentication (users table) — raw psycopg3 SQL.

Only the SHA-256 hash of an API key is stored. Keys are long random strings
(secrets.token_urlsafe), so a plain fast hash is enough — there is nothing to brute-force.
"""

import hashlib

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
            "SELECT id, email, role FROM users WHERE hashed_key = %s AND is_active",
            (hash_api_key(api_key),),
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return {"id": str(row[0]), "email": row[1], "role": row[2]}
