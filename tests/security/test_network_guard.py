"""
The network guard (evals/network_guard.py, installed by tests/conftest.py): external
connections are blocked,
a blocked attempt fails the test even when the code swallows the error, and the
local Postgres stays usable.

Addresses used: 192.0.2.1 and 2001:db8::1 are reserved documentation ranges — nothing
answers there, so even a hole in the guard could not reach a real service.
Each test clears the recorded attempts at the end; otherwise the guard would fail it.
"""

import asyncio
import socket
import sys
import threading

import httpx
import psycopg
import pytest
from evals.network_guard import NetworkBlockedError, _is_local

pytestmark = pytest.mark.security

EXTERNAL_V4 = "192.0.2.1"
EXTERNAL_V6 = "2001:db8::1"


# ---------------------------------------------------------------------------
# What counts as local
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host", [
    "localhost", "LOCALHOST", "127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1", b"127.0.0.1",
    None, "",
])
def test_loopback_addresses_are_local(host):
    assert _is_local(host) is True


@pytest.mark.parametrize("host", [
    EXTERNAL_V4, EXTERNAL_V6, "8.8.8.8", "10.0.0.5", "192.168.1.10", "0.0.0.0", "::",
    "::ffff:8.8.8.8", "api.groq.com", "localhost.evil.com", "127.0.0.1.evil.com",
])
def test_everything_else_is_external(host):
    assert _is_local(host) is False


# ---------------------------------------------------------------------------
# Synchronous code
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("address", [(EXTERNAL_V4, 443), (EXTERNAL_V6, 443)])
def test_direct_ip_connection_is_blocked(network_guard, address):
    family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        with pytest.raises(NetworkBlockedError):
            sock.connect(address)
        with pytest.raises(NetworkBlockedError):
            sock.connect_ex(address)

    assert network_guard == [f"connection to {address[0]}:443"] * 2
    network_guard.clear()


def test_hostname_resolution_is_blocked(network_guard):
    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo("api.groq.com", 443)
    with pytest.raises(NetworkBlockedError):
        socket.create_connection(("example.com", 80), timeout=1)

    assert network_guard == ["name lookup of 'api.groq.com'", "name lookup of 'example.com'"]
    network_guard.clear()


@pytest.mark.parametrize("url", [f"http://{EXTERNAL_V4}/", "https://open.er-api.com/v6/latest/EUR"])
def test_sync_http_request_is_blocked(network_guard, url):
    with pytest.raises(httpx.ConnectError):
        httpx.get(url, timeout=2)

    assert len(network_guard) == 1
    network_guard.clear()


# ---------------------------------------------------------------------------
# asyncio (pytest-asyncio runs these on the selector loop, as the app's tests do)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host", [EXTERNAL_V4, EXTERNAL_V6, "api.groq.com"])
async def test_asyncio_connection_is_blocked(network_guard, host):
    with pytest.raises(NetworkBlockedError):
        await asyncio.open_connection(host, 443)

    assert len(network_guard) == 1 and host in network_guard[0]
    network_guard.clear()


@pytest.mark.parametrize("url", [f"http://{EXTERNAL_V4}/", "https://api.groq.com/openai/v1/models"])
async def test_async_http_request_is_blocked(network_guard, url):
    async with httpx.AsyncClient(timeout=2) as client:
        with pytest.raises(httpx.ConnectError):
            await client.get(url)

    assert len(network_guard) == 1
    network_guard.clear()


@pytest.mark.skipif(sys.platform != "win32", reason="the proactor loop exists only on Windows")
@pytest.mark.parametrize("host", [EXTERNAL_V4, EXTERNAL_V6, "api.groq.com"])
def test_windows_proactor_loop_connection_is_blocked(network_guard, host):
    """Windows' default event loop connects through IOCP instead of socket.connect."""
    outcome: list[BaseException | None] = []

    def run_in_proactor_loop():
        loop = asyncio.ProactorEventLoop()
        try:
            loop.run_until_complete(asyncio.wait_for(asyncio.open_connection(host, 443), 5))
            outcome.append(None)
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)
        finally:
            loop.close()

    thread = threading.Thread(target=run_in_proactor_loop)
    thread.start()
    thread.join()

    assert isinstance(outcome[0], NetworkBlockedError)
    assert len(network_guard) == 1 and host in network_guard[0]
    network_guard.clear()


# ---------------------------------------------------------------------------
# The application's own external clients — with NOTHING faked
# ---------------------------------------------------------------------------

async def test_real_llm_gateway_cannot_reach_its_provider(network_guard):
    """The path of the earlier incident: a real LLMGateway that no test faked.
    The gateway turns the failure into GatewayError; the guard still recorded it."""
    from averon.llm.gateway import GatewayError, LLMGateway

    with pytest.raises(GatewayError):
        await LLMGateway().complete(
            model="groq/llama-3.1-8b-instant",
            messages=[{"role": "user", "content": "synthetic guard test"}],
            max_retries=1,
        )

    assert network_guard and all("groq" in attempt for attempt in network_guard)
    network_guard.clear()


async def test_real_fx_client_cannot_reach_its_api(network_guard):
    """FXAPIClient swallows the failure and returns its seeded rate — still recorded."""
    from averon.tools.fx_api import FXAPIClient

    rate, degraded = await FXAPIClient().get_rate("EUR")

    assert (rate, degraded) == (1.085, True)
    assert network_guard == ["name lookup of 'open.er-api.com'"]
    network_guard.clear()


async def test_real_embedding_client_cannot_reach_its_api(network_guard):
    from averon.retrieval.embedder import GeminiEmbeddingProvider

    with pytest.raises(Exception):  # noqa: B017, PT011 — any failure; the point is the record
        await GeminiEmbeddingProvider(api_key="test-key-not-real").embed(["synthetic guard test"])

    assert network_guard and all("googleapis" in attempt for attempt in network_guard)
    network_guard.clear()


# ---------------------------------------------------------------------------
# A blocked attempt fails the test, even when the code swallows the error
# ---------------------------------------------------------------------------

def test_swallowed_network_attempt_still_fails_the_test(pytester):
    """Run a tiny test suite with the same guard and check the verdicts."""
    pytester.makeconftest(
        "from tests.conftest import network_guard, pytest_runtest_call  # noqa: F401\n"
    )
    pytester.makepyfile("""
        import socket

        def test_swallows_the_error():
            try:
                socket.create_connection(("192.0.2.1", 443), timeout=1)
            except OSError:
                pass                      # application code hiding the failure

        def test_swallows_a_name_lookup():
            try:
                socket.getaddrinfo("api.groq.com", 443)
            except Exception:
                pass

        def test_uses_no_network():
            assert 1 + 1 == 2

        def test_talks_to_this_machine_only():
            try:
                socket.create_connection(("127.0.0.1", 1), timeout=1)   # closed port
            except OSError:               # refused or timed out by the OS — not by the guard
                pass
    """)

    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")

    result.assert_outcomes(passed=2, failed=2)
    result.stdout.fnmatch_lines([
        "*Test tried to use the network (blocked): *192.0.2.1*",
        "*Test tried to use the network (blocked): name lookup of 'api.groq.com'*",
    ])


def test_network_attempt_during_fixture_teardown_is_reported(pytester):
    pytester.makeconftest(
        "from tests.conftest import network_guard, pytest_runtest_call  # noqa: F401\n"
    )
    pytester.makepyfile("""
        import socket
        import pytest

        @pytest.fixture
        def leaky():
            yield
            try:
                socket.getaddrinfo("api.smith.langchain.com", 443)
            except Exception:
                pass

        def test_with_leaky_fixture(leaky):
            pass
    """)

    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")

    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*name lookup of 'api.smith.langchain.com'*"])


# ---------------------------------------------------------------------------
# Localhost stays usable
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("address", [("127.0.0.1", 1), ("::1", 1), ("localhost", 1)])
def test_loopback_connections_are_not_blocked(network_guard, address):
    """Port 1 is closed, so the connection is refused by the OS — not by the guard."""
    with pytest.raises(OSError) as caught:
        socket.create_connection(address, timeout=2)

    assert not isinstance(caught.value, NetworkBlockedError)
    assert network_guard == []


async def test_local_postgres_works_with_the_guard_active(db, network_guard):
    from averon.db.pool import get_connection

    with psycopg.connect(db) as conn:                                   # sync driver
        assert conn.execute("SELECT 1").fetchone() == (1,)

    async with get_connection() as conn, conn.cursor() as cur:          # async pool
        await cur.execute("SELECT COUNT(*) FROM enterprise_vendors")
        assert (await cur.fetchone())[0] == 11     # one per row of preferred_vendors.csv

    assert network_guard == []
