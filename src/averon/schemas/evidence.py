"""
Evidence and retrieval schemas — Phase 1 implementation.

EvidenceChunk:   A retrieved document chunk with CRAG grade
CRAGGrade:       Corrective RAG relevance classification

Implements CRAG (Corrective RAG) grading:
Yan et al., arXiv:2401.15884
"""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class CRAGGrade(StrEnum):
    CORRECT = "CORRECT"       # Chunk is relevant — use for generation
    AMBIGUOUS = "AMBIGUOUS"   # Partial relevance — trigger query rewrite + retry
    INCORRECT = "INCORRECT"   # Chunk is irrelevant — escalate or abstain


class EvidenceChunk(BaseModel):
    """A retrieved document chunk, graded by CRAG."""

    chunk_id: UUID
    document_id: UUID
    doc_key: str = Field(description="Document key (e.g., 'procurement_policy').")
    doc_version: str = Field(description="Policy version (e.g., 'v2.1').")
    doc_status: str = Field(description="'ACTIVE' or 'SUPERSEDED'.")
    section_heading: str | None = None
    page_num: int | None = None
    content: str = Field(description="Raw chunk text.")
    crag_grade: CRAGGrade | None = None
    relevance_score: float | None = Field(default=None, ge=0.0, le=1.0)
    rrf_score: float | None = Field(
        default=None,
        description="Reciprocal Rank Fusion combined score (vector + BM25).",
    )


class RetrievalResult(BaseModel):
    """Container for CRAG-graded retrieval results from one query."""

    query: str
    chunks: list[EvidenceChunk] = Field(default_factory=list)
    top_grade: CRAGGrade | None = None
    policy_conflict_detected: bool = False
    conflict_detail: str | None = None
    rewrite_attempted: bool = False
