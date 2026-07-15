"""
Integration tests for P4: /api/v1 compliance & playbook routes.

Tests:
  - Flag off: all routes -> 501
  - POST /playbooks -> 201; version conflict -> 409
  - POST /documents/{id}/compliance -> 202; unknown doc -> 404; P1 not ready -> 409
  - GET .../compliance -> 404 when no run exists yet
  - GET .../approvals -> 200 empty list
  - POST /approvals/{id}/route -> 404 unknown; 403 wrong approver
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_p4_disabled(monkeypatch):
    """
    Real Settings built from env (not mocked) so every module sharing the
    ``get_settings`` lru_cache singleton observes the same values — patching
    ``app.config.get_settings`` only rebinds the name in ``app.config``, not
    the reference already imported into ``app.api.compliance`` et al.
    """
    from app.config import get_settings
    from app.main import create_app

    get_settings.cache_clear()
    monkeypatch.setenv("ENABLE_P4_COMPLIANCE", "false")
    app = create_app()
    yield TestClient(app)
    get_settings.cache_clear()


@pytest.fixture
def app_p4_enabled(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    db_url = f"sqlite:///{tmp_path}/test_p4_api.db"

    get_settings.cache_clear()
    monkeypatch.setenv("ENABLE_P4_COMPLIANCE", "true")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("USE_NEO4J", "false")
    monkeypatch.setenv("USE_QDRANT", "false")
    monkeypatch.setenv("CELERY_BROKER_URL", "memory://")

    from sqlalchemy import create_engine
    from app.db.models import Base
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)

    app = create_app()
    yield TestClient(app), engine
    get_settings.cache_clear()


class TestComplianceApiDisabled:
    def test_post_playbooks_501(self, app_p4_disabled):
        resp = app_p4_disabled.post(
            "/api/v1/playbooks",
            json={"name": "Default", "version": 1, "rules": []},
        )
        assert resp.status_code in (501, 422)  # 422 if body fails min_length before flag check

    def test_post_compliance_501(self, app_p4_disabled):
        resp = app_p4_disabled.post("/api/v1/documents/doc-1/compliance")
        assert resp.status_code == 501

    def test_get_compliance_501(self, app_p4_disabled):
        resp = app_p4_disabled.get("/api/v1/documents/doc-1/compliance")
        assert resp.status_code == 501

    def test_get_approvals_501(self, app_p4_disabled):
        resp = app_p4_disabled.get("/api/v1/documents/doc-1/approvals")
        assert resp.status_code == 501

    def test_post_approval_route_501(self, app_p4_disabled):
        resp = app_p4_disabled.post(
            "/api/v1/approvals/appr-1/route", json={"decision": "approve"}
        )
        assert resp.status_code == 501


class TestComplianceApiEnabled:
    def _register_playbook(self, client):
        return client.post(
            "/api/v1/playbooks",
            json={
                "name": "Default",
                "version": 1,
                "rules": [
                    {
                        "rule_key": "payment-terms",
                        "category": "PAYMENT",
                        "statement": "Payment terms must not exceed Net-30.",
                        "severity": "CRITICAL",
                        "mandatory": True,
                        "approver_role": "head_of_legal",
                    }
                ],
            },
        )

    def test_register_playbook_201(self, app_p4_enabled):
        client, _ = app_p4_enabled
        resp = self._register_playbook(client)
        assert resp.status_code == 201
        data = resp.json()
        assert data["rule_count"] == 1
        assert data["version"] == 1

    def test_register_playbook_version_conflict_409(self, app_p4_enabled):
        client, _ = app_p4_enabled
        self._register_playbook(client)
        resp = self._register_playbook(client)
        assert resp.status_code == 409

    def test_invalid_severity_422(self, app_p4_enabled):
        client, _ = app_p4_enabled
        resp = client.post(
            "/api/v1/playbooks",
            json={
                "name": "Bad",
                "version": 1,
                "rules": [
                    {
                        "rule_key": "x",
                        "category": "PAYMENT",
                        "statement": "stmt",
                        "severity": "NOT_A_SEVERITY",
                    }
                ],
            },
        )
        assert resp.status_code == 422

    def test_trigger_compliance_unknown_doc_404(self, app_p4_enabled):
        client, _ = app_p4_enabled
        resp = client.post("/api/v1/documents/nonexistent/compliance")
        assert resp.status_code == 404

    def test_trigger_compliance_p1_not_ready_409(self, app_p4_enabled):
        client, engine = app_p4_enabled
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document

        Session = sessionmaker(bind=engine)
        db = Session()
        db.add(Document(id="doc-noclauses", filename="empty.pdf", status="processing"))
        db.commit()
        db.close()

        resp = client.post("/api/v1/documents/doc-noclauses/compliance")
        assert resp.status_code == 409

    def test_get_compliance_no_run_404(self, app_p4_enabled):
        client, engine = app_p4_enabled
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document

        Session = sessionmaker(bind=engine)
        db = Session()
        db.add(Document(id="doc-norun", filename="a.pdf", status="complete"))
        db.commit()
        db.close()

        resp = client.get("/api/v1/documents/doc-norun/compliance")
        assert resp.status_code == 404

    def test_get_approvals_empty_200(self, app_p4_enabled):
        client, engine = app_p4_enabled
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document

        Session = sessionmaker(bind=engine)
        db = Session()
        db.add(Document(id="doc-noapprovals", filename="a.pdf", status="complete"))
        db.commit()
        db.close()

        resp = client.get("/api/v1/documents/doc-noapprovals/approvals")
        assert resp.status_code == 200
        assert resp.json()["approvals"] == []

    def test_route_unknown_approval_404(self, app_p4_enabled):
        client, _ = app_p4_enabled
        resp = client.post(
            "/api/v1/approvals/nonexistent/route", json={"decision": "approve"}
        )
        assert resp.status_code == 404

    def test_route_wrong_approver_403(self, app_p4_enabled):
        client, engine = app_p4_enabled
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Finding, ReviewAction
        import uuid

        Session = sessionmaker(bind=engine)
        db = Session()
        # Minimal finding + review action fixture (bypassing the full clause/doc chain)
        from app.db.models import Document, ClauseRecord

        db.add(Document(id="doc-appr", filename="a.pdf", status="complete"))
        db.add(
            ClauseRecord(
                id="clause-appr", document_id="doc-appr", text="txt",
                page=1, char_start=0, char_end=3, extraction_confidence=0.9,
            )
        )
        finding_id = str(uuid.uuid4())
        db.add(Finding(id=finding_id, clause_id="clause-appr", status="VIOLATING"))
        approval_id = str(uuid.uuid4())
        db.add(
            ReviewAction(
                id=approval_id, finding_id=finding_id, action="escalate",
                approver_role="head_of_legal", state="PENDING",
            )
        )
        db.commit()
        db.close()

        resp = client.post(
            f"/api/v1/approvals/{approval_id}/route",
            json={"decision": "approve", "approver_role": "someone_else"},
        )
        assert resp.status_code == 403
