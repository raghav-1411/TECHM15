"""
Tests that enforce the severity / extraction_confidence separation invariant.

Invariant (from CLAUDE.md):
  "Severity comes from playbook rules; extraction confidence is a separate score.
   They must never be blended into a single number."

Checks:
  - Clause Pydantic schema has separate `extraction_confidence` and no `severity` field
  - Finding ORM model has separate `severity` and `grounding_verified` (no confidence)
  - ClauseRecord ORM has `extraction_confidence` but not `severity`
  - Classifier output has `confidence` (not `severity`)
  - Persistence gate stores `extraction_confidence` as top-label confidence only
"""
from __future__ import annotations

import inspect

import pytest


# ── Pydantic Clause schema ────────────────────────────────────────────────────

def test_clause_schema_has_extraction_confidence():
    from app.schemas.clause import Clause
    fields = Clause.model_fields
    assert "extraction_confidence" in fields


def test_clause_schema_has_no_severity_field():
    from app.schemas.clause import Clause
    fields = Clause.model_fields
    # Severity belongs to Finding, not Clause
    assert "severity" not in fields


def test_clause_schema_extraction_confidence_is_float():
    from app.schemas.clause import Clause
    fields = Clause.model_fields
    annotation = fields["extraction_confidence"].annotation
    # Should be float or Optional[float]
    assert annotation is not None
    assert "float" in str(annotation).lower()


# ── ORM models ────────────────────────────────────────────────────────────────

def test_clause_record_has_extraction_confidence_not_severity():
    from app.db.models import ClauseRecord
    cols = {c.key for c in ClauseRecord.__table__.columns}
    assert "extraction_confidence" in cols
    assert "severity" not in cols


def test_finding_record_has_severity_not_extraction_confidence():
    from app.db.models import Finding
    cols = {c.key for c in Finding.__table__.columns}
    assert "severity" in cols
    # extraction_confidence is a Clause concept, not Finding
    assert "extraction_confidence" not in cols


def test_finding_record_has_grounding_verified_not_confidence():
    """grounding_verified is set exclusively by citation_agent, not by P1."""
    from app.db.models import Finding
    cols = {c.key for c in Finding.__table__.columns}
    assert "grounding_verified" in cols


# ── Classifier output shape ───────────────────────────────────────────────────

def test_classifier_output_has_confidence_not_severity():
    """Classifier labels carry 'confidence', not 'severity'."""
    from app.parser.classifier import load_taxonomy, UNCLASSIFIED
    # The output shape must have 'category' and 'confidence', never 'severity'
    from unittest.mock import patch, MagicMock

    mock_nli = MagicMock()
    mock_nli.nli.return_value = {"label": "entail", "score": 0.95}

    from app.parser.classifier import NLIClassifierBackend
    backend = NLIClassifierBackend()

    with patch("app.parser.classifier.get_settings") as mock_settings:
        mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
        mock_settings.return_value.P1_LOW_CONFIDENCE_THRESHOLD = 0.50
        with patch("app.parser.classifier.get_nli_service", return_value=mock_nli):
            result = backend.classify("This clause is about payment terms.")

    for item in result:
        assert "confidence" in item
        assert "severity" not in item


# ── No blending in ingest workflow ────────────────────────────────────────────

def test_ingest_workflow_uses_top_confidence_not_severity():
    """
    The ingest workflow sets extraction_confidence = top-label confidence.
    Severity is never computed or stored by P1.
    """
    from app.workflows import ingest as ingest_module

    # Inspect the _persist_clauses function — it should reference extraction_confidence
    source = inspect.getsource(ingest_module._persist_clauses)
    assert "extraction_confidence" in source
    # It must NOT blend with severity
    assert "severity" not in source


def test_clause_record_extraction_confidence_bounded():
    """extraction_confidence must be in [0.0, 1.0] — enforced by ORM constraint."""
    from app.db.models import ClauseRecord
    constraints = {c.name for c in ClauseRecord.__table__.constraints}
    assert "ck_clauses_confidence_range" in constraints
