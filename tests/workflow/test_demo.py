"""Local-only demo contract. Real auth, Postgres, checkpoints and financial tools."""

import asyncio

import psycopg
import pytest

from averon.config import get_settings
from tests.conftest import auth
from tests.workflow.helpers import KEYBOARDS, LAPTOPS, MICE, llm_plan, rows

pytestmark = pytest.mark.workflow
API = "/api/v1"
WF = API + "/workflows"
APP = API + "/approvals"
BODY = {"request_text": "Please buy the synthetic test purchase for our team."}


@pytest.fixture
def enabled(app, monkeypatch):
    cfg = get_settings()
    for name, value in {
        "demo_enabled": True,
        "demo_provider_calls_per_hour": 50,
        "demo_provider_calls_per_day": 100,
        "demo_provider_tokens_per_day": 300000,
    }.items():
        monkeypatch.setattr(cfg, name, value)
    return cfg


def bearer(result):
    assert result.headers["cache-control"] == "no-store"
    return {"Authorization": "Bearer " + result.json()["token"]}


async def new(c):
    res = await c.post("/demo/sessions")
    assert res.status_code == 201, res.text
    assert res.json()["role"] == "REQUESTER"
    return bearer(res)


async def switch(c, h, role):
    res = await c.post(API + "/demo/role", headers=h, json={"role": role})
    assert res.status_code == 200, res.text
    assert res.json()["role"] == role
    return bearer(res)


async def submit(c, h, key="same"):
    return await c.post(WF, headers={**h, "Idempotency-Key": key}, json=BODY)


async def test_demo_default_closed_and_staff_cannot_switch(anon_client):
    c = anon_client
    assert (await c.post("/demo/sessions")).status_code == 503
    h = auth("FINANCE")
    assert (await c.get(API + "/me", headers=h)).json()["is_demo"] is False
    assert (
        await c.post(API + "/demo/role", headers=h, json={"role": "MANAGER"})
    ).status_code == 403
    assert (await c.delete(API + "/demo/session", headers=h)).status_code == 403


async def test_rotation_exit_expiry_and_limits(enabled, anon_client, clean_db):
    c = anon_client
    enabled.demo_sessions_per_source_hour = 2
    a = await new(c)
    me = (await c.get(API + "/me", headers=a)).json()
    assert me["runs_remaining"] == 5 and me["edits_remaining"] == 2
    assert len(rows(clean_db, "SELECT * FROM users WHERE demo_session_id IS NOT NULL")) == 3
    for bad in ({"role": "ADMIN"}, {"role": "FINANCE", "user_id": "other"}):
        assert (await c.post(API + "/demo/role", headers=a, json=bad)).status_code == 422
    b = await switch(c, a, "MANAGER")
    assert (await c.get(API + "/me", headers=a)).status_code == 401
    assert (await submit(c, b)).status_code == 403
    assert (await c.delete(API + "/demo/session", headers=b)).status_code == 204
    assert (await c.get(API + "/me", headers=b)).status_code == 401
    other = await new(c)
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE demo_sessions SET expires_at = NOW() - interval '1 second'")
    assert (await c.get(API + "/me", headers=other)).status_code == 401
    assert (await c.post("/demo/sessions")).status_code == 429


async def test_scoped_workflows_and_edit(enabled, anon_client, policies, fakes, clean_db):
    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    a, b = await new(c), await new(c)
    ids = [(await submit(c, h)).json()["workflow_id"] for h in (a, b, auth("REQUESTER"))]
    assert len(set(ids)) == 3
    assert (await c.get(APP + "/pending", headers=a)).status_code == 403
    ma, mb = await switch(c, a, "MANAGER"), await switch(c, b, "FINANCE")
    for h, own in zip((ma, mb, auth("FINANCE")), ids, strict=True):
        assert (await c.get(WF, headers=h)).json()["total"] == 1
        assert (await c.get(WF + "/stats", headers=h)).json()["total_runs"] == 1
        queue = (await c.get(APP + "/pending", headers=h)).json()["pending"]
        assert [x["workflow_id"] for x in queue] == [own]
        for foreign in set(ids) - {own}:
            for tail in ("", "/trace", "/status"):
                assert (await c.get(f"{WF}/{foreign}{tail}", headers=h)).status_code == 404
            for op in ("approve", "reject"):
                res = await c.post(
                    f"{APP}/{foreign}/{op}", headers=h, json={"rejection_reason": "no"}
                )
                assert res.status_code == (409 if h == auth("FINANCE") else 404)
    edit = {"edited_args": {"quantity": 5}, "reviewer_note": "private edit note"}
    res = await c.post(f"{APP}/{ids[0]}/approve", headers=ma, json=edit)
    assert res.json()["final_packet"]["po_number"].startswith("DEMO-")
    assert (await c.post(f"{APP}/{ids[0]}/approve", headers=ma, json={})).status_code == 409
    assert (await c.get(API + "/me", headers=ma)).json()["edits_remaining"] == 1
    assert (await c.get(WF + "/stats", headers=mb)).json()["by_status"] == {"AWAITING_APPROVAL": 1}
    budgets = rows(
        clean_db, "SELECT reserved_usd FROM demo_budgets WHERE cost_center='IT-HARDWARE'"
    )
    assert sorted(x["reserved_usd"] for x in budgets) == [0, 420]
    assert (
        rows(
            clean_db, "SELECT reserved_usd FROM enterprise_budgets WHERE cost_center='IT-HARDWARE'"
        )[0]["reserved_usd"]
        == 0
    )
    payload = str(
        rows(clean_db, "SELECT payload_json FROM audit_logs WHERE workflow_id=%s", (ids[0],))
    )
    assert BODY["request_text"] not in payload and "private edit note" not in payload


async def test_duplicate_at_limit_and_private_baseline(
    enabled, anon_client, policies, fakes, clean_db
):
    enabled.demo_max_runs = 1
    c = anon_client
    fakes.set_llm(MICE, llm_plan())
    with psycopg.connect(clean_db) as conn:
        conn.execute(
            "UPDATE enterprise_budgets SET reserved_usd=28000 WHERE cost_center='IT-HARDWARE'"
        )
    a = await new(c)
    calls = await asyncio.gather(submit(c, a), submit(c, a))
    assert sorted(x.json()["status"] for x in calls) == ["DUPLICATE", "RUNNING"]
    wf = calls[0].json()["workflow_id"]
    assert (await c.get(WF + "/" + wf, headers=a)).json()["total_usd"] == 380
    assert (await submit(c, a)).json()["workflow_id"] == wf
    assert (await submit(c, a, "second")).status_code == 429
    assert len(rows(clean_db, "SELECT * FROM purchase_orders")) == 1
    assert (
        rows(clean_db, "SELECT reserved_usd FROM demo_budgets WHERE cost_center='IT-HARDWARE'")[0][
            "reserved_usd"
        ]
        == 380
    )


async def test_finance_only_edit_quota_and_free_reject(enabled, anon_client, policies, fakes):
    c = anon_client
    enabled.demo_max_edits = 0
    fakes.set_llm(LAPTOPS, llm_plan())
    wf = (await submit(c, await new(c))).json()["workflow_id"]
    # Use the active requester for a second session to verify same-role isolation.
    a = await new(c)
    own = (await submit(c, a)).json()["workflow_id"]
    manager = await switch(c, a, "MANAGER")
    assert (await c.post(f"{APP}/{own}/approve", headers=manager, json={})).status_code == 403
    finance = await switch(c, manager, "FINANCE")
    assert (await c.post(f"{APP}/{wf}/approve", headers=finance, json={})).status_code == 404
    assert (
        await c.post(f"{APP}/{own}/approve", headers=finance, json={"edited_args": {"quantity": 2}})
    ).status_code == 429
    res = await c.post(f"{APP}/{own}/reject", headers=finance, json={"rejection_reason": "Decline"})
    assert res.json()["final_packet"]["status"] == "REJECTED"


async def test_concurrent_admission_and_duplicate_replay(
    enabled, anon_client, monkeypatch, clean_db
):
    from averon.api.routes import workflows
    from averon.db.workflow_store import mark_failed

    async def stay_running(*args):
        pass

    monkeypatch.setattr(workflows, "run_workflow", stay_running)
    enabled.demo_max_concurrent = 1
    c = anon_client
    a, b = await new(c), await new(c)
    res = await asyncio.gather(submit(c, a), submit(c, b))
    assert sorted(x.status_code for x in res) == [202, 429]
    winner, loser = (a, b) if res[0].status_code == 202 else (b, a)
    assert (await submit(c, winner, "another")).status_code == 429
    duplicate = await submit(c, winner)
    assert duplicate.json()["status"] == "DUPLICATE"
    assert (await c.get(API + "/me", headers=loser)).json()["runs_remaining"] == 5
    await mark_failed(duplicate.json()["workflow_id"], "synthetic interruption")
    assert (await submit(c, loser)).status_code == 202
    assert sum(r["runs"] for r in rows(clean_db, "SELECT runs FROM demo_sessions")) == 2


async def test_restart_and_no_staff_fallback(enabled, anon_client, app, clean_db, fakes, policies):
    from averon.approval.approval_service import ApprovalService
    from averon.db.users import find_user_by_key
    from averon.orchestration.runner import recover_runs
    from averon.tools.erp_db import ERPDatabaseTools, InsufficientBudgetError

    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    a = await new(c)
    wf = (await submit(c, a)).json()["workflow_id"]
    state = await app.state.graph.aget_state({"configurable": {"thread_id": wf}})
    assert state.values["user_id"] == (await c.get(API + "/me", headers=a)).json()["user_id"]
    manager = await switch(c, a, "MANAGER")
    actor = await find_user_by_key(manager["Authorization"].split()[1])
    await ApprovalService().decide(
        wf, {"decision": "EDITED", "edited_args": {"quantity": 5}}, actor
    )
    await recover_runs(app.state.graph)
    await recover_runs(app.state.graph)
    assert (await c.get(WF + "/" + wf, headers=manager)).json()["total_usd"] == 420
    assert len(rows(clean_db, "SELECT * FROM purchase_orders")) == 1
    with psycopg.connect(clean_db) as conn:
        conn.execute("DELETE FROM demo_budgets WHERE cost_center='LEGAL'")
    erp = ERPDatabaseTools()
    assert await erp.check_budget("LEGAL", wf) is None
    wf2 = (await submit(c, await switch(c, manager, "REQUESTER"), "next")).json()["workflow_id"]
    with pytest.raises(InsufficientBudgetError):
        await erp.create_purchase_order("CDW-001", "LEGAL", 10, "unique", wf2)
    assert len(rows(clean_db, "SELECT * FROM purchase_orders")) == 1


async def test_provider_attempts_and_tokens(enabled, anon_client, monkeypatch, clean_db):
    from unittest.mock import AsyncMock

    from litellm import RateLimitError

    from averon.api.routes import workflows
    from averon.db import demo
    from averon.llm import gateway
    from averon.orchestration.runner import execution_scope
    from averon.retrieval.embedder import GeminiEmbeddingProvider
    from tests.unit.test_gateway import _make_response

    async def stay_running(*args):
        pass

    monkeypatch.setattr(workflows, "run_workflow", stay_running)
    c = anon_client
    wf = (await submit(c, await new(c))).json()["workflow_id"]
    call = AsyncMock(
        side_effect=[RateLimitError("429", llm_provider="groq", model="x"), _make_response("ok")]
    )
    monkeypatch.setattr(gateway, "acompletion", call)
    monkeypatch.setattr(gateway, "_BACKOFF", [0, 0, 0])
    embed = GeminiEmbeddingProvider("test")
    monkeypatch.setattr(embed, "_sync_embed", lambda *a: [[0.0]])
    enabled.demo_provider_calls_per_hour = 3
    async with execution_scope(wf):
        await gateway.LLMGateway().complete(
            "groq/x", [{"role": "user", "content": "Hello"}], max_retries=1
        )
        await embed.embed(["test"])
        with pytest.raises(demo.UsageLimit):
            await embed.embed(["another"])
    assert call.await_count == 2
    assert call.await_args.kwargs["num_retries"] == 0
    charges = rows(clean_db, "SELECT tokens FROM demo_provider_usage ORDER BY id")
    assert len(charges) == 3 and charges[1]["tokens"] == 30
    enabled.demo_provider_calls_per_hour = 4
    enabled.max_tokens_per_workflow = 1
    async with execution_scope(wf):
        with pytest.raises(demo.UsageLimit):
            await embed.embed(["another"])
    assert len(rows(clean_db, "SELECT * FROM demo_provider_usage")) == 3
    await embed.embed(["staff"])


async def test_bootstrap_needs_provider_caps_and_retained_sessions_count(
    enabled, anon_client, clean_db
):
    c = anon_client
    enabled.demo_provider_calls_per_day = 0
    assert (await c.post("/demo/sessions")).status_code == 503
    assert not rows(clean_db, "SELECT * FROM demo_sessions")
    enabled.demo_provider_calls_per_day = 50
    enabled.demo_max_stored_sessions = 1
    h = await new(c)
    assert (await c.delete(API + "/demo/session", headers=h)).status_code == 204
    assert (await c.post("/demo/sessions")).status_code == 429
    assert not rows(clean_db, "SELECT * FROM demo_provider_usage")


async def test_exhausted_workflow_cannot_commit_edit(
    enabled, anon_client, fakes, policies, clean_db
):
    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    h = await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    manager = await switch(c, h, "MANAGER")
    with psycopg.connect(clean_db) as conn:
        conn.execute(
            "INSERT INTO demo_provider_usage(workflow_id,tokens) VALUES (%s,%s)",
            (wf, enabled.max_tokens_per_workflow),
        )
    edit = {"edited_args": {"quantity": 1}}
    assert (await c.post(f"{APP}/{wf}/approve", headers=manager, json=edit)).status_code == 429
    assert (await c.get(API + "/me", headers=manager)).json()["edits_remaining"] == 2
    assert (await c.get(APP + "/pending", headers=manager)).json()["pending"][0][
        "workflow_id"
    ] == wf
    enabled.demo_provider_tokens_per_day = enabled.max_tokens_per_workflow
    other = await new(c)
    assert (await submit(c, other)).status_code == 429
    assert (await c.get(API + "/me", headers=other)).json()["runs_remaining"] == 5
    res = await c.post(f"{APP}/{wf}/reject", headers=manager, json={"rejection_reason": "No"})
    assert res.json()["final_packet"]["status"] == "REJECTED"
    assert not rows(clean_db, "SELECT * FROM purchase_orders")


async def test_scope_on_initial_and_resumed_model_calls(
    enabled, anon_client, fakes, policies, monkeypatch
):
    from langsmith.run_helpers import get_tracing_context

    from averon.db.demo import current_demo_run
    from averon.orchestration import nodes

    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    observed = []

    async def record_scope(*args, **kwargs):
        observed.append((current_demo_run.get(), get_tracing_context()["enabled"]))
        return await fakes.llm.complete(*args, **kwargs)

    monkeypatch.setattr(nodes._gateway, "complete", record_scope)
    h = await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    assert observed and set(observed) == {(wf, False)}
    observed.clear()
    manager = await switch(c, h, "MANAGER")
    edit = {"edited_args": {"quantity": 2}}
    assert (await c.post(f"{APP}/{wf}/approve", headers=manager, json=edit)).status_code == 200
    assert observed and set(observed) == {(wf, False)}
    observed.clear()
    assert (await submit(c, auth("REQUESTER"))).status_code == 202
    assert observed and all(w is None for w, _ in observed)


async def test_private_reservation_race_and_scope_loss(
    enabled, anon_client, fakes, policies, clean_db
):
    from averon.orchestration.runner import execution_scope
    from averon.tools.erp_db import ERPDatabaseTools, InsufficientBudgetError

    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    h = await new(c)
    first, second = [(await submit(c, h, key)).json()["workflow_id"] for key in ("one", "two")]
    erp = ERPDatabaseTools()
    async with execution_scope(first):
        with pytest.raises(ValueError):
            await erp.check_budget("LEGAL")
        with pytest.raises(ValueError):
            await erp.check_budget("LEGAL", second)

    # Two orders compete for the same last $50 in the private ledger.
    results = await asyncio.gather(
        *(
            erp.create_purchase_order("CDW-001", "RESEARCH-AI", 40, wf, wf)
            for wf in (first, second)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(r, InsufficientBudgetError) for r in results) == 1
    winner = first if isinstance(results[0], str) else second
    repeat = await erp.create_purchase_order("CDW-001", "RESEARCH-AI", 40, "retry", winner)
    assert repeat == f"DEMO-{winner}"
    assert len(rows(clean_db, "SELECT * FROM purchase_orders")) == 1
    assert (await erp.check_budget("RESEARCH-AI", winner)).available_usd == 10
    assert (await erp.check_budget("RESEARCH-AI")).available_usd == 50
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE workflow_runs SET demo_session_id=NULL WHERE id=%s", (winner,))
    with pytest.raises(ValueError):
        await erp.check_budget("LEGAL", winner)


async def test_approval_needs_slot_but_no_ai_budget(
    enabled, anon_client, fakes, policies, monkeypatch, clean_db
):
    from averon.api.routes import workflows
    from averon.db.workflow_store import mark_failed

    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    h = await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]

    async def stay_running(*args):
        pass

    monkeypatch.setattr(workflows, "run_workflow", stay_running)
    busy = (await submit(c, h, "other")).json()["workflow_id"]
    manager = await switch(c, h, "MANAGER")
    path = f"{APP}/{wf}/approve"
    assert (await c.post(path, headers=manager, json={})).status_code == 429
    await mark_failed(busy, "interrupted")
    enabled.demo_provider_calls_per_hour = 0
    results = await asyncio.gather(*(c.post(path, headers=manager, json={}) for _ in range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert len(rows(clean_db, "SELECT * FROM purchase_orders")) == 1
    assert (await c.get(API + "/me", headers=manager)).json()["edits_remaining"] == 2


async def test_only_one_concurrent_switch_wins_and_stale_request_cannot_submit(
    enabled, anon_client, clean_db
):
    from uuid import uuid4

    from averon.db import demo, workflow_store
    from averon.db.users import find_user_by_key

    c = anon_client
    h = await new(c)
    user = await find_user_by_key(h["Authorization"].split()[1])
    results = await asyncio.gather(
        *(c.post(API + "/demo/role", headers=h, json={"role": r}) for r in ("MANAGER", "FINANCE"))
    )
    assert sorted(r.status_code for r in results) == [200, 401]
    winner = next(r for r in results if r.status_code == 200)
    assert winner.json()["user_id"] != user["id"]
    current = await switch(c, bearer(winner), "REQUESTER")
    assert (await c.get(API + "/me", headers=current)).json()["user_id"] == user["id"]
    # An earlier in-flight request has the same user ID but an obsolete credential.
    with pytest.raises(demo.SessionEnded):
        await workflow_store.create_run(
            str(uuid4()), "test", "stale", user["id"], user["demo_session_id"], user["generation"]
        )
    assert not rows(clean_db, "SELECT * FROM workflow_runs")
    assert (
        len(rows(clean_db, "SELECT * FROM audit_logs WHERE event_type='DEMO_ROLE_SELECTED'")) == 2
    )
