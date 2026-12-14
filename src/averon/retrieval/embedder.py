"""
Embedding provider — wraps Gemini text-embedding-004 (768-dim).

Rule: Only synthetic/redacted data may be sent to free-tier Gemini.
      In production, replace with a paid embedding provider for real data.

Usage:
    provider = GeminiEmbeddingProvider(api_key=settings.gemini_api_key)
    vectors = await provider.embed(["text 1", "text 2"])
"""

import asyncio
import re
import zlib

from google import genai  # google-genai SDK (replaces deprecated google-generativeai)
from google.genai import types as genai_types

EMBEDDING_MODEL = "text-embedding-004"
EMBEDDING_DIM = 768
# Gemini free tier allows up to 100 texts per batch call
BATCH_SIZE = 100


class EmbeddingProvider:
    """Abstract base — swap implementations without changing calling code."""

    async def embed(
        self, texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT"
    ) -> list[list[float]]:
        """task_type: RETRIEVAL_DOCUMENT when storing text, RETRIEVAL_QUERY when searching."""
        raise NotImplementedError


class GeminiEmbeddingProvider(EmbeddingProvider):
    """
    Embeds text using Gemini text-embedding-004 (768-dim halfvec).

    Free tier note: batches up to 100 texts per call.
    For large ingestion runs, we batch automatically.
    """

    def __init__(self, api_key: str):
        self._client = genai.Client(api_key=api_key)

    async def embed(
        self, texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT"
    ) -> list[list[float]]:
        """
        Embed a list of texts. Returns one vector per text.
        Automatically batches if len(texts) > BATCH_SIZE.
        """
        if not texts:
            return []

        all_embeddings: list[list[float]] = []

        # Process in batches to respect API limits
        for i in range(0, len(texts), BATCH_SIZE):
            batch = texts[i : i + BATCH_SIZE]
            batch_embeddings = await self._embed_batch(batch, task_type)
            all_embeddings.extend(batch_embeddings)

        return all_embeddings

    async def _embed_batch(self, texts: list[str], task_type: str) -> list[list[float]]:
        """Call Gemini embedding API for one batch. Runs in thread pool."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._sync_embed, texts, task_type)

    def _sync_embed(self, texts: list[str], task_type: str) -> list[list[float]]:
        """Synchronous Gemini API call (google-genai SDK is sync for embeddings)."""
        result = self._client.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=texts,
            config=genai_types.EmbedContentConfig(task_type=task_type),
        )
        # result.embeddings is a list of ContentEmbedding objects
        vectors = [list(e.values or []) for e in result.embeddings or []]
        if len(vectors) != len(texts):
            raise RuntimeError(f"Expected {len(texts)} embeddings, got {len(vectors)}")
        return vectors


class FakeEmbeddingProvider(EmbeddingProvider):
    """
    Offline embeddings for tests — no API call.

    Each word adds 1 to one slot of the vector (chosen by a hash of the word),
    so texts that share words get similar vectors. Not semantic, but deterministic
    and good enough to exercise real pgvector search. (All-zero vectors would make
    cosine distance undefined.)
    """

    async def embed(
        self, texts: list[str], task_type: str = "RETRIEVAL_DOCUMENT"
    ) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec = [0.0] * EMBEDDING_DIM
            for word in re.findall(r"\w+", text.lower()) or ["empty"]:
                vec[zlib.crc32(word.encode()) % EMBEDDING_DIM] += 1.0
            vectors.append(vec)
        return vectors
