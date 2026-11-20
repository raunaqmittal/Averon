"""
Health check routes.

GET /health — Liveness probe (always returns 200 if process is running)
GET /ready  — Readiness probe (checks DB connectivity)

Render's health check hits GET /health every 30s.
On first request after 15-min sleep, /health wakes the container.
The frontend polls /ready until 200 before submitting the first workflow.
"""

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from averon.config import get_settings
from averon.db.pool import get_connection

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Health"])


@router.get("/health")
async def health() -> dict:
    """
    Liveness probe.
    Returns 200 as long as the process is running.
    Does NOT check external dependencies (DB, LLM APIs).
    """
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": "0.1.0",
        "env": settings.app_env,
    }


@router.get("/ready")
async def ready() -> JSONResponse:
    """
    Readiness probe.
    Checks that the database connection pool is healthy.
    Returns 200 when ready, 503 when not.

    The React frontend polls this endpoint after detecting Render's cold start
    (60s wake time) and displays a 'Service warming up...' banner until ready.
    """
    try:
        async with get_connection() as conn:
            await conn.execute("SELECT 1")

        return JSONResponse(
            status_code=200,
            content={"status": "ready", "db": "connected"},
        )

    except Exception as exc:
        logger.warning("Readiness check failed", extra={"error": str(exc)})
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "db": "disconnected",
                "message": "Database connection unavailable. Retrying...",
            },
        )

