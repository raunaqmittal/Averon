"""
Startup tests — the real FastAPI lifespan against a real Postgres. No mocks.

Proves the app boots, the LangGraph checkpointer is attached, and state written
through the graph is durable (readable by a freshly started app).
"""

import psycopg
import pytest

pytestmark = pytest.mark.integration

CHECKPOINT_TABLES = {
    "checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations",
}


async def test_app_starts_and_is_ready(client):
    assert (await client.get("/health")).status_code == 200

    ready = await client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["db"] == "connected"


async def test_lifespan_creates_checkpoint_tables(app, clean_db):
    with psycopg.connect(clean_db) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()
    assert {r[0] for r in rows} >= CHECKPOINT_TABLES


async def test_graph_has_checkpointer(app):
    graph = app.state.graph
    assert graph.checkpointer is not None

    # Reading state for a thread that never ran must work (it used to raise).
    state = await graph.aget_state({"configurable": {"thread_id": "no-such-thread"}})
    assert state.values == {}


async def test_checkpoint_survives_app_restart(clean_db):
    """State saved by one app instance is readable by a brand-new instance."""
    from averon.api.main import create_app

    config = {"configurable": {"thread_id": "restart-test"}}

    first = create_app()
    async with first.router.lifespan_context(first):
        await first.state.graph.aupdate_state(config, {"raw_request": "4 mice from CDW"})

    second = create_app()
    async with second.router.lifespan_context(second):
        state = await second.state.graph.aget_state(config)

    assert state.values["raw_request"] == "4 mice from CDW"


async def test_status_route_uses_checkpointed_graph(client, app):
    """The status route must read from the durable graph, not error out."""
    config = {"configurable": {"thread_id": "wf-123"}}
    await app.state.graph.aupdate_state(config, {"risk_tier": "TIER_1"})

    resp = await client.get("/api/v1/workflows/wf-123/status")
    assert resp.status_code == 200
    assert resp.json()["risk_tier"] == "TIER_1"
