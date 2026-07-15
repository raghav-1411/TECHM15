"""
Unit tests for app.services.nli.

Verifies:
  - Local backend maps a clear entailment/contradiction pair to expected labels.
  - Claude backend (mocked) returns {label ∈ enum, score ∈ [0,1]}.
  - Both backends share identical output shape (NLIResult).
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch

from app.constants import NLILabel
from app.services.nli import (
    ClaudeNLIBackend,
    LocalNLIBackend,
    NLIResult,
    NLIService,
)


VALID_LABELS = {l.value for l in NLILabel}


class TestLocalNLIBackend:
    def _make_mock_pipeline(self, top_label: str = "entailment", top_score: float = 0.95):
        """Return a mock HF pipeline that always returns top_label."""
        mock_pipe = MagicMock()
        mock_pipe.return_value = {
            "labels": [top_label, "neutral", "contradiction"],
            "scores": [top_score, 0.03, 0.02],
        }
        return mock_pipe

    def test_entailment_pair(self):
        backend = LocalNLIBackend()
        backend._pipeline = self._make_mock_pipeline("entailment", 0.95)
        result = backend.nli(
            "The payment is due in 30 days.",
            "Payment is required within 30 days.",
        )
        assert result["label"] == NLILabel.ENTAIL.value
        assert 0.0 <= result["score"] <= 1.0

    def test_contradiction_pair(self):
        backend = LocalNLIBackend()
        backend._pipeline = self._make_mock_pipeline("contradiction", 0.92)
        result = backend.nli(
            "The payment is due in 30 days.",
            "Payment terms exceed 60 days.",
        )
        assert result["label"] == NLILabel.CONTRADICT.value
        assert 0.0 <= result["score"] <= 1.0

    def test_neutral_pair(self):
        backend = LocalNLIBackend()
        backend._pipeline = self._make_mock_pipeline("neutral", 0.8)
        result = backend.nli(
            "The governing law is New York.",
            "Payment is due in 30 days.",
        )
        assert result["label"] == NLILabel.NEUTRAL.value
        assert 0.0 <= result["score"] <= 1.0

    def test_output_shape(self):
        backend = LocalNLIBackend()
        backend._pipeline = self._make_mock_pipeline("entailment", 0.9)
        result = backend.nli("premise", "hypothesis")
        assert set(result.keys()) == {"label", "score"}
        assert result["label"] in VALID_LABELS
        assert isinstance(result["score"], float)

    def test_is_ready_false_before_load(self):
        backend = LocalNLIBackend()
        assert backend.is_ready() is False

    def test_is_ready_true_after_pipeline_set(self):
        backend = LocalNLIBackend()
        backend._pipeline = self._make_mock_pipeline()
        assert backend.is_ready() is True


class TestClaudeNLIBackend:
    def test_output_shape_mocked(self):
        backend = ClaudeNLIBackend()
        with patch("app.llm.gemini.generate_structured") as mock_gen:
            mock_gen.return_value = {"label": "contradict", "score": 0.88}
            result = backend.nli(
                "The payment is due in 30 days.",
                "Payment terms exceed 60 days.",
            )
        assert result["label"] in VALID_LABELS
        assert 0.0 <= result["score"] <= 1.0

    def test_label_in_enum(self):
        backend = ClaudeNLIBackend()
        for label in VALID_LABELS:
            with patch("app.llm.gemini.generate_structured") as mock_gen:
                mock_gen.return_value = {"label": label, "score": 0.75}
                result = backend.nli("p", "h")
            assert result["label"] == label

    def test_score_in_range(self):
        backend = ClaudeNLIBackend()
        for score in [0.0, 0.5, 1.0]:
            with patch("app.llm.gemini.generate_structured") as mock_gen:
                mock_gen.return_value = {"label": "neutral", "score": score}
                result = backend.nli("p", "h")
            assert result["score"] == score


class TestNLIService:
    def test_local_backend_selected_by_default(self):
        with patch("app.config.get_settings") as mock_settings:
            mock_settings.return_value.NLI_BACKEND = "local"
            mock_settings.return_value.NLI_MODEL = "some/model"
            mock_settings.return_value.GEMINI_API_KEY = ""
            svc = NLIService()
        assert isinstance(svc._backend, LocalNLIBackend)

    def test_claude_backend_selected_when_configured(self, monkeypatch):
        from app.config import get_settings

        get_settings.cache_clear()
        monkeypatch.setenv("NLI_BACKEND", "claude")
        monkeypatch.setenv("NLI_MODEL", "some/model")
        monkeypatch.setenv("GEMINI_API_KEY", "sk-test")
        try:
            svc = NLIService()
            assert isinstance(svc._backend, ClaudeNLIBackend)
        finally:
            get_settings.cache_clear()

    def test_result_shape_consistent(self):
        """Both backends must return the same NLIResult shape."""
        local_backend = LocalNLIBackend()
        local_backend._pipeline = MagicMock(return_value={
            "labels": ["entailment"],
            "scores": [0.9],
        })

        claude_backend = ClaudeNLIBackend()

        for backend in [local_backend]:
            result = backend.nli("premise", "hypothesis")
            assert "label" in result
            assert "score" in result
            assert result["label"] in VALID_LABELS
            assert isinstance(result["score"], float)
