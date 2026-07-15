"""
Unit tests for app.graph.schema and app.constants.

Verifies:
  - Node labels match constants.NodeLabel.
  - P1 edge types match constants.P1EdgeType.
  - No pipeline redefines another pipeline's edge type.
"""
from __future__ import annotations

import pytest

from app.constants import (
    NodeLabel,
    P1EdgeType,
    P2EdgeType,
    P3EdgeType,
    P4EdgeType,
    P5EdgeType,
    PIPELINE_EDGE_OWNERSHIP,
)
from app.graph.schema import NODE_LABELS, EDGE_TYPE_OWNERSHIP, all_edge_types


class TestNodeLabels:
    def test_node_labels_contain_all_constants(self):
        for label in NodeLabel:
            assert label.value in NODE_LABELS, f"{label.value} missing from NODE_LABELS"

    def test_node_labels_no_extras(self):
        constant_values = {l.value for l in NodeLabel}
        assert NODE_LABELS == constant_values


class TestEdgeTypeOwnership:
    def test_p1_edges_registered(self):
        assert "P1" in EDGE_TYPE_OWNERSHIP
        for edge in P1EdgeType:
            assert edge.value in {e.value for e in EDGE_TYPE_OWNERSHIP["P1"]}

    def test_all_pipelines_registered(self):
        for pipeline in ["P1", "P2", "P3", "P4", "P5"]:
            assert pipeline in EDGE_TYPE_OWNERSHIP

    def test_no_edge_type_conflicts(self):
        """No pipeline may redefine another pipeline's edge type."""
        ownership = all_edge_types()
        # All values must be unique (all_edge_types raises on conflict)
        values = list(ownership.keys())
        assert len(values) == len(set(values))

    def test_p1_owns_has_section(self):
        ownership = all_edge_types()
        assert ownership.get("HAS_SECTION") == "P1"

    def test_p1_owns_contains_clause(self):
        ownership = all_edge_types()
        assert ownership.get("CONTAINS_CLAUSE") == "P1"

    def test_p1_owns_classified_as(self):
        ownership = all_edge_types()
        assert ownership.get("CLASSIFIED_AS") == "P1"

    def test_p2_owns_references(self):
        ownership = all_edge_types()
        assert ownership.get("EXPLICITLY_REFERENCES") == "P2"

    def test_p3_owns_contradicts(self):
        ownership = all_edge_types()
        assert ownership.get("CONTRADICTS") == "P3"

    def test_p4_owns_violates(self):
        ownership = all_edge_types()
        assert ownership.get("VIOLATES") == "P4"

    def test_p5_owns_modifies(self):
        ownership = all_edge_types()
        assert ownership.get("MODIFIES") == "P5"
