"""
Document routes.

GET    /api/v1/documents            List the policy documents (metadata only)
GET    /api/v1/documents/directory  Supplier names and cost centers to use in a request
GET    /api/v1/documents/{doc_key}/{version}/text  The text of one policy document

Uploading a document through the API is not implemented (use scripts/ingest.py).
"""

from fastapi import APIRouter, Depends, HTTPException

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


@router.get("/{doc_key}/{version}/text")
async def read_document(doc_key: str, version: str) -> dict:
    """The sections the agent searches, so a reader can check a cited passage."""
    sections = await HybridSearchStore().document_text(doc_key, version)
    if not sections:
        raise HTTPException(404, "Policy document not found.")
    return {"sections": sections}
