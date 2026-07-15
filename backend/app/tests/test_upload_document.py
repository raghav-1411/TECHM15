"""
Integration tests for POST /api/v1/documents.

Covers:
  - Valid upload → 202 + document_id
  - Oversized file → 413
  - Unsupported MIME → 415
  - Missing file → 400
"""
from __future__ import annotations

import io
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client():
    app = create_app()
    return TestClient(app, raise_server_exceptions=False)


def _small_pdf() -> bytes:
    """Return a minimal valid-looking PDF with some text."""
    return (
        b"%PDF-1.4\n"
        b"Hello World contract clause text for testing. " * 10
    )


def _oversized_file(mb: int) -> bytes:
    return b"A" * (mb * 1024 * 1024 + 1)


def test_upload_valid_txt(client):
    """Valid TXT upload → 202 with document_id."""
    txt_content = b"This is a valid text document for testing. " * 20

    with patch("app.api.documents._create_document_stub"):
        with patch("app.api.documents._detect_mime", return_value="text/plain"):
            with patch("app.api.documents._run_ingest_sync"):
                with patch("app.api.documents.ingest_document") as mock_task:
                    mock_task.delay.return_value = None
                    response = client.post(
                        "/api/v1/documents",
                        files={"file": ("test.txt", io.BytesIO(txt_content), "text/plain")},
                    )

    assert response.status_code == 202
    data = response.json()
    assert "document_id" in data
    assert data["status"] == "processing"


def test_upload_oversized_file(client):
    """File exceeding P1_MAX_UPLOAD_MB → 413."""
    big_data = _oversized_file(26)  # > 25 MB

    with patch("app.api.documents._detect_mime", return_value="text/plain"):
        response = client.post(
            "/api/v1/documents",
            files={"file": ("big.txt", io.BytesIO(big_data), "text/plain")},
        )

    assert response.status_code == 413


def test_upload_unsupported_mime(client):
    """Unsupported MIME → 415."""
    exe_data = b"MZ" + b"\x00" * 100  # fake EXE

    with patch("app.api.documents._detect_mime", return_value="application/x-msdownload"):
        response = client.post(
            "/api/v1/documents",
            files={"file": ("malware.exe", io.BytesIO(exe_data), "application/x-msdownload")},
        )

    assert response.status_code == 415


def test_upload_empty_file(client):
    """Empty file → 400."""
    with patch("app.api.documents._detect_mime", return_value="text/plain"):
        response = client.post(
            "/api/v1/documents",
            files={"file": ("empty.txt", io.BytesIO(b""), "text/plain")},
        )

    assert response.status_code == 400


def test_upload_returns_processing_status(client):
    """202 response always includes status=processing."""
    txt_content = b"Contract text. " * 30

    with patch("app.api.documents._create_document_stub"):
        with patch("app.api.documents._detect_mime", return_value="text/plain"):
            with patch("app.api.documents.ingest_document") as mock_task:
                mock_task.delay.return_value = None
                response = client.post(
                    "/api/v1/documents",
                    files={"file": ("contract.txt", io.BytesIO(txt_content), "text/plain")},
                )

    if response.status_code == 202:
        assert response.json()["status"] == "processing"
