"""
Unit tests for app.services.embedding.

Verifies:
  - embed(["a","b"]) returns 2 vectors of length EMBEDDING_DIM.
  - Same input → same vector (deterministic).
  - ModelUnavailable raised on forced load failure (mocked model).
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch

from app.services.embedding import EmbeddingService, ModelUnavailable


class TestEmbeddingService:
    def _make_mock_model(self, dim: int = 1024):
        """Return a mock SentenceTransformer that returns fixed-dim float vectors."""
        import numpy as np

        mock_model = MagicMock()
        mock_model.encode.side_effect = lambda texts, **kwargs: np.zeros(
            (len(texts), dim), dtype="float32"
        )
        return mock_model

    def test_embed_returns_correct_count(self):
        svc = EmbeddingService()
        svc._model = self._make_mock_model(dim=1024)
        vectors = svc.embed(["hello", "world"])
        assert len(vectors) == 2

    def test_embed_returns_correct_dim(self):
        svc = EmbeddingService()
        dim = 1024
        svc._model = self._make_mock_model(dim=dim)
        vectors = svc.embed(["test clause text"])
        assert len(vectors[0]) == dim

    def test_embed_deterministic(self):
        import numpy as np

        fixed_vec = [float(i) for i in range(1024)]
        mock_model = MagicMock()
        mock_model.encode.return_value = np.array([fixed_vec], dtype="float32")

        svc = EmbeddingService()
        svc._model = mock_model

        v1 = svc.embed(["same text"])[0]
        v2 = svc.embed(["same text"])[0]
        assert v1 == v2

    def test_embed_empty_list_raises(self):
        svc = EmbeddingService()
        svc._model = self._make_mock_model()
        with pytest.raises(ValueError, match="non-empty"):
            svc.embed([])

    def test_model_unavailable_on_import_failure(self):
        svc = EmbeddingService()
        # Force sentence_transformers import to fail
        with patch.dict("sys.modules", {"sentence_transformers": None}):
            with pytest.raises(ModelUnavailable):
                svc.load()

    def test_is_ready_false_before_load(self):
        svc = EmbeddingService()
        assert svc.is_ready() is False

    def test_is_ready_true_after_model_set(self):
        svc = EmbeddingService()
        svc._model = self._make_mock_model()
        assert svc.is_ready() is True

    def test_dim_property_from_settings(self):
        svc = EmbeddingService()
        from app.config import get_settings
        assert svc.dim == get_settings().EMBEDDING_DIM
