"""
Shared test fixtures.

Unit tests need nothing from here.
Integration / workflow tests use a REAL Postgres (pgvector) database:

    $env:AVERON_DB_PORT = "5433"; docker compose up db -d
    uv run pytest tests/ -v

Override the location with TEST_DATABASE_URL. The database must be local and
named averon_test, because the `db` fixture deletes rows before every test.
"""

import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import pytest
from pydantic import BaseModel

# Tests must never send traces to LangSmith, even if the developer's .env enables it.
# Set before any averon/litellm import (litellm loads .env but won't override this).
os.environ["LANGSMITH_TRACING"] = "false"
# ...and must never be able to authenticate to a real LLM provider with the developer's keys.
os.environ["GROQ_API_KEY"] = "test-key-not-real"
os.environ["GEMINI_API_KEY"] = "test-key-not-real"

ROOT = Path(__file__).parent.parent
MIGRATIONS_DIR = ROOT / "src" / "averon" / "db" / "migrations"
sys.path.insert(0, str(ROOT / "scripts"))  # so tests can reuse scripts/seed_db.py

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://averon:averon@localhost:5433/averon_test"
)

# Tables the app writes to. Cleared before every DB test (seed tables are re-seeded).
APP_TABLES = (
    "purchase_orders, audit_logs, workflow_runs, evaluation_runs, knowledge_documents, users"
)
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

# Test users, re-created before every DB test: (email, role, api_key)
TEST_USERS = [
    ("requester@averon.test", "REQUESTER", "test-key-requester"),
    ("requester2@averon.test", "REQUESTER", "test-key-requester2"),
    ("manager@averon.test", "MANAGER", "test-key-manager"),
    ("finance@averon.test", "FINANCE", "test-key-finance"),
]
TEST_KEYS = {email.split("@")[0].upper(): key for email, _, key in TEST_USERS}


def auth(who: str) -> dict:
    """Authorization header for a test user: REQUESTER, REQUESTER2, MANAGER or FINANCE."""
    return {"Authorization": f"Bearer {TEST_KEYS[who]}"}


@pytest.fixture(autouse=True)
def _no_real_llm_calls(monkeypatch):
    """
    Safety net for EVERY test: a real LLM network call fails the test immediately.
    Tests that exercise the gateway patch averon.llm.gateway.acompletion themselves,
    which replaces this guard for the duration of that test.
    """
    async def blocked(*args, **kwargs):
        raise AssertionError("A test tried to call a real LLM. Fake the gateway instead.")

    monkeypatch.setattr("averon.llm.gateway.acompletion", blocked)


@pytest.fixture(scope="session")
def event_loop_policy():
    """psycopg3 async needs the selector event loop on Windows."""
    if sys.platform == "win32":
        return asyncio.WindowsSelectorEventLoopPolicy()
    return asyncio.DefaultEventLoopPolicy()


def _check_safe(url: str) -> None:
    """Refuse to run destructive fixtures against anything but a local test DB."""
    parsed = urlparse(url)
    if parsed.hostname not in ("localhost", "127.0.0.1") or parsed.path != "/averon_test":
        raise RuntimeError("TEST_DATABASE_URL must point to a local database named averon_test")


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Create the averon_test database (if missing) and apply the real migrations."""
    _check_safe(TEST_DATABASE_URL)
    admin_url = TEST_DATABASE_URL.rsplit("/", 1)[0] + "/postgres"

    try:
        conn = psycopg.connect(admin_url, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError as exc:
        pytest.fail(f"Test Postgres not reachable — start it with docker compose. ({exc})")

    with conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = 'averon_test'").fetchone()
        if not exists:
            conn.execute("CREATE DATABASE averon_test")

    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
            conn.execute(sql_file.read_text(encoding="utf-8"))

    return TEST_DATABASE_URL


@pytest.fixture
async def clean_db(test_db_url, monkeypatch):
    """Empty app + checkpoint tables, re-seed, and point settings at the test DB."""
    from seed_db import seed

    from averon.config import get_settings

    with psycopg.connect(test_db_url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {APP_TABLES} CASCADE")
        for table in CHECKPOINT_TABLES:  # exist only after the app has started once
            if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]:
                conn.execute(f"TRUNCATE {table}")
    await seed(test_db_url, TEST_USERS)

    monkeypatch.setenv("NEON_POOL_URL", test_db_url)
    monkeypatch.setenv("NEON_DATABASE_URL", test_db_url)
    get_settings.cache_clear()

    yield test_db_url

    get_settings.cache_clear()


@pytest.fixture
async def db(clean_db):
    """Clean database + the real application pool (for tool/store tests). Yields the DB URL."""
    from averon.db.pool import close_pool, create_pool

    await create_pool()
    yield clean_db
    await close_pool()


@pytest.fixture
async def app(clean_db):
    """The real FastAPI app with its real lifespan running (pool + checkpointed graph)."""
    from averon.api.main import create_app

    application = create_app()
    async with application.router.lifespan_context(application):
        yield application


async def ingest_policies() -> None:
    """Ingest the real policy files (real parser, chunker, store) with offline embeddings.
    Needs the app pool to be open."""
    from ingest import ingest_file

    from averon.retrieval.chunker import TextChunker
    from averon.retrieval.embedder import FakeEmbeddingProvider
    from averon.retrieval.parser import DocumentParser
    from averon.retrieval.store import HybridSearchStore

    for path in sorted((ROOT / "data" / "policies").glob("*.*")):
        if path.suffix in (".md", ".csv"):
            await ingest_file(
                path, DocumentParser(), TextChunker(), FakeEmbeddingProvider(), HybridSearchStore()
            )


@pytest.fixture
async def policies(app):
    await ingest_policies()


@pytest.fixture
async def client(app):
    """HTTP client talking to the app in-process, signed in as the FINANCE test user.
    Pass headers=auth("MANAGER") etc. on a call to act as someone else."""
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test",
                           headers=auth("FINANCE")) as c:
        yield c


@pytest.fixture
async def anon_client(app):
    """HTTP client with NO API key. Server errors come back as responses, not exceptions."""
    from httpx import ASGITransport, AsyncClient

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class FakeGateway:
    """
    Stand-in for LLMGateway: returns scripted answers instead of calling an LLM.

    Script structured answers by response model class, plain-text answers with `text`
    (a string, or a function that gets the messages and returns a string):
        gw = FakeGateway({ExtractedRequest: extracted, ExecutionPlan: plan}, text="1: SUPPORTED")
    An Exception as an answer is raised instead of returned.
    Every call is recorded in gw.calls. Returns the same 3-tuple as the real gateway.
    """

    def __init__(self, responses: dict | None = None, text="") -> None:  # noqa: ANN001
        self.responses = responses or {}
        self.text = text
        self.calls: list[dict] = []

    async def complete(
        self,
        model: str,
        messages: list[dict],
        response_model: type[BaseModel] | None = None,
        max_retries: int = 3,
    ) -> tuple[BaseModel | str, int, int]:
        self.calls.append({"model": model, "messages": messages, "response_model": response_model})
        if response_model is None:
            text = self.text(messages) if callable(self.text) else self.text
            if isinstance(text, Exception):
                raise text
            return text, 10, 5
        answer = self.responses[response_model]
        if isinstance(answer, Exception):
            raise answer
        return answer.model_copy(deep=True), 10, 5
