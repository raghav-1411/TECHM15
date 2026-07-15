"""
Unit tests for P2: app/graph/cycle_detector.py

Coverage:
  - {§4→§9→§12→§4} yields SCC {§4, §9, §12}, all edges flagged
  - Acyclic input yields no SCCs
  - Linear chain (not circular) → is_dag True
  - is_dag() convenience function
"""
from __future__ import annotations

import pytest

from app.graph.cycle_detector import SCC, detect_cycles, is_dag


# ── Helpers ───────────────────────────────────────────────────────────────────

def _edge(edge_id: str, src: str, tgt: str, edge_type: str = "DEPENDS_ON") -> dict:
    return {
        "edge_id": edge_id,
        "edge_type": edge_type,
        "source_clause_id": src,
        "target_id": tgt,
    }


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestDetectCycles:
    def test_circular_ring(self):
        """§4 → §9 → §12 → §4 yields one SCC with all three nodes."""
        edges = [
            _edge("e1", "c4",  "c9"),
            _edge("e2", "c9",  "c12"),
            _edge("e3", "c12", "c4"),
        ]
        sccs = detect_cycles(edges)
        assert len(sccs) == 1
        scc = sccs[0]
        assert {"c4", "c9", "c12"} == scc.node_ids
        # All three participating edges should be in the SCC
        assert set(scc.edge_ids) == {"e1", "e2", "e3"}

    def test_circular_all_edges_flagged(self):
        """Every edge participating in the cycle is returned in the SCC."""
        edges = [
            _edge("e1", "c4",  "c9"),
            _edge("e2", "c9",  "c12"),
            _edge("e3", "c12", "c4"),
        ]
        sccs = detect_cycles(edges)
        all_cycle_edge_ids = {eid for scc in sccs for eid in scc.edge_ids}
        assert "e1" in all_cycle_edge_ids
        assert "e2" in all_cycle_edge_ids
        assert "e3" in all_cycle_edge_ids

    def test_acyclic_input_no_sccs(self):
        """A simple chain a → b → c is acyclic."""
        edges = [
            _edge("e1", "ca", "cb"),
            _edge("e2", "cb", "cc"),
        ]
        sccs = detect_cycles(edges)
        assert sccs == []

    def test_is_dag_acyclic(self):
        edges = [
            _edge("e1", "ca", "cb"),
            _edge("e2", "cb", "cc"),
        ]
        assert is_dag(edges) is True

    def test_is_dag_cyclic(self):
        edges = [
            _edge("e1", "c4",  "c9"),
            _edge("e2", "c9",  "c12"),
            _edge("e3", "c12", "c4"),
        ]
        assert is_dag(edges) is False

    def test_acyclic_remainder_after_scc(self):
        """Edges outside the SCC form a valid DAG."""
        edges = [
            # Cycle
            _edge("e1", "c4",  "c9"),
            _edge("e2", "c9",  "c12"),
            _edge("e3", "c12", "c4"),
            # Acyclic tail
            _edge("e4", "c1",  "c4"),  # c1 → c4 (into the cycle, but c1 itself is not in SCC)
            _edge("e5", "c12", "c20"), # c12 → c20 (c20 is downstream, not in cycle)
        ]
        sccs = detect_cycles(edges)
        cycle_nodes = {n for scc in sccs for n in scc.node_ids}
        assert "c1" not in cycle_nodes
        assert "c20" not in cycle_nodes
        assert {"c4", "c9", "c12"} == cycle_nodes

    def test_empty_edges_no_cycles(self):
        sccs = detect_cycles([])
        assert sccs == []

    def test_explicitly_references_edge_type_included(self):
        """EXPLICITLY_REFERENCES edges are included in cycle detection."""
        edges = [
            _edge("e1", "ca", "cb", edge_type="EXPLICITLY_REFERENCES"),
            _edge("e2", "cb", "ca", edge_type="EXPLICITLY_REFERENCES"),
        ]
        sccs = detect_cycles(edges)
        assert len(sccs) == 1
        assert {"ca", "cb"} == sccs[0].node_ids

    def test_defines_term_edge_excluded_from_cycle_detection(self):
        """DEFINES_TERM edges should NOT be included in cycle detection."""
        edges = [
            _edge("e1", "ca", "cb", edge_type="DEFINES_TERM"),
            _edge("e2", "cb", "ca", edge_type="DEFINES_TERM"),
        ]
        # DEFINES_TERM is excluded from the dependency subgraph
        sccs = detect_cycles(edges)
        assert sccs == []  # filtered out

    def test_conflicts_with_excluded_from_cycle_detection(self):
        """CONFLICTS_WITH edges are not included in cycle detection subgraph."""
        edges = [
            _edge("e1", "ca", "cb", edge_type="CONFLICTS_WITH"),
            _edge("e2", "cb", "ca", edge_type="CONFLICTS_WITH"),
        ]
        sccs = detect_cycles(edges)
        assert sccs == []  # filtered out
