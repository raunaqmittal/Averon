"""Security tests reuse the workflow fixtures (real graph + Postgres; LLM/FX/embeddings faked)."""

from tests.workflow.conftest import fakes, run  # noqa: F401
