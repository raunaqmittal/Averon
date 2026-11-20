"""
LLM Gateway — routes calls through providers via LiteLLM.
Groq (primary) → Gemini (verifier) → OpenRouter (fallback)

Features:
- Model aliases via settings.llm_tier_* (never hardcoded model names)
- Automatic retry on 429/503 with exponential backoff
- Structured JSON output via response_format
- Token/cost accounting logged to Langfuse
Implementation: Phase 2
"""


class LLMGateway:
    """Phase 2 implementation pending."""
    pass
