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
import ipaddress
import os
import socket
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
# litellm downloads a model price list from GitHub when imported unless told to use its local copy
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"


# ---------------------------------------------------------------------------
# Network guard — tests may only talk to this machine (the local Postgres).
#
# Installed once, here, before any application code is imported. It covers the LLM,
# embedding, FX and LangSmith clients alike, because it sits below all of them:
#   - name lookups (socket.getaddrinfo)           → hostnames such as api.groq.com
#   - Python socket connects (sync, and asyncio's selector loop)
#   - Windows' proactor event loop connects
# A blocked attempt raises NetworkBlockedError AND is recorded, so the test fails even
# if the application catches the error (see _network_guard / pytest_runtest_call below).
#
# Not covered: connections opened by C libraries without Python sockets — in this
# project that is only libpq (psycopg). _check_safe() below keeps that one local.
# ---------------------------------------------------------------------------

class NetworkBlockedError(OSError):
    """A test tried to reach a host other than this machine."""


blocked_network_calls: list[str] = []   # filled during a test, checked when it ends


def _is_local(host) -> bool:  # noqa: ANN001
    """True for localhost and loopback addresses (IPv4 127.0.0.0/8 and IPv6 ::1)."""
    if host is None or host == "":
        return True   # "no host" means this machine (used when binding)
    if isinstance(host, bytes):
        host = host.decode()
    if host.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host.split("%")[0])   # drop an IPv6 zone id
    except ValueError:
        return False   # any other hostname is external
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def _block(what: str) -> None:
    blocked_network_calls.append(what)
    raise NetworkBlockedError(f"Blocked by the test network guard: {what}")


def _install_network_guard() -> None:
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def is_external(sock, address) -> bool:  # noqa: ANN001
        internet = sock.family in (socket.AF_INET, socket.AF_INET6)
        return internet and not _is_local(address[0])

    def getaddrinfo(host, *args, **kwargs):  # noqa: ANN001
        if not _is_local(host):
            name = host.decode() if isinstance(host, bytes) else host
            _block(f"name lookup of {name!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):  # noqa: ANN001
        if is_external(self, address):
            _block(f"connection to {address[0]}:{address[1]}")
        return real_connect(self, address)

    def connect_ex(self, address):  # noqa: ANN001
        if is_external(self, address):
            _block(f"connection to {address[0]}:{address[1]}")
        return real_connect_ex(self, address)

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]

    # Windows' default (proactor) event loop connects through IOCP, not socket.connect
    if sys.platform == "win32":
        from asyncio.windows_events import IocpProactor

        real_iocp_connect = IocpProactor.connect

        def iocp_connect(self, conn, address):  # noqa: ANN001
            if is_external(conn, address):
                _block(f"connection to {address[0]}:{address[1]}")
            return real_iocp_connect(self, conn, address)

        IocpProactor.connect = iocp_connect  # type: ignore[method-assign]


_install_network_guard()


def _fail_if_network_was_used() -> None:
    if blocked_network_calls:
        attempts = "; ".join(blocked_network_calls)
        blocked_network_calls.clear()
        pytest.fail(f"Test tried to use the network (blocked): {attempts}", pytrace=False)


@pytest.fixture(autouse=True)
def network_guard():
    """
    Runs for EVERY test. Yields the list of blocked attempts.
    The test fails if that list is not empty when it ends — even when the code under
    test caught the NetworkBlockedError. Only tests of the guard itself clear the list.
    """
    blocked_network_calls.clear()
    yield blocked_network_calls
    _fail_if_network_was_used()   # attempts made during teardown of other fixtures


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):  # noqa: ANN001
    """Fail the test itself (not just its teardown) for attempts made in setup or the test."""
    result = yield
    _fail_if_network_was_used()
    return result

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
# (keys are padded to the 32-character minimum that new_key_hash() enforces)
TEST_USERS = [
    ("requester@averon.test", "REQUESTER", "test-key-requester".ljust(40, "x")),
    ("requester2@averon.test", "REQUESTER", "test-key-requester2".ljust(40, "x")),
    ("manager@averon.test", "MANAGER", "test-key-manager".ljust(40, "x")),
    ("finance@averon.test", "FINANCE", "test-key-finance".ljust(40, "x")),
]
TEST_KEYS = {email.split("@")[0].upper(): key for email, _, key in TEST_USERS}


def auth(who: str) -> dict:
    """Authorization header for a test user: REQUESTER, REQUESTER2, MANAGER or FINANCE."""
    return {"Authorization": f"Bearer {TEST_KEYS[who]}"}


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
    (a string, or a function that gets (messages, model) and returns a string):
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
            text = self.text(messages, model) if callable(self.text) else self.text
            if isinstance(text, Exception):
                raise text
            return text, 10, 5
        answer = self.responses[response_model]
        if isinstance(answer, Exception):
            raise answer
        return answer.model_copy(deep=True), 10, 5
