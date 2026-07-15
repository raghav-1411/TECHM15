"""
Unit tests for P3: role_classifier.py

Tests:
  - contract_final_v3.pdf with no filename cue but header "STATEMENT OF WORK No. 4"
    + zero-shot converges on SOW high-confidence
  - Conflicting signals + low confidence → UNKNOWN + needs_human_confirmation=true
  - signals carries per-signal evidence
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.compare.role_classifier import (
    _filename_cue,
    _header_cue,
    classify_role,
)
from app.constants import DocumentRole


# ── Filename cue tests ────────────────────────────────────────────────────────

class TestFilenameCue:
    def test_msa_filename(self):
        role, conf = _filename_cue("Master_Service_Agreement_v2.pdf")
        assert role == DocumentRole.MSA
        assert conf > 0.5

    def test_sow_filename(self):
        role, conf = _filename_cue("SOW_2024_Q1.pdf")
        assert role == DocumentRole.SOW
        assert conf > 0.5

    def test_amendment_filename(self):
        role, conf = _filename_cue("Amendment_No2_v1.pdf")
        assert role == DocumentRole.AMENDMENT
        assert conf > 0.5

    def test_exhibit_filename(self):
        role, conf = _filename_cue("Exhibit_A_Pricing.pdf")
        assert role == DocumentRole.EXHIBIT
        assert conf > 0.5

    def test_no_cue_filename(self):
        role, conf = _filename_cue("contract_final_v3.pdf")
        assert role is None
        assert conf == 0.0

    def test_ambiguous_filename_low_confidence(self):
        # "msa_amendment" matches both MSA and AMENDMENT → conflict
        role, conf = _filename_cue("msa_amendment_v1.pdf")
        # When multiple roles match, confidence drops
        assert conf < 0.5


# ── Header cue tests ──────────────────────────────────────────────────────────

class TestHeaderCue:
    def test_sow_header(self):
        text = "STATEMENT OF WORK No. 4\nEffective Date: January 1, 2024"
        role, conf = _header_cue(text)
        assert role == DocumentRole.SOW
        assert conf > 0.7

    def test_msa_header(self):
        text = "MASTER SERVICES AGREEMENT\nThis Agreement is entered into..."
        role, conf = _header_cue(text)
        assert role == DocumentRole.MSA
        assert conf > 0.7

    def test_amendment_header(self):
        text = "AMENDMENT NO. 2 to the Master Service Agreement"
        role, conf = _header_cue(text)
        assert role == DocumentRole.AMENDMENT
        assert conf > 0.7

    def test_exhibit_header(self):
        text = "EXHIBIT A — Security Requirements"
        role, conf = _header_cue(text)
        assert role == DocumentRole.EXHIBIT
        assert conf > 0.7

    def test_no_header_cue(self):
        text = "This agreement sets forth the terms..."
        role, conf = _header_cue(text)
        assert role is None
        assert conf == 0.0


# ── Full classifier tests ─────────────────────────────────────────────────────

class TestClassifyRole:
    def test_contract_final_v3_sow_via_header_and_zeroshot(self):
        """
        contract_final_v3.pdf has no filename cue but header "STATEMENT OF WORK No. 4"
        + zero-shot converges on SOW high-confidence.
        """
        mock_nli_result = {"label": "entail", "score": 0.92}

        with patch("app.compare.role_classifier.get_nli_service") as mock_get_nli:
            mock_svc = MagicMock()
            mock_svc.nli.return_value = mock_nli_result
            mock_get_nli.return_value = mock_svc

            label = classify_role(
                document_id="doc-sow-1",
                filename="contract_final_v3.pdf",
                first_page_text="STATEMENT OF WORK No. 4\nProject: Cloud Migration",
                family_id="family-1",
            )

        assert label.role == DocumentRole.SOW.value
        assert label.confidence > 0.5
        assert label.needs_human_confirmation is False
        # signals must carry per-signal evidence
        assert label.signals is not None
        assert "filename_cue" in label.signals
        assert "header_cue" in label.signals
        assert "zeroshot_label" in label.signals

    def test_conflicting_signals_low_confidence_returns_unknown(self):
        """Conflicting signals → UNKNOWN + needs_human_confirmation=true."""
        # filename says AMENDMENT, header says SOW, zero-shot says MSA
        with patch("app.compare.role_classifier.get_nli_service") as mock_get_nli:
            mock_svc = MagicMock()
            # zero-shot returns MSA as best match
            def _nli_side_effect(premise, hypothesis):
                if "master service agreement" in hypothesis:
                    return {"label": "entail", "score": 0.85}
                return {"label": "neutral", "score": 0.1}
            mock_svc.nli.side_effect = _nli_side_effect
            mock_get_nli.return_value = mock_svc

            label = classify_role(
                document_id="doc-ambiguous",
                filename="amendment_statement_of_work.pdf",
                first_page_text="STATEMENT OF WORK No. 1\nAmendment to the base agreement",
                family_id="family-1",
            )

        assert label.needs_human_confirmation is True
        assert label.signals is not None
        assert "filename_cue" in label.signals
        assert "header_cue" in label.signals
        assert "zeroshot_label" in label.signals

    def test_signals_populated(self):
        """signals dict always carries per-signal evidence."""
        label = classify_role(
            document_id="doc-1",
            filename="msa.pdf",
            first_page_text="MASTER SERVICE AGREEMENT\nTerms and conditions...",
            family_id="family-1",
        )
        assert label.signals is not None
        assert "filename_cue" in label.signals
        assert "header_cue" in label.signals
        # zeroshot may be None if NLI unavailable but key must be present
        assert "zeroshot_label" in label.signals

    def test_no_signals_returns_unknown(self):
        """No signals at all → UNKNOWN + needs_human_confirmation."""
        with patch("app.compare.role_classifier.get_nli_service") as mock_get_nli:
            mock_svc = MagicMock()
            mock_svc.nli.return_value = {"label": "neutral", "score": 0.1}
            mock_get_nli.return_value = mock_svc

            label = classify_role(
                document_id="doc-unknown",
                filename="general_terms.pdf",
                first_page_text="These are the terms and conditions.",
                family_id="family-1",
            )

        assert label.role == DocumentRole.UNKNOWN.value
        assert label.needs_human_confirmation is True

    def test_no_direct_anthropic_import(self):
        """role_classifier must never import anthropic directly."""
        import importlib
        import sys

        # Remove cached module to force re-import
        mods_to_remove = [k for k in sys.modules if "role_classifier" in k]
        for mod in mods_to_remove:
            del sys.modules[mod]

        import app.compare.role_classifier as rc
        source = open(rc.__file__).read()
        assert "import anthropic" not in source
        assert "from anthropic" not in source
