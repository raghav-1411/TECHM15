"""
Dependency resolver for P2: Clause Dependency Detection.

``DependencyResolver.run(document_id, db, driver=None) -> DependencyResult``
    Orchestrates the five deterministic stages:
      1. Load:  clauses + sections from Clause Store.
      2. Explicit reference resolution (EXPLICITLY_REFERENCES edges, rule-based).
      3. Defined-term linking (DEFINES_TERM edges, rule-based).
      4. Implicit NLI inference (DEPENDS_ON + CONFLICTS_WITH, gated by flag).
      5. Cycle detection + DAG assembly (Tarjan SCC → CONFLICTS_WITH circular).

Only this component decides which edges are written to the stores.
All other modules are pure functions / pure data processors.

INVARIANT: This module never calls the LLM API directly.
           nli_score is NEVER blended into severity.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.constants import ConflictType, NLILabel, P2EdgeType, Resolution, TargetKind
from app.db.models import ClauseRecord, SectionRecord
from app.graph.cycle_detector import detect_cycles
from app.graph.defined_terms import DefinedTermLinker, DefinedTermIndex
from app.graph.edge_writer import (
    delete_document_edges,
    upsert_conflict_reports,
    upsert_defined_terms,
    upsert_edges,
)
from app.graph.nli_adapter import ClausePair, NLIAdapter
from app.graph.reference_parser import (
    AmbiguousRef,
    ResolvedRef,
    build_section_index,
    parse_references,
    resolve,
)

logger = logging.getLogger(__name__)


# ── Result type ───────────────────────────────────────────────────────────────

@dataclass
class DependencyResult:
    """Output of a single DependencyResolver.run() call."""
    document_id: str
    edge_ids: List[str] = field(default_factory=list)
    conflict_report_ids: List[str] = field(default_factory=list)
    defined_term_ids: List[str] = field(default_factory=list)
    is_dag: bool = True
    stage_counts: Dict[str, int] = field(default_factory=dict)


# ── Resolver ──────────────────────────────────────────────────────────────────

class DependencyResolver:
    """
    Orchestrates P2 dependency detection for a single document.

    Parameters
    ----------
    nli_backend_override:
        Per-run NLI backend override ("local" | "claude" | None).
        When None, the global NLI_BACKEND setting is used.
        This is applied only to this run — global Settings are never mutated.
    """

    def __init__(self, nli_backend_override: Optional[str] = None) -> None:
        self._nli_backend_override = nli_backend_override

    def run(
        self,
        document_id: str,
        db: Session,
        driver: Optional[Any] = None,
        force: bool = False,
    ) -> DependencyResult:
        """
        Execute all five P2 stages for the given document.

        Parameters
        ----------
        document_id:
            The document to analyze.
        db:
            Active SQLAlchemy session (caller manages commit/rollback).
        driver:
            Neo4j driver or None.
        force:
            When True, delete existing P2 edges before re-running.

        Returns
        -------
        DependencyResult
        """
        settings = get_settings()
        result = DependencyResult(document_id=document_id)

        # ── Pre-flight: clear previous run if forced ──────────────────────────
        if force:
            logger.info("Force=True: deleting prior P2 data for %s", document_id)
            delete_document_edges(document_id, db, driver)

        # ── Stage 1: Load ─────────────────────────────────────────────────────
        clauses = self._load_clauses(document_id, db)
        sections = self._load_sections(document_id, db)

        if not clauses:
            logger.warning("No clauses found for document %s — skipping P2", document_id)
            return result

        clause_map: Dict[str, dict] = {c["id"]: c for c in clauses}
        section_index = build_section_index(sections)

        result.stage_counts["clauses_loaded"] = len(clauses)
        result.stage_counts["sections_loaded"] = len(sections)

        # Edges, conflict reports, and defined terms accumulated across stages
        all_edges: List[dict] = []
        conflict_reports: List[dict] = []

        # ── Stage 2: Explicit reference resolution ────────────────────────────
        explicit_edges, unresolved_conflicts = self._stage_explicit_references(
            document_id, clauses, section_index
        )
        all_edges.extend(explicit_edges)
        conflict_reports.extend(unresolved_conflicts)
        result.stage_counts["explicit_edges"] = len(explicit_edges)
        result.stage_counts["unresolved_references"] = len(unresolved_conflicts)

        # ── Stage 3: Defined-term linking ─────────────────────────────────────
        term_edges, term_records, term_conflicts = self._stage_defined_terms(
            document_id, clauses
        )
        all_edges.extend(term_edges)
        conflict_reports.extend(term_conflicts)
        result.stage_counts["term_edges"] = len(term_edges)
        result.stage_counts["term_records"] = len(term_records)

        # ── Stage 4: Implicit NLI inference (gated) ───────────────────────────
        if settings.P2_ENABLE_IMPLICIT_NLI:
            nli_edges, nli_conflicts = self._stage_nli_inference(
                document_id, clauses, all_edges
            )
            all_edges.extend(nli_edges)
            conflict_reports.extend(nli_conflicts)
            result.stage_counts["nli_edges"] = len(nli_edges)
            result.stage_counts["nli_contradiction_conflicts"] = len(nli_conflicts)
        else:
            logger.info(
                "P2_ENABLE_IMPLICIT_NLI=false; skipping implicit NLI for %s",
                document_id,
            )
            result.stage_counts["nli_edges"] = 0

        # ── Stage 5: Cycle detection + DAG assembly ───────────────────────────
        section_to_clauses: Dict[str, List[str]] = {}
        for c in clauses:
            section_to_clauses.setdefault(c["section_id"], []).append(c["id"])

        cycle_edges, cycle_conflicts, is_dag = self._stage_cycle_detection(
            document_id, all_edges, section_to_clauses
        )
        # Replace dep edges that are in cycles with CONFLICTS_WITH variants
        _ids_to_remove = {e["edge_id"] for e in cycle_edges}
        all_edges = [e for e in all_edges if e.get("edge_id") not in _ids_to_remove]
        all_edges.extend(cycle_edges)
        conflict_reports.extend(cycle_conflicts)
        result.is_dag = is_dag
        result.stage_counts["circular_cycles"] = len(cycle_conflicts)

        # ── Persist: edges ────────────────────────────────────────────────────
        edge_ids = upsert_edges(all_edges, db, driver)
        result.edge_ids = edge_ids

        # ── Persist: defined terms ────────────────────────────────────────────
        upsert_defined_terms(term_records, document_id, db)
        result.defined_term_ids = [t["term_id"] for t in term_records]

        # ── Persist: conflict reports ─────────────────────────────────────────
        upsert_conflict_reports(conflict_reports, document_id, db)
        result.conflict_report_ids = [r["report_id"] for r in conflict_reports]

        logger.info(
            "P2 complete for %s: %d edges, %d conflicts, is_dag=%s",
            document_id,
            len(edge_ids),
            len(conflict_reports),
            is_dag,
        )
        return result

    # ── Private stage methods ──────────────────────────────────────────────────

    def _load_clauses(self, document_id: str, db: Session) -> List[dict]:
        rows = db.execute(
            select(ClauseRecord).where(ClauseRecord.document_id == document_id)
        ).scalars().all()
        return [
            {
                "id": r.id,
                "document_id": r.document_id,
                "section_id": r.section_id,
                "text": r.text,
                "page": r.page,
                "char_start": r.char_start,
                "char_end": r.char_end,
                "taxonomy_labels": r.taxonomy_labels or [],
                "embedding_id": r.embedding_id,
            }
            for r in rows
        ]

    def _load_sections(self, document_id: str, db: Session) -> List[dict]:
        rows = db.execute(
            select(SectionRecord).where(SectionRecord.document_id == document_id)
        ).scalars().all()
        return [
            {
                "id": r.id,
                "document_id": r.document_id,
                "heading": r.heading or "",
                "page": r.page,
                "char_start": r.char_start,
                "char_end": r.char_end,
            }
            for r in rows
        ]

    def _stage_explicit_references(
        self,
        document_id: str,
        clauses: List[dict],
        section_index: Dict[str, List[str]],
    ) -> Tuple[List[dict], List[dict]]:
        """Stage 2: parse explicit cross-references and emit EXPLICITLY_REFERENCES edges."""
        edges: List[dict] = []
        conflict_reports: List[dict] = []

        clause_ids_ordered = [c["id"] for c in clauses]

        for i, clause in enumerate(clauses):
            clause_id = clause["id"]
            text = clause["text"]
            preceding_section_id = (
                clauses[i - 1]["section_id"] if i > 0 else None
            )

            raw_refs = parse_references(text)
            for raw_ref in raw_refs:
                resolution_result = resolve(
                    raw_ref=raw_ref,
                    section_index=section_index,
                    scope_document_id=document_id,
                    preceding_clause_section_id=preceding_section_id,
                )

                if isinstance(resolution_result, ResolvedRef):
                    edges.append(
                        _make_edge(
                            edge_id=str(uuid.uuid4()),
                            document_id=document_id,
                            edge_type=P2EdgeType.EXPLICITLY_REFERENCES.value,
                            source_clause_id=clause_id,
                            target_id=resolution_result.section_id,
                            target_kind=TargetKind.SECTION.value,
                            resolution=Resolution.RULE.value,
                        )
                    )
                elif isinstance(resolution_result, AmbiguousRef):
                    conflict_reports.append(
                        _make_conflict_report(
                            document_id=document_id,
                            conflict_type=ConflictType.UNRESOLVED_REFERENCE.value,
                            clause_ids=[clause_id],
                            edge_ids=[],
                            detail={
                                "matched_text": raw_ref.matched_text,
                                "reason": resolution_result.reason,
                                "candidates": resolution_result.candidates,
                            },
                        )
                    )

        return edges, conflict_reports

    def _stage_defined_terms(
        self,
        document_id: str,
        clauses: List[dict],
    ) -> Tuple[List[dict], List[dict], List[dict]]:
        """Stage 3: link term usages to definitions, emit DEFINES_TERM edges."""
        linker = DefinedTermLinker()
        term_index = linker.build_index(clauses)

        edges: List[dict] = []
        conflict_reports: List[dict] = []
        term_records: List[dict] = []

        for entry in term_index.all_terms():
            term_id = str(uuid.uuid4())
            defining_clause_id = (
                entry.defining_clause_ids[0] if entry.defining_clause_ids else None
            )
            term_records.append(
                {
                    "term_id": term_id,
                    "document_id": document_id,
                    "term": entry.display,
                    "aliases": entry.aliases,
                    "defining_clause_id": defining_clause_id,
                    "defined": entry.defined,
                    "duplicate": entry.duplicate,
                    "usage_clause_ids": entry.usage_clause_ids,
                }
            )

            if not entry.defined:
                conflict_reports.append(
                    _make_conflict_report(
                        document_id=document_id,
                        conflict_type=ConflictType.UNDEFINED_TERM.value,
                        clause_ids=entry.usage_clause_ids,
                        edge_ids=[],
                        detail={
                            "term": entry.display,
                            "usage_count": len(entry.usage_clause_ids),
                        },
                    )
                )
            elif entry.duplicate:
                conflict_reports.append(
                    _make_conflict_report(
                        document_id=document_id,
                        conflict_type=ConflictType.DUPLICATE_DEFINITION.value,
                        clause_ids=entry.defining_clause_ids,
                        edge_ids=[],
                        detail={
                            "term": entry.display,
                            "defining_clause_ids": entry.defining_clause_ids,
                        },
                    )
                )

        # Emit DEFINES_TERM edges (use→definition)
        for clause in clauses:
            links = term_index.link_clause(clause["id"], clause["text"])
            for link in links:
                if link.defining_clause_id is None:
                    continue  # undefined term — no edge emitted
                edges.append(
                    _make_edge(
                        edge_id=str(uuid.uuid4()),
                        document_id=document_id,
                        edge_type=P2EdgeType.DEFINES_TERM.value,
                        source_clause_id=clause["id"],
                        target_id=link.defining_clause_id,
                        target_kind=TargetKind.CLAUSE.value,
                        resolution=Resolution.RULE.value,
                    )
                )

        return edges, term_records, conflict_reports

    def _stage_nli_inference(
        self,
        document_id: str,
        clauses: List[dict],
        existing_edges: List[dict],
    ) -> Tuple[List[dict], List[dict]]:
        """Stage 4: NLI-based implicit dependency inference."""
        # Build set of already-connected pairs to use as graph neighborhood hint
        connected_pairs: set[Tuple[str, str]] = set()
        for e in existing_edges:
            connected_pairs.add((e["source_clause_id"], e["target_id"]))

        # Build all clause pairs (O(n²) before pre-filter)
        pairs: List[ClausePair] = []
        for i, src in enumerate(clauses):
            for j, tgt in enumerate(clauses):
                if i >= j:
                    continue  # avoid duplicates and self-pairs
                pairs.append(
                    ClausePair(
                        source_clause_id=src["id"],
                        target_clause_id=tgt["id"],
                        source_text=src["text"],
                        target_text=tgt["text"],
                        in_graph_neighborhood=(
                            (src["id"], tgt["id"]) in connected_pairs
                            or (tgt["id"], src["id"]) in connected_pairs
                        ),
                    )
                )

        adapter = NLIAdapter(nli_backend_override=self._nli_backend_override)
        candidates = adapter.infer(pairs)

        edges: List[dict] = []
        conflict_reports: List[dict] = []

        for candidate in candidates:
            edge_id = str(uuid.uuid4())
            edge_dict = _make_edge(
                edge_id=edge_id,
                document_id=document_id,
                edge_type=candidate.edge_type.value,
                source_clause_id=candidate.source_clause_id,
                target_id=candidate.target_clause_id,
                target_kind=TargetKind.CLAUSE.value,
                resolution=Resolution.NLI.value,
                nli_label=candidate.nli_label.value,
                nli_score=candidate.nli_score,
                circular_ref=candidate.circular_ref,
            )
            edges.append(edge_dict)

            if candidate.edge_type == P2EdgeType.CONFLICTS_WITH:
                conflict_reports.append(
                    _make_conflict_report(
                        document_id=document_id,
                        conflict_type=ConflictType.DIRECT_CONTRADICTION.value,
                        clause_ids=[
                            candidate.source_clause_id,
                            candidate.target_clause_id,
                        ],
                        edge_ids=[edge_id],
                        nli_label=candidate.nli_label.value,
                        nli_score=candidate.nli_score,
                        detail={
                            "nli_label": candidate.nli_label.value,
                            # Note: nli_score is evidence only — not a severity proxy
                        },
                    )
                )

        return edges, conflict_reports

    def _stage_cycle_detection(
        self,
        document_id: str,
        all_edges: List[dict],
        section_to_clauses: Dict[str, List[str]],
    ) -> Tuple[List[dict], List[dict], bool]:
        """Stage 5: Tarjan SCC → flag circular edges as CONFLICTS_WITH.

        EXPLICITLY_REFERENCES edges point at a *section* id (the reference
        resolver only ever resolves to sections), but a cycle is a clause-level
        obligation loop. Expand each section target to the clause(s) it
        contains before building the cycle graph, so a chain like
        c4 -> s9 -> c9 -> s12 -> c12 -> s4 -> c4 is actually walkable. The
        edge_id is preserved on each expanded copy so the SCC's edge_ids still
        map back to the real, stored edges.
        """
        cycle_graph_edges: List[dict] = []
        for e in all_edges:
            if e.get("target_kind") == TargetKind.SECTION.value:
                for clause_id in section_to_clauses.get(e["target_id"], []):
                    cycle_graph_edges.append({**e, "target_id": clause_id})
            else:
                cycle_graph_edges.append(e)

        try:
            sccs = detect_cycles(cycle_graph_edges)
        except ImportError as exc:
            logger.error("networkx not available for cycle detection: %s", exc)
            return [], [], True  # assume DAG if we can't check

        if not sccs:
            return [], [], True  # graph is a DAG

        # For each SCC, re-emit participating edges as CONFLICTS_WITH circular_ref=True
        conflict_edges: List[dict] = []
        conflict_reports: List[dict] = []

        for scc in sccs:
            scc_edge_ids: set[str] = set(scc.edge_ids)
            scc_clause_ids: List[str] = list(scc.node_ids)

            # Build CONFLICTS_WITH edges replacing participating dep edges
            for orig_edge in all_edges:
                if orig_edge.get("edge_id") not in scc_edge_ids:
                    continue
                edge_id = str(uuid.uuid4())
                conflict_edges.append(
                    _make_edge(
                        edge_id=edge_id,
                        document_id=document_id,
                        edge_type=P2EdgeType.CONFLICTS_WITH.value,
                        source_clause_id=orig_edge["source_clause_id"],
                        target_id=orig_edge["target_id"],
                        target_kind=orig_edge["target_kind"],
                        resolution=Resolution.RULE.value,
                        circular_ref=True,
                    )
                )

            conflict_reports.append(
                _make_conflict_report(
                    document_id=document_id,
                    conflict_type=ConflictType.CIRCULAR_REFERENCE.value,
                    clause_ids=scc_clause_ids,
                    edge_ids=[e["edge_id"] for e in conflict_edges],
                    detail={
                        "cycle_nodes": scc_clause_ids,
                        "cycle_size": len(scc_clause_ids),
                    },
                )
            )

        return conflict_edges, conflict_reports, False  # not a DAG


# ── Helpers ────────────────────────────────────────────────────────────────────

def _make_edge(
    *,
    edge_id: str,
    document_id: str,
    edge_type: str,
    source_clause_id: str,
    target_id: str,
    target_kind: str,
    resolution: str,
    nli_label: Optional[str] = None,
    nli_score: Optional[float] = None,
    circular_ref: Optional[bool] = None,
) -> dict:
    return {
        "edge_id": edge_id,
        "document_id": document_id,
        "edge_type": edge_type,
        "source_clause_id": source_clause_id,
        "target_id": target_id,
        "target_kind": target_kind,
        "resolution": resolution,
        "nli_label": nli_label,
        "nli_score": nli_score,
        "circular_ref": circular_ref,
    }


def _make_conflict_report(
    *,
    document_id: str,
    conflict_type: str,
    clause_ids: List[str],
    edge_ids: List[str],
    nli_label: Optional[str] = None,
    nli_score: Optional[float] = None,
    detail: Optional[dict] = None,
) -> dict:
    return {
        "report_id": str(uuid.uuid4()),
        "document_id": document_id,
        "conflict_type": conflict_type,
        "clause_ids": clause_ids,
        "edge_ids": edge_ids,
        "nli_label": nli_label,
        "nli_score": nli_score,
        "detail": detail or {},
    }
