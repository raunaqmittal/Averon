"""Local-only demo contract. Real auth, Postgres, checkpoints and financial tools."""

import asyncio

import psycopg
import pytest

from averon.config import get_settings
from tests.conftest import auth
from tests.workflow.helpers import (
    KEYBOARDS,
    LAPTOPS,
    MICE,
    SAAS_EUR,
    SHADOW,
    extracted,
    llm_plan,
    rows,
)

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
    assert call.await_args.kwargs["max_tokens"] == enabled.demo_max_output_tokens
    charges = rows(clean_db, "SELECT tokens FROM demo_provider_usage ORDER BY id")
    assert len(charges) == 3 and charges[1]["tokens"] == 30
    enabled.demo_provider_calls_per_hour = 4
    enabled.max_tokens_per_workflow = 1
    async with execution_scope(wf):
        with pytest.raises(demo.UsageLimit):
            await embed.embed(["another"])
    assert len(rows(clean_db, "SELECT * FROM demo_provider_usage")) == 3
    await embed.embed(["staff"])


async def test_guard_model_gets_an_output_limit_it_accepts(enabled, anon_client, monkeypatch):
    """The guard model refuses max_tokens above 512. A refused call means "not screened",
    which silently sent every small demo purchase to a manager."""
    from unittest.mock import AsyncMock

    from averon.api.routes import workflows
    from averon.llm import gateway
    from averon.orchestration.runner import execution_scope
    from averon.planner.extractor import screen_for_injection
    from tests.unit.test_gateway import _make_response

    async def stay_running(*args):
        pass

    monkeypatch.setattr(workflows, "run_workflow", stay_running)
    wf = (await submit(anon_client, await new(anon_client))).json()["workflow_id"]
    call = AsyncMock(return_value=_make_response("0.0004"))
    monkeypatch.setattr(gateway, "acompletion", call)
    async with execution_scope(wf):
        verdict, _ = await screen_for_injection(gateway.LLMGateway(), enabled, "Order 4 mice")
    assert verdict == "CLEAN"
    assert call.await_args.kwargs["max_tokens"] <= 512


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


MONITORS = extracted(vendor_name="Dell Technologies", item_description="monitors",
                     quantity=3, unit_price=400.0, cost_center="MARKETING")


async def status_of(c, h, wf):
    return (await c.get(f"{WF}/{wf}/status", headers=h)).json()


async def test_review_handoff_from_request_to_order(
    enabled, anon_client, fakes, policies, clean_db
):
    """Submit three monitors, preview two as Manager, approve, return as Requester:
    one $800 order and one $800 reservation. A separate rejection creates neither."""
    c = anon_client
    fakes.set_llm(MONITORS, llm_plan())
    h = await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    other = (await submit(c, h, "second")).json()["workflow_id"]

    seen = await status_of(c, h, wf)
    assert seen["summary"] == {
        "item_description": "monitors", "vendor_name": "Dell Technologies", "quantity": 3.0,
        "unit_price": 400.0, "currency": "USD", "cost_center": "MARKETING", "total_usd": "1200.00",
    }
    assert seen["approval"]["required_role"] == "MANAGER" and not seen["approval"]["can_review"]
    assert seen["request_text"] == BODY["request_text"] and not seen["has_packet"]

    manager = await switch(c, h, "MANAGER")
    seen = await status_of(c, manager, wf)
    assert seen["approval"]["can_review"] and seen["request_text"] is None
    revision = seen["approval"]["revision"]

    def recorded():
        return [rows(clean_db, f"SELECT * FROM {table} ORDER BY 1") for table in (
            "audit_logs", "approval_requests", "purchase_orders", "demo_budgets",
            "demo_provider_usage", "workflow_runs", "tool_invocations")]

    before, model_calls = recorded(), len(fakes.llm.calls)
    preview = (await c.post(f"{APP}/{wf}/preview", headers=manager,
                            json={"quantity": 2, "revision": revision})).json()
    assert preview["original"] == {"quantity": 3.0, "total_usd": "1200.00"}
    assert preview["proposed"] == {"quantity": 2.0, "total_usd": "800.00"}
    assert preview["warnings"] == [] and preview["needs_new_approval"] is False
    assert recorded() == before and len(fakes.llm.calls) == model_calls   # nothing happened

    done = (await c.post(f"{APP}/{wf}/approve", headers=manager, json={
        "edited_args": {"quantity": 2}, "revision": revision})).json()
    assert (done["decision"], done["workflow_status"]) == ("EDITED", "COMPLETED")
    blank = await c.post(f"{APP}/{other}/reject", headers=manager, json={"rejection_reason": "  "})
    assert blank.status_code == 422
    done = (await c.post(f"{APP}/{other}/reject", headers=manager,
                         json={"rejection_reason": " Not needed "})).json()
    assert (done["decision"], done["workflow_status"]) == ("REJECTED", "REJECTED")
    assert done["final_packet"]["reviewer_note"] == "Not needed"

    requester = await switch(c, manager, "REQUESTER")
    seen = await status_of(c, requester, wf)
    assert seen["status"] == "COMPLETED" and seen["approval"] is None and seen["has_packet"]
    assert seen["decision"] == {"decision": "EDITED", "reviewer_role": "MANAGER"}
    assert seen["summary"]["total_usd"] == "800.00" and seen["po_number"].startswith("DEMO-")
    assert (await status_of(c, requester, other))["po_number"] is None
    [order] = rows(clean_db, "SELECT amount_usd FROM purchase_orders")
    [budget] = rows(
        clean_db, "SELECT reserved_usd FROM demo_budgets WHERE cost_center='MARKETING'")
    assert order["amount_usd"] == budget["reserved_usd"] == 800


async def test_stale_review_cannot_decide_a_reopened_request(
    enabled, anon_client, fakes, policies, clean_db
):
    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())   # 6 x $84, manager level
    h = await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    finance = await switch(c, h, "FINANCE")
    old = (await status_of(c, finance, wf))["approval"]["revision"]

    preview = (await c.post(f"{APP}/{wf}/preview", headers=finance, json={"quantity": 60})).json()
    assert preview["needs_new_approval"] and "Finance must approve" in preview["warnings"][0]
    res = (await c.post(f"{APP}/{wf}/approve", headers=finance, json={
        "edited_args": {"quantity": 60}, "revision": old})).json()
    assert (res["decision"], res["workflow_status"]) == ("EDITED", "AWAITING_APPROVAL")

    # The page opened before the edit still shows $504. It may not approve $5,040.
    for path, body in (("preview", {"quantity": 6}), ("approve", {}),
                       ("reject", {"rejection_reason": "no"})):
        stale = await c.post(f"{APP}/{wf}/{path}", headers=finance, json={**body, "revision": old})
        assert stale.status_code == 409 and "changed" in stale.json()["message"]
    assert not rows(clean_db, "SELECT * FROM purchase_orders")

    now = await status_of(c, finance, wf)
    assert now["approval"]["required_role"] == "FINANCE" and now["decision"] is None
    res = await c.post(f"{APP}/{wf}/approve", headers=finance,
                       json={"revision": now["approval"]["revision"]})
    assert res.json()["workflow_status"] == "COMPLETED"


async def test_preview_has_the_same_access_rules_as_approving(
    enabled, anon_client, fakes, policies
):
    c = anon_client
    fakes.set_llm(LAPTOPS, llm_plan())
    h, stranger = await new(c), await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    path, body = f"{APP}/{wf}/preview", {"quantity": 1}
    assert (await c.post(path, headers=h, json=body)).status_code == 403          # requester
    manager = await switch(c, h, "MANAGER")
    assert (await c.post(path, headers=manager, json=body)).status_code == 403    # finance work
    other = await switch(c, stranger, "FINANCE")
    assert (await c.post(path, headers=other, json=body)).status_code == 404      # other session
    finance = await switch(c, manager, "FINANCE")
    for bad in ({"quantity": 0}, {"quantity": 1_000_001}, {"quantity": 1, "amount_usd": 1}):
        assert (await c.post(path, headers=finance, json=bad)).status_code == 422


async def test_preview_uses_the_recorded_rate_and_names_blockers(
    enabled, anon_client, fakes, policies
):
    c = anon_client
    h = await new(c)
    fakes.set_llm(SAAS_EUR, llm_plan(fx=True))
    euros = (await submit(c, h)).json()["workflow_id"]
    fakes.set_llm(SHADOW, llm_plan())
    unknown = (await submit(c, h, "second")).json()["workflow_id"]
    finance = await switch(c, h, "FINANCE")

    async def look_up_again(*args):
        raise AssertionError("a preview must not fetch an FX rate")

    fakes._monkeypatch.setattr("averon.tools.fx_api.FXAPIClient.get_rate", look_up_again)
    seen = (await c.post(f"{APP}/{euros}/preview", headers=finance, json={"quantity": 15})).json()
    assert (seen["proposed"]["total_usd"], seen["fx_rate"]) == ("7323.75", 1.085)
    seen = (await c.post(f"{APP}/{unknown}/preview", headers=finance, json={"quantity": 1})).json()
    assert "not in the registry" in seen["warnings"][0] and "$50.00" in seen["warnings"][1]


async def test_evidence_is_available_before_the_decision(enabled, anon_client, fakes, policies):
    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan(), verdicts="1: SUPPORTED\n2: UNSUPPORTED\n3: SUPPORTED")
    h, stranger = await new(c), await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    path = f"{WF}/{wf}/evidence"
    assert (await c.get(path, headers=stranger)).status_code == 404

    seen = (await c.get(path, headers=h)).json()
    assert len(seen["claims"]) == 3
    report = seen["verification"]
    assert (report["supported_claims"], report["total_claims"]) == (2, 3)
    assert report["unsupported_claims"] == [seen["claims"][1]] and report["math_verified"]
    assert seen["policy_citations"] and all(x["excerpt"] for x in seen["policy_citations"])

    manager = await switch(c, h, "MANAGER")
    packet = (await c.post(f"{APP}/{wf}/approve", headers=manager, json={})).json()["final_packet"]
    assert packet["verification"] == report                      # one builder, same report
    assert packet["policy_citations"] == seen["policy_citations"]


async def test_running_status_names_the_real_step(enabled, anon_client, fakes, policies):
    """The step comes from the checkpoint, read here while the model is being called."""
    from averon.orchestration import nodes

    c = anon_client
    fakes.set_llm(MICE, llm_plan())
    h = await new(c)
    seen = []

    async def look(*args, **kwargs):
        [run] = (await c.get(WF, headers=h)).json()["items"]
        seen.append((await status_of(c, h, run["workflow_id"]))["stage"])
        return await fakes.llm.complete(*args, **kwargs)

    fakes._monkeypatch.setattr(nodes._gateway, "complete", look)
    wf = (await submit(c, h)).json()["workflow_id"]
    assert list(dict.fromkeys(seen)) == ["READ", "PLAN", "POLICY", "VERIFY"]
    assert (await status_of(c, h, wf))["stage"] is None


async def test_an_undecided_request_expires_without_an_order(
    enabled, anon_client, fakes, policies, clean_db
):
    c = anon_client
    fakes.set_llm(KEYBOARDS, llm_plan())
    h = await new(c)
    late, fresh = [(await submit(c, h, k)).json()["workflow_id"] for k in ("one", "two")]
    manager = await switch(c, h, "MANAGER")
    with psycopg.connect(clean_db) as conn:
        conn.execute("UPDATE approval_requests SET expires_at = NOW() - interval '1 second' "
                     "WHERE workflow_id = %s", (late,))

    refused = await c.post(f"{APP}/{late}/approve", headers=manager, json={})
    assert refused.status_code == 409 and "has passed" in refused.json()["message"]

    for _ in range(2):      # the second look changes nothing
        pending = (await c.get(APP + "/pending", headers=manager)).json()["pending"]
        assert [p["workflow_id"] for p in pending] == [fresh]
    seen = await status_of(c, manager, late)
    assert (seen["status"], seen["approval"]) == ("REJECTED", None)
    assert seen["decision"] == {"decision": "EXPIRED", "reviewer_role": None}
    events = [r["event_type"] for r in rows(
        clean_db, "SELECT event_type FROM audit_logs WHERE workflow_id=%s", (late,))]
    assert events.count("APPROVAL_EXPIRED") == 1
    assert not rows(clean_db, "SELECT * FROM purchase_orders")


async def test_directory_lists_names_only(enabled, anon_client):
    c = anon_client
    seen = (await c.get(API + "/documents/directory", headers=await new(c))).json()
    assert {"name": "CDW Corp", "status": "PREFERRED"} in seen["suppliers"]
    assert "ShadowTech Industries" not in str(seen)              # blacklisted
    assert {"code": "MARKETING", "department": "Marketing"} in seen["cost_centers"]
    assert all(set(x) == {"code", "department"} for x in seen["cost_centers"])


async def test_zero_quantity_or_price_asks_the_requester(enabled, anon_client, fakes, policies):
    c = anon_client
    fakes.set_llm(extracted(quantity=0, unit_price=0), llm_plan())
    h = await new(c)
    wf = (await submit(c, h)).json()["workflow_id"]
    packet = (await c.get(f"{WF}/{wf}", headers=h)).json()
    assert packet["status"] == "AWAITING_CLARIFICATION"
    assert packet["missing_fields"] == ["quantity", "unit_price"]
