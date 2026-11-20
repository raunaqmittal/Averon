"""
Embedding provider — wraps Gemini text-embedding-004 (768-dim).
Interface: EmbeddingProvider.embed(texts) → list[list[float]]
Implementation: Phase 1
"""


class EmbeddingProvider:
    """Abstract base — swap implementations without changing calling code."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Phase 1 implementation pending."""
    pass
