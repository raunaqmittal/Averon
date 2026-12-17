"""
Roadmap Step 7 — authentication, role-based authorization, safe errors.

REAL app, REAL Postgres, REAL users table. Requests go through the real HTTP routes.
"""

import uuid
from decimal import Decimal

import psycopg
import pytest

from averon.db import workflow_store as store
from averon.logging_config import safe_db_label
from tests.conftest import auth
from tests.workflow.helpers import KEYBOARDS, LAPTOPS, MICE, llm_plan, rows

pytestmark = pytest.mark.security

UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"

# The business routes that exist today, used to run the checks below once per route.
# Protection does not depend on this list: test_every_api_operation_requires_a_key reads
# the routes from the running app, and auth sits on the routers.
BUSINESS_ROUTES = {
    ("GET", "/api/v1/me"),
    ("POST", "/api/v1/workflows"),
    ("GET", "/api/v1/workflows/{workflow_id}/status"),
    ("GET", "/api/v1/workflows/{workflow_id}"),
    ("GET", "/api/v1/approvals/pending"),
    ("POST", "/api/v1/approvals/{workflow_id}/preview"),
    ("POST", "/api/v1/approvals/{workflow_id}/approve"),
    ("POST", "/api/v1/approvals/{workflow_id}/reject"),
}
DEMO_ONLY = {("POST", "/api/v1/demo/role"), ("DELETE", "/api/v1/demo/session")}
PUBLIC_ROUTES = {("GET", "/health"), ("GET", "/ready"), ("POST", "/demo/sessions")}
REVIEWER_ONLY = {r for r in BUSINESS_ROUTES if "/approvals/" in r[1]}

BODIES = {
    "/api/v1/demo/role": {"role": "FINANCE"},
    "/api/v1/workflows": {"request_text": "Order 4 mice at $95 each from CDW Corp."},
    "/api/v1/approvals/{workflow_id}/preview": {"quantity": 2},
    "/api/v1/approvals/{workflow_id}/approve": {},
    "/api/v1/approvals/{workflow_id}/reject": {"rejection_reason": "no"},
}


def _app_routes(app) -> set[tuple[str, str]]:
    """Every (method, path) the app serves, taken from its own OpenAPI schema."""
    paths = app.openapi()["paths"]
    return {(method.upper(), path) for path, methods in paths.items() for method in methods}


async def _call(client, method: str, path: str, headers: dict | None = None):
    url = path.replace("{workflow_id}", UNKNOWN_ID)
    return await client.request(method, url, json=BODIES.get(path), headers=headers)


def _assert_safe_error(resp, status: int, code: str) -> None:
    assert resp.status_code == status
    body = resp.json()
    assert set(body) == {"error_code", "message", "details", "trace_id"}
    assert body["error_code"] == code
    for leak in ("Traceback", "postgresql://", "psycopg", "SELECT ", 'File "'):
        assert leak not in resp.text


# ---------------------------------------------------------------------------
# Every business route is protected
# ---------------------------------------------------------------------------

async def test_every_api_operation_requires_a_key(app, anon_client):
    """Every HTTP operation the app serves (read from its own OpenAPI schema) is either
    a health check, the limited demo bootstrap, or refuses a request without a key."""
    operations = _app_routes(app)
    assert operations >= BUSINESS_ROUTES | DEMO_ONLY

    public = {op for op in operations if not op[1].startswith("/api/v1")}
    assert public == PUBLIC_ROUTES                          # nothing else is outside /api/v1

    for method, path in sorted(operations - public):
        url = path.replace("{workflow_id}", UNKNOWN_ID)
        resp = await anon_client.request(method, url, json={})
        _assert_safe_error(resp, 401, "UNAUTHORIZED")


async def test_route_added_without_declaring_auth_is_still_protected(app, anon_client):
    """Auth lives on the routers, so a new route that forgets about auth is protected anyway."""
    from httpx import ASGITransport, AsyncClient

    from averon.api.main import create_app
    from averon.api.routes import approvals, documents, workflows

    async def forgot_auth() -> dict:        # no CurrentUser / Reviewer parameter at all
        return {"secret": "data"}

    PROBE = "/probe/no-auth"                # two segments: cannot match /{workflow_id}
    routers = (workflows.router, approvals.router, documents.router)
    try:
        for router in routers:
            router.add_api_route(PROBE, forgot_auth, methods=["GET"])
        probe_app = create_app()             # includes the routers with the new routes
        transport = ASGITransport(app=probe_app)
        async with AsyncClient(transport=transport, base_url="http://test") as probe:
            for area in ("workflows", "approvals", "documents"):
                url = f"/api/v1/{area}{PROBE}"
                _assert_safe_error(await probe.get(url), 401, "UNAUTHORIZED")
                assert (await probe.get(url, headers=auth("FINANCE"))).status_code == 200

            # The approvals router is reviewer-only by default
            forbidden = await probe.get(f"/api/v1/approvals{PROBE}",
                                        headers=auth("REQUESTER"))
            _assert_safe_error(forbidden, 403, "FORBIDDEN")
            assert (await probe.get(f"/api/v1/workflows{PROBE}",
                                    headers=auth("REQUESTER"))).status_code == 200
    finally:
        for router in routers:
            router.routes[:] = [r for r in router.routes if not r.path.endswith(PROBE)]


@pytest.mark.parametrize("method, path", sorted(BUSINESS_ROUTES | DEMO_ONLY))
async def test_business_route_refuses_missing_and_invalid_keys(anon_client, method, path):
    _assert_safe_error(await _call(anon_client, method, path), 401, "UNAUTHORIZED")

    for bad in ("not-a-real-key", "", "test-key-finance-x"):
        resp = await _call(anon_client, method, path, {"Authorization": f"Bearer {bad}"})
        _assert_safe_error(resp, 401, "UNAUTHORIZED")

    basic = await _call(anon_client, method, path, {"Authorization": "Basic dGVzdDp0ZXN0"})
    _assert_safe_error(basic, 401, "UNAUTHORIZED")


@pytest.mark.parametrize("method, path", sorted(BUSINESS_ROUTES | DEMO_ONLY))
async def test_business_route_refuses_deactivated_user(anon_client, clean_db, method, path):
    with psycopg.connect(clean_db, autocommit=True) as conn:
        conn.execute("UPDATE users SET is_active = FALSE WHERE email = 'finance@averon.test'")

    _assert_safe_error(await _call(anon_client, method, path, auth("FINANCE")), 401, "UNAUTHORIZED")


@pytest.mark.parametrize("method, path", sorted(REVIEWER_ONLY))
async def test_requester_is_forbidden_on_reviewer_routes(anon_client, method, path):
    _assert_safe_error(await _call(anon_client, method, path, auth("REQUESTER")), 403, "FORBIDDEN")


async def test_valid_key_gets_past_auth_on_every_route(anon_client):
    """With a FINANCE key no business route answers 401 or 403 (404/409/202/200 instead)."""
    for method, path in sorted(BUSINESS_ROUTES - {("POST", "/api/v1/workflows")}):
        resp = await _call(anon_client, method, path, auth("FINANCE"))
        assert resp.status_code not in (401, 403), (method, path)


async def test_health_routes_stay_public(anon_client):
    assert (await anon_client.get("/health")).status_code == 200
    assert (await anon_client.get("/ready")).status_code == 200


async def test_short_api_keys_are_refused_before_anything_is_stored(clean_db):
    """Minimum 32 characters, checked before the seed writes a single row."""
    from seed_db import seed

    from averon.db.users import MIN_API_KEY_LENGTH, new_key_hash

    assert MIN_API_KEY_LENGTH == 32
    with pytest.raises(ValueError, match="at least 32 characters"):
        new_key_hash("x" * 31)
    assert len(new_key_hash("x" * 32)) == 64

    before = rows(clean_db, "SELECT email, hashed_key FROM users ORDER BY email")
    with pytest.raises(ValueError, match="at least 32 characters"):
        await seed(clean_db, [("good@averon.test", "FINANCE", "g" * 40),
                              ("weak@averon.test", "FINANCE", "short-key")])
    assert rows(clean_db, "SELECT email, hashed_key FROM users ORDER BY email") == before


async def test_short_key_never_authenticates_even_if_inserted_by_hand(anon_client, clean_db):
    from averon.db.users import hash_api_key

    with psycopg.connect(clean_db, autocommit=True) as conn:
        conn.execute("INSERT INTO users (email, role, hashed_key) VALUES (%s, 'FINANCE', %s)",
                     ("byhand@averon.test", hash_api_key("short-key")))

    resp = await anon_client.get("/api/v1/approvals/pending",
                                 headers={"Authorization": "Bearer short-key"})
    _assert_safe_error(resp, 401, "UNAUTHORIZED")


async def test_only_the_key_hash_is_stored(clean_db):
    stored = rows(clean_db, "SELECT email, hashed_key FROM users")
    assert len(stored) == 4
    for user in stored:
        assert len(user["hashed_key"]) == 64 and "test-key" not in user["hashed_key"]


# ---------------------------------------------------------------------------
# Role checks on approvals
# ---------------------------------------------------------------------------

def _approval(db, wf) -> dict:
    [row] = rows(db, "SELECT * FROM approval_requests WHERE workflow_id = %s", (wf,))
    return row


def _user_id(db, email) -> str:
    [row] = rows(db, "SELECT id FROM users WHERE email = %s", (email,))
    return str(row["id"])


def _po_count(db) -> int:
    return rows(db, "SELECT COUNT(*) AS n FROM purchase_orders")[0]["n"]


async def test_requester_cannot_approve_reject_or_edit(run, client, clean_db):
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]
    as_requester = auth("REQUESTER")

    for url, body in (
        (f"/api/v1/approvals/{wf}/approve", {}),
        (f"/api/v1/approvals/{wf}/approve", {"edited_args": {"quantity": 1}}),
        (f"/api/v1/approvals/{wf}/reject", {"rejection_reason": "no"}),
    ):
        _assert_safe_error(await client.post(url, json=body, headers=as_requester),
                           403, "FORBIDDEN")

    assert _approval(clean_db, wf)["status"] == "PENDING"       # nothing changed
    assert _approval(clean_db, wf)["reviewer_id"] is None
    assert _po_count(clean_db) == 0


async def test_manager_can_decide_manager_level_request(run, client, clean_db):
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]         # $504 → MANAGER
    assert _approval(clean_db, wf)["required_role"] == "MANAGER"

    resp = await client.post(f"/api/v1/approvals/{wf}/approve",
                             json={"reviewer_note": "ok"}, headers=auth("MANAGER"))

    assert resp.status_code == 200
    assert _po_count(clean_db) == 1


async def test_manager_cannot_decide_finance_level_request(run, client, clean_db):
    wf = (await run(LAPTOPS, llm_plan())).values["workflow_id"]           # $6,000 → FINANCE
    assert _approval(clean_db, wf)["required_role"] == "FINANCE"
    as_manager = auth("MANAGER")

    for url, body in (
        (f"/api/v1/approvals/{wf}/approve", {}),
        (f"/api/v1/approvals/{wf}/approve", {"edited_args": {"quantity": 1}}),
        (f"/api/v1/approvals/{wf}/reject", {"rejection_reason": "no"}),
    ):
        resp = await client.post(url, json=body, headers=as_manager)
        _assert_safe_error(resp, 403, "FORBIDDEN")
        assert "FINANCE" in resp.json()["message"]

    assert _approval(clean_db, wf)["status"] == "PENDING"
    assert _po_count(clean_db) == 0
    assert rows(clean_db, "SELECT 1 FROM audit_logs WHERE event_type = 'APPROVAL_DECIDED'") == []

    # Finance can
    ok = await client.post(f"/api/v1/approvals/{wf}/approve", json={}, headers=auth("FINANCE"))
    assert ok.status_code == 200 and _po_count(clean_db) == 1


async def test_manager_edit_that_escalates_needs_finance_not_the_same_manager(run, client,
                                                                             clean_db):
    """Manager edits 6 → 60 keyboards ($5,040). The request now needs FINANCE: the manager
    who edited it cannot give the second approval."""
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]
    url = f"/api/v1/approvals/{wf}/approve"

    edit = await client.post(url, json={"edited_args": {"quantity": 60}}, headers=auth("MANAGER"))
    assert edit.status_code == 200
    assert _approval(clean_db, wf)["required_role"] == "FINANCE"

    again = await client.post(url, json={}, headers=auth("MANAGER"))
    _assert_safe_error(again, 403, "FORBIDDEN")
    assert _po_count(clean_db) == 0

    final = await client.post(url, json={}, headers=auth("FINANCE"))
    assert final.status_code == 200
    assert rows(clean_db, "SELECT amount_usd FROM purchase_orders")[0]["amount_usd"] == Decimal(
        "5040.00")


async def test_nobody_can_approve_their_own_request(app, policies, fakes, client, clean_db):
    """A manager submits a $504 request (manager-level) and tries to approve it themselves."""
    fakes.set_llm(KEYBOARDS, llm_plan())
    as_manager = auth("MANAGER")

    submitted = await client.post(
        "/api/v1/workflows", headers=as_manager,
        json={"request_text": "Order 6 keyboards at $84 each from Dell Technologies."},
    )
    wf = submitted.json()["workflow_id"]

    own = await client.post(f"/api/v1/approvals/{wf}/approve", json={}, headers=as_manager)
    _assert_safe_error(own, 403, "FORBIDDEN")
    assert _approval(clean_db, wf)["status"] == "PENDING" and _po_count(clean_db) == 0

    other = await client.post(f"/api/v1/approvals/{wf}/approve", json={}, headers=auth("FINANCE"))
    assert other.status_code == 200 and _po_count(clean_db) == 1


async def test_reviewer_identity_is_recorded(run, client, clean_db):
    wf = (await run(KEYBOARDS, llm_plan())).values["workflow_id"]
    manager_id = _user_id(clean_db, "manager@averon.test")

    await client.post(f"/api/v1/approvals/{wf}/approve",
                      json={"edited_args": {"quantity": 7}, "reviewer_note": "one extra"},
                      headers=auth("MANAGER"))

    assert str(_approval(clean_db, wf)["reviewer_id"]) == manager_id
    [decided] = rows(clean_db, "SELECT * FROM audit_logs WHERE workflow_id = %s "
                               "AND event_type = 'APPROVAL_DECIDED'", (wf,))
    assert decided["actor_type"] == "REVIEWER" and decided["actor_id"] == manager_id
    assert decided["payload_json"]["reviewer_email"] == "manager@averon.test"
    assert decided["payload_json"]["reviewer_role"] == "MANAGER"
    [edited] = rows(clean_db, "SELECT * FROM audit_logs WHERE workflow_id = %s "
                              "AND event_type = 'REQUEST_EDITED'", (wf,))
    assert edited["actor_id"] == manager_id


# ---------------------------------------------------------------------------
# Who can see and submit what
# ---------------------------------------------------------------------------

async def test_submitter_is_recorded_and_only_owner_or_reviewer_can_read(
    app, policies, fakes, client, clean_db
):
    fakes.set_llm(MICE, llm_plan())
    submitted = await client.post(
        "/api/v1/workflows", headers=auth("REQUESTER"),
        json={"request_text": "Please order 4 Logitech mice at $95 each from CDW Corp."},
    )
    wf = submitted.json()["workflow_id"]
    requester_id = _user_id(clean_db, "requester@averon.test")

    [run_row] = rows(clean_db, "SELECT user_id FROM workflow_runs WHERE id = %s", (wf,))
    assert str(run_row["user_id"]) == requester_id
    [audit] = rows(clean_db, "SELECT actor_id FROM audit_logs WHERE workflow_id = %s "
                             "AND event_type = 'WORKFLOW_SUBMITTED'", (wf,))
    assert audit["actor_id"] == requester_id

    for path in (f"/api/v1/workflows/{wf}/status", f"/api/v1/workflows/{wf}"):
        assert (await client.get(path, headers=auth("REQUESTER"))).status_code == 200   # owner
        assert (await client.get(path, headers=auth("MANAGER"))).status_code == 200     # reviewer
        other = await client.get(path, headers=auth("REQUESTER2"))                      # stranger
        _assert_safe_error(other, 404, "NOT_FOUND")


async def test_idempotency_key_is_scoped_to_the_user(app, policies, fakes, client, clean_db):
    fakes.set_llm(MICE, llm_plan())
    body = {"request_text": "Please order 4 Logitech mice at $95 each from CDW Corp."}
    key = {"Idempotency-Key": "same-key"}

    first = await client.post("/api/v1/workflows", json=body,
                              headers={**auth("REQUESTER"), **key})
    repeat = await client.post("/api/v1/workflows", json=body,
                               headers={**auth("REQUESTER"), **key})
    other_user = await client.post("/api/v1/workflows", json=body,
                                   headers={**auth("REQUESTER2"), **key})

    assert repeat.json()["workflow_id"] == first.json()["workflow_id"]
    assert other_user.json()["workflow_id"] != first.json()["workflow_id"]   # no cross-user leak
    assert rows(clean_db, "SELECT COUNT(*) AS n FROM workflow_runs")[0]["n"] == 2


# ---------------------------------------------------------------------------
# Safe, consistent error responses
# ---------------------------------------------------------------------------

async def test_validation_errors_are_consistent_and_do_not_echo_input(client):
    secret_looking = "sk-live-THIS-SHOULD-NOT-COME-BACK"
    resp = await client.post("/api/v1/workflows", json={"request_text": "x", "x": secret_looking})
    _assert_safe_error(resp, 422, "SCHEMA_VALIDATION_ERROR")
    assert resp.json()["details"][0]["field"] == "body.request_text"

    bad_id = await client.get("/api/v1/workflows/not-a-uuid/status")
    _assert_safe_error(bad_id, 422, "SCHEMA_VALIDATION_ERROR")

    edit = await client.post(f"/api/v1/approvals/{UNKNOWN_ID}/approve",
                             json={"edited_args": {"quantity": 1, "amount_usd": secret_looking}})
    _assert_safe_error(edit, 422, "SCHEMA_VALIDATION_ERROR")
    assert secret_looking not in resp.text + edit.text


async def test_not_found_and_conflict_use_the_same_error_shape(client):
    _assert_safe_error(await client.get(f"/api/v1/workflows/{UNKNOWN_ID}"), 404, "NOT_FOUND")
    conflict = await client.post(f"/api/v1/approvals/{UNKNOWN_ID}/approve", json={})
    _assert_safe_error(conflict, 409, "CONFLICT")


async def test_internal_error_body_hides_exception_details(anon_client, monkeypatch):
    """An unexpected failure deep in the stack must not leak its message to the client."""
    async def explode(workflow_id, demo_session_id=None):
        raise RuntimeError("could not connect: postgresql://averon:S3cr3tPass@db.internal/prod")

    monkeypatch.setattr(store, "get_run", explode)
    resp = await anon_client.get(f"/api/v1/workflows/{uuid.uuid4()}/status",
                                 headers=auth("FINANCE"))

    _assert_safe_error(resp, 500, "INTERNAL_SERVER_ERROR")
    assert resp.json()["message"] == "An unexpected error occurred."
    assert "S3cr3tPass" not in resp.text and "db.internal" not in resp.text


# ---------------------------------------------------------------------------
# No credentials in script output
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.parametrize("url", [
    "postgresql://neondb_owner:S3cr3tPass@ep-cool-1.us-east-2.aws.neon.tech/neondb?sslmode=require",
    "postgresql://averon:averon@localhost:5433/averon_test",
    "postgresql://user:p%40ss:word@host/db",
])
def test_safe_db_label_never_contains_user_or_password(url):
    label = safe_db_label(url)
    for secret in ("S3cr3tPass", "neondb_owner", "averon:averon", "p%40ss", "user:", "@",
                   "sslmode"):
        assert secret not in label
    assert "/" in label


@pytest.mark.unit
def test_scripts_no_longer_slice_the_url_for_display():
    """migrate.py and seed_db.py used url[:url.find('@') + 1], which printed user:password."""
    from pathlib import Path

    for script in ("migrate.py", "seed_db.py"):
        source = (Path(__file__).parents[2] / "scripts" / script).read_text(encoding="utf-8")
        assert 'url.find("@")' not in source
        assert "safe_db_label(url)" in source
