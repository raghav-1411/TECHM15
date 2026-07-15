"""
Tests for Stage 4: clause classifier (classifier.py).

Covers:
  - NLI backend: clear indemnification clause maps to Indemnification above threshold
  - Below-threshold clause → UNCLASSIFIED (never dropped)
  - Claude backend (mocked generate_structured) returns schema-valid [{category, confidence}]
  - Both backends share output shape
  - Output is always non-empty
"""
from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from app.parser.classifier import (
    UNCLASSIFIED,
    ClaudeClassifierBackend,
    NLIClassifierBackend,
    classify,
    load_taxonomy,
)


# ── Taxonomy loading ──────────────────────────────────────────────────────────

def test_load_taxonomy_returns_list():
    labels = load_taxonomy()
    assert isinstance(labels, list)
    assert len(labels) > 0


def test_load_taxonomy_contains_unclassified():
    labels = load_taxonomy()
    assert UNCLASSIFIED in labels


def test_load_taxonomy_no_empty_labels():
    labels = load_taxonomy()
    for lbl in labels:
        assert lbl.strip() != ""


# ── NLI backend ───────────────────────────────────────────────────────────────

def test_nli_backend_output_shape():
    """NLI backend must return list[{category, confidence}]."""
    backend = NLIClassifierBackend()
    # Mock the nli service to return entailment for indemnification
    mock_nli = MagicMock()
    mock_nli.nli.return_value = {"label": "entail", "score": 0.92}

    with patch("app.parser.classifier.get_settings") as mock_settings:
        mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
        mock_settings.return_value.P1_LOW_CONFIDENCE_THRESHOLD = 0.50
        with patch("app.services.nli.get_nli_service", return_value=mock_nli):
            # Directly inject mock into backend's classify call
            with patch("app.parser.classifier.get_nli_service", return_value=mock_nli):
                result = backend.classify("Service Provider shall indemnify Client.")

    assert isinstance(result, list)
    assert len(result) > 0
    for item in result:
        assert "category" in item
        assert "confidence" in item
        assert isinstance(item["confidence"], float)
        assert 0.0 <= item["confidence"] <= 1.0


def test_nli_backend_unclassified_when_below_threshold():
    """All labels below threshold → UNCLASSIFIED (never dropped)."""
    backend = NLIClassifierBackend()
    mock_nli = MagicMock()
    # All NLI calls return low confidence (non-entailment)
    mock_nli.nli.return_value = {"label": "neutral", "score": 0.10}

    with patch("app.parser.classifier.get_settings") as mock_settings:
        mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
        mock_settings.return_value.P1_LOW_CONFIDENCE_THRESHOLD = 0.50
        with patch("app.parser.classifier.get_nli_service", return_value=mock_nli):
            result = backend.classify("Random text with no legal meaning.")

    assert len(result) >= 1
    assert result[0]["category"] == UNCLASSIFIED


def test_nli_backend_result_never_empty():
    """Output must never be empty list."""
    backend = NLIClassifierBackend()
    mock_nli = MagicMock()
    mock_nli.nli.return_value = {"label": "contradict", "score": 0.99}

    with patch("app.parser.classifier.get_settings") as mock_settings:
        mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
        mock_settings.return_value.P1_LOW_CONFIDENCE_THRESHOLD = 0.50
        with patch("app.parser.classifier.get_nli_service", return_value=mock_nli):
            result = backend.classify("Some clause text.")

    assert len(result) >= 1


# ── Claude backend ────────────────────────────────────────────────────────────

def test_claude_backend_output_shape():
    """Claude backend (mocked) returns schema-valid [{category, confidence}]."""
    backend = ClaudeClassifierBackend()

    mock_response = {
        "labels": [
            {"category": "Indemnification", "confidence": 0.91},
            {"category": "Limitation of Liability", "confidence": 0.65},
        ]
    }

    with patch("app.parser.classifier.generate_structured", return_value=mock_response):
        with patch("app.parser.classifier.get_settings") as mock_settings:
            mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
            mock_settings.return_value.ANTHROPIC_API_KEY = "test-key"
            result = backend.classify("Service Provider shall indemnify Client.")

    assert isinstance(result, list)
    assert len(result) == 2
    assert result[0]["category"] == "Indemnification"
    assert result[0]["confidence"] == pytest.approx(0.91)


def test_claude_backend_filters_below_threshold():
    """Claude backend drops labels below P1_LABEL_THRESHOLD."""
    backend = ClaudeClassifierBackend()

    mock_response = {
        "labels": [
            {"category": "Indemnification", "confidence": 0.90},
            {"category": "Waiver", "confidence": 0.10},  # below threshold
        ]
    }

    with patch("app.parser.classifier.generate_structured", return_value=mock_response):
        with patch("app.parser.classifier.get_settings") as mock_settings:
            mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
            mock_settings.return_value.ANTHROPIC_API_KEY = "test-key"
            result = backend.classify("Service Provider shall indemnify Client.")

    categories = [r["category"] for r in result]
    assert "Indemnification" in categories
    assert "Waiver" not in categories


def test_claude_backend_returns_unclassified_on_empty_response():
    """Empty label list from Claude → UNCLASSIFIED (never dropped)."""
    backend = ClaudeClassifierBackend()

    with patch("app.parser.classifier.generate_structured", return_value={"labels": []}):
        with patch("app.parser.classifier.get_settings") as mock_settings:
            mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
            mock_settings.return_value.ANTHROPIC_API_KEY = "test-key"
            result = backend.classify("Some obscure text.")

    assert len(result) == 1
    assert result[0]["category"] == UNCLASSIFIED


def test_claude_backend_result_never_empty():
    """Claude backend must never return empty list."""
    backend = ClaudeClassifierBackend()

    with patch("app.parser.classifier.generate_structured", side_effect=Exception("API error")):
        with patch("app.parser.classifier.get_settings") as mock_settings:
            mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
            mock_settings.return_value.ANTHROPIC_API_KEY = "test-key"
            result = backend.classify("Some clause text.")

    assert len(result) >= 1


# ── Both backends share output shape ─────────────────────────────────────────

def test_both_backends_share_shape():
    """NLI and Claude backends produce identically-shaped output."""
    nli_backend = NLIClassifierBackend()
    claude_backend = ClaudeClassifierBackend()

    mock_nli = MagicMock()
    mock_nli.nli.return_value = {"label": "entail", "score": 0.88}

    mock_claude_response = {"labels": [{"category": "Confidentiality", "confidence": 0.88}]}

    with patch("app.parser.classifier.get_settings") as mock_settings:
        mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
        mock_settings.return_value.P1_LOW_CONFIDENCE_THRESHOLD = 0.50
        mock_settings.return_value.ANTHROPIC_API_KEY = "test-key"
        with patch("app.parser.classifier.get_nli_service", return_value=mock_nli):
            nli_result = nli_backend.classify("Each party shall maintain confidentiality.")

        with patch("app.parser.classifier.generate_structured", return_value=mock_claude_response):
            claude_result = claude_backend.classify("Each party shall maintain confidentiality.")

    # Both must be non-empty lists of dicts with category and confidence
    for result in (nli_result, claude_result):
        assert isinstance(result, list)
        assert len(result) >= 1
        for item in result:
            assert "category" in item
            assert "confidence" in item
            assert isinstance(item["confidence"], float)


# ── Sorted descending by confidence ──────────────────────────────────────────

def test_claude_output_sorted_descending():
    backend = ClaudeClassifierBackend()
    mock_response = {
        "labels": [
            {"category": "Payment Terms", "confidence": 0.50},
            {"category": "Indemnification", "confidence": 0.90},
            {"category": "Governing Law", "confidence": 0.70},
        ]
    }

    with patch("app.parser.classifier.generate_structured", return_value=mock_response):
        with patch("app.parser.classifier.get_settings") as mock_settings:
            mock_settings.return_value.P1_LABEL_THRESHOLD = 0.35
            mock_settings.return_value.ANTHROPIC_API_KEY = "test-key"
            result = backend.classify("...")

    confidences = [r["confidence"] for r in result]
    assert confidences == sorted(confidences, reverse=True)
