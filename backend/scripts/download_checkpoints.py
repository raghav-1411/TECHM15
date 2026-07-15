"""
Pre-pull embedding and NLI model checkpoints into HF_HOME for
offline / cold-start amortization.

Usage:
    cd backend
    python scripts/download_checkpoints.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import logging

from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


def pull_embedding_model(model_name: str, cache_dir: str) -> None:
    logger.info("Pulling embedding model: %s", model_name)
    try:
        from sentence_transformers import SentenceTransformer  # type: ignore[import]
        SentenceTransformer(model_name, cache_folder=cache_dir)
        logger.info("Embedding model cached: %s", model_name)
    except ImportError:
        logger.error("sentence-transformers not installed.  Run: uv pip install sentence-transformers")
    except Exception as exc:
        logger.error("Failed to pull embedding model: %s", exc)


def pull_nli_model(model_name: str, cache_dir: str) -> None:
    logger.info("Pulling NLI model: %s", model_name)
    try:
        from transformers import AutoTokenizer, AutoModelForSequenceClassification  # type: ignore[import]
        AutoTokenizer.from_pretrained(model_name, cache_dir=cache_dir)
        AutoModelForSequenceClassification.from_pretrained(model_name, cache_dir=cache_dir)
        logger.info("NLI model cached: %s", model_name)
    except ImportError:
        logger.error("transformers not installed.  Run: uv pip install transformers")
    except Exception as exc:
        logger.error("Failed to pull NLI model: %s", exc)


def main() -> None:
    settings = get_settings()
    cache_dir = settings.HF_HOME

    logger.info("HF_HOME = %s", cache_dir)

    pull_embedding_model(settings.EMBEDDING_MODEL, cache_dir)

    if settings.NLI_BACKEND == "local":
        pull_nli_model(settings.NLI_MODEL, cache_dir)
    else:
        logger.info("NLI_BACKEND=claude — skipping local NLI checkpoint.")

    logger.info("Done.")


if __name__ == "__main__":
    main()
