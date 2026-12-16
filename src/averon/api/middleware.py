"""
API authentication and authorization.

Every business route depends on one of these:

    current_user   any active user with a valid API key      → 401 otherwise
    reviewer       a MANAGER, FINANCE or ADMIN user           → 403 otherwise

Clients send:  Authorization: Bearer <api key>
Keys belong to rows in the `users` table (only their SHA-256 hash is stored).
There is no "auth disabled" mode: a missing or unknown key is always refused.

Which reviewer may decide WHICH approval (manager vs finance, and never your own
request) is enforced in ApprovalService.decide(), inside the row-locked transaction.
"""

import logging
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from averon.db.users import find_user_by_key

logger = logging.getLogger(__name__)

_security = HTTPBearer(auto_error=False)

REVIEWER_ROLES = ("MANAGER", "FINANCE", "ADMIN")


@dataclass(frozen=True)
class User:
    id: str
    email: str
    role: str   # REQUESTER | MANAGER | FINANCE | ADMIN
    demo_session_id: str | None = None
    generation: int = 0


async def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_security),
) -> User:
    """Authenticate the request by API key. Raises 401 if the key is missing or unknown."""
    found = await find_user_by_key(credentials.credentials) if credentials else None
    if found is None:
        logger.warning("Unauthorized request: invalid or missing API key")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return User(**found)


async def reviewer(user: User = Depends(current_user)) -> User:
    """Authorize a reviewer-only route. Raises 403 for requesters."""
    if user.role not in REVIEWER_ROLES:
        logger.warning("Forbidden: role may not review", extra={"role": user.role})
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role is not allowed to do this.",
        )
    return user
