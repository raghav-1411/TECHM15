"""
Idempotent downloader for the four legal contract datasets.

Datasets:
  - CUAD         → {DATA_DIR}/cuad/
  - LEDGAR       → {DATA_DIR}/ledgar/
  - ContractNLI  → {DATA_DIR}/contractnli/
  - Unfair ToS   → {DATA_DIR}/unfair_tos/

Re-run is a no-op if the dataset is already present.

Usage:
    cd backend
    python scripts/download_datasets.py
"""
from __future__ import annotations

import os
import sys

# Ensure app package is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import logging
from pathlib import Path

from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


# ── Dataset specs ─────────────────────────────────────────────────────────────

DATASETS = [
    {
        "name": "CUAD",
        "hf_name": "theatticusproject/cuad",
        "subdir": "cuad",
        "split": "train",
        "sentinel": "train.json",
    },
    {
        "name": "LEDGAR",
        "hf_name": "lex_glue",
        "hf_config": "ledgar",
        "subdir": "ledgar",
        "split": "train",
        "sentinel": "dataset_info.json",
    },
    {
        "name": "ContractNLI",
        "hf_name": "kiddothe2b/contract_nli",
        "subdir": "contractnli",
        "split": "train",
        "sentinel": "dataset_info.json",
    },
    {
        "name": "Unfair ToS",
        "hf_name": "lex_glue",
        "hf_config": "unfair_tos",
        "subdir": "unfair_tos",
        "split": "train",
        "sentinel": "dataset_info.json",
    },
]


def download_dataset(spec: dict, data_dir: Path, hf_home: str) -> None:
    dest = data_dir / spec["subdir"]
    sentinel = dest / spec["sentinel"]

    if sentinel.exists():
        logger.info("[%s] Already present at %s — skipping.", spec["name"], dest)
        return

    dest.mkdir(parents=True, exist_ok=True)
    logger.info("[%s] Downloading to %s …", spec["name"], dest)

    try:
        from datasets import load_dataset  # type: ignore[import]
    except ImportError:
        logger.error("datasets package not installed.  Run: uv pip install datasets")
        sys.exit(1)

    kwargs: dict = {
        "path": spec["hf_name"],
        "split": spec["split"],
        "cache_dir": hf_home,
    }
    if "hf_config" in spec:
        kwargs["name"] = spec["hf_config"]

    try:
        ds = load_dataset(**kwargs)
        # Save to disk in the canonical path
        ds.save_to_disk(str(dest))
        logger.info("[%s] Saved to %s.", spec["name"], dest)
    except Exception as exc:
        logger.error("[%s] Download failed: %s", spec["name"], exc)
        # Don't crash — other datasets can still succeed


def main() -> None:
    settings = get_settings()
    data_dir = Path(settings.DATA_DIR)
    hf_home = settings.HF_HOME

    logger.info("DATA_DIR = %s", data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    for spec in DATASETS:
        download_dataset(spec, data_dir, hf_home)

    logger.info("Done.")


if __name__ == "__main__":
    main()
