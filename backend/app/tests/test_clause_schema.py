"""
Unit tests for app.schemas.clause.

Verifies:
  - Valid spans are accepted.
  - char_end <= char_start is rejected.
  - page < 1 is rejected.
  - extraction_confidence outside [0, 1] is rejected.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.clause import Clause, ClauseSpan, TaxonomyLabel


# ── Helpers ───────────────────────────────────────────────────────────────────

def _valid_clause(**overrides) -> dict:
    base = {
        "id": "c-001",
        "document_id": "doc-001",
        "text": "The payment shall be made within 30 days.",
        "page": 1,
        "char_start": 0,
        "char_end": 42,
        "extraction_confidence": 0.95,
    }
    base.update(overrides)
    return base


# ── ClauseSpan ────────────────────────────────────────────────────────────────

class TestClauseSpan:
    def test_valid_span(self):
        span = ClauseSpan(page=1, char_start=0, char_end=10)
        assert span.page == 1
        assert span.char_start == 0
        assert span.char_end == 10

    def test_char_end_equal_start_rejected(self):
        with pytest.raises(ValidationError, match="char_end"):
            ClauseSpan(page=1, char_start=10, char_end=10)

    def test_char_end_less_than_start_rejected(self):
        with pytest.raises(ValidationError, match="char_end"):
            ClauseSpan(page=1, char_start=20, char_end=5)

    def test_page_zero_rejected(self):
        with pytest.raises(ValidationError):
            ClauseSpan(page=0, char_start=0, char_end=10)

    def test_page_negative_rejected(self):
        with pytest.raises(ValidationError):
            ClauseSpan(page=-1, char_start=0, char_end=10)

    def test_char_start_negative_rejected(self):
        with pytest.raises(ValidationError):
            ClauseSpan(page=1, char_start=-1, char_end=10)


# ── Clause ────────────────────────────────────────────────────────────────────

class TestClause:
    def test_valid_clause(self):
        c = Clause(**_valid_clause())
        assert c.id == "c-001"
        assert c.char_end > c.char_start

    def test_span_method_returns_clausespan(self):
        c = Clause(**_valid_clause())
        span = c.span()
        assert isinstance(span, ClauseSpan)
        assert span.page == c.page

    def test_char_end_equal_start_rejected(self):
        with pytest.raises(ValidationError, match="char_end"):
            Clause(**_valid_clause(char_start=10, char_end=10))

    def test_char_end_less_than_start_rejected(self):
        with pytest.raises(ValidationError, match="char_end"):
            Clause(**_valid_clause(char_start=50, char_end=10))

    def test_page_zero_rejected(self):
        with pytest.raises(ValidationError):
            Clause(**_valid_clause(page=0))

    def test_confidence_above_one_rejected(self):
        with pytest.raises(ValidationError):
            Clause(**_valid_clause(extraction_confidence=1.01))

    def test_confidence_below_zero_rejected(self):
        with pytest.raises(ValidationError):
            Clause(**_valid_clause(extraction_confidence=-0.01))

    def test_confidence_boundary_zero(self):
        c = Clause(**_valid_clause(extraction_confidence=0.0))
        assert c.extraction_confidence == 0.0

    def test_confidence_boundary_one(self):
        c = Clause(**_valid_clause(extraction_confidence=1.0))
        assert c.extraction_confidence == 1.0

    def test_taxonomy_labels_empty_by_default(self):
        c = Clause(**_valid_clause())
        assert c.taxonomy_labels == []

    def test_taxonomy_label_confidence_range(self):
        with pytest.raises(ValidationError):
            TaxonomyLabel(category="payment", confidence=1.5)

    def test_clause_with_taxonomy_labels(self):
        c = Clause(
            **_valid_clause(),
            taxonomy_labels=[
                TaxonomyLabel(category="payment", confidence=0.9),
            ],
        )
        assert len(c.taxonomy_labels) == 1
        assert c.taxonomy_labels[0].category == "payment"
