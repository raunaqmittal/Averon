"""
PostgreSQL hybrid search store.

Fuses pgvector HNSW (cosine) + tsvector GIN (BM25) using SQL Reciprocal Rank Fusion.

Two main operations:
  upsert_chunk()   — Insert or update a document chunk with its embedding
  hybrid_search()  — Query: returns top-k chunks ranked by RRF(vector, fulltext)

RRF formula:  score = 1/(60 + vector_rank) + 1/(60 + text_rank)
Higher score = more relevant. Equal scores are ordered by chunk id, so results are repeatable.
"""

import re
from uuid import UUID

from averon.db.pool import get_connection
from averon.schemas.evidence import EvidenceChunk

# ---------------------------------------------------------------------------
# Static SQL templates — no f-strings in SQL (Rule 2).
# Two variants: with and without status filter. Chosen at call time.
# ---------------------------------------------------------------------------
_SQL_WITH_STATUS = """
WITH vector_ranked AS (
    SELECT
        dc.id,
        ROW_NUMBER() OVER (
            ORDER BY dc.embedding <=> %s::halfvec
        ) AS vector_rank
    FROM document_chunks dc
    JOIN knowledge_documents kd ON kd.id = dc.document_id
    WHERE dc.embedding IS NOT NULL
      AND kd.status = %s
),
text_ranked AS (
    SELECT
        dc.id,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank(dc.fts, websearch_to_tsquery('english', %s)) DESC
        ) AS text_rank
    FROM document_chunks dc
    JOIN knowledge_documents kd ON kd.id = dc.document_id
    WHERE dc.fts @@ websearch_to_tsquery('english', %s)
      AND kd.status = %s
),
fused AS (
    SELECT
        COALESCE(vr.id, tr.id) AS id,
        (%s::float8 / (60 + COALESCE(vr.vector_rank, 1000)))
        + (%s::float8 / (60 + COALESCE(tr.text_rank, 1000))) AS rrf_score
    FROM vector_ranked vr
    FULL OUTER JOIN text_ranked tr ON tr.id = vr.id
)
SELECT
    dc.id,
    dc.document_id,
    kd.doc_key,
    kd.version,
    kd.status,
    dc.section_heading,
    dc.page_num,
    dc.content,
    f.rrf_score
FROM fused f
JOIN document_chunks dc ON dc.id = f.id
JOIN knowledge_documents kd ON kd.id = dc.document_id
ORDER BY f.rrf_score DESC, dc.id
LIMIT %s
"""

_SQL_NO_STATUS = """
WITH vector_ranked AS (
    SELECT
        dc.id,
        ROW_NUMBER() OVER (
            ORDER BY dc.embedding <=> %s::halfvec
        ) AS vector_rank
    FROM document_chunks dc
    JOIN knowledge_documents kd ON kd.id = dc.document_id
    WHERE dc.embedding IS NOT NULL
),
text_ranked AS (
    SELECT
        dc.id,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank(dc.fts, websearch_to_tsquery('english', %s)) DESC
        ) AS text_rank
    FROM document_chunks dc
    JOIN knowledge_documents kd ON kd.id = dc.document_id
    WHERE dc.fts @@ websearch_to_tsquery('english', %s)
),
fused AS (
    SELECT
        COALESCE(vr.id, tr.id) AS id,
        (%s::float8 / (60 + COALESCE(vr.vector_rank, 1000)))
        + (%s::float8 / (60 + COALESCE(tr.text_rank, 1000))) AS rrf_score
    FROM vector_ranked vr
    FULL OUTER JOIN text_ranked tr ON tr.id = vr.id
)
SELECT
    dc.id,
    dc.document_id,
    kd.doc_key,
    kd.version,
    kd.status,
    dc.section_heading,
    dc.page_num,
    dc.content,
    f.rrf_score
FROM fused f
JOIN document_chunks dc ON dc.id = f.id
JOIN knowledge_documents kd ON kd.id = dc.document_id
ORDER BY f.rrf_score DESC, dc.id
LIMIT %s
"""


class HybridSearchStore:
    """Stores document chunks and runs hybrid vector + full-text search."""

    async def upsert_document(
        self,
        doc_key: str,
        title: str,
        doc_type: str,
        version: str,
        status: str,
        effective_date: str | None,
        source_hash: str,
        file_path: str,
    ) -> UUID:
        """
        Insert a knowledge document record. Returns the document UUID.
        If a document with the same doc_key + version exists, return its ID.
        """
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                    SELECT id FROM knowledge_documents
                    WHERE doc_key = %s AND version = %s
                    """,
                (doc_key, version),
            )
            row = await cur.fetchone()
            if row:
                return row[0]

            await cur.execute(
                """
                    INSERT INTO knowledge_documents
                        (doc_key, title, doc_type, version, status,
                         effective_date, source_hash, file_path)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                (doc_key, title, doc_type, version, status, effective_date, source_hash, file_path),
            )
            row = await cur.fetchone()
            await conn.commit()
            return row[0]  # type: ignore[index]

    async def upsert_chunk(
        self,
        document_id: UUID,
        chunk_index: int,
        content: str,
        embedding: list[float],
        section_heading: str | None = None,
        page_num: int | None = None,
        metadata: dict | None = None,
    ) -> UUID:
        """
        Insert a chunk with its embedding.
        If chunk_index already exists for the document, update it.
        Returns the chunk UUID.
        """
        import json

        # Format embedding as pgvector literal: '[0.1, 0.2, ...]'
        embedding_str = "[" + ",".join(str(v) for v in embedding) + "]"
        meta_json = json.dumps(metadata or {})

        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                    INSERT INTO document_chunks
                        (document_id, chunk_index, section_heading,
                         page_num, content, embedding, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s::halfvec, %s::jsonb)
                    ON CONFLICT (document_id, chunk_index)
                    DO UPDATE SET
                        content = EXCLUDED.content,
                        embedding = EXCLUDED.embedding,
                        section_heading = EXCLUDED.section_heading,
                        metadata = EXCLUDED.metadata
                    RETURNING id
                    """,
                (
                    str(document_id),
                    chunk_index,
                    section_heading,
                    page_num,
                    content,
                    embedding_str,
                    meta_json,
                ),
            )
            row = await cur.fetchone()
            await conn.commit()
            return row[0]  # type: ignore[index]

    async def delete_chunks_from(self, document_id: UUID, chunk_index: int) -> None:
        """Delete the chunks at this index and after it (left over when a document gets shorter)."""
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM document_chunks WHERE document_id = %s AND chunk_index >= %s",
                (str(document_id), chunk_index),
            )
            await conn.commit()

    async def hybrid_search(
        self,
        query_text: str,
        query_embedding: list[float],
        top_k: int = 5,
        status_filter: str | None = "ACTIVE",
        legs: str = "hybrid",
    ) -> list[EvidenceChunk]:
        """
        Run hybrid search: vector (cosine) + BM25 (tsvector), fused by RRF.

        Args:
            query_text: Raw query string (used for full-text search).
            query_embedding: 768-dim query vector.
            top_k: Number of results to return.
            status_filter: Only return chunks from documents with this status.
                           None = return from all statuses.
            legs: "hybrid" (default), or "vector" / "text" to rank by one leg only
                  (used by the retrieval ablation in evals/ablations.py).

        Returns:
            List of EvidenceChunk sorted by RRF score descending.
        """
        embedding_str = "[" + ",".join(str(v) for v in query_embedding) + "]"

        # Full-text leg: match chunks containing ANY word of the query, ranked by ts_rank.
        # (Requiring every word, as before, almost never matched a whole request.)
        query_text = " or ".join(re.findall(r"\w+", query_text))

        # Weight of each leg in the fused score: (vector, text). 0 switches a leg off.
        weights = {"hybrid": (1, 1), "vector": (1, 0), "text": (0, 1)}[legs]

        sql_params: tuple
        if status_filter:
            sql = _SQL_WITH_STATUS
            # embedding, status (vector CTE), query_text x2, status (text CTE), weights, top_k
            sql_params = (
                embedding_str, status_filter, query_text, query_text, status_filter,
                *weights, top_k,
            )
        else:
            sql = _SQL_NO_STATUS
            # embedding, query_text x2, weights, top_k
            sql_params = (embedding_str, query_text, query_text, *weights, top_k)

        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(sql, sql_params)
            rows = await cur.fetchall()

        chunks = []
        for row in rows:
            chunks.append(
                EvidenceChunk(
                    chunk_id=row[0],
                    document_id=row[1],
                    doc_key=row[2],
                    doc_version=row[3],
                    doc_status=row[4],
                    section_heading=row[5],
                    page_num=row[6],
                    content=row[7],
                    rrf_score=float(row[8]),
                )
            )
        return chunks

    async def statuses_mentioning(self, terms: list[str]) -> dict[str, set[str]]:
        """
        For each term, which document statuses (ACTIVE / SUPERSEDED) it belongs to:
          - a version such as "v1.8"   → status of the policy documents with that version
          - an amount such as "$3,500" → status of the documents whose text contains it
        Used to spot a request that relies on superseded policy.
        """
        found: dict[str, set[str]] = {}
        async with get_connection() as conn, conn.cursor() as cur:
            for term in terms:
                if term.startswith("v"):
                    await cur.execute(
                        "SELECT DISTINCT status FROM knowledge_documents WHERE version = %s",
                        (term,),
                    )
                else:
                    await cur.execute(
                        """
                        SELECT DISTINCT kd.status
                        FROM document_chunks dc
                        JOIN knowledge_documents kd ON kd.id = dc.document_id
                        WHERE position(%s in dc.content) > 0
                        """,
                        (term,),
                    )
                found[term] = {row[0] for row in await cur.fetchall()}
        return found

    async def document_text(self, doc_key: str, version: str) -> list[str]:
        """The stored sections of one policy document, in order. E-mail addresses are hidden."""
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT dc.content FROM document_chunks dc
                JOIN knowledge_documents kd ON kd.id = dc.document_id
                WHERE kd.doc_key = %s AND kd.version = %s
                ORDER BY dc.chunk_index
                """,
                (doc_key, version),
            )
            rows = await cur.fetchall()
        return [re.sub(r"\S+@\S+", "(hidden)", row[0]) for row in rows]

    async def list_documents(self) -> list[dict]:
        """Metadata of every policy document (no text, no file paths), newest version first."""
        async with get_connection() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT kd.doc_key, kd.title, kd.doc_type, kd.version, kd.status,
                       kd.effective_date, COUNT(dc.id)
                FROM knowledge_documents kd
                LEFT JOIN document_chunks dc ON dc.document_id = kd.id
                GROUP BY kd.id
                ORDER BY kd.doc_key, kd.version DESC
                """
            )
            rows = await cur.fetchall()
        return [
            {"doc_key": r[0], "title": r[1], "doc_type": r[2], "version": r[3], "status": r[4],
             "effective_date": r[5].isoformat() if r[5] else None, "chunks": r[6]}
            for r in rows
        ]
