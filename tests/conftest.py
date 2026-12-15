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
# The guard itself lives in evals/network_guard.py (the offline evaluations use the
# same one). It is installed once, here, before any application code is imported.
# A blocked attempt raises NetworkBlockedError AND is recorded, so the test fails even
# if the application catches the error (see network_guard / pytest_runtest_call below).
# ---------------------------------------------------------------------------

from evals.network_guard import blocked_network_calls, install_network_guard  # noqa: E402

install_network_guard()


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

from evals.offline import (  # noqa: E402
    LOCAL_TEST_DB,
    create_test_db,
    ingest_policies,
    reset_db,
)

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", LOCAL_TEST_DB)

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


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Create the averon_test database (if missing) and apply the real migrations.
    create_test_db refuses any database that is not local and named averon_test."""
    try:
        create_test_db(TEST_DATABASE_URL)
    except psycopg.OperationalError as exc:
        pytest.fail(f"Test Postgres not reachable — start it with docker compose. ({exc})")
    return TEST_DATABASE_URL


@pytest.fixture
async def clean_db(test_db_url, monkeypatch):
    """Empty app + checkpoint tables, re-seed, and point settings at the test DB."""
    from averon.config import get_settings

    await reset_db(test_db_url, TEST_USERS)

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
