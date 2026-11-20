"""
API Middleware — authentication, rate limiting, prompt injection screening.

Phase 0: Bearer token authentication (verify_api_key dependency).
Phase 6: Full rate limiting and prompt injection screening added.

Usage in route handlers:
    from averon.api.middleware import verify_api_key
    from fastapi import Depends

    @router.post("/workflows")
    async def create_workflow(
        request: WorkflowRequest,
        _: str = Depends(verify_api_key),
    ):
        ...
"""

import logging

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from averon.config import get_settings

logger = logging.getLogger(__name__)

_security = HTTPBearer(auto_error=False)


async def verify_api_key(
    credentials: HTTPAuthorizationCredentials | None = Depends(_security),
) -> str:
    """
    FastAPI dependency: verify Bearer token against configured API_KEY.

    - If API_KEY is not set (empty string): all requests pass through.
      This is the development default — no auth configuration required.
    - If API_KEY is set: the Authorization header must match exactly.

    Returns the token string on success (can be used for user identification).
    Raises HTTP 401 on failure.
    """
    settings = get_settings()

    # Development mode: no API key configured → allow all requests
    if not settings.api_key:
        logger.debug("Auth bypassed: API_KEY not configured (development mode)")
        return "anonymous"

    if credentials is None or credentials.credentials != settings.api_key:
        logger.warning("Unauthorized request: invalid or missing API key")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error_code": "UNAUTHORIZED",
                "message": "Invalid or missing API key.",
                "details": "Provide a valid key in the Authorization: Bearer <key> header.",
            },
            headers={"WWW-Authenticate": "Bearer"},
        )

    return credentials.credentials

