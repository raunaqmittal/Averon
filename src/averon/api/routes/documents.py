"""
Document routes.

GET    /api/v1/documents            List the policy documents (metadata only)
GET    /api/v1/documents/directory  Supplier names and cost centers to use in a request

Uploading a document through the API is not implemented (use scripts/ingest.py).
"""

from fastapi import APIRouter, Depends

from averon.api.middleware import current_user
from averon.retrieval.store import HybridSearchStore
from averon.tools.erp_db import ERPDatabaseTools

# Auth is on the ROUTER: every route added here needs a valid API key by default.
router = APIRouter(
    prefix="/documents", tags=["Documents"], dependencies=[Depends(current_user)]
)


@router.get("")
async def list_documents() -> dict:
    """Policy documents with version and status. No document text is returned."""
    return {"documents": await HybridSearchStore().list_documents()}


@router.get("/directory")
async def purchasing_directory() -> dict:
    """Names only: no contact details, no balances, no blocked suppliers."""
    return await ERPDatabaseTools().directory()
