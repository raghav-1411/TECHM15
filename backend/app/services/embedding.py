"""
Embedding service for LexGuard AI.

``EmbeddingService.embed(texts)`` returns fixed-dim float vectors using the
model specified by ``EMBEDDING_MODEL`` (default: ``BAAI/bge-large-en-v1.5``).

Design decisions:
  - Model loaded once at startup and held resident in memory.
  - Batched encoding for throughput.
  - Exposes ``dim`` property so callers can assert it matches Qdrant collection.
  - Raises ``ModelUnavailable`` on load failure so health endpoint can report
    ``embedding: false`` without crashing the server.
"""
from __future__ import annotations

import logging
from typing import List

from app.config import get_settings

logger = logging.getLogger(__name__)

# Type alias
Vector = List[float]


class ModelUnavailable(RuntimeError):
    """Raised when the embedding (or NLI) model cannot be loaded."""


class EmbeddingService:
    """
    Sentence-transformer based text embedding service.

    Parameters
    ----------
    model_name:
        HuggingFace model ID or local path.  Defaults to ``EMBEDDING_MODEL``.
    device:
        Torch device string (``"cpu"``, ``"cuda"``, ``"mps"``).
        Defaults to ``EMBEDDING_DEVICE``.
    """

    def __init__(
        self,
        model_name: str | None = None,
        device: str | None = None,
    ) -> None:
        settings = get_settings()
        self._model_name = model_name or settings.EMBEDDING_MODEL
        self._device = device or settings.EMBEDDING_DEVICE
        self._model = None  # lazy: loaded on first embed() call or explicit load()

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def dim(self) -> int:
        """Return the declared embedding dimension from settings."""
        return get_settings().EMBEDDING_DIM

    def load(self) -> None:
        """
        Pre-load the model into memory.

        Raises
        ------
        ModelUnavailable
            If the sentence-transformers package is not installed or the
            checkpoint cannot be loaded.
        """
        if self._model is not None:
            return
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import]
        except ImportError as exc:
            raise ModelUnavailable(
                "sentence-transformers is not installed. "
                "Run: uv pip install sentence-transformers"
            ) from exc

        try:
            self._model = SentenceTransformer(
                self._model_name,
                device=self._device,
                cache_folder=get_settings().HF_HOME,
            )
            logger.info(
                "Embedding model loaded: %s on %s (dim=%d)",
                self._model_name,
                self._device,
                self.dim,
            )
        except Exception as exc:
            raise ModelUnavailable(
                f"Failed to load embedding model '{self._model_name}': {exc}"
            ) from exc

    def embed(self, texts: List[str]) -> List[Vector]:
        """
        Encode a list of texts into fixed-dim float vectors.

        Parameters
        ----------
        texts:
            Non-empty list of strings to encode.

        Returns
        -------
        list[Vector]
            One vector per input string; each vector has length ``self.dim``.

        Raises
        ------
        ModelUnavailable
            If the model has not been loaded and cannot be loaded on demand.
        ValueError
            If ``texts`` is empty.
        """
        if not texts:
            raise ValueError("texts must be a non-empty list")

        self.load()  # no-op if already loaded

        vectors = self._model.encode(  # type: ignore[union-attr]
            texts,
            convert_to_numpy=True,
            show_progress_bar=False,
            batch_size=32,
        )
        return [v.tolist() for v in vectors]

    def is_ready(self) -> bool:
        """Return ``True`` if the model is loaded and ready."""
        return self._model is not None


# ── Module-level singleton ────────────────────────────────────────────────────

_embedding_service: EmbeddingService | None = None


def get_embedding_service() -> EmbeddingService:
    """Return the module-level singleton EmbeddingService."""
    global _embedding_service
    if _embedding_service is None:
        _embedding_service = EmbeddingService()
    return _embedding_service
