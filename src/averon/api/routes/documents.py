"""
Document management routes — Phase 1 implementation.

POST   /api/v1/documents/ingest  Admin: ingest a policy document (ADMIN role only)
GET    /api/v1/documents         List all knowledge documents with status
"""

from fastapi import APIRouter, Depends

from averon.api.middleware import current_user

# No routes yet. Auth is already on the router so any route added later is protected.
router = APIRouter(
    prefix="/documents", tags=["Documents"], dependencies=[Depends(current_user)]
)

# ---------------------------------------------------------------------------
# Phase 1: Full implementation
# ---------------------------------------------------------------------------

