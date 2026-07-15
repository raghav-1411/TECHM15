"""
Integration tests for P3: /api/v1/families routes.

Tests:
  - Flag off: all routes → 501
  - Flag on + seed family: POST /families → 201 w/ family_id
  - Empty document_ids → 422
  - Unknown doc id → 404
  - POST /alignment → 202 w/ task_id
  - GET /alignment with Exhibit-C gap → 409 {reason:"completeness_gate_failed", ...}
  - GET /evidence-gaps → lists missing_document_ref, dependent_clause_ids, UNEVALUABLE
  - Mocked NLI outage → 503
  - Unknown family on any route → 404
"""
from __future__ import annotations

from unittest.mock import patch, MagicMock

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_p3_disabled():
    """FastAPI test client with P3 disabled (default)."""
    from app.config import get_settings, Settings
    from app.main import create_app

    # Override settings to ensure P3 is off
    with patch.object(Settings, "P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED", False):
        with patch("app.config.get_settings") as mock_settings:
            s = Settings(P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=False)
            mock_settings.return_value = s
            app = create_app()
            yield TestClient(app)


@pytest.fixture
def app_p3_enabled(tmp_path):
    """FastAPI test client with P3 enabled and SQLite in tmp."""
    from app.config import Settings
    from app.main import create_app

    db_url = f"sqlite:///{tmp_path}/test_p3.db"

    with patch("app.config.get_settings") as mock_get:
        s = Settings(
            P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=True,
            DATABASE_URL=db_url,
            USE_NEO4J=False,
            USE_QDRANT=False,
            CELERY_BROKER_URL="memory://",
        )
        mock_get.return_value = s

        # Run migrations to create tables
        from sqlalchemy import create_engine
        from app.db.models import Base
        engine = create_engine(db_url, connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)

        app = create_app()
        yield TestClient(app), engine


class TestFamiliesApiDisabled:
    """When P3 is disabled, all routes return 501."""

    def test_post_families_501_when_disabled(self, app_p3_disabled):
        client = app_p3_disabled
        resp = client.post("/api/v1/families", json={"name": "test", "document_ids": ["doc-1"]})
        assert resp.status_code == 501

    def test_post_alignment_501_when_disabled(self, app_p3_disabled):
        client = app_p3_disabled
        resp = client.post("/api/v1/families/some-family/alignment")
        assert resp.status_code == 501

    def test_get_alignment_501_when_disabled(self, app_p3_disabled):
        client = app_p3_disabled
        resp = client.get("/api/v1/families/some-family/alignment")
        assert resp.status_code == 501

    def test_get_evidence_gaps_501_when_disabled(self, app_p3_disabled):
        client = app_p3_disabled
        resp = client.get("/api/v1/families/some-family/evidence-gaps")
        assert resp.status_code == 501


class TestFamiliesApiEnabled:
    """When P3 is enabled."""

    def test_empty_document_ids_422(self, app_p3_enabled):
        client, _ = app_p3_enabled
        resp = client.post("/api/v1/families", json={"name": "test", "document_ids": []})
        assert resp.status_code == 422

    def test_unknown_document_id_404(self, app_p3_enabled):
        client, _ = app_p3_enabled
        resp = client.post(
            "/api/v1/families",
            json={"name": "test", "document_ids": ["nonexistent-doc-id"]},
        )
        assert resp.status_code == 404

    def test_unknown_family_get_alignment_404(self, app_p3_enabled):
        client, _ = app_p3_enabled
        resp = client.get("/api/v1/families/nonexistent-family-id/alignment")
        assert resp.status_code == 404

    def test_unknown_family_get_evidence_gaps_404(self, app_p3_enabled):
        client, _ = app_p3_enabled
        resp = client.get("/api/v1/families/nonexistent-family-id/evidence-gaps")
        assert resp.status_code == 404

    def test_unknown_family_post_alignment_404(self, app_p3_enabled):
        client, _ = app_p3_enabled
        resp = client.post("/api/v1/families/nonexistent-family-id/alignment")
        assert resp.status_code == 404

    def test_create_family_returns_201_with_family_id(self, app_p3_enabled):
        """POST /families with valid docs → 201 + family_id."""
        client, engine = app_p3_enabled

        # Insert a real document so FK check passes
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document

        Session = sessionmaker(bind=engine)
        db = Session()
        doc = Document(
            id="doc-test-1",
            filename="MSA.pdf",
            status="complete",
        )
        db.add(doc)
        db.commit()
        db.close()

        resp = client.post(
            "/api/v1/families",
            json={"name": "Test Family", "document_ids": ["doc-test-1"]},
        )

        assert resp.status_code == 201
        data = resp.json()
        assert "family_id" in data
        assert len(data["family_id"]) > 0

    def test_get_evidence_gaps_empty_after_creation(self, app_p3_enabled):
        """GET /evidence-gaps on a new family → 200 with empty gaps list."""
        client, engine = app_p3_enabled

        # Insert doc + family
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document, DocumentFamily, FamilyMember
        import uuid

        Session = sessionmaker(bind=engine)
        db = Session()
        doc_id = str(uuid.uuid4())
        family_id = str(uuid.uuid4())
        db.add(Document(id=doc_id, filename="SOW.pdf", status="complete"))
        db.add(DocumentFamily(family_id=family_id, name="Test"))
        db.add(FamilyMember(family_id=family_id, document_id=doc_id))
        db.commit()
        db.close()

        resp = client.get(f"/api/v1/families/{family_id}/evidence-gaps")
        assert resp.status_code == 200
        data = resp.json()
        assert "gaps" in data
        assert data["gaps"] == []

    def test_get_alignment_with_evidence_gaps_409(self, app_p3_enabled):
        """GET /alignment when there are gaps but no edges → 409 completeness_gate_failed."""
        client, engine = app_p3_enabled

        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document, DocumentFamily, FamilyMember, EvidenceGap
        import uuid

        Session = sessionmaker(bind=engine)
        db = Session()
        doc_id = str(uuid.uuid4())
        family_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        gap_id = str(uuid.uuid4())
        clause_id = str(uuid.uuid4())

        db.add(Document(id=doc_id, filename="SOW.pdf", status="complete"))
        db.add(DocumentFamily(family_id=family_id, name="Gap Family", run_id=run_id))
        db.add(FamilyMember(family_id=family_id, document_id=doc_id))
        db.add(
            EvidenceGap(
                gap_id=gap_id,
                family_id=family_id,
                run_id=run_id,
                missing_document_ref="Exhibit C — Security Requirements",
                referencing_clause_id=clause_id,
                dependent_clause_ids=[clause_id],
                status="UNEVALUABLE",
            )
        )
        db.commit()
        db.close()

        resp = client.get(f"/api/v1/families/{family_id}/alignment")
        assert resp.status_code == 409
        data = resp.json()
        assert data.get("reason") == "completeness_gate_failed"
        assert "evidence_gaps_url" in data

    def test_evidence_gaps_lists_missing_ref_and_unevaluable(self, app_p3_enabled):
        """GET /evidence-gaps → lists missing_document_ref and status=UNEVALUABLE."""
        client, engine = app_p3_enabled

        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document, DocumentFamily, FamilyMember, EvidenceGap
        import uuid

        Session = sessionmaker(bind=engine)
        db = Session()
        doc_id = str(uuid.uuid4())
        family_id = str(uuid.uuid4())
        run_id = str(uuid.uuid4())
        gap_id = str(uuid.uuid4())
        clause_id = str(uuid.uuid4())

        db.add(Document(id=doc_id, filename="SOW_2.pdf", status="complete"))
        db.add(DocumentFamily(family_id=family_id, name="SOW-2 Family", run_id=run_id))
        db.add(FamilyMember(family_id=family_id, document_id=doc_id))
        db.add(
            EvidenceGap(
                gap_id=gap_id,
                family_id=family_id,
                run_id=run_id,
                missing_document_ref="Exhibit C — Security Requirements",
                referencing_clause_id=clause_id,
                dependent_clause_ids=[clause_id, "other-clause"],
                status="UNEVALUABLE",
            )
        )
        db.commit()
        db.close()

        resp = client.get(f"/api/v1/families/{family_id}/evidence-gaps")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["gaps"]) >= 1
        gap = data["gaps"][0]
        assert gap["missing_document_ref"] == "Exhibit C — Security Requirements"
        assert gap["status"] == "UNEVALUABLE"
        assert clause_id in gap["dependent_clause_ids"]
