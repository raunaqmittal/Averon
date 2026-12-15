"""
Database connection pool — psycopg3 async connection pool.

Uses Neon's PgBouncer pooled URL for application runtime connections.
Uses the direct URL only for migrations (scripts/migrate.py).

Design decisions:
- psycopg3 (psycopg package), NOT psycopg2
- AsyncConnectionPool from psycopg_pool (included in psycopg[pool] extra)
- No SQLAlchemy — raw parameterized psycopg3 queries throughout
- Pool size intentionally small (max=5) for Render Free 512 MB ceiling
- Neon auto-wakes in 300–500ms on first connection; pool retry absorbs this
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from averon.config import get_settings

logger = logging.getLogger(__name__)

_pool: AsyncConnectionPool | None = None


async def create_pool() -> AsyncConnectionPool:
    """
    Initialize the async connection pool at application startup.
    Called once from the FastAPI lifespan context manager.
    """
    global _pool

    settings = get_settings()

    logger.info(
        "Initializing database connection pool",
        extra={
            "pool_min_size": settings.db_pool_min_size,
            "pool_max_size": settings.db_pool_max_size,
        },
    )

    _pool = AsyncConnectionPool(
        conninfo=settings.neon_pool_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        reconnect_timeout=30.0,
        # open=False: pool opens lazily on first request.
        # This prevents startup failure when Neon is cold-waking (300-500ms).
        open=False,
        # No server-side prepared statements: NEON_POOL_URL goes through PgBouncer, where
        # the next query may land on a different server connection (same as the checkpoint pool).
        kwargs={"prepare_threshold": None},
    )
    await _pool.open(wait=True, timeout=10.0)
    logger.info("Database connection pool ready")
    return _pool


async def close_pool() -> None:
    """
    Close the connection pool at application shutdown.
    Called from the FastAPI lifespan context manager.
    """
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("Database connection pool closed")


def get_pool() -> AsyncConnectionPool:
    """
    Return the active connection pool.
    Raises RuntimeError if called before create_pool().
    """
    if _pool is None:
        raise RuntimeError(
            "Database pool not initialized. "
            "Ensure create_pool() is called in the FastAPI lifespan."
        )
    return _pool


@asynccontextmanager
async def get_connection() -> AsyncIterator[AsyncConnection]:
    """
    Async context manager that yields a psycopg3 connection from the pool.

    Usage:
        async with get_connection() as conn:
            row = await conn.fetchone("SELECT 1")
            await conn.commit()

    The connection is automatically returned to the pool on exit.
    Transactions must be committed explicitly with await conn.commit().
    Uncaught exceptions trigger an automatic rollback.
    """
    pool = get_pool()
    async with pool.connection() as conn:
        yield conn
