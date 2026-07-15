"""
Unit tests for Qdrant dimension guard in scripts/bootstrap_qdrant.py.

Verifies that bootstrap raises a RuntimeError when the existing collection
has a different vector size than EMBEDDING_DIM (mocked client).
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch


def _make_mock_client(existing_dim: int, collection_name: str = "clauses"):
    """Build a mock QdrantClient that reports an existing collection with given dim."""
    mock_collection_info = MagicMock()
    mock_collection_info.name = collection_name

    mock_vector_params = MagicMock()
    mock_vector_params.size = existing_dim

    mock_config = MagicMock()
    mock_config.params.vectors.size = existing_dim

    mock_full_info = MagicMock()
    mock_full_info.config = mock_config

    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = [mock_collection_info]
    mock_client.get_collection.return_value = mock_full_info
    return mock_client


class TestQdrantDimGuard:
    def test_dim_mismatch_raises_runtime_error(self):
        """
        When the existing collection has dim=512 but EMBEDDING_DIM=1024,
        bootstrap_qdrant.main() must raise RuntimeError.
        """
        mock_client = _make_mock_client(existing_dim=512)

        with patch("app.config.get_settings") as mock_settings:
            mock_settings.return_value.USE_QDRANT = True
            mock_settings.return_value.QDRANT_URL = "http://localhost:6333"
            mock_settings.return_value.QDRANT_COLLECTION = "clauses"
            mock_settings.return_value.EMBEDDING_DIM = 1024

            with patch("qdrant_client.QdrantClient", return_value=mock_client):
                import importlib
                import scripts.bootstrap_qdrant as bq
                importlib.reload(bq)

                with pytest.raises(RuntimeError, match="dim=512"):
                    bq.main()

    def test_matching_dim_does_not_raise(self):
        """
        When the existing collection has the same dim as EMBEDDING_DIM,
        bootstrap_qdrant.main() must succeed silently.
        """
        mock_client = _make_mock_client(existing_dim=1024)

        with patch("app.config.get_settings") as mock_settings:
            mock_settings.return_value.USE_QDRANT = True
            mock_settings.return_value.QDRANT_URL = "http://localhost:6333"
            mock_settings.return_value.QDRANT_COLLECTION = "clauses"
            mock_settings.return_value.EMBEDDING_DIM = 1024

            with patch("qdrant_client.QdrantClient", return_value=mock_client):
                import importlib
                import scripts.bootstrap_qdrant as bq
                importlib.reload(bq)

                # Should not raise
                bq.main()

    def test_disabled_qdrant_is_noop(self):
        """When USE_QDRANT=false, bootstrap_qdrant.main() exits without touching the client."""
        with patch("app.config.get_settings") as mock_settings:
            mock_settings.return_value.USE_QDRANT = False

            with patch("qdrant_client.QdrantClient") as mock_qdrant_cls:
                import importlib
                import scripts.bootstrap_qdrant as bq
                importlib.reload(bq)
                bq.main()

            mock_qdrant_cls.assert_not_called()
