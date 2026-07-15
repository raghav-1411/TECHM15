"""
Unit tests for P3: relationship_classifier.py

Tests:
  - "Notwithstanding Section 9..." → OVERRIDES with lexical_trigger="notwithstanding"
  - Silent inheritance → GOVERNED_BY
  - nli_score NEVER written to priority
  - No direct Gemini/Claude import
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.compare.relationship_classifier import (
    _detect_lexical_trigger,
    classify,
    classify_batch,
)
from app.constants import DocumentRole
from app.schemas.family import CandidatePair


def _make_pair(
    source_id,
    target_id,
    source_doc,
    target_doc,
    source_text,
    target_text,
):
    return CandidatePair(
        source_clause_id=source_id,
        source_document_id=source_doc,
        source_text=source_text,
        source_page=1,
        source_char_start=0,
        source_char_end=len(source_text),
        target_clause_id=target_id,
        target_document_id=target_doc,
        target_text=target_text,
        target_page=1,
        target_char_start=0,
        target_char_end=len(target_text),
        cosine_score=0.85,
    )


# ── Lexical trigger detection ─────────────────────────────────────────────────

class TestLexicalTriggers:
    def test_notwithstanding_detected(self):
        text = "Notwithstanding Section 9.1 of the MSA, payment shall be Net-90."
        trigger = _detect_lexical_trigger(text)
        assert trigger == "notwithstanding"

    def test_supersedes_detected(self):
        text = "This clause supersedes Section 4 of the Master Agreement."
        trigger = _detect_lexical_trigger(text)
        assert trigger == "supersedes"

    def test_in_lieu_of_detected(self):
        text = "In lieu of the MSA payment terms, the SOW terms apply."
        trigger = _detect_lexical_trigger(text)
        assert trigger == "in lieu of"

    def test_no_trigger(self):
        text = "Payment shall be made within 30 days of invoice."
        trigger = _detect_lexical_trigger(text)
        assert trigger is None


# ── Single-pair classification ────────────────────────────────────────────────

class TestClassify:
    def test_notwithstanding_produces_overrides(self):
        """Notwithstanding → OVERRIDES with lexical_trigger='notwithstanding'."""
        pair = _make_pair(
            "sow-4-2", "msa-9-1", "doc-sow", "doc-msa",
            source_text="Notwithstanding Section 9.1 of the MSA, payment shall be Net-90.",
            target_text="Payment terms are Net-30 from invoice date.",
        )

        label = classify(
            pair=pair,
            source_role=DocumentRole.SOW.value,
            target_role=DocumentRole.MSA.value,
        )

        assert label.edge_type == "OVERRIDES"
        assert label.lexical_trigger == "notwithstanding"

    def test_silent_inheritance_produces_governed_by(self):
        """Silent inheritance (entailment, no trigger) → GOVERNED_BY."""
        pair = _make_pair(
            "sow-ind", "msa-12", "doc-sow", "doc-msa",
            source_text=(
                "Vendor shall indemnify Client against all third-party claims."
            ),
            target_text=(
                "Vendor agrees to indemnify and hold harmless Client from any "
                "third-party claims arising from vendor's acts or omissions."
            ),
        )

        mock_nli_result = {"label": "entail", "score": 0.88}

        with patch("app.compare.relationship_classifier.get_nli_service") as mock_get_nli:
            mock_svc = MagicMock()
            mock_svc.nli.return_value = mock_nli_result
            mock_get_nli.return_value = mock_svc

            label = classify(
                pair=pair,
                source_role=DocumentRole.SOW.value,
                target_role=DocumentRole.MSA.value,
            )

        assert label.edge_type == "GOVERNED_BY"
        assert label.lexical_trigger is None
        # nli_score is provenance only — never used for priority
        assert label.nli_score == pytest.approx(0.88, abs=0.01)

    def test_nli_score_never_equals_priority(self):
        """Confirm nli_score field is separate from priority (invariant check)."""
        pair = _make_pair(
            "sow-1", "msa-1", "doc-sow", "doc-msa",
            source_text="Payment is due within 90 days.",
            target_text="Payment is due within 30 days.",
        )

        mock_nli_result = {"label": "contradict", "score": 0.94}

        with patch("app.compare.relationship_classifier.get_nli_service") as mock_get_nli:
            mock_svc = MagicMock()
            mock_svc.nli.return_value = mock_nli_result
            mock_get_nli.return_value = mock_svc

            label = classify(
                pair=pair,
                source_role=DocumentRole.SOW.value,
                target_role=DocumentRole.MSA.value,
            )

        # edge_type is OVERRIDES (from contradiction)
        assert label.edge_type == "OVERRIDES"
        # nli_score is present as provenance
        assert label.nli_score is not None
        # But priority is NOT a field on RelationLabel — it belongs to PriorityResolution
        assert not hasattr(label, "priority")

    def test_neutral_no_trigger_produces_none(self):
        """Neutral NLI + no lexical trigger → no relationship (drop the pair)."""
        pair = _make_pair(
            "sow-1", "msa-1", "doc-sow", "doc-msa",
            source_text="The parties may terminate this agreement on 30 days notice.",
            target_text="Vendor shall maintain insurance coverage.",
        )

        mock_nli_result = {"label": "neutral", "score": 0.55}

        with patch("app.compare.relationship_classifier.get_nli_service") as mock_get_nli:
            mock_svc = MagicMock()
            mock_svc.nli.return_value = mock_nli_result
            mock_get_nli.return_value = mock_svc

            label = classify(
                pair=pair,
                source_role=DocumentRole.SOW.value,
                target_role=DocumentRole.MSA.value,
            )

        assert label.edge_type is None

    def test_no_direct_claude_import(self):
        """relationship_classifier must never import anthropic or gemini directly."""
        import app.compare.relationship_classifier as rc
        source = open(rc.__file__).read()
        assert "import anthropic" not in source
        assert "from anthropic" not in source
        assert "from app.llm.gemini" not in source
        assert "import gemini" not in source
