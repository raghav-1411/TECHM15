"""
Integration tests for GET /api/v1/documents/{id}/clauses.

Covers:
  - Unknown id → 404
  - Mid-ingest → status: processing
  - Unprocessable → 422
  - Complete → 200 with clauses having spans + labels + page
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.constants import DocumentStatus


@pytest.fixture()
def client():
    app = create_app()
    return TestClient(app, raise_server_exceptions=False)


def test_get_clauses_unknown_id(client):
    with patch("app.api.documents._get_document", return_value=None):
        response = client.get("/api/v1/documents/nonexistent/clauses")
    assert response.status_code == 404


def test_get_clauses_processing(client):
    with patch("app.api.documents._get_document", return_value={
        "id": "doc1",
        "status": DocumentStatus.PROCESSING.value,
    }):
        response = client.get("/api/v1/documents/doc1/clauses")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "processing"
    assert data["clauses"] == []


def test_get_clauses_unprocessable(client):
    with patch("app.api.documents._get_document", return_value={
        "id": "doc2",
        "status": DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value,
    }):
        with patch("app.api.documents._load_context", return_value={
            "evidence_gaps": [{"reason": "No text layer", "document_id": None}]
        }):
            response = client.get("/api/v1/documents/doc2/clauses")

    assert response.status_code == 422
    data = response.json()
    assert "unprocessable" in data["detail"]["error"]


def test_get_clauses_complete_returns_spans(client):
    sample_clauses = [
        {
            "id": "doc3:c1",
            "document_id": "doc3",
            "section_id": "doc3:s1",
            "text": "Service Provider shall indemnify Client.",
            "page": 1,
            "char_start": 0,
            "char_end": 40,
            "extraction_confidence": 0.90,
            "taxonomy_labels": [{"category": "Indemnification", "confidence": 0.90}],
            "embedding_id": "doc3:c1",
            "is_table": False,
            "flags": [],
        }
    ]

    with patch("app.api.documents._get_document", return_value={
        "id": "doc3",
        "status": DocumentStatus.COMPLETE.value,
    }):
        with patch("app.api.documents._fetch_clauses", return_value=sample_clauses):
            response = client.get("/api/v1/documents/doc3/clauses")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == DocumentStatus.COMPLETE.value
    assert len(data["clauses"]) == 1
    clause = data["clauses"][0]
    assert clause["page"] == 1
    assert clause["char_start"] == 0
    assert clause["char_end"] == 40
    assert clause["taxonomy_labels"][0]["category"] == "Indemnification"


def test_get_clauses_no_fake_data_when_processing(client):
    """Mid-ingest response must never include placeholder clauses."""
    with patch("app.api.documents._get_document", return_value={
        "id": "doc4",
        "status": "processing",
    }):
        response = client.get("/api/v1/documents/doc4/clauses")

    data = response.json()
    assert data.get("clauses") == [] or data.get("clauses") is None
