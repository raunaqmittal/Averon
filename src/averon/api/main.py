"""
FastAPI application factory and lifespan.

Entry point: averon.api.main:app
Run: uvicorn averon.api.main:app --host 0.0.0.0 --port 8000 --reload

Lifespan manages:
- Database connection pool (psycopg3 AsyncConnectionPool)
- LangGraph graph + AsyncPostgresSaver checkpointer (stored on app.state.graph)
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

# Route modules (import here to register with the app)
from averon.api.routes import approvals, demo, documents, health, workflows
from averon.config import Settings, get_settings
from averon.db.demo import SessionEnded, UsageLimit
from averon.db.pool import close_pool, create_pool
from averon.logging_config import setup_logging

logger = logging.getLogger(__name__)

_ERROR_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "SCHEMA_VALIDATION_ERROR",
    429: "RATE_LIMIT_EXCEEDED",
    503: "SERVICE_UNAVAILABLE",
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """
    FastAPI lifespan context manager.
    Code before 'yield' runs at startup; code after runs at shutdown.
    """
    settings: Settings = get_settings()

    # 1. Configure structured logging first
    log_level = "DEBUG" if settings.app_env == "development" else "INFO"
    setup_logging(level=log_level)

    logger.info("Starting Averon API", extra={"env": settings.app_env})

    # 2. Initialize database connection pool
    await create_pool()

    # 3. Build the LangGraph graph with a durable Postgres checkpointer.
    #    Routes read it from app.state.graph (see api/dependencies.py).
    from averon.orchestration.graph import setup_checkpointer  # noqa: PLC0415

    app.state.graph, checkpoint_pool = await setup_checkpointer()

    # 4. Repair any workflow a crash/restart left marked as RUNNING
    from averon.orchestration.runner import recover_runs  # noqa: PLC0415

    await recover_runs(app.state.graph)

    # 5. LangSmith tracing already activated via env vars — no SDK init needed.
    #    Set LANGSMITH_TRACING=true + LANGSMITH_API_KEY in .env to enable.

    logger.info("Averon API ready")

    yield  # Application runs here

    # Shutdown
    logger.info("Shutting down Averon API")
    await checkpoint_pool.close()
    await close_pool()


def create_app() -> FastAPI:
    """
    Application factory. Returns a configured FastAPI instance.
    Using a factory function (rather than a module-level app) makes
    testing cleaner — each test can create a fresh app instance.
    """
    settings = get_settings()

    app = FastAPI(
        title=f"{settings.app_name} API",
        description=(
            "Agentic AI Procurement & Vendor Approval Workflow Service. "
            "Interprets business requests, retrieves enterprise policies, "
            "invokes tools, and generates structured decisions with "
            "human-in-the-loop approval and hallucination verification."
        ),
        version="0.1.0",
        # Disable interactive docs in production
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url="/redoc" if settings.app_env != "production" else None,
        lifespan=lifespan,
    )

    # -------------------------------------------------------------------------
    # CORS
    # Development: allow all origins (Vite dev server on localhost:5173)
    # Production: locked to Cloudflare Pages domain via CORS_ALLOWED_ORIGINS env var
    # Set CORS_ALLOWED_ORIGINS=https://averon.pages.dev in production .env
    # -------------------------------------------------------------------------
    if settings.app_env == "development":
        cors_origins: list[str] = ["*"]
    else:
        cors_origins = [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()]

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,   # auth is a Bearer header, never a cookie
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Retry-After"],   # the browser shows when a 429 can be retried
    )

    # -------------------------------------------------------------------------
    # Error handlers — every error has the same body:
    #   {"error_code", "message", "details", "trace_id"}
    # Messages are fixed, safe text. Exception text, stack traces, SQL and
    # connection details are only ever written to the server log.
    # -------------------------------------------------------------------------
    def error_body(code: str, message: str, details: object = None) -> dict:
        return {"error_code": code, "message": message, "details": details, "trace_id": None}

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _ERROR_CODES.get(exc.status_code, "ERROR")
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(code, str(exc.detail)),
            headers=exc.headers,
        )

    @app.exception_handler(UsageLimit)
    async def usage_limit(request: Request, exc: UsageLimit) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
        return JSONResponse(error_body(_ERROR_CODES[429], str(exc)), 429, headers=headers)

    @app.exception_handler(SessionEnded)
    async def session_ended(request: Request, exc: SessionEnded) -> JSONResponse:
        return JSONResponse(error_body(_ERROR_CODES[401], "Demo session ended."), 401,
                            headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Field name + problem only — the submitted values are not echoed back
        problems = [
            {"field": ".".join(str(part) for part in err["loc"]), "problem": err["msg"]}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_body("SCHEMA_VALIDATION_ERROR", "Request validation failed.", problems),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "Unhandled exception",
            extra={"path": request.url.path, "error_type": type(exc).__name__},
            exc_info=exc,
        )
        return JSONResponse(
            status_code=500,
            content=error_body("INTERNAL_SERVER_ERROR", "An unexpected error occurred."),
        )

    # -------------------------------------------------------------------------
    # Route registration
    # Health routes at root (Render's health probe hits /health, /ready)
    # All business routes under /api/v1
    # -------------------------------------------------------------------------
    app.include_router(health.router)
    app.include_router(demo.bootstrap)
    app.include_router(demo.router, prefix="/api/v1")
    app.include_router(workflows.router, prefix="/api/v1")
    app.include_router(approvals.router, prefix="/api/v1")
    app.include_router(documents.router, prefix="/api/v1")

    return app


# Module-level app instance (required by uvicorn: averon.api.main:app)
app = create_app()


if __name__ == "__main__":
    import uvicorn

    # reload=True runs the app in a subprocess, where uvicorn uses the selector event
    # loop that psycopg's async driver needs on Windows.
    uvicorn.run("averon.api.main:app", host="0.0.0.0", port=8000, reload=True)
