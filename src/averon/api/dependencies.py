"""
FastAPI dependency providers.

Centralizes shared dependencies (DB connection, settings, auth)
so route handlers stay clean and testable.
"""

from typing import Annotated, Any

from fastapi import Depends, Request
from psycopg import AsyncConnection

from averon.api.middleware import verify_api_key
from averon.config import Settings, get_settings
from averon.db.pool import get_connection


async def _get_db_connection():
    """Yield a database connection from the pool."""
    async with get_connection() as conn:
        yield conn


def _get_graph(request: Request) -> Any:
    """Return the checkpointed LangGraph graph built in the lifespan."""
    return request.app.state.graph


# Type aliases for use in route function signatures
# Example: async def my_route(db: DBConn, settings: AppSettings): ...
DBConn = Annotated[AsyncConnection, Depends(_get_db_connection)]
AppSettings = Annotated[Settings, Depends(get_settings)]
AuthToken = Annotated[str, Depends(verify_api_key)]
Graph = Annotated[Any, Depends(_get_graph)]

