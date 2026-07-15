"""
Cross-document aligner for P3: Cross-Document Alignment.

``CrossDocAligner.run(family_id, db, driver, qdrant_client) -> AlignmentResult``

5-stage orchestrator. This is the ONLY component that decides which
alignment edges are written to the stores.

Stage 1 — Role classification
Stage 2 — Candidate pairing (Qdrant top-k over P1 vectors)
[Completeness gate — fail-closed, between Stage 2 and Stage 3]
Stage 3 — Relationship classification (NLI + lexical triggers)
Stage 4 — Priority resolution (deterministic rules)
Stage 5 — Graph assembly (idempotent edge upsert)

INVARIANT: This module NEVER calls the LLM API.
           All NLI routes through app.services.nli.
           nli_score is NEVER used to determine priority.
           Unimplemented = NotImplementedError, never fake data.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.constants import DocumentRole, GapStatus
from app.db.models import (
    AlignmentEdge,
    ClauseRecord,
    Document,
    DocumentFamily,
    DocumentRoleLabel,
    EvidenceGap,
    FamilyMember,
    PriorityResolution,
)
from app.schemas.family import (
    AlignmentEdgeSchema,
    AlignmentResult,
    CandidatePair,
    EvidenceGapSchema,
    GateResult,
    PriorityResolutionSchema,
    RoleLabel,
)

logger = logging.getLogger(__name__)


class CrossDocAligner:
    """
    Orchestrates P3 cross-document alignment for a document family.

    Parameters
    ----------
    nli_backend_override:
        Per-run NLI backend override ("local" | "claude" | None).
        When None, the global NLI_BACKEND setting is used.
    """

    def __init__(self, nli_backend_override: Optional[str] = None) -> None:
        self._nli_backend_override = nli_backend_override

    def run(
        self,
        family_id: str,
        db: Session,
        driver: Optional[Any] = None,
        qdrant_client: Optional[Any] = None,
        force: bool = False,
    ) -> AlignmentResult:
        """
        Execute all 5 P3 stages for the given document family.

        Parameters
        ----------
        family_id:
            The family to align.
        db:
            Active SQLAlchemy session (caller manages commit/rollback).
        driver:
            Neo4j driver or None.
        qdrant_client:
            Qdrant client or None.
        force:
            When True, delete existing P3 alignment data before re-running.

        Returns
        -------
        AlignmentResult
        """
        settings = get_settings()
        run_id = str(uuid.uuid4())
        warnings: List[str] = []

        logger.info("P3 CrossDocAligner.run: family_id=%s run_id=%s", family_id, run_id)

        # ── Load family ───────────────────────────────────────────────────────
        family = db.get(DocumentFamily, family_id)
        if family is None:
            raise ValueError(f"Family not found: {family_id}")

        member_rows = (
            db.execute(
                select(FamilyMember).where(FamilyMember.family_id == family_id)
            )
            .scalars()
            .all()
        )
        member_doc_ids = [m.document_id for m in member_rows]

        if not member_doc_ids:
            logger.warning("Family %s has no members; alignment skipped", family_id)
            return AlignmentResult(family_id=family_id, run_id=run_id, warnings=["Family has no members"])

        # Load documents
        docs = (
            db.execute(
                select(Document).where(Document.id.in_(member_doc_ids))
            )
            .scalars()
            .all()
        )
        doc_map: Dict[str, Document] = {d.id: d for d in docs}

        # Load all clauses for the family
        all_clauses_rows = (
            db.execute(
                select(ClauseRecord).where(ClauseRecord.document_id.in_(member_doc_ids))
            )
            .scalars()
            .all()
        )
        all_clauses = [
            {
                "id": c.id,
                "document_id": c.document_id,
                "text": c.text,
                "page": c.page,
                "char_start": c.char_start,
                "char_end": c.char_end,
                "embedding_id": c.embedding_id,
                "section_id": c.section_id,
            }
            for c in all_clauses_rows
        ]

        if force:
            logger.info("force=True: clearing existing P3 data for family %s", family_id)
            self._clear_alignment_data(family_id, db)

        # ── Stage 1: Role classification ──────────────────────────────────────
        role_labels = self._stage_role_classification(
            family_id=family_id,
            docs=doc_map,
            all_clauses=all_clauses,
        )
        warnings.extend(self._check_for_orphan_sow(role_labels))

        # ── Stage 2: Candidate pairing ────────────────────────────────────────
        candidate_pairs = self._stage_candidate_pairing(
            family_id=family_id,
            role_labels=role_labels,
            all_clauses=all_clauses,
            qdrant_client=qdrant_client,
        )

        # ── Completeness gate ─────────────────────────────────────────────────
        family_members_list = [
            {"document_id": doc_id, "filename": doc_map.get(doc_id, Document()).filename or ""}
            for doc_id in member_doc_ids
        ]
        gate_result = self._completeness_gate(
            family_id=family_id,
            run_id=run_id,
            all_clauses=all_clauses,
            family_members=family_members_list,
        )

        # Remove unevaluable clauses from candidate pairs
        unevaluable_set: Set[str] = set(gate_result.unevaluable_clause_ids)
        surviving_pairs = [
            p for p in candidate_pairs
            if p.source_clause_id not in unevaluable_set
            and p.target_clause_id not in unevaluable_set
        ]

        is_partial = not gate_result.passed and len(surviving_pairs) > 0

        # ── Stage 3: Relationship classification ──────────────────────────────
        alignment_edges = self._stage_relationship_classification(
            run_id=run_id,
            pairs=surviving_pairs,
            role_labels=role_labels,
        )

        # ── Stage 4: Priority resolution ──────────────────────────────────────
        priority_resolutions = self._stage_priority_resolution(
            edges=alignment_edges,
            role_labels=role_labels,
        )

        # ── Stage 5: Graph assembly + persist ─────────────────────────────────
        self._persist(
            family_id=family_id,
            run_id=run_id,
            role_labels=role_labels,
            edges=alignment_edges,
            gaps=gate_result.gaps,
            resolutions=priority_resolutions,
            db=db,
            driver=driver,
        )

        # Update family run_id
        family.run_id = run_id
        db.flush()

        logger.info(
            "P3 alignment complete: family=%s run=%s edges=%d gaps=%d priorities=%d partial=%s",
            family_id,
            run_id,
            len(alignment_edges),
            len(gate_result.gaps),
            len(priority_resolutions),
            is_partial,
        )

        return AlignmentResult(
            family_id=family_id,
            run_id=run_id,
            roles=role_labels,
            edges=alignment_edges,
            priorities=priority_resolutions,
            gaps=gate_result.gaps,
            warnings=warnings,
            partial=is_partial,
        )

    # ── Stage methods ──────────────────────────────────────────────────────────

    def _stage_role_classification(
        self,
        family_id: str,
        docs: Dict[str, Document],
        all_clauses: List[dict],
    ) -> List[RoleLabel]:
        """Stage 1: Classify the role of each family member."""
        from app.compare.role_classifier import classify_role

        labels: List[RoleLabel] = []
        for doc_id, doc in docs.items():
            # Get first-page text from the first clauses of this document
            doc_clauses = [c for c in all_clauses if c["document_id"] == doc_id]
            # Sort by page/char_start to get the first-page content
            doc_clauses.sort(key=lambda c: (c["page"], c["char_start"]))
            first_page_clauses = [c for c in doc_clauses if c["page"] == 1][:5]
            first_page_text = " ".join(c["text"] for c in first_page_clauses)

            label = classify_role(
                document_id=doc_id,
                filename=doc.filename or "",
                first_page_text=first_page_text,
                family_id=family_id,
            )
            labels.append(label)
            logger.debug("Role classification: doc=%s role=%s conf=%.2f", doc_id, label.role, label.confidence)

        return labels

    def _stage_candidate_pairing(
        self,
        family_id: str,
        role_labels: List[RoleLabel],
        all_clauses: List[dict],
        qdrant_client: Optional[Any],
    ) -> List[CandidatePair]:
        """Stage 2: Build cross-document candidate pairs."""
        from app.compare.candidate_pairer import pair

        role_map = {rl.document_id: rl.role for rl in role_labels}
        msa_doc_ids = {
            doc_id for doc_id, role in role_map.items()
            if role == DocumentRole.MSA.value
        }
        non_msa_doc_ids = {
            doc_id for doc_id, role in role_map.items()
            if role != DocumentRole.MSA.value
        }

        msa_clauses = [c for c in all_clauses if c["document_id"] in msa_doc_ids]
        source_clauses = [c for c in all_clauses if c["document_id"] in non_msa_doc_ids]

        if not msa_clauses:
            logger.warning("No MSA clauses found in family %s; skipping candidate pairing", family_id)
            return []

        return pair(
            source_clauses=source_clauses,
            msa_clauses=msa_clauses,
            family_id=family_id,
            qdrant_client=qdrant_client,
        )

    def _completeness_gate(
        self,
        family_id: str,
        run_id: str,
        all_clauses: List[dict],
        family_members: List[dict],
    ) -> GateResult:
        """Completeness gate: ensure all referenced exhibits are present."""
        from app.compare.completeness_gate import check

        return check(
            family_clauses=all_clauses,
            family_members=family_members,
            family_id=family_id,
            run_id=run_id,
        )

    def _stage_relationship_classification(
        self,
        run_id: str,
        pairs: List[CandidatePair],
        role_labels: List[RoleLabel],
    ) -> List[AlignmentEdgeSchema]:
        """Stage 3: Classify relationships for surviving pairs."""
        from app.compare.relationship_classifier import classify_batch

        source_role_map = {rl.document_id: rl.role for rl in role_labels}
        target_role_map = source_role_map  # same family

        relation_labels = classify_batch(
            pairs=pairs,
            source_role_map=source_role_map,
            target_role_map=target_role_map,
        )

        edges: List[AlignmentEdgeSchema] = []
        for pair, rel in zip(pairs, relation_labels):
            if rel.edge_type is None:
                continue  # neutral — no edge

            edges.append(
                AlignmentEdgeSchema(
                    edge_id=str(uuid.uuid4()),
                    run_id=run_id,
                    edge_type=rel.edge_type,
                    source_clause_id=pair.source_clause_id,
                    target_clause_id=pair.target_clause_id,
                    source_document_id=pair.source_document_id,
                    target_document_id=pair.target_document_id,
                    priority=None,  # set by priority resolver
                    nli_label=rel.nli_label,  # provenance only
                    nli_score=rel.nli_score,  # provenance only — NEVER used for priority
                    lexical_trigger=rel.lexical_trigger,
                )
            )

        logger.info(
            "Stage 3 relationship classification: %d pairs → %d edges",
            len(pairs),
            len(edges),
        )
        return edges

    def _stage_priority_resolution(
        self,
        edges: List[AlignmentEdgeSchema],
        role_labels: List[RoleLabel],
    ) -> List[PriorityResolutionSchema]:
        """Stage 4: Deterministic priority resolution."""
        from app.compare.priority_resolver import resolve

        return resolve(edges=edges, role_labels=role_labels)

    def _check_for_orphan_sow(self, role_labels: List[RoleLabel]) -> List[str]:
        """Check for SOW documents without a governing MSA in the family."""
        warnings: List[str] = []
        roles = {rl.role for rl in role_labels}
        if DocumentRole.SOW.value in roles and DocumentRole.MSA.value not in roles:
            warnings.append(
                "orphan SOW: no governing MSA in family. "
                "GOVERNED_BY edges cannot be established. "
                "Inherited obligations are reported unresolved, not fabricated."
            )
            logger.warning("Orphan SOW detected: no MSA present in family")
        return warnings

    # ── Persistence ───────────────────────────────────────────────────────────

    def _persist(
        self,
        family_id: str,
        run_id: str,
        role_labels: List[RoleLabel],
        edges: List[AlignmentEdgeSchema],
        gaps: List[EvidenceGapSchema],
        resolutions: List[PriorityResolutionSchema],
        db: Session,
        driver: Optional[Any],
    ) -> None:
        """Persist all P3 alignment data (idempotent upsert by natural key)."""
        # Role labels — upsert by document_id (PK)
        for rl in role_labels:
            existing = db.get(DocumentRoleLabel, rl.document_id)
            if existing is not None:
                existing.role = rl.role
                existing.confidence = rl.confidence
                existing.signals = rl.signals
                existing.needs_human_confirmation = rl.needs_human_confirmation
                existing.amendment_effective_date = rl.amendment_effective_date
            else:
                db.add(
                    DocumentRoleLabel(
                        document_id=rl.document_id,
                        family_id=rl.family_id,
                        role=rl.role,
                        confidence=rl.confidence,
                        signals=rl.signals,
                        needs_human_confirmation=rl.needs_human_confirmation,
                        amendment_effective_date=rl.amendment_effective_date,
                    )
                )

        # Alignment edges — idempotent upsert by (type, source_clause_id, target_clause_id)
        for edge in edges:
            existing = db.execute(
                select(AlignmentEdge).where(
                    AlignmentEdge.edge_type == edge.edge_type,
                    AlignmentEdge.source_clause_id == edge.source_clause_id,
                    AlignmentEdge.target_clause_id == edge.target_clause_id,
                )
            ).scalar_one_or_none()

            if existing is not None:
                # Update mutable fields
                existing.run_id = edge.run_id
                existing.priority = edge.priority
                existing.nli_label = edge.nli_label
                existing.nli_score = edge.nli_score
                existing.lexical_trigger = edge.lexical_trigger
            else:
                db.add(
                    AlignmentEdge(
                        edge_id=edge.edge_id,
                        run_id=edge.run_id,
                        edge_type=edge.edge_type,
                        source_clause_id=edge.source_clause_id,
                        target_clause_id=edge.target_clause_id,
                        source_document_id=edge.source_document_id,
                        target_document_id=edge.target_document_id,
                        priority=edge.priority,
                        nli_label=edge.nli_label,
                        nli_score=edge.nli_score,
                        lexical_trigger=edge.lexical_trigger,
                    )
                )

        # Update edge priorities from resolution records
        for res in resolutions:
            winning_edge = db.execute(
                select(AlignmentEdge).where(
                    AlignmentEdge.source_clause_id == res.winning_clause_id,
                    AlignmentEdge.run_id == res.run_id,
                )
            ).scalar_one_or_none()
            if winning_edge is not None:
                winning_edge.priority = res.priority

        # Evidence gaps
        for gap in gaps:
            existing_gap = db.get(EvidenceGap, gap.gap_id)
            if existing_gap is None:
                db.add(
                    EvidenceGap(
                        gap_id=gap.gap_id,
                        family_id=gap.family_id,
                        run_id=gap.run_id,
                        missing_document_ref=gap.missing_document_ref,
                        referencing_clause_id=gap.referencing_clause_id,
                        dependent_clause_ids=gap.dependent_clause_ids,
                        status=gap.status,
                    )
                )

        # Priority resolutions
        for res in resolutions:
            db.add(
                PriorityResolution(
                    resolution_id=res.resolution_id,
                    run_id=res.run_id,
                    winning_clause_id=res.winning_clause_id,
                    superseded_clause_id=res.superseded_clause_id,
                    rule_applied=res.rule_applied,
                    priority=res.priority,
                    rationale=res.rationale,
                )
            )

        db.flush()

        # Neo4j alignment edges (when enabled)
        settings = get_settings()
        if settings.USE_NEO4J and driver is not None:
            self._write_neo4j_alignment_edges(edges, driver)

    def _write_neo4j_alignment_edges(
        self,
        edges: List[AlignmentEdgeSchema],
        driver: Any,
    ) -> None:
        """Write P3 alignment edges to Neo4j (idempotent MERGE)."""
        try:
            with driver.session() as session:
                for edge in edges:
                    if edge.target_clause_id is None:
                        continue  # CONTAINS_EXHIBIT doc-level edge — skip clause graph
                    props = {
                        "edge_id": edge.edge_id,
                        "run_id": edge.run_id,
                        "priority": edge.priority,
                        "nli_label": edge.nli_label,
                        "nli_score": edge.nli_score,
                        "lexical_trigger": edge.lexical_trigger,
                    }
                    # Remove None values
                    props = {k: v for k, v in props.items() if v is not None}
                    session.run(
                        f"""
                        MATCH (src:Clause {{id: $src_id}})
                        MATCH (tgt:Clause {{id: $tgt_id}})
                        MERGE (src)-[r:{edge.edge_type}]->(tgt)
                        SET r += $props
                        """,
                        src_id=edge.source_clause_id,
                        tgt_id=edge.target_clause_id,
                        props=props,
                    )
        except Exception as exc:
            logger.error("Neo4j P3 edge write failed: %s", exc)
            # Non-fatal: relational store is source of truth

    def _clear_alignment_data(self, family_id: str, db: Session) -> None:
        """Delete existing P3 alignment data for a family (used by force re-run)."""
        # Get the existing run_id for this family
        family = db.get(DocumentFamily, family_id)
        if family and family.run_id:
            old_run_id = family.run_id
            db.execute(delete(AlignmentEdge).where(AlignmentEdge.run_id == old_run_id))
            db.execute(delete(EvidenceGap).where(EvidenceGap.run_id == old_run_id))
            db.execute(delete(PriorityResolution).where(PriorityResolution.run_id == old_run_id))
        # Clear role labels for this family
        db.execute(
            delete(DocumentRoleLabel).where(DocumentRoleLabel.family_id == family_id)
        )
        db.flush()


# ── Canonical Cypher queries ───────────────────────────────────────────────────

BLAST_RADIUS_CYPHER = """
MATCH (src:Clause {id: $clause_id})
CALL apoc.path.subgraphAll(src, {
    relationshipFilter: '<DEPENDS_ON|<EXPLICITLY_REFERENCES|<GOVERNED_BY',
    maxLevel: -1
})
YIELD nodes
RETURN [n IN nodes | n.id] AS dependent_clause_ids
"""

EXPORT_FAMILY_GRAPH_CYPHER = """
MATCH (d:Document {family_id: $family_id})
OPTIONAL MATCH (d)-[:HAS_SECTION]->(s:Section)-[:CONTAINS_CLAUSE]->(c:Clause)
OPTIONAL MATCH (c)-[r:GOVERNED_BY|OVERRIDES|AMENDS|CONTAINS_EXHIBIT]->(tgt:Clause)
RETURN
  d.id AS document_id,
  d.role AS role,
  c.id AS clause_id,
  type(r) AS edge_type,
  tgt.id AS target_clause_id,
  r.priority AS priority,
  r.nli_label AS nli_label,
  r.nli_score AS nli_score,
  r.lexical_trigger AS lexical_trigger
"""
