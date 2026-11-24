"""
Embedding provider — wraps Gemini text-embedding-004 (768-dim).

Rule: Only synthetic/redacted data may be sent to free-tier Gemini.
      In production, replace with a paid embedding provider for real data.

Usage:
    provider = GeminiEmbeddingProvider(api_key=settings.gemini_api_key)
    vectors = await provider.embed(["text 1", "text 2"])
"""

import asyncio

from google import genai  # google-genai SDK (replaces deprecated google-generativeai)
from google.genai import types as genai_types

EMBEDDING_MODEL = "text-embedding-004"
EMBEDDING_DIM = 768
# Gemini free tier allows up to 100 texts per batch call
BATCH_SIZE = 100


class EmbeddingProvider:
    """Abstract base — swap implementations without changing calling code."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class GeminiEmbeddingProvider(EmbeddingProvider):
    """
    Embeds text using Gemini text-embedding-004 (768-dim halfvec).

    Free tier note: batches up to 100 texts per call.
    For large ingestion runs, we batch automatically.
    """

    def __init__(self, api_key: str):
        self._client = genai.Client(api_key=api_key)

    async def embed(self, texts: list[str]) -> list[list[float]]:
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
            batch_embeddings = await self._embed_batch(batch)
            all_embeddings.extend(batch_embeddings)

        return all_embeddings

    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Call Gemini embedding API for one batch. Runs in thread pool."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._sync_embed, texts)

    def _sync_embed(self, texts: list[str]) -> list[list[float]]:
        """Synchronous Gemini API call (google-genai SDK is sync for embeddings)."""
        result = self._client.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=texts,
            config=genai_types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT"),
        )
        # result.embeddings is a list of ContentEmbedding objects
        return [list(e.values) for e in result.embeddings]


class FakeEmbeddingProvider(EmbeddingProvider):
    """
    Returns zero vectors — for unit tests only.
    Use this in tests to avoid hitting the real Gemini API.
    """

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * EMBEDDING_DIM for _ in texts]
