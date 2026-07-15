"""
Tests for the persistence gate in the ingest workflow.

Covers:
  - Clause missing embedding_id (when USE_QDRANT=true) → rejected, partial_ingestion_warning
  - Clause missing span → rejected
  - Valid clause → persisted
  - UNCLASSIFIED clause is persisted (never dropped)
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.parser.models import CanonicalBuffer, CharProvenance, ClauseSpan, SectionNode
from app.parser.classifier import UNCLASSIFIED


def _make_clause_span(char_start: int = 0, char_end: int = 100, text: str = "A" * 100) -> ClauseSpan:
    span = ClauseSpan(page=1, char_start=char_start, char_end=char_end, text=text)
    return span


def _make_buffer(text: str) -> CanonicalBuffer:
    from app.parser.models import CanonicalBuffer, CharProvenance
    prov = [CharProvenance(page=1, original_offset=i) for i in range(len(text))]
    return CanonicalBuffer(text=text, provenance=prov)


# ── Import the persistence helper ─────────────────────────────────────────────

def _run_gate(
    spans,
    clause_labels,
    embedding_map,
    buffer_text="",
    use_qdrant=False,
):
    """Run the persistence gate and return (persisted, rejected)."""
    from app.workflows.ingest import _persist_clauses

    with patch("app.workflows.ingest.get_settings") as mock_settings:
        mock_settings.return_value.USE_QDRANT = use_qdrant
        mock_settings.return_value.P1_LOW_CONFIDENCE_THRESHOLD = 0.50
        mock_settings.return_value.DATABASE_URL = "sqlite:///:memory:"

        with patch("app.workflows.ingest._get_db_session") as mock_session_factory:
            # Create a mock session that tracks add/commit calls
            mock_session = MagicMock()
            mock_session.query.return_value.filter_by.return_value.delete.return_value = None
            mock_session_factory.return_value = mock_session

            persisted, rejected = _persist_clauses(
                document_id="test_doc",
                clause_spans=spans,
                clause_labels=clause_labels,
                embedding_map=embedding_map,
                buffer_text=buffer_text,
                tables=[],
            )
    return persisted, rejected


def test_clause_with_no_stable_id_rejected():
    span = _make_clause_span()
    # No _stable_id assigned
    persisted, rejected = _run_gate([span], {}, {}, buffer_text="A" * 100)
    assert rejected == 1
    assert persisted == 0


def test_clause_missing_labels_rejected():
    span = _make_clause_span()
    span._stable_id = "doc:c1"
    # No labels for this clause
    persisted, rejected = _run_gate([span], {}, {"doc:c1": "doc:c1"}, buffer_text="A" * 100)
    assert rejected == 1
    assert persisted == 0


def test_clause_missing_embedding_rejected_when_qdrant_enabled():
    span = _make_clause_span()
    span._stable_id = "doc:c1"
    labels = {"doc:c1": [{"category": "Indemnification", "confidence": 0.90}]}
    # No embedding_id but USE_QDRANT=true
    persisted, rejected = _run_gate([span], labels, {}, buffer_text="A" * 100, use_qdrant=True)
    assert rejected == 1
    assert persisted == 0


def test_clause_persisted_when_qdrant_disabled():
    span = _make_clause_span()
    span._stable_id = "doc:c1"
    labels = {"doc:c1": [{"category": "Indemnification", "confidence": 0.90}]}
    # No embedding_id but USE_QDRANT=false → should be allowed
    persisted, rejected = _run_gate([span], labels, {}, buffer_text="A" * 100, use_qdrant=False)
    assert persisted == 1
    assert rejected == 0


def test_unclassified_clause_is_persisted():
    """UNCLASSIFIED clauses must be persisted, never silently dropped."""
    span = _make_clause_span()
    span._stable_id = "doc:c1"
    labels = {"doc:c1": [{"category": UNCLASSIFIED, "confidence": 0.0}]}
    persisted, rejected = _run_gate([span], labels, {}, buffer_text="A" * 100, use_qdrant=False)
    assert persisted == 1
    assert rejected == 0


def test_multiple_clauses_partial_rejection():
    """Mix of valid and invalid clauses → correct persisted/rejected counts."""
    span1 = _make_clause_span()
    span1._stable_id = "doc:c1"

    span2 = _make_clause_span(char_start=100, char_end=200, text="B" * 100)
    span2._stable_id = "doc:c2"

    span3 = _make_clause_span(char_start=200, char_end=300, text="C" * 100)
    # No _stable_id → rejected

    labels = {
        "doc:c1": [{"category": "Payment Terms", "confidence": 0.80}],
        "doc:c2": [{"category": UNCLASSIFIED, "confidence": 0.0}],
    }

    persisted, rejected = _run_gate(
        [span1, span2, span3],
        labels,
        {},
        buffer_text="A" * 300,
        use_qdrant=False,
    )
    assert persisted == 2
    assert rejected == 1
