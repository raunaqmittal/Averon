"""
Workflow API routes — Phase 5 implementation.

POST   /api/v1/workflows              Submit a new procurement request (async, returns 202)
GET    /api/v1/workflows/{id}/status  Lightweight status polling
GET    /api/v1/workflows/{id}/stream  SSE live execution stream
GET    /api/v1/workflows/{id}         Full ProcurementDecisionPacket
GET    /api/v1/workflows              Paginated workflow history
POST   /api/v1/workflows/{id}/resume  Supply clarification answers
"""

from fastapi import APIRouter

router = APIRouter(prefix="/workflows", tags=["Workflows"])

# ---------------------------------------------------------------------------
# Phase 5: Full implementation
# All routes below will be implemented in Phase 5 (LangGraph Orchestration).
# The router is registered here so the module structure is established.
# ---------------------------------------------------------------------------

