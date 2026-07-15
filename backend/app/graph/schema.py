"""
Canonical graph node-label registry and per-pipeline edge-type ownership map.

This module is the single source of truth for what the Neo4j graph looks like.
It also provides a conflict-detection helper used in tests to ensure no two
pipelines claim the same edge type.
"""
from __future__ import annotations

from enum import Enum
from typing import Dict, Set, Type

from app.constants import (
    NodeLabel,
    P1EdgeType,
    P2EdgeType,
    P3EdgeType,
    P4EdgeType,
    P5EdgeType,
    PIPELINE_EDGE_OWNERSHIP,
)

# ── Node label registry ───────────────────────────────────────────────────────

#: All valid Neo4j node labels in this schema.
NODE_LABELS: Set[str] = {label.value for label in NodeLabel}

# ── Per-pipeline edge-type ownership map ─────────────────────────────────────

#: Maps pipeline name → its EdgeType enum class.
EDGE_TYPE_OWNERSHIP: Dict[str, Type[Enum]] = PIPELINE_EDGE_OWNERSHIP

# ── Conflict detection ────────────────────────────────────────────────────────


def all_edge_types() -> Dict[str, str]:
    """
    Return a flat mapping of ``edge_type_value → owning_pipeline`` for all
    registered pipelines.

    Raises
    ------
    ValueError
        If the same edge type value is claimed by more than one pipeline.
    """
    seen: Dict[str, str] = {}
    conflicts: list[str] = []

    for pipeline, edge_enum in EDGE_TYPE_OWNERSHIP.items():
        for member in edge_enum:
            if member.value in seen:
                conflicts.append(
                    f"'{member.value}' is claimed by both "
                    f"'{seen[member.value]}' and '{pipeline}'"
                )
            else:
                seen[member.value] = pipeline

    if conflicts:
        raise ValueError(
            "Edge-type ownership conflicts detected:\n" + "\n".join(conflicts)
        )

    return seen


def validate_no_edge_conflicts() -> None:
    """
    Assert that no pipeline redefines another pipeline's edge type.

    Call this in tests and at app startup (optional).
    """
    all_edge_types()  # raises if there are conflicts


# Run a passive check at import time so schema misconfigurations surface early.
validate_no_edge_conflicts()
