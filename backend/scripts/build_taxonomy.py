"""
Build taxonomy: derive the LEDGAR ∪ CUAD label set.

Reads from:
  - ``DATA_DIR/ledgar/``  — LEDGAR JSON files (optional)
  - ``DATA_DIR/cuad/``    — CUAD annotation files (optional)

Writes to:
  - ``P1_TAXONOMY_PATH``  (default: ``./data/taxonomy/ledgar_cuad_labels.json``)

Idempotent: re-running merges new labels without duplicating existing ones.
Appends reserved ``UNCLASSIFIED`` sentinel at the end.

Usage:
    python scripts/build_taxonomy.py
    python scripts/build_taxonomy.py --data-dir /path/to/data --output /path/to/labels.json
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import List, Set

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# Built-in minimal CUAD label set (always included as a baseline)
_CUAD_BASELINE: List[str] = [
    "Indemnification",
    "Limitation of Liability",
    "Termination For Convenience",
    "Termination For Cause",
    "Governing Law",
    "Dispute Resolution",
    "Arbitration",
    "Confidentiality",
    "Non-Disclosure",
    "Intellectual Property",
    "IP Ownership Assignment",
    "License Grant",
    "Payment Terms",
    "Price Restrictions",
    "Warranties",
    "Force Majeure",
    "Non-Compete",
    "Non-Solicitation of Customers",
    "Non-Solicitation of Employees",
    "Assignment",
    "Change of Control",
    "Anti-Assignment",
    "Amendment",
    "Notices",
    "Entire Agreement",
    "Severability",
    "Waiver",
    "Insurance",
    "Audit Rights",
    "Most Favored Nation",
    "Liquidated Damages",
    "Exclusivity",
    "Renewal Terms",
    "Uncapped Liability",
    "Cap on Liability",
    "Minimum Commitment",
    "Volume Restriction",
    "Source Code Escrow",
    "Third Party Beneficiary",
    "No-Solicit of Customers",
    "Covenant Not To Sue",
    "ROFR/ROFO/ROFN",
    "Post-Agreement Obligations",
    "Revenue/Profit Sharing",
    "Penalties",
    "Delivery",
    "Acceptance",
    "Warranty Duration",
    "Scope of Engagement",
    "Statement of Work",
    "Service Level Agreement",
    "Data Privacy",
    "Data Security",
    "GDPR",
    "HIPAA",
    "Compliance",
    "Regulatory",
    "Export Control",
    "Anti-Corruption",
    "Audit",
    "Record Keeping",
    "Change Order",
    "Milestone",
    "Delay",
    "Liquidated Damages",
    "Indemnity Cap",
    "Mutual Indemnification",
    "Third-Party Claims",
    "Product Liability",
    "Environmental",
    "Employment",
    "Benefits",
    "Compensation",
    "Bonus",
    "Equity",
    "Non-Disparagement",
    "Press Release",
    "Publicity",
    "Subcontracting",
    "Supplier",
    "Vendor",
    "Contractor",
    "Staffing",
    "Background Check",
    "Security Clearance",
    "Benchmarking",
    "Transition",
    "Termination Assistance",
    "Step-In Rights",
    "Escrow",
    "Performance Bond",
    "Parent Guarantee",
    "Letter of Credit",
    "Set-Off",
    "Right of Offset",
]

UNCLASSIFIED_SENTINEL = "UNCLASSIFIED"


def _collect_ledgar_labels(data_dir: str) -> Set[str]:
    """Scan LEDGAR JSON files for unique category labels."""
    labels: Set[str] = set()
    ledgar_dir = os.path.join(data_dir, "ledgar")
    if not os.path.isdir(ledgar_dir):
        logger.info("No LEDGAR data at %s; skipping", ledgar_dir)
        return labels

    for fname in os.listdir(ledgar_dir):
        if not fname.endswith(".json"):
            continue
        fpath = os.path.join(ledgar_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        cat = item.get("category") or item.get("label") or item.get("provision_type")
                        if cat:
                            labels.add(str(cat).strip())
            elif isinstance(data, dict):
                cat = data.get("category") or data.get("label")
                if cat:
                    labels.add(str(cat).strip())
        except Exception as exc:
            logger.warning("Could not parse LEDGAR file %s: %s", fname, exc)

    logger.info("Collected %d LEDGAR labels", len(labels))
    return labels


def _collect_cuad_labels(data_dir: str) -> Set[str]:
    """Scan CUAD annotation files for question/category labels."""
    labels: Set[str] = set()
    cuad_dir = os.path.join(data_dir, "cuad")
    if not os.path.isdir(cuad_dir):
        logger.info("No CUAD data at %s; using baseline", cuad_dir)
        return labels

    for fname in os.listdir(cuad_dir):
        if not fname.endswith(".json"):
            continue
        fpath = os.path.join(cuad_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            # CUAD SQuAD-format: data[*].paragraphs[*].qas[*].question
            if isinstance(data, dict) and "data" in data:
                for article in data["data"]:
                    for para in article.get("paragraphs", []):
                        for qa in para.get("qas", []):
                            q = qa.get("question", "")
                            # Strip common suffixes to get the category name
                            for suffix in [
                                "Highlight the parts (if any) of this contract related to",
                                "that should be reviewed by a lawyer.",
                                "Is there ",
                                "Does the contract ",
                            ]:
                                q = q.replace(suffix, "").strip('". ')
                            if len(q) > 3:
                                labels.add(q)
        except Exception as exc:
            logger.warning("Could not parse CUAD file %s: %s", fname, exc)

    logger.info("Collected %d CUAD labels", len(labels))
    return labels


def build_taxonomy(data_dir: str, output_path: str) -> None:
    """Build and write the taxonomy label file."""
    # Start with baseline
    labels: Set[str] = set(_CUAD_BASELINE)

    # Add from local data if present
    labels |= _collect_ledgar_labels(data_dir)
    labels |= _collect_cuad_labels(data_dir)

    # Remove the sentinel if present (we append it last)
    labels.discard(UNCLASSIFIED_SENTINEL)

    # Sort for deterministic output
    sorted_labels = sorted(labels)
    sorted_labels.append(UNCLASSIFIED_SENTINEL)

    # Load existing file and merge (idempotent)
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as fh:
                existing = json.load(fh)
            if isinstance(existing, list):
                combined = set(sorted_labels) | set(existing)
                combined.discard(UNCLASSIFIED_SENTINEL)
                sorted_labels = sorted(combined)
                sorted_labels.append(UNCLASSIFIED_SENTINEL)
        except Exception as exc:
            logger.warning("Could not read existing taxonomy at %s: %s", output_path, exc)

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(sorted_labels, fh, indent=2)

    logger.info(
        "Taxonomy written to %s (%d labels, including UNCLASSIFIED sentinel)",
        output_path,
        len(sorted_labels),
    )


def main() -> None:
    # Add backend to path so app.config is importable
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

    parser = argparse.ArgumentParser(description="Build LEDGAR ∪ CUAD taxonomy label file")
    parser.add_argument("--data-dir", default=None, help="DATA_DIR path (overrides config)")
    parser.add_argument("--output", default=None, help="Output JSON path (overrides config)")
    args = parser.parse_args()

    from app.config import get_settings
    settings = get_settings()

    data_dir = args.data_dir or settings.DATA_DIR
    output_path = args.output or settings.P1_TAXONOMY_PATH

    build_taxonomy(data_dir, output_path)


if __name__ == "__main__":
    main()
