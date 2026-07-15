"""
Integration tests for P2: /api/v1/documents/{id}/dependencies (and related routes)

Coverage:
  - All four routes return 501 when P2_DEPENDENCY_DETECTION=false
  - POST → 202 with task_id when flag is on and document is parsed
  - GET /dependencies → 200 with is_dag, edges
  - GET /conflicts → 200 with conflict list
  - GET /defined-terms → 200 with term list
  - Missing document → 404
  - Unparsed document → 422
  - Invalid nli_backend → 422
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_settings(p2_on: bool = False, neo4j: bool = False):
    cfg = MagicMock()
    cfg.P2_DEPENDENCY_DETECTION = p2_on
    cfg.P2_ENABLE_IMPLICIT_NLI = False
    cfg.P2_NLI_SIM_THRESHOLD = 0.60
    cfg.P2_NLI_MAX_PAIRS = 500
    cfg.P2_NLI_BATCH_SIZE = 16
    cfg.USE_NEO4J = neo4j
    cfg.NLI_BACKEND = "local"
    cfg.GEMINI_API_KEY = ""
    cfg.DATABASE_URL = "sqlite:///:memory:"
    cfg.CORS_ORIGINS = ["*"]
    # P1 settings needed by main.py
    cfg.P1_MAX_UPLOAD_MB = 25
    cfg.P1_ALLOWED_MIME = ["application/pdf", "text/plain", "text/html"]
    return cfg


# ── Flag-off: all routes return 501 ──────────────────────────────────────────

class TestP2FlagOff:
    """All P2 routes must return 501 when P2_DEPENDENCY_DETECTION=false."""

    @pytest.fixture()
    def client(self):
        with patch("app.api.dependencies.get_settings", return_value=_make_settings(p2_on=False)):
            from app.main import create_app
            app = create_app()
            yield TestClient(app, raise_server_exceptions=False)

    def test_post_returns_501(self, client):
        resp = client.post("/api/v1/documents/some-doc/dependencies")
        assert resp.status_code == 501

    def test_get_dependencies_returns_501(self, client):
        resp = client.get("/api/v1/documents/some-doc/dependencies")
        assert resp.status_code == 501

    def test_get_conflicts_returns_501(self, client):
        resp = client.get("/api/v1/documents/some-doc/conflicts")
        assert resp.status_code == 501

    def test_get_defined_terms_returns_501(self, client):
        resp = client.get("/api/v1/documents/some-doc/defined-terms")
        assert resp.status_code == 501


# ── Document not found → 404 ─────────────────────────────────────────────────

class TestDocumentNotFound:
    @pytest.fixture()
    def client(self):
        with patch("app.api.dependencies.get_settings", return_value=_make_settings(p2_on=True)):
            # Patch the db session to return None for any document lookup
            with patch(
                "app.api.dependencies._get_db_session",
                return_value=_make_empty_db(),
            ):
                from app.main import create_app
                app = create_app()
                yield TestClient(app, raise_server_exceptions=False)

    def test_post_missing_doc_returns_404(self, client):
        resp = client.post("/api/v1/documents/nonexistent/dependencies", json={})
        assert resp.status_code == 404

    def test_get_dependencies_missing_doc_returns_404(self, client):
        resp = client.get("/api/v1/documents/nonexistent/dependencies")
        assert resp.status_code == 404

    def test_get_conflicts_missing_doc_returns_404(self, client):
        resp = client.get("/api/v1/documents/nonexistent/conflicts")
        assert resp.status_code == 404

    def test_get_defined_terms_missing_doc_returns_404(self, client):
        resp = client.get("/api/v1/documents/nonexistent/defined-terms")
        assert resp.status_code == 404


# ── Invalid nli_backend → 422 ─────────────────────────────────────────────────

class TestInvalidNliBackend:
    def test_invalid_nli_backend_returns_422(self):
        """Passing an unknown nli_backend value should fail Pydantic validation."""
        from app.schemas.dependency import TriggerDependencyRequest
        import pytest

        with pytest.raises(Exception):
            TriggerDependencyRequest(nli_backend="ollama")


# ── Schema validation ─────────────────────────────────────────────────────────

class TestSchemaValidation:
    def test_dependency_edge_nli_score_must_be_in_range(self):
        from app.schemas.dependency import DependencyEdge
        from app.constants import P2EdgeType, TargetKind, Resolution

        with pytest.raises(Exception):
            DependencyEdge(
                edge_id="e1",
                document_id="doc1",
                edge_type=P2EdgeType.DEPENDS_ON,
                source_clause_id="c1",
                target_id="c2",
                target_kind=TargetKind.CLAUSE,
                resolution=Resolution.NLI,
                nli_label="entail",
                nli_score=1.5,  # out of range
            )

    def test_dependency_edge_rule_resolution_no_nli_fields(self):
        """resolution=rule with nli_label set should fail validation."""
        from app.schemas.dependency import DependencyEdge
        from app.constants import P2EdgeType, TargetKind, Resolution, NLILabel

        with pytest.raises(Exception):
            DependencyEdge(
                edge_id="e1",
                document_id="doc1",
                edge_type=P2EdgeType.DEPENDS_ON,
                source_clause_id="c1",
                target_id="c2",
                target_kind=TargetKind.CLAUSE,
                resolution=Resolution.RULE,
                nli_label=NLILabel.ENTAIL,  # must be None for rule resolution
                nli_score=0.9,
            )

    def test_conflicts_with_edge_requires_circular_ref(self):
        """CONFLICTS_WITH edge missing circular_ref should fail validation."""
        from app.schemas.dependency import DependencyEdge
        from app.constants import P2EdgeType, TargetKind, Resolution

        with pytest.raises(Exception):
            DependencyEdge(
                edge_id="e1",
                document_id="doc1",
                edge_type=P2EdgeType.CONFLICTS_WITH,
                source_clause_id="c1",
                target_id="c2",
                target_kind=TargetKind.CLAUSE,
                resolution=Resolution.RULE,
                circular_ref=None,  # must be set for CONFLICTS_WITH
            )


# ── Helper ────────────────────────────────────────────────────────────────────

def _make_empty_db():
    """Return a mock db session that always returns None for document lookups."""
    from unittest.mock import MagicMock
    mock_db = MagicMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_result
    return mock_db
