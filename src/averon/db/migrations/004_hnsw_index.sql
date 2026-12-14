-- =============================================================================
-- Averon — Migration 004: vector index
--
-- Additive only, and safe to run more than once.
-- =============================================================================

-- HNSW index for cosine similarity search on the policy chunk embeddings.
-- (With only a few dozen chunks Postgres will still choose a sequential scan;
--  the index matters once the knowledge base grows.)
CREATE INDEX IF NOT EXISTS document_chunks_embedding_hnsw_idx
    ON document_chunks USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 64);
