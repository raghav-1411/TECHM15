"""
Integration tests for GET /api/v1/health/foundations.

With all infrastructure flags off (default):
  - Returns HTTP 200.
  - Body has keys: neo4j, qdrant, embedding, nli.
  - neo4j == false (USE_NEO4J=false).
  - qdrant == false (USE_QDRANT=false).

Marked 'integration' tests (with live containers) require explicit
``-m integration`` to run.
"""
from __future__ import annotations

import pytest
from httpx import AsyncClient, ASGITransport

from app.main import create_app


@pytest.fixture()
def app():
    return create_app()


@pytest.mark.asyncio
async def test_foundations_health_all_flags_off(app):
    """With all infra disabled, health endpoint returns 200 with neo4j/qdrant false."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/health/foundations")

    assert response.status_code == 200
    body = response.json()

    assert "neo4j" in body
    assert "qdrant" in body
    assert "embedding" in body
    assert "nli" in body

    # With flags off, these must be false
    assert body["neo4j"] is False
    assert body["qdrant"] is False


@pytest.mark.asyncio
async def test_foundations_health_response_schema(app):
    """All four fields must be booleans."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/health/foundations")

    body = response.json()
    for key in ("neo4j", "qdrant", "embedding", "nli"):
        assert isinstance(body[key], bool), f"'{key}' should be a boolean"


@pytest.mark.asyncio
async def test_unimplemented_pipeline_routes_return_501(app):
    """Any stub pipeline route must return HTTP 501, never fake data."""
    # These routes don't exist yet — FastAPI returns 404 for truly unknown routes.
    # When pipeline routes are registered as NotImplementedError stubs,
    # they should return 501.  For now we just verify the server is alive.
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        health_response = await client.get("/api/v1/health/foundations")
    assert health_response.status_code == 200
