"""
Integration tests for GET /api/v1/citations/{kind}/{id}.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_with_db(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    db_url = f"sqlite:///{tmp_path}/test_citations_api.db"

    get_settings.cache_clear()
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("USE_NEO4J", "false")
    monkeypatch.setenv("USE_QDRANT", "false")

    from sqlalchemy import create_engine
    from app.db.models import Base
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)

    app = create_app()
    yield TestClient(app), engine
    get_settings.cache_clear()


def _seed(engine):
    from sqlalchemy.orm import sessionmaker
    from app.agents import citation_agent
    from app.db.models import ClauseRecord, Document, Finding, ProposedRedline, SectionRecord

    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db.add(SectionRecord(
        id="sec-1", document_id="doc-1", heading="4. Payment Terms",
        page=1, char_start=0, char_end=200,
    ))
    db.add(ClauseRecord(
        id="clause-1", document_id="doc-1", section_id="sec-1",
        text="Payment shall be net 90 days.", page=1, char_start=0, char_end=29,
        extraction_confidence=0.9,
    ))
    db.add(Finding(id="finding-1", clause_id="clause-1", status="VIOLATING"))
    db.add(ProposedRedline(
        redline_id="redline-1", finding_id="finding-1", target_clause_id="clause-1",
        operation="replace", original_text="90", revised_text="30", status="VALIDATED",
    ))
    db.commit()
    citation_agent.verify_finding("finding-1", db)
    citation_agent.verify_redline("redline-1", db)
    db.commit()
    db.close()


class TestCitationsApi:
    def test_get_clause_citation_200(self, app_with_db):
        client, engine = app_with_db
        _seed(engine)

        resp = client.get("/api/v1/citations/clause/clause-1")
        assert resp.status_code == 200
        data = resp.json()
        assert data["clause_id"] == "clause-1"
        assert data["document_id"] == "doc-1"
        assert data["page"] == 1
        assert data["section_breadcrumb"] == ["4. Payment Terms"]
        assert data["grounding_verified"] is True

    def test_get_finding_citation_200_verified(self, app_with_db):
        client, engine = app_with_db
        _seed(engine)

        resp = client.get("/api/v1/citations/finding/finding-1")
        assert resp.status_code == 200
        data = resp.json()
        assert data["clause_id"] == "clause-1"
        assert data["grounding_verified"] is True
        assert data["mismatch_reason"] is None

    def test_get_redline_citation_200_verified(self, app_with_db):
        client, engine = app_with_db
        _seed(engine)

        resp = client.get("/api/v1/citations/redline/redline-1")
        assert resp.status_code == 200
        data = resp.json()
        assert data["clause_id"] == "clause-1"
        assert data["grounding_verified"] is True

    def test_get_citation_invalid_kind_422(self, app_with_db):
        client, engine = app_with_db
        _seed(engine)

        resp = client.get("/api/v1/citations/bogus-kind/finding-1")
        assert resp.status_code == 422

    def test_get_citation_unknown_id_404(self, app_with_db):
        client, engine = app_with_db
        _seed(engine)

        resp = client.get("/api/v1/citations/clause/does-not-exist")
        assert resp.status_code == 404
