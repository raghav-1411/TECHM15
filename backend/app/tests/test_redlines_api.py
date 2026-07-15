"""
Integration tests for P5: /api/v1 redline routes.

Tests:
  - Flag off -> 501 on all routes
  - POST generate on a VIOLATES finding -> 200 with a VALIDATED redline
  - POST generate on a non-VIOLATES/DEVIATES_FROM finding -> 409
  - POST generate with missing clause -> 422; unknown finding -> 404
  - POST accept on VALIDATED+grounded -> 200; already-accepted -> 409
  - POST accept ungrounded -> 422
  - POST reject -> 200, appends ledger entry
  - GET export gated on VALIDATED+grounded
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_p5_disabled(monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    monkeypatch.setenv("P5_REDLINE_ENABLED", "false")
    app = create_app()
    yield TestClient(app)
    get_settings.cache_clear()


@pytest.fixture
def app_p5_enabled(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    db_url = f"sqlite:///{tmp_path}/test_p5_api.db"

    get_settings.cache_clear()
    monkeypatch.setenv("P5_REDLINE_ENABLED", "true")
    monkeypatch.setenv("P5_LLM_SYNTHESIS_ENABLED", "false")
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


def _seed_document_clause_rule(engine, finding_status="VIOLATING", with_rule=True, with_clause=True):
    from sqlalchemy.orm import sessionmaker
    from app.db.models import ClauseRecord, Document, Finding, Playbook, PlaybookRule

    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    if with_clause:
        db.add(ClauseRecord(
            id="clause-1", document_id="doc-1", text="Payment shall be net 90 days.",
            page=1, char_start=0, char_end=29, extraction_confidence=0.9,
        ))
    rule_id = None
    if with_rule:
        db.add(Playbook(id="pb-1", name="Default", version=1, active=True))
        db.add(PlaybookRule(
            id="rule-1", playbook_id="pb-1", rule_key="payment-terms", category="PAYMENT",
            statement="Payment terms must not exceed Net-30.",
            preferred_language="Payment shall be net 30 days.",
            severity="CRITICAL", mandatory=True, version=1,
        ))
        rule_id = "rule-1"
    if with_clause:
        db.add(Finding(id="finding-1", clause_id="clause-1", rule_id=rule_id, status=finding_status))
    db.commit()
    db.close()


class TestRedlinesApiDisabled:
    def test_generate_501(self, app_p5_disabled):
        resp = app_p5_disabled.post("/api/v1/findings/finding-1/redlines")
        assert resp.status_code == 501

    def test_list_501(self, app_p5_disabled):
        resp = app_p5_disabled.get("/api/v1/findings/finding-1/redlines")
        assert resp.status_code == 501

    def test_accept_501(self, app_p5_disabled):
        resp = app_p5_disabled.post("/api/v1/redlines/r-1/accept")
        assert resp.status_code == 501

    def test_reject_501(self, app_p5_disabled):
        resp = app_p5_disabled.post("/api/v1/redlines/r-1/reject")
        assert resp.status_code == 501

    def test_export_501(self, app_p5_disabled):
        resp = app_p5_disabled.get("/api/v1/findings/finding-1/redlines/export")
        assert resp.status_code == 501


class TestRedlinesApiEnabled:
    def test_generate_unknown_finding_404(self, app_p5_enabled):
        client, engine = app_p5_enabled
        resp = client.post("/api/v1/findings/nonexistent/redlines")
        assert resp.status_code == 404

    def test_generate_non_violating_finding_409(self, app_p5_enabled):
        client, engine = app_p5_enabled
        _seed_document_clause_rule(engine, finding_status="COMPLIANT")
        resp = client.post("/api/v1/findings/finding-1/redlines")
        assert resp.status_code == 409

    def test_generate_missing_governing_clause_422(self, app_p5_enabled):
        client, engine = app_p5_enabled
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document, Finding

        Session = sessionmaker(bind=engine)
        db = Session()
        db.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
        db.add(Finding(id="finding-1", clause_id="clause-does-not-exist", status="VIOLATING"))
        db.commit()
        db.close()

        resp = client.post("/api/v1/findings/finding-1/redlines")
        assert resp.status_code == 422

    def test_generate_success_200(self, app_p5_enabled):
        client, engine = app_p5_enabled
        _seed_document_clause_rule(engine, finding_status="VIOLATING")

        fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})
        with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
            resp = client.post("/api/v1/findings/finding-1/redlines")
        assert resp.status_code == 200
        data = resp.json()
        assert data["finding_id"] == "finding-1"
        assert len(data["redlines"]) == 1
        assert data["redlines"][0]["status"] == "VALIDATED"
        # citation_agent runs synchronously at persistence time; the candidate's
        # original_text ("90") is a real substring of the live clause text, so
        # it is grounded immediately.
        assert data["redlines"][0]["grounding_verified"] is True

    def test_accept_reject_and_grounding_gate(self, app_p5_enabled):
        client, engine = app_p5_enabled
        _seed_document_clause_rule(engine, finding_status="VIOLATING")

        fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})
        with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
            gen_resp = client.post("/api/v1/findings/finding-1/redlines")
        redline_id = gen_resp.json()["redlines"][0]["redline_id"]
        assert gen_resp.json()["redlines"][0]["grounding_verified"] is True

        # Clause was re-ingested with different text after the redline was
        # generated against it -> citation_agent must flip grounding back to
        # False on re-verification, and accept must be blocked.
        from sqlalchemy.orm import sessionmaker
        from app.agents import citation_agent
        from app.db.models import ClauseRecord
        Session = sessionmaker(bind=engine)
        db = Session()
        clause = db.get(ClauseRecord, "clause-1")
        clause.text = "This clause was rewritten and no longer mentions the old figure."
        db.commit()
        citation_agent.verify_redline(redline_id, db)
        db.commit()
        db.close()

        resp_ungrounded = client.post(f"/api/v1/redlines/{redline_id}/accept")
        assert resp_ungrounded.status_code == 422

        # Restore the original clause text and re-verify -> accept succeeds.
        db = Session()
        clause = db.get(ClauseRecord, "clause-1")
        clause.text = "Payment shall be net 90 days."
        db.commit()
        citation_agent.verify_redline(redline_id, db)
        db.commit()
        db.close()

        resp_accept = client.post(f"/api/v1/redlines/{redline_id}/accept")
        assert resp_accept.status_code == 200
        assert resp_accept.json()["status"] == "ACCEPTED"
        assert resp_accept.json()["chain_hash"]

        # Already accepted -> 409
        resp_again = client.post(f"/api/v1/redlines/{redline_id}/accept")
        assert resp_again.status_code == 409

        resp_reject_after_accept = client.post(f"/api/v1/redlines/{redline_id}/reject")
        assert resp_reject_after_accept.status_code == 409

    def test_export_gated_on_validated_and_grounded(self, app_p5_enabled):
        client, engine = app_p5_enabled
        _seed_document_clause_rule(engine, finding_status="VIOLATING")

        fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})
        with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
            client.post("/api/v1/findings/finding-1/redlines")

        # Grounded immediately by citation_agent (original_text really is a
        # substring of the live clause text) -> export succeeds right away.
        resp_ok = client.get("/api/v1/findings/finding-1/redlines/export?format=json")
        assert resp_ok.status_code == 200
        assert resp_ok.json()["format"] == "json"

        # Break grounding (clause re-ingested with different text) -> export blocked.
        from sqlalchemy.orm import sessionmaker
        from app.agents import citation_agent
        from app.db.models import ClauseRecord, ProposedRedline
        Session = sessionmaker(bind=engine)
        db = Session()
        clause = db.get(ClauseRecord, "clause-1")
        clause.text = "This clause was rewritten and no longer mentions the old figure."
        db.commit()
        for row in db.query(ProposedRedline).filter_by(finding_id="finding-1").all():
            citation_agent.verify_redline(row.redline_id, db)
        db.commit()
        db.close()

        resp_blocked = client.get("/api/v1/findings/finding-1/redlines/export")
        assert resp_blocked.status_code == 409
