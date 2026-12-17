"""
Roadmap Step 13 — read endpoints for the UI: who may see what, and what is never shown.

REAL app, REAL Postgres, requests through the real HTTP routes (LLM scripted).

  GET /api/v1/workflows               list (own runs; reviewers see all)
  GET /api/v1/workflows/stats         reviewers only
  GET /api/v1/workflows/{id}/trace    tool steps + audit timeline, redacted
  GET /api/v1/approvals/pending       requests this reviewer may decide
  GET /api/v1/documents               policy metadata
"""

import psycopg
import pytest

from averon.db import workflow_store as store
from averon.tools.erp_db import ERPDatabaseTools, VendorBlockedError
from averon.tools.registry import bind_args
from tests.conftest import auth
from tests.security.test_auth import UNKNOWN_ID, _assert_safe_error
from tests.workflow.helpers import KEYBOARDS, LAPTOPS, MICE, extracted, llm_plan, rows

pytestmark = pytest.mark.security

NEW_ROUTES = [
    "/api/v1/workflows",
    "/api/v1/workflows/stats",
    f"/api/v1/workflows/{UNKNOWN_ID}/trace",
    "/api/v1/approvals/pending",
    "/api/v1/documents",
]
# Text that must never reach a client: raw exceptions, SQL, connection strings
LEAKS = ("postgresql://", "psycopg", "OperationalError", "Traceback", "SELECT ", "s3cret")
RAW_ERROR = "OperationalError: connection to postgresql://averon:s3cret@db-host/averon failed"


async def _submit(client, fakes, extraction, who: str) -> str:
    """Submit a request over HTTP as this user. Returns the workflow id."""
    fakes.set_llm(extraction, llm_plan())
    resp = await client.post(
        "/api/v1/workflows", headers=auth(who),
        json={"request_text": f"synthetic request for {extraction.item_description}"},
    )
    assert resp.status_code == 202
    return resp.json()["workflow_id"]


def _sql(db: str, statement: str, params: tuple = ()) -> None:
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(statement, params)


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("path", NEW_ROUTES)
async def test_new_read_routes_refuse_a_missing_or_wrong_key(anon_client, path):
    _assert_safe_error(await anon_client.get(path), 401, "UNAUTHORIZED")
    wrong = await anon_client.get(path, headers={"Authorization": "Bearer not-a-real-key"})
    _assert_safe_error(wrong, 401, "UNAUTHORIZED")


# ---------------------------------------------------------------------------
# GET /workflows
# ---------------------------------------------------------------------------

async def test_requester_lists_only_own_workflows_and_reviewers_see_all(
        app, policies, fakes, client, clean_db):
    mine = {await _submit(client, fakes, MICE, "REQUESTER") for _ in range(2)}
    theirs = await _submit(client, fakes, MICE, "REQUESTER2")

    own = (await client.get("/api/v1/workflows", headers=auth("REQUESTER"))).json()
    assert own["total"] == 2 and {item["workflow_id"] for item in own["items"]} == mine

    other = (await client.get("/api/v1/workflows", headers=auth("REQUESTER2"))).json()
    assert [item["workflow_id"] for item in other["items"]] == [theirs]

    everyone = (await client.get("/api/v1/workflows", headers=auth("MANAGER"))).json()
    assert everyone["total"] == 3

    item = other["items"][0]
    assert set(item) == {"workflow_id", "status", "risk_tier", "vendor_name", "total_usd",
                         "ers", "created_at", "item_description", "cost_center", "po_number"}
    assert item["item_description"] == "Logitech mice" and item["po_number"].startswith("PO-")
    assert (item["status"], item["risk_tier"], item["vendor_name"], item["total_usd"],
            item["ers"]) == ("COMPLETED", "TIER_0", "CDW Corp", "380.00", 1.0)


async def test_list_is_paged_newest_first_and_filtered_by_status(
        app, policies, fakes, client, clean_db):
    first = await _submit(client, fakes, MICE, "REQUESTER")
    second = await _submit(client, fakes, KEYBOARDS, "REQUESTER")    # pauses for a manager
    third = await _submit(client, fakes, MICE, "REQUESTER")
    who = auth("REQUESTER")

    page_1 = (await client.get("/api/v1/workflows?limit=2", headers=who)).json()
    page_2 = (await client.get("/api/v1/workflows?limit=2&offset=2", headers=who)).json()
    assert [i["workflow_id"] for i in page_1["items"]] == [third, second]
    assert [i["workflow_id"] for i in page_2["items"]] == [first]
    assert page_1["total"] == page_2["total"] == 3

    waiting = (await client.get("/api/v1/workflows?status=AWAITING_APPROVAL", headers=who)).json()
    assert [i["workflow_id"] for i in waiting["items"]] == [second]
    assert waiting["total"] == 1 and waiting["items"][0]["total_usd"] == "504.00"
    assert waiting["items"][0]["ers"] is None       # not computed until the workflow finishes


@pytest.mark.parametrize("query", [
    "limit=101", "limit=0", "limit=abc", "offset=-1", "status=BOGUS",
    "status=COMPLETED'%20OR%20'1'='1",
])
async def test_list_rejects_invalid_paging_and_status(client, query):
    resp = await client.get(f"/api/v1/workflows?{query}")
    _assert_safe_error(resp, 422, "SCHEMA_VALIDATION_ERROR")


# ---------------------------------------------------------------------------
# GET /workflows/{id}/trace
# ---------------------------------------------------------------------------

async def test_trace_is_ordered_redacted_and_only_for_owner_or_reviewer(
        app, policies, fakes, client, clean_db):
    wf = await _submit(client, fakes, KEYBOARDS, "REQUESTER")
    await client.post(f"/api/v1/approvals/{wf}/approve", headers=auth("FINANCE"),
                      json={"reviewer_note": "ok for Q1"})

    resp = await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth("REQUESTER"))
    trace = resp.json()
    assert resp.status_code == 200 and trace["status"] == "COMPLETED"
    assert trace["failure_reason"] is None

    # Tool steps in the order they ran; the purchase order last, after the approval
    assert [step["tool_name"] for step in trace["steps"]] == [
        "lookup_vendor", "check_budget", "compute_total", "create_purchase_order",
    ]
    assert all(step["status"] == "SUCCESS" and step["error"] is None for step in trace["steps"])
    assert trace["steps"][2]["result"]["grand_total_usd"] == 504.0
    assert trace["steps"][3]["result"]["po_number"].startswith("PO-")

    # Audit timeline, oldest first
    events = [event["event"] for event in trace["events"]]
    assert events[0] == "WORKFLOW_SUBMITTED" and events[-1] == "WORKFLOW_COMPLETED"
    assert events.index("APPROVAL_REQUESTED") < events.index("APPROVAL_DECIDED")
    assert [event["at"] for event in trace["events"]] == sorted(e["at"] for e in trace["events"])

    # Only allow-listed, structured fields — exactly these
    assert trace["steps"][0]["args"] == {"vendor_name": "Dell Technologies"}
    assert trace["steps"][0]["result"] == {
        "vendor_id": "DELL-001", "name": "Dell Technologies", "status": "PREFERRED",
        "risk_level": "LOW", "soc2_verified": True, "dpa_on_file": True,
    }
    assert trace["steps"][3]["args"] == {"vendor_id": "DELL-001", "cost_center": "IT-HARDWARE",
                                         "amount_usd": 504.0}
    decided = trace["events"][events.index("APPROVAL_DECIDED")]["details"]
    assert decided == {"decision": "APPROVED", "reviewer_role": "FINANCE", "edited_args": {}}
    assert trace["events"][0]["details"] == {}                  # the request text is not shown

    # Never shown: keys, e-mail addresses, user ids, and text written by people
    for hidden in ("idempotency_key", f"po-{wf}", "reviewer_email", "finance@averon.test",
                   "actor_id", "max_auto_usd", "synthetic request", "ok for Q1",
                   "reviewer_note", "description", "6 x keyboards"):
        assert hidden not in resp.text

    # Same access rule as the detail route
    assert (await client.get(f"/api/v1/workflows/{wf}/trace",
                             headers=auth("MANAGER"))).status_code == 200
    stranger = await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth("REQUESTER2"))
    _assert_safe_error(stranger, 404, "NOT_FOUND")
    unknown = await client.get(f"/api/v1/workflows/{UNKNOWN_ID}/trace", headers=auth("FINANCE"))
    _assert_safe_error(unknown, 404, "NOT_FOUND")


async def test_trace_gives_the_business_reason_for_a_late_budget_failure(
        app, policies, fakes, client, clean_db):
    """The money was spent elsewhere while the request waited: the PO step fails, and the
    requester is told why (our own message) instead of a bare FAILED."""
    wf = await _submit(client, fakes, KEYBOARDS, "REQUESTER")
    _sql(clean_db, "UPDATE enterprise_budgets SET spent_usd = allocated_usd "
                   "WHERE cost_center = 'IT-HARDWARE'")
    await client.post(f"/api/v1/approvals/{wf}/approve", headers=auth("FINANCE"), json={})

    trace = (await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth("REQUESTER"))).json()

    assert trace["status"] == "FAILED"
    assert trace["failure_reason"] == "Insufficient budget in IT-HARDWARE for $504.00"
    assert trace["steps"][-1]["status"] == "FAILED"
    assert trace["steps"][-1]["error"] == trace["failure_reason"]


async def test_trace_never_returns_raw_exception_text(app, policies, fakes, client, clean_db):
    """A crash stores raw exception text in three places (workflow_runs.error, the
    WORKFLOW_FAILED audit row, a tool result). None of it may reach the client."""
    wf = await _submit(client, fakes, KEYBOARDS, "REQUESTER")
    await store.mark_failed(wf, RAW_ERROR)
    _sql(clean_db,
         "INSERT INTO tool_invocations (workflow_id, step_id, tool_name, result_json, status) "
         "VALUES (%s, 'Z', 'create_purchase_order', %s, 'FAILED')",
         (wf, psycopg.types.json.Jsonb({"ok": False, "error": RAW_ERROR, "degraded": True})))
    [run_row] = rows(clean_db, "SELECT status, error FROM workflow_runs WHERE id = %s", (wf,))
    assert run_row["status"] == "FAILED" and "s3cret" in run_row["error"]   # it IS stored

    for who in ("REQUESTER", "FINANCE"):
        resp = await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth(who))
        trace = resp.json()
        assert trace["failure_reason"] == store.GENERIC_FAILURE
        assert trace["steps"][-1]["error"] == store.GENERIC_FAILURE
        failed = [e for e in trace["events"] if e["event"] == "WORKFLOW_FAILED"]
        assert failed[0]["details"] == {}            # the stored error text is not a listed field
        for leak in LEAKS:
            assert leak not in resp.text

    # ...and the list, status and detail routes do not carry it either
    for path in ("/api/v1/workflows", f"/api/v1/workflows/{wf}/status", f"/api/v1/workflows/{wf}"):
        resp = await client.get(path, headers=auth("REQUESTER"))
        assert all(leak not in resp.text for leak in LEAKS)


@pytest.mark.unit
@pytest.mark.parametrize(("error", "shown"), [
    ("Insufficient budget in IT-HARDWARE for $1,504.00", True),
    ("Vendor SHADOW-001 is blacklisted — no PO allowed", True),
    ("Cost center is missing", True),
    (RAW_ERROR, False),
    ("Insufficient budget in IT-HARDWARE for $504.00\npostgresql://averon:s3cret@db", False),
    ("relation \"enterprise_budgets\" does not exist", False),
    ("", False),
    (None, False),
])
def test_only_known_application_messages_are_shown(error, shown):
    assert store.safe_tool_error(error) == (error if shown else store.GENERIC_FAILURE)


async def test_every_real_tool_failure_message_is_recognised(db):
    """The safe-message list repeats the tools' own wording. This test produces each real
    message, so rewording one fails here instead of silently becoming the generic text."""
    ok_vendor = {"lookup_vendor": {"vendor_id": "CDW-001", "status": "PREFERRED"}}
    total = {"compute_total": {"grand_total_usd": 380.0}}
    failing_calls = [
        ("lookup_vendor", {}, {}),
        ("check_budget", {}, {}),
        ("get_fx_rate", {}, {}),
        ("compute_total", {}, {}),
        ("compute_total", {"quantity": 1, "unit_price": 5, "currency": "EUR"}, {}),
        ("create_purchase_order", {}, {}),
        ("create_purchase_order", {}, {"lookup_vendor": {"status": "BLACKLISTED"}}),
        ("create_purchase_order", {}, ok_vendor),
        ("create_purchase_order", {}, {**ok_vendor, **total}),
    ]
    messages = []
    for tool, extraction, done in failing_calls:
        with pytest.raises(ValueError) as raised:   # noqa: PT011 — the message is checked below
            bind_args(tool, extraction, done, "wf")
        messages.append(str(raised.value))

    with pytest.raises(VendorBlockedError) as blocked:      # the PO transaction's own check
        await ERPDatabaseTools().create_purchase_order("SHADOW-001", "IT-HARDWARE", 10.0, "k", "")
    messages.append(str(blocked.value))
    # (InsufficientBudgetError is produced for real in the late-budget-failure test above.)

    assert len(set(messages)) == 9                 # nine different messages were produced
    for message in messages:
        assert store.safe_tool_error(message) == message

    # The one tool message deliberately NOT shown: it names whatever tool the plan asked for
    with pytest.raises(ValueError, match="Unknown tool"):
        bind_args("drop_tables", {}, {}, "wf")
    assert store.safe_tool_error("Unknown tool: drop_tables") == store.GENERIC_FAILURE


@pytest.mark.unit
def test_only_listed_fields_with_the_expected_kind_of_value_are_kept():
    allowed = {"vendor_id": "text", "amount_usd": "amount", "quantity": "number",
               "dpa_on_file": "flag", "edited_args": {"quantity": "number"}}
    stored = {
        "vendor_id": "CDW-001", "amount_usd": "380.00", "quantity": 4, "dpa_on_file": True,
        "edited_args": {"quantity": 3, "vendor_id": "EVIL-999", "note": "free text"},
        # not listed
        "dsn": "postgresql://averon:s3cret@db", "detail": RAW_ERROR, "nested": {"api_token": "t"},
    }
    assert store._pick(stored, allowed) == {
        "vendor_id": "CDW-001", "amount_usd": "380.00", "quantity": 4, "dpa_on_file": True,
        "edited_args": {"quantity": 3},
    }

    # A listed field holding the wrong kind of value is dropped, not passed through
    wrong = {"vendor_id": {"dsn": "postgresql://x"}, "amount_usd": "380 OR 1=1",
             "quantity": "four", "dpa_on_file": "yes", "edited_args": "quantity=3"}
    assert store._pick(wrong, allowed) == {"edited_args": {}}
    assert store._pick({"vendor_id": "x" * 101}, allowed) == {}     # prose, not a code or name
    assert store._pick({"quantity": True}, allowed) == {}           # a flag is not a number
    assert store._pick({"vendor_id": None}, allowed) == {"vendor_id": None}
    assert store._pick("not an object", allowed) == {} == store._pick(None, allowed)


async def test_trace_drops_unlisted_fields_and_unknown_tools_and_events(
        app, policies, fakes, client, clean_db):
    """Whatever ends up in a stored tool result or audit row, only listed fields come out."""
    wf = await _submit(client, fakes, MICE, "REQUESTER")
    junk = psycopg.types.json.Jsonb({
        "ok": True, "detail": RAW_ERROR,
        "data": {"vendor_id": "CDW-001", "dsn": "postgresql://averon:s3cret@db",
                 "nested": {"api_token": "s3cret"}, "status": {"detail": RAW_ERROR}},
    })
    args = psycopg.types.json.Jsonb({"vendor_name": "CDW Corp", "password": "s3cret"})
    for step_id, tool in (("X1", "lookup_vendor"), ("X2", "export_everything")):
        _sql(clean_db,
             "INSERT INTO tool_invocations (workflow_id, step_id, tool_name, args_json, "
             "result_json, status) VALUES (%s, %s, %s, %s, %s, 'SUCCESS')",
             (wf, step_id, tool, args, junk))
    for event in ("PO_CREATED", "SOMETHING_NEW"):
        _sql(clean_db,
             "INSERT INTO audit_logs (workflow_id, actor_type, event_type, payload_json) "
             "VALUES (%s, 'SYSTEM', %s, %s)",
             (wf, event, psycopg.types.json.Jsonb(
                 {"po_number": "PO-2026-9999", "dsn": "postgresql://averon:s3cret@db",
                  "detail": RAW_ERROR})))

    for who in ("REQUESTER", "FINANCE"):
        resp = await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth(who))
        steps = {step["step_id"]: step for step in resp.json()["steps"]}
        events = {event["event"]: event["details"] for event in resp.json()["events"]}

        assert steps["X1"]["args"] == {"vendor_name": "CDW Corp"}
        assert steps["X1"]["result"] == {"vendor_id": "CDW-001"}        # wrong-kind status dropped
        assert steps["X2"]["args"] == {} == steps["X2"]["result"]       # unknown tool
        assert events["PO_CREATED"] == {"po_number": "PO-2026-9999"}
        assert events["SOMETHING_NEW"] == {}                            # unknown event
        for leak in (*LEAKS, "dsn", "api_token", "password"):
            assert leak not in resp.text


async def test_requester_sees_available_budget_only_and_reviewer_sees_the_figures(
        app, policies, fakes, client, clean_db):
    wf = await _submit(client, fakes, MICE, "REQUESTER")      # Tier 0: budget reserved at once

    def budget_view(trace: dict) -> tuple[dict, dict]:
        [check] = [s["result"] for s in trace["steps"] if s["tool_name"] == "check_budget"]
        [reserved] = [e["details"] for e in trace["events"] if e["event"] == "BUDGET_RESERVED"]
        return check, reserved

    requester = await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth("REQUESTER"))
    assert budget_view(requester.json()) == (
        {"cost_center": "IT-HARDWARE", "available_usd": 28000.0},
        {"cost_center": "IT-HARDWARE", "amount_usd": "380.0"},
    )
    for hidden in ("allocated_usd", "spent_usd", "reserved_usd", "department",
                   "reserved_after_usd", "available_after_usd", "50000", "22000"):
        assert hidden not in requester.text

    for who in ("MANAGER", "FINANCE"):
        reviewer = await client.get(f"/api/v1/workflows/{wf}/trace", headers=auth(who))
        assert budget_view(reviewer.json()) == (
            {"cost_center": "IT-HARDWARE", "available_usd": 28000.0,
             "department": "Information Technology", "allocated_usd": 50000.0,
             "spent_usd": 22000.0, "reserved_usd": 0.0},
            {"cost_center": "IT-HARDWARE", "amount_usd": "380.0",
             "reserved_after_usd": "380.00", "available_after_usd": "27620.00"},
        )


# ---------------------------------------------------------------------------
# GET /approvals/pending
# ---------------------------------------------------------------------------

async def test_inbox_shows_only_what_this_reviewer_may_decide(
        app, policies, fakes, client, clean_db):
    manager_level = await _submit(client, fakes, KEYBOARDS, "REQUESTER")    # $504   → MANAGER
    finance_level = await _submit(client, fakes, LAPTOPS, "REQUESTER")      # $6,000 → FINANCE
    managers_own = await _submit(client, fakes, KEYBOARDS, "MANAGER")       # manager's own request

    async def inbox(who: str) -> list[str]:
        resp = await client.get("/api/v1/approvals/pending", headers=auth(who))
        assert resp.status_code == 200
        return [item["workflow_id"] for item in resp.json()["pending"]]

    assert await inbox("MANAGER") == [manager_level]             # not finance-level, not own
    assert await inbox("FINANCE") == [manager_level, finance_level, managers_own]   # oldest first

    # The inbox and the decision agree: what is not listed is refused
    refused = await client.post(f"/api/v1/approvals/{finance_level}/approve",
                                headers=auth("MANAGER"), json={})
    _assert_safe_error(refused, 403, "FORBIDDEN")
    own = await client.post(f"/api/v1/approvals/{managers_own}/approve",
                            headers=auth("MANAGER"), json={})
    _assert_safe_error(own, 403, "FORBIDDEN")

    resp = await client.get("/api/v1/approvals/pending", headers=auth("FINANCE"))
    assert resp.json()["pending"][1] | {"requested_at": "", "expires_at": ""} == {
        "workflow_id": finance_level, "required_role": "FINANCE", "risk_tier": "TIER_2",
        "vendor_name": "Dell Technologies", "cost_center": "IT-HARDWARE",
        "amount_usd": "6000.00",
        "risk_reasons": ["Total $6,000.00 exceeds Tier 1 limit $5,000"],
        "item_description": "laptops", "quantity": 5.0, "unit_price": 1200.0, "currency": "USD",
        "requested_at": "", "expires_at": "",
    }

    # A decided request leaves the inbox
    await client.post(f"/api/v1/approvals/{manager_level}/reject", headers=auth("FINANCE"),
                      json={"rejection_reason": "not needed"})
    assert await inbox("MANAGER") == []
    assert await inbox("FINANCE") == [finance_level, managers_own]

    forbidden = await client.get("/api/v1/approvals/pending", headers=auth("REQUESTER"))
    _assert_safe_error(forbidden, 403, "FORBIDDEN")


async def test_inbox_shows_what_is_being_bought_but_not_the_request_text(
        app, policies, fakes, client, clean_db):
    """Reviewers see the structured purchase (item, quantity, unit price, currency) from
    the stored extraction — never the raw request, and a runaway description is cut."""
    await _submit(client, fakes, KEYBOARDS, "REQUESTER")                     # → MANAGER level
    await _submit(client, fakes, extracted(item_description="laptop " * 100, quantity=5,
                                           unit_price=1200.0), "REQUESTER")   # → FINANCE level

    manager = await client.get("/api/v1/approvals/pending", headers=auth("MANAGER"))
    [keyboards] = manager.json()["pending"]
    assert (keyboards["item_description"], keyboards["quantity"], keyboards["unit_price"],
            keyboards["currency"]) == ("keyboards", 6.0, 84.0, "USD")

    finance = await client.get("/api/v1/approvals/pending", headers=auth("FINANCE"))
    assert [item["quantity"] for item in finance.json()["pending"]] == [6.0, 5.0]
    assert len(finance.json()["pending"][1]["item_description"]) == 200    # cut, not the full text

    assert set(keyboards) == {
        "workflow_id", "required_role", "risk_tier", "vendor_name", "cost_center", "amount_usd",
        "risk_reasons", "requested_at", "expires_at",
        "item_description", "quantity", "unit_price", "currency",
    }
    for resp in (manager, finance):
        for hidden in ("synthetic request", "raw_request", "request_text", "reviewer_note",
                       "extracted_json", "handles_pii", "user_id"):
            assert hidden not in resp.text

    denied = await client.get("/api/v1/approvals/pending", headers=auth("REQUESTER"))
    _assert_safe_error(denied, 403, "FORBIDDEN")
    assert "keyboards" not in denied.text


# ---------------------------------------------------------------------------
# GET /workflows/stats
# ---------------------------------------------------------------------------

async def test_stats_are_reviewer_only_and_missing_values_are_not_zero(run, client, clean_db):
    empty = (await client.get("/api/v1/workflows/stats")).json()
    assert empty == {
        "total_runs": 0, "by_status": {}, "by_risk_tier": {},
        "ers": {"average": None, "runs_measured": 0},
        "latency_ms": {"average": None, "runs_measured": 0},
        "tokens": {"total": None, "runs_measured": 0},
    }

    await run(MICE, llm_plan())                                  # Tier 0 → completed, ERS 1.0
    await run(KEYBOARDS, llm_plan())                             # Tier 1 → paused, no ERS yet
    await run(extracted(cost_center=None), llm_plan())           # clarification, no tier, no ERS

    stats = (await client.get("/api/v1/workflows/stats", headers=auth("MANAGER"))).json()
    assert stats["total_runs"] == 3
    assert stats["by_status"] == {"COMPLETED": 1, "AWAITING_APPROVAL": 1,
                                  "AWAITING_CLARIFICATION": 1}
    assert stats["by_risk_tier"] == {"TIER_0": 1, "TIER_1": 1, "NOT_CLASSIFIED": 1}
    assert stats["ers"] == {"average": 1.0, "runs_measured": 1}  # an average of ONE run, not 3

    [db] = rows(clean_db, "SELECT SUM(total_tokens) AS tokens, COUNT(total_tokens) AS n, "
                          "AVG(latency_ms) AS latency FROM workflow_runs")
    assert stats["tokens"] == {"total": db["tokens"], "runs_measured": db["n"]}
    assert stats["latency_ms"] == {"average": round(float(db["latency"])), "runs_measured": 3}

    forbidden = await client.get("/api/v1/workflows/stats", headers=auth("REQUESTER"))
    _assert_safe_error(forbidden, 403, "FORBIDDEN")


# ---------------------------------------------------------------------------
# GET /documents
# ---------------------------------------------------------------------------

async def test_documents_are_listed_as_metadata_only(app, policies, client):
    resp = await client.get("/api/v1/documents", headers=auth("REQUESTER"))
    documents = resp.json()["documents"]

    assert resp.status_code == 200 and len(documents) == 6
    assert all(set(d) == {"doc_key", "title", "doc_type", "version", "status",
                          "effective_date", "chunks"} for d in documents)
    assert all(d["chunks"] > 0 for d in documents)
    policy = {d["version"]: d["status"] for d in documents if d["doc_key"] == "procurement_policy"}
    assert policy == {"v2.1": "ACTIVE", "v1.8": "SUPERSEDED"}

    # No document text, file path or hash
    for hidden in ("Preferred Vendor Program", "file_path", "source_hash", "policies"):
        assert hidden not in resp.text


async def test_a_policy_document_can_be_read_in_full(app, policies, client):
    async def read(path: str):
        return await client.get(f"/api/v1/documents/{path}/text", headers=auth("REQUESTER"))

    policy = (await read("procurement_policy/v2.1")).json()["sections"]
    assert policy[0].startswith("Procurement Policy") and policy[-1].startswith("8. Audit")
    assert any("Manager must approve within 48 hours" in section for section in policy)

    vendors = "".join((await read("preferred_vendors/v1.0")).json()["sections"])
    assert "CDW Corp" in vendors and "@" not in vendors          # contact details stay hidden
    assert (await read("procurement_policy/v9")).status_code == 404
