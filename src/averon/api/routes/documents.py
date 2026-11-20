"""
Document management routes — Phase 1 implementation.

POST   /api/v1/documents/ingest  Admin: ingest a policy document (ADMIN role only)
GET    /api/v1/documents         List all knowledge documents with status
"""

from fastapi import APIRouter

router = APIRouter(prefix="/documents", tags=["Documents"])

# ---------------------------------------------------------------------------
# Phase 1: Full implementation
# ---------------------------------------------------------------------------

