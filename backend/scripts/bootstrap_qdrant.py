"""
Bootstrap Qdrant: create the ``clauses`` collection guarded by EMBEDDING_DIM.

Fails fast if the existing collection has a different vector size than
``EMBEDDING_DIM`` — prevents silent embedding dimension mismatches.

Usage:
    cd backend
    python scripts/bootstrap_qdrant.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import logging

from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    settings = get_settings()

    if not settings.USE_QDRANT:
        logger.info("USE_QDRANT=false — nothing to bootstrap.")
        return

    try:
        from qdrant_client import QdrantClient  # type: ignore[import]
        from qdrant_client.models import Distance, VectorParams  # type: ignore[import]
    except ImportError:
        logger.error("qdrant-client not installed.  Run: uv pip install qdrant-client")
        sys.exit(1)

    dim = settings.EMBEDDING_DIM
    collection = settings.QDRANT_COLLECTION

    client = QdrantClient(url=settings.QDRANT_URL)

    # Check if collection already exists
    existing = [c.name for c in client.get_collections().collections]

    if collection in existing:
        info = client.get_collection(collection)
        existing_dim = info.config.params.vectors.size  # type: ignore[union-attr]
        if existing_dim != dim:
            raise RuntimeError(
                f"Qdrant collection '{collection}' exists with dim={existing_dim} "
                f"but EMBEDDING_DIM={dim}.  "
                f"Drop and recreate the collection or update EMBEDDING_DIM."
            )
        logger.info(
            "Collection '%s' already exists with dim=%d — nothing to do.", collection, dim
        )
        return

    client.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
    )
    logger.info("Created Qdrant collection '%s' (dim=%d, cosine).", collection, dim)


if __name__ == "__main__":
    main()
