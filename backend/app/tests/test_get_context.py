"""
Integration tests for GET /api/v1/documents/{id}/context.

Covers:
  - Unknown id → 404
  - Scanned PDF → context reports UNPROCESSABLE_NO_TEXT_LAYER
  - Low-confidence run → context lists flagged clauses
  - Complete run → context has total_clauses > 0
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


def test_get_context_unknown_id(client):
    with patch("app.api.documents._get_document", return_value=None):
        response = client.get("/api/v1/documents/nonexistent/context")
    assert response.status_code == 404


def test_get_context_scanned_pdf_reports_unprocessable(client):
    context_data = {
        "document_id": "doc_scan",
        "status": DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value,
        "evidence_gaps": [
            {"reason": "Document appears to be a scanned image-only PDF.", "document_id": None}
        ],
        "low_confidence": [],
        "unclassified_count": 0,
        "total_clauses": 0,
        "partial_ingestion_warning": None,
    }

    with patch("app.api.documents._get_document", return_value={
        "id": "doc_scan",
        "status": DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value,
    }):
        with patch("app.api.documents._load_context", return_value=context_data):
            response = client.get("/api/v1/documents/doc_scan/context")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value
    assert len(data["evidence_gaps"]) >= 1


def test_get_context_low_confidence_run_lists_flagged_clauses(client):
    context_data = {
        "document_id": "doc_low",
        "status": DocumentStatus.COMPLETE.value,
        "evidence_gaps": [],
        "low_confidence": [
            {"clause_id": "doc_low:c3", "top_label": "Waiver", "top_confidence": 0.38}
        ],
        "unclassified_count": 0,
        "total_clauses": 5,
        "partial_ingestion_warning": None,
    }

    with patch("app.api.documents._get_document", return_value={
        "id": "doc_low",
        "status": DocumentStatus.COMPLETE.value,
    }):
        with patch("app.api.documents._load_context", return_value=context_data):
            response = client.get("/api/v1/documents/doc_low/context")

    assert response.status_code == 200
    data = response.json()
    assert len(data["low_confidence"]) == 1
    assert data["low_confidence"][0]["clause_id"] == "doc_low:c3"


def test_get_context_complete_has_total_clauses(client):
    context_data = {
        "document_id": "doc_ok",
        "status": DocumentStatus.COMPLETE.value,
        "evidence_gaps": [],
        "low_confidence": [],
        "unclassified_count": 2,
        "total_clauses": 15,
        "partial_ingestion_warning": None,
    }

    with patch("app.api.documents._get_document", return_value={
        "id": "doc_ok",
        "status": DocumentStatus.COMPLETE.value,
    }):
        with patch("app.api.documents._load_context", return_value=context_data):
            response = client.get("/api/v1/documents/doc_ok/context")

    assert response.status_code == 200
    data = response.json()
    assert data["total_clauses"] == 15


def test_get_context_processing_returns_empty_gaps(client):
    """Mid-ingest context: no evidence gaps, status=processing."""
    with patch("app.api.documents._get_document", return_value={
        "id": "doc_proc",
        "status": DocumentStatus.PROCESSING.value,
    }):
        with patch("app.api.documents._load_context", return_value=None):
            response = client.get("/api/v1/documents/doc_proc/context")

    assert response.status_code == 200
    data = response.json()
    assert data["evidence_gaps"] == []
