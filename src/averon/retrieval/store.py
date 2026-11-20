"""
PostgreSQL hybrid search store.
Fuses pgvector HNSW (cosine) + tsvector GIN (BM25) using SQL Reciprocal Rank Fusion.
Implementation: Phase 1

SQL RRF pattern used in hybrid_search():
    SELECT ..., (1.0/(60+vector_rank) + 1.0/(60+text_rank)) AS rrf_score
    FROM document_chunks
    ORDER BY rrf_score DESC LIMIT top_k
"""


class HybridSearchStore:
    """Phase 1 implementation pending."""
    pass
