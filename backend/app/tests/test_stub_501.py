"""
Tests that unimplemented P2-P5 branches return HTTP 501, never placeholder data.

Covers:
  - The NotImplementedError → 501 handler is wired in create_app()
  - Any route that raises NotImplementedError returns 501
  - 501 response has the correct error key
"""
from __future__ import annotations

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.main import create_app


# ── Test that the 501 handler is registered ───────────────────────────────────

def test_not_implemented_handler_returns_501():
    """A route raising NotImplementedError must return 501."""
    app = create_app()

    # Add a temporary stub route that raises NotImplementedError
    @app.get("/api/v1/__test_stub__")
    def _stub():
        raise NotImplementedError("This pipeline is not yet implemented.")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/__test_stub__")
    assert response.status_code == 501
    data = response.json()
    assert data.get("error") == "not_implemented"


def test_not_implemented_response_has_detail():
    """501 response must carry a 'detail' key."""
    app = create_app()

    @app.get("/api/v1/__test_stub_detail__")
    def _stub2():
        raise NotImplementedError("Risk scoring (P4) is not yet implemented.")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/__test_stub_detail__")
    assert response.status_code == 501
    data = response.json()
    assert "detail" in data
    assert "not_implemented" in str(data)


def test_not_implemented_no_placeholder_data():
    """501 response must not contain any clause or risk data."""
    app = create_app()

    @app.get("/api/v1/__test_stub_no_data__")
    def _stub3():
        raise NotImplementedError("P2 not yet implemented.")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/__test_stub_no_data__")

    data = response.json()
    # Should not contain fake data fields
    assert "clauses" not in data
    assert "findings" not in data
    assert "risks" not in data


# ── Health endpoint still works ───────────────────────────────────────────────

def test_health_endpoint_is_not_501():
    """Health foundations endpoint must not return 501."""
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/api/v1/health/foundations")
    assert response.status_code != 501
    assert response.status_code == 200
