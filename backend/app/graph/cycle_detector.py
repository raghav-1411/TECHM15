"""
Cycle detector for P2: Clause Dependency Detection.

``detect_cycles(edges) -> list[SCC]``
    Find all strongly-connected components (SCCs) of size >= 2 in the
    DEPENDS_ON + EXPLICITLY_REFERENCES subgraph using networkx Tarjan's SCC.

``SCC`` — a set of node IDs that form a cycle.

An SCC of size 1 is acyclic (no self-loop).
An SCC of size >= 2 indicates a circular reference.

The caller (DependencyResolver) marks all edges whose source_clause_id or
target_id appears in a non-trivial SCC as CONFLICTS_WITH {circular_ref: True}.

INVARIANT: This module never calls the LLM API.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Set

try:
    import networkx as nx  # type: ignore[import]
    _NX_AVAILABLE = True
except ImportError:
    _NX_AVAILABLE = False


@dataclass
class SCC:
    """A strongly-connected component (cycle) in the dependency graph."""
    node_ids: Set[str]      # set of clause/section IDs in the cycle
    edge_ids: List[str]     # edge_ids that participate in the cycle


def detect_cycles(edges: List[dict]) -> List[SCC]:
    """
    Detect circular dependencies using Tarjan's SCC algorithm.

    Parameters
    ----------
    edges:
        List of edge dicts with at minimum:
          - ``edge_id``         : str
          - ``edge_type``       : str  (filter: DEPENDS_ON | EXPLICITLY_REFERENCES)
          - ``source_clause_id``: str
          - ``target_id``       : str

    Returns
    -------
    list[SCC]
        One SCC per detected cycle.  Each SCC contains the node IDs and the
        edge IDs that participate in the cycle.
        Returns an empty list when the graph is acyclic.

    Raises
    ------
    ImportError
        If networkx is not installed.
    """
    if not _NX_AVAILABLE:
        raise ImportError(
            "networkx is required for cycle detection. "
            "Run: uv pip install networkx==3.4.2"
        )

    # Filter to dependency-subgraph edges only
    CYCLIC_EDGE_TYPES = {"DEPENDS_ON", "EXPLICITLY_REFERENCES"}
    dep_edges = [
        e for e in edges
        if e.get("edge_type") in CYCLIC_EDGE_TYPES
    ]

    if not dep_edges:
        return []

    # Build directed graph
    G = nx.DiGraph()
    for e in dep_edges:
        src = e["source_clause_id"]
        tgt = e["target_id"]
        G.add_edge(src, tgt, edge_id=e["edge_id"], edge_type=e["edge_type"])

    # Tarjan SCC
    sccs: List[SCC] = []
    for component in nx.strongly_connected_components(G):
        if len(component) < 2:
            # Trivial SCC — acyclic node
            continue

        # Collect all edges whose both endpoints are in this SCC
        participating_edge_ids: List[str] = []
        for e in dep_edges:
            src = e["source_clause_id"]
            tgt = e["target_id"]
            if src in component and tgt in component:
                participating_edge_ids.append(e["edge_id"])

        sccs.append(SCC(node_ids=set(component), edge_ids=participating_edge_ids))

    return sccs


def is_dag(edges: List[dict]) -> bool:
    """
    Return True if the DEPENDS_ON + EXPLICITLY_REFERENCES subgraph is a DAG.

    Parameters
    ----------
    edges:
        Same format as ``detect_cycles``.

    Returns
    -------
    bool
        True when no cycles are detected.
    """
    return len(detect_cycles(edges)) == 0
