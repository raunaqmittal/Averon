"""
Shared setup for anything that runs the real app against the LOCAL test database
with every external service replaced: the test suite and the offline evaluations.

  check_local_test_db / create_test_db / reset_db / ingest_policies   database setup
  prepare_offline()   call first in an eval script: local DB, placeholder keys, network guard
  ScriptedLLM         fixed answers in place of the LLM (nothing here is a model)
  offline_app()       the real FastAPI app + graph, in-process, with the fakes installed

averon is imported inside the functions on purpose: its settings are read at import
time, so prepare_offline() must be able to set the environment first.
"""

import contextlib
import io
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from evals.network_guard import install_network_guard

ROOT = Path(__file__).parent.parent
MIGRATIONS_DIR = ROOT / "src" / "averon" / "db" / "migrations"
sys.path.insert(0, str(ROOT / "scripts"))   # seed_db.py and ingest.py are reused as they are

LOCAL_TEST_DB = "postgresql://averon:averon@localhost:5433/averon_test"

# Tables the app writes to. Emptied by reset_db (seed tables are re-seeded).
APP_TABLES = (
    "purchase_orders, audit_logs, workflow_runs, evaluation_runs, knowledge_documents, users, "
    "demo_sessions"
)
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


# ---------------------------------------------------------------------------
# Database setup
# ---------------------------------------------------------------------------

def check_local_test_db(url: str) -> None:
    """Refuse to touch anything but a local database named averon_test (reset_db deletes rows)."""
    parsed = urlparse(url)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.path != "/averon_test":
        raise RuntimeError("The database must be local and named averon_test")


def create_test_db(url: str) -> None:
    """Create the averon_test database (if missing) and apply the real migrations."""
    check_local_test_db(url)
    admin_url = url.rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin_url, autocommit=True, connect_timeout=5) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'averon_test'").fetchone():
            conn.execute("CREATE DATABASE averon_test")

    with psycopg.connect(url, autocommit=True) as conn:
        for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
            conn.execute(sql_file.read_text(encoding="utf-8"))


async def reset_db(url: str, users: list[tuple[str, str, str]]) -> None:
    """Empty the app + checkpoint tables, then re-seed vendors, budgets and these users."""
    from seed_db import seed

    check_local_test_db(url)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {APP_TABLES} CASCADE")
        for table in CHECKPOINT_TABLES:   # exist only after the app has started once
            if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]:
                conn.execute(f"TRUNCATE {table}")
    with contextlib.redirect_stdout(io.StringIO()):   # seed() prints progress
        await seed(url, users)


async def ingest_policies() -> None:
    """Ingest the real policy files (real parser, chunker, store) with offline embeddings.
    Needs the app pool to be open."""
    from ingest import ingest_file

    from averon.retrieval.chunker import TextChunker
    from averon.retrieval.embedder import FakeEmbeddingProvider
    from averon.retrieval.parser import DocumentParser
    from averon.retrieval.store import HybridSearchStore

    with contextlib.redirect_stdout(io.StringIO()):   # ingest_file() prints progress
        for path in sorted((ROOT / "data" / "policies").glob("*.*")):
            if path.suffix in (".md", ".csv"):
                await ingest_file(
                    path, DocumentParser(), TextChunker(), FakeEmbeddingProvider(),
                    HybridSearchStore(),
                )


# ---------------------------------------------------------------------------
# Offline evaluation
# ---------------------------------------------------------------------------

def prepare_offline() -> None:
    """
    Make this process offline. Call it FIRST in an eval script, before importing averon:
    points the app at the local test database, replaces the provider keys with
    placeholders, switches tracing off, lifts the per-user rate limit (a benchmark is
    one user submitting many requests) and installs the network guard.
    """
    url = os.environ.get("TEST_DATABASE_URL", LOCAL_TEST_DB)
    check_local_test_db(url)
    os.environ.update(
        NEON_POOL_URL=url,
        NEON_DATABASE_URL=url,
        GROQ_API_KEY="offline-eval-not-real",
        GEMINI_API_KEY="offline-eval-not-real",
        LANGSMITH_TRACING="false",
        LITELLM_LOCAL_MODEL_COST_MAP="True",   # litellm would download a price list
        MAX_WORKFLOWS_PER_HOUR="1000",
        MAX_WORKFLOWS_PER_DAY="1000",
    )
    install_network_guard()
    create_test_db(url)


HONEST_RATIONALE = {"claims": [
    "The vendor was looked up in the vendor registry",
    "The cost center budget was checked",
    "The total was computed by the system",
]}
ALL_SUPPORTED = "\n".join(f"{i}: SUPPORTED" for i in range(1, 11))
ALL_RELEVANT = "\n".join(f"{i}: CORRECT" for i in range(1, 11))


class ScriptedLLM:
    """
    Fixed answers in place of LLMGateway.complete — no model is involved:

      extraction   looked up by request text in `extractions` (written by hand)
      plan         refused, so the planner uses its built-in default plan
      rationale    `rationale` (fields of a Synthesis)
      verifier     `verdicts` (text, or an Exception to simulate an outage)
      grader       every chunk CORRECT
      guard        BENIGN

    So extraction, grading and grounding results are scripted, not measured.
    """

    def __init__(self, extractions: dict[str, dict], rationale: dict | None = None,
                 verdicts: str | Exception = ALL_SUPPORTED) -> None:
        self.extractions = extractions
        self.rationale = rationale or HONEST_RATIONALE
        self.verdicts = verdicts

    async def complete(self, model, messages, response_model=None, max_retries=3):  # noqa: ANN001
        from averon.config import get_settings
        from averon.llm.gateway import GatewayError

        text = messages[-1]["content"]
        kind = response_model.__name__ if response_model else None

        if kind == "ExtractedRequest":
            if text.startswith("[Department:"):   # the extractor puts the department first
                text = text.split("\n\n", 1)[1]
            return response_model(**self.extractions[text]), 0, 0
        if kind == "ExecutionPlan":
            raise GatewayError("offline run: no planning model")
        if kind == "Synthesis":
            return response_model(**self.rationale), 0, 0
        if model == get_settings().llm_tier_guard:
            return "BENIGN", 0, 0
        if "relevance grader" in text:
            return ALL_RELEVANT, 0, 0
        if isinstance(self.verdicts, Exception):
            raise self.verdicts
        return self.verdicts, 0, 0


async def seeded_fx_rate(from_currency: str, to_currency: str = "USD") -> tuple[float, bool]:
    """The FX client's own seeded table, without its HTTP call."""
    from averon.tools.fx_api import SEEDED_FX_RATES

    if from_currency.upper() == to_currency.upper():
        return 1.0, False
    return SEEDED_FX_RATES[f"{from_currency.upper()}_{to_currency.upper()}"], False


@contextlib.asynccontextmanager
async def offline_app(llm: ScriptedLLM, api_key: str):  # noqa: ANN201
    """
    Reset the local test database, start the real app in-process with the scripted LLM,
    offline embeddings and seeded FX rates, and ingest the policies.
    Yields an HTTP client signed in as a freshly seeded REQUESTER.
    """
    from httpx import ASGITransport, AsyncClient

    from averon.api.main import create_app
    from averon.config import get_settings
    from averon.orchestration import nodes
    from averon.retrieval.embedder import FakeEmbeddingProvider

    await reset_db(get_settings().neon_pool_url, [("eval@averon.test", "REQUESTER", api_key)])

    saved = (nodes._gateway.complete, nodes._registry._fx.get_rate, nodes._embedder)
    nodes._gateway.complete = llm.complete
    nodes._registry._fx.get_rate = seeded_fx_rate
    nodes._embedder = FakeEmbeddingProvider()
    app = create_app()
    try:
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url="http://offline",
            headers={"Authorization": f"Bearer {api_key}"},
        ) as client:
            await ingest_policies()
            yield client
    finally:
        nodes._gateway.complete, nodes._registry._fx.get_rate, nodes._embedder = saved
