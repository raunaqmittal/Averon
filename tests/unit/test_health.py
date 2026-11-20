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
