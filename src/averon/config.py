"""
Application configuration — single source of truth for all settings.

All environment variables are loaded here via Pydantic Settings.
No other module should read os.environ directly.

Usage:
    from averon.config import get_settings
    settings = get_settings()
    model = settings.llm_tier_fast
"""

from functools import lru_cache

from pydantic import NonNegativeInt, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables and .env file.

    Pydantic Settings reads variables in this priority order:
    1. Environment variables (highest priority)
    2. .env file
    3. Field defaults (lowest priority)
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",          # Silently ignore unknown env vars
        case_sensitive=False,    # GROQ_API_KEY == groq_api_key
    )

    # -------------------------------------------------------------------------
    # Application
    # -------------------------------------------------------------------------
    app_env: str = "development"   # development | production | test
    app_name: str = "Averon"

    # -------------------------------------------------------------------------
    # LLM Model Aliases
    # NEVER hardcode model names in application code — update these env vars
    # when Groq/Gemini change their free-tier roster.
    # -------------------------------------------------------------------------
    llm_tier_fast: str = "groq/openai/gpt-oss-20b"
    """Fastest + cheapest model. Used for: intent classification, extraction."""

    llm_tier_reasoning: str = "groq/openai/gpt-oss-120b"
    """Strongest model. Used for: DAG planning, final synthesis."""

    llm_tier_verifier: str = "gemini/gemini-3.5-flash-lite"
    """Cross-family verifier (Gemini checks Groq output — no same-model bias)."""

    llm_tier_guard: str = "groq/meta-llama/llama-prompt-guard-2-86m"
    """Lightweight prompt injection guard."""

    embedding_model: str = "gemini-embedding-001"
    """Gemini embedding model (google-genai SDK name, no provider prefix). Vectors are
    requested at 768 dimensions. CHANGING THIS MODEL REQUIRES RE-INGESTING EVERY POLICY
    DOCUMENT: vectors from two models must never be mixed (see Docs/deployment.md)."""

    # -------------------------------------------------------------------------
    # LLM API Keys
    # -------------------------------------------------------------------------
    groq_api_key: str = ""
    gemini_api_key: str = ""
    openrouter_api_key: str = ""   # Optional — tertiary fallback

    # -------------------------------------------------------------------------
    # Database (Neon Serverless PostgreSQL)
    # Use NEON_POOL_URL for application runtime (PgBouncer pooled connection)
    # Use NEON_DATABASE_URL for migrations (direct connection)
    # -------------------------------------------------------------------------
    neon_database_url: str = "postgresql://averon:averon@localhost:5432/averon_dev"
    """Direct connection — migrations only. Default: local docker-compose."""

    neon_pool_url: str = "postgresql://averon:averon@localhost:5432/averon_dev"
    """PgBouncer pooled connection — application runtime. Default: local."""

    db_pool_min_size: int = 2
    db_pool_max_size: int = 5
    """Connection pool size. Keep small on Render Free (512 MB RAM)."""

    # -------------------------------------------------------------------------
    # API Authentication — one API key per user (users table, SHA-256 hashed).
    # These three keys are only read by scripts/seed_db.py to create the demo users.
    # Generate each: python -c "import secrets; print(secrets.token_urlsafe(32))"
    # There is no "auth disabled" mode.
    # -------------------------------------------------------------------------
    demo_requester_api_key: str = ""
    demo_manager_api_key: str = ""
    demo_finance_api_key: str = ""

    # -------------------------------------------------------------------------
    # LangSmith Observability (Phase 8 — set these when ready to enable tracing)
    # -------------------------------------------------------------------------
    langsmith_tracing: bool = False
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    langsmith_api_key: str = ""
    langsmith_project: str = "averon"

    # -------------------------------------------------------------------------
    # CORS — allowed origins for the React frontend
    # Development: allow_origins=["*"] is used automatically (see main.py)
    # Production: set CORS_ALLOWED_ORIGINS=https://your-app.pages.dev
    # Comma-separated list; leave empty to block all cross-origin requests.
    # -------------------------------------------------------------------------
    cors_allowed_origins: str = ""

    # -------------------------------------------------------------------------
    # Rate Limiting — protects shared free LLM quotas
    # -------------------------------------------------------------------------
    max_workflows_per_hour: int = 5
    max_workflows_per_day: int = 20

    # The public bootstrap also requires explicit provider ceilings. All demo actors
    # in a session share the same allowances, independent of staff API-key quotas.
    demo_enabled: bool = False
    demo_session_minutes: PositiveInt = 60
    demo_sessions_per_source_hour: PositiveInt = 30
    demo_sessions_per_hour: PositiveInt = 60
    demo_max_stored_sessions: PositiveInt = 1000
    demo_max_runs: NonNegativeInt = 5
    demo_max_edits: NonNegativeInt = 2
    demo_max_concurrent: PositiveInt = 2
    demo_provider_calls_per_hour: NonNegativeInt = 0
    demo_provider_calls_per_day: NonNegativeInt = 0
    demo_provider_tokens_per_day: NonNegativeInt = 0
    demo_max_output_tokens: PositiveInt = 1536

    # -------------------------------------------------------------------------
    # Agent Safety Limits
    # -------------------------------------------------------------------------
    max_recursion_limit: int = 15
    """LangGraph recursion_limit. Hard ceiling on agent steps."""

    max_tokens_per_workflow: int = 25_000
    """Hard token budget per workflow. Prevents runaway LLM loops."""

    # -------------------------------------------------------------------------
    # HITL Approval
    # -------------------------------------------------------------------------
    approval_sla_hours: int = 48
    """Hours before a pending approval_request expires and auto-rejects."""

    # -------------------------------------------------------------------------
    # Risk Tier Thresholds (USD)
    # These match the enterprise policy documents exactly.
    # Changing them here without updating the policy docs breaks Scenario 3.
    # -------------------------------------------------------------------------
    tier_0_max_usd: float = 500.0
    """Tier 0 auto-approve: total ≤ this amount (preferred vendor, no PII)."""

    tier_1_max_usd: float = 5_000.0
    """Tier 1 manager approval: total ≤ this amount."""
    # Tier 2: total > tier_1_max_usd OR unapproved vendor OR PII flag


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return the cached Settings instance.
    Uses lru_cache so the .env file is read only once at startup.

    In tests, call get_settings.cache_clear() to reload settings.
    """
    return Settings()

