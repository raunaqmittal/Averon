"""Unit tests for /health and /ready endpoints."""
import pytest
from httpx import ASGITransport, AsyncClient


@pytest.mark.unit
async def test_health_returns_200():
    from averon.api.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "Averon"
    assert "version" in data


@pytest.mark.unit
async def test_health_no_db_required():
    """/health must succeed without a live DB connection (liveness probe)."""
    from averon.api.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200


@pytest.mark.unit
async def test_cors_allows_only_the_configured_origin_and_never_credentials(monkeypatch):
    """Auth is a Bearer header, so browsers are never told to send credentials (cookies).
    In production only the configured frontend origin is allowed."""
    from averon.api.main import create_app
    from averon.config import get_settings

    async def cors_headers(origin: str) -> dict:
        app = create_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            preflight = await client.options("/api/v1/workflows", headers={
                "Origin": origin, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
            })
            simple = await client.get("/health", headers={"Origin": origin})
        return {**preflight.headers, **simple.headers}

    frontend, stranger = "https://averon.pages.dev", "https://evil.example"
    try:
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", frontend)
        get_settings.cache_clear()
        allowed = await cors_headers(frontend)
        assert allowed["access-control-allow-origin"] == frontend
        assert "access-control-allow-credentials" not in allowed
        assert allowed["access-control-expose-headers"] == "Retry-After"   # 429 countdown in the UI
        assert "access-control-allow-origin" not in await cors_headers(stranger)

        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "")          # nothing configured → nobody
        get_settings.cache_clear()
        assert "access-control-allow-origin" not in await cors_headers(frontend)

        monkeypatch.setenv("APP_ENV", "development")           # local dev: any origin...
        get_settings.cache_clear()
        dev = await cors_headers(stranger)
        assert dev["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in dev    # ...but still no credentials
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
