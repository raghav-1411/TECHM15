"""
Edge writer for P2: Clause Dependency Detection.

``upsert_edges(edges, db_session, driver=None) -> list[str]``
    Idempotent upsert of dependency edges to:
      1. Relational table (dependency_edges) — always.
      2. Neo4j — only when USE_NEO4J=true and driver is provided.

Natural key for upsert: (source_clause_id, target_id, edge_type).
Running the same edges twice produces no duplicates.

``delete_document_edges(document_id, db_session, driver=None)``
    Remove all P2 edges for a document (used by force-re-run and rollback).

INVARIANT: This module never calls the LLM API.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import ConflictReport, DefinedTermRecord, DependencyEdge

logger = logging.getLogger(__name__)


def upsert_edges(
    edges: List[dict],
    db: Session,
    driver: Optional[Any] = None,
) -> List[str]:
    """
    Upsert dependency edges to the relational store (and Neo4j when enabled).

    Parameters
    ----------
    edges:
        List of dicts with fields matching the DependencyEdge model.
        Required keys: document_id, edge_type, source_clause_id, target_id,
        target_kind, resolution.
        Optional keys: circular_ref, nli_label, nli_score.
    db:
        Active SQLAlchemy session.
    driver:
        Neo4j driver or None.

    Returns
    -------
    list[str]
        edge_ids of all upserted edges (new or existing).
    """
    edge_ids: List[str] = []

    for edge_dict in edges:
        # Check for existing edge by natural key
        existing = db.execute(
            select(DependencyEdge).where(
                DependencyEdge.source_clause_id == edge_dict["source_clause_id"],
                DependencyEdge.target_id == edge_dict["target_id"],
                DependencyEdge.edge_type == edge_dict["edge_type"],
            )
        ).scalar_one_or_none()

        if existing is not None:
            # Update mutable fields in-place (idempotent upsert)
            existing.circular_ref = edge_dict.get("circular_ref")
            existing.nli_label = edge_dict.get("nli_label")
            existing.nli_score = edge_dict.get("nli_score")
            existing.resolution = edge_dict["resolution"]
            edge_ids.append(existing.edge_id)
            logger.debug("Upserted existing edge %s", existing.edge_id)
        else:
            new_id = edge_dict.get("edge_id") or str(uuid.uuid4())
            new_edge = DependencyEdge(
                edge_id=new_id,
                document_id=edge_dict["document_id"],
                edge_type=edge_dict["edge_type"],
                source_clause_id=edge_dict["source_clause_id"],
                target_id=edge_dict["target_id"],
                target_kind=edge_dict["target_kind"],
                circular_ref=edge_dict.get("circular_ref"),
                nli_label=edge_dict.get("nli_label"),
                nli_score=edge_dict.get("nli_score"),
                resolution=edge_dict["resolution"],
            )
            db.add(new_edge)
            edge_ids.append(new_id)
            logger.debug("Inserted new edge %s (%s)", new_id, edge_dict["edge_type"])

    db.flush()  # flush to catch constraint violations before commit

    # Neo4j write (optional)
    settings = get_settings()
    if settings.USE_NEO4J and driver is not None:
        _write_neo4j_edges(edges, driver)

    return edge_ids


def upsert_defined_terms(
    terms: List[dict],
    document_id: str,
    db: Session,
) -> None:
    """
    Replace all defined-term records for a document (atomic replacement).

    Parameters
    ----------
    terms:
        List of dicts with fields matching the DefinedTermRecord model.
    document_id:
        The owning document's ID. Existing rows are deleted first.
    db:
        Active SQLAlchemy session.
    """
    # Delete existing rows for this document (atomic replacement)
    db.execute(
        delete(DefinedTermRecord).where(
            DefinedTermRecord.document_id == document_id
        )
    )

    for t in terms:
        term_id = t.get("term_id") or str(uuid.uuid4())
        record = DefinedTermRecord(
            term_id=term_id,
            document_id=document_id,
            term=t["term"],
            aliases=t.get("aliases", []),
            defining_clause_id=t.get("defining_clause_id"),
            defined=t["defined"],
            duplicate=t.get("duplicate", False),
            usage_clause_ids=t.get("usage_clause_ids", []),
        )
        db.add(record)

    db.flush()


def upsert_conflict_reports(
    reports: List[dict],
    document_id: str,
    db: Session,
) -> None:
    """
    Replace all conflict reports for a document (atomic replacement).

    Parameters
    ----------
    reports:
        List of dicts with fields matching the ConflictReport model.
    document_id:
        The owning document's ID. Existing rows are deleted first.
    db:
        Active SQLAlchemy session.
    """
    db.execute(
        delete(ConflictReport).where(
            ConflictReport.document_id == document_id
        )
    )

    for r in reports:
        report_id = r.get("report_id") or str(uuid.uuid4())
        record = ConflictReport(
            report_id=report_id,
            document_id=document_id,
            conflict_type=r["conflict_type"],
            clause_ids=r.get("clause_ids", []),
            edge_ids=r.get("edge_ids", []),
            nli_label=r.get("nli_label"),
            nli_score=r.get("nli_score"),
            detail=r.get("detail"),
        )
        db.add(record)

    db.flush()


def delete_document_edges(
    document_id: str,
    db: Session,
    driver: Optional[Any] = None,
) -> None:
    """
    Remove all P2 edges, defined terms, and conflict reports for a document.

    Used by force-re-run and rollback.  P1 clauses/sections are untouched.
    """
    db.execute(
        delete(DependencyEdge).where(
            DependencyEdge.document_id == document_id
        )
    )
    db.execute(
        delete(DefinedTermRecord).where(
            DefinedTermRecord.document_id == document_id
        )
    )
    db.execute(
        delete(ConflictReport).where(
            ConflictReport.document_id == document_id
        )
    )
    db.flush()

    settings = get_settings()
    if settings.USE_NEO4J and driver is not None:
        _delete_neo4j_edges(document_id, driver)


# ── Neo4j helpers ─────────────────────────────────────────────────────────────

_P2_EDGE_TYPES = {
    "DEPENDS_ON",
    "EXPLICITLY_REFERENCES",
    "DEFINES_TERM",
    "CONFLICTS_WITH",
}


def _write_neo4j_edges(edges: List[dict], driver: Any) -> None:
    """Write P2 edges to Neo4j using MERGE (idempotent)."""
    try:
        with driver.session() as session:
            for edge_dict in edges:
                edge_type = edge_dict["edge_type"]
                if edge_type not in _P2_EDGE_TYPES:
                    continue
                props = {k: v for k, v in {
                    "edge_id": edge_dict.get("edge_id"),
                    "target_kind": edge_dict.get("target_kind"),
                    "circular_ref": edge_dict.get("circular_ref"),
                    "nli_label": edge_dict.get("nli_label"),
                    "nli_score": edge_dict.get("nli_score"),
                    "resolution": edge_dict["resolution"],
                }.items() if v is not None}

                session.run(
                    f"""
                    MATCH (src:Clause {{id: $src_id}})
                    MERGE (tgt:Clause {{id: $tgt_id}})
                    MERGE (src)-[r:{edge_type}]->(tgt)
                    SET r += $props
                    """,
                    src_id=edge_dict["source_clause_id"],
                    tgt_id=edge_dict["target_id"],
                    props=props,
                )
    except Exception as exc:
        logger.error("Neo4j P2 edge write failed: %s", exc)
        # Non-fatal: relational store is source of truth


def _delete_neo4j_edges(document_id: str, driver: Any) -> None:
    """Delete all P2 edges for a document from Neo4j."""
    try:
        with driver.session() as session:
            for edge_type in _P2_EDGE_TYPES:
                session.run(
                    f"""
                    MATCH (src:Clause {{document_id: $doc_id}})-[r:{edge_type}]->()
                    DELETE r
                    """,
                    doc_id=document_id,
                )
    except Exception as exc:
        logger.error("Neo4j P2 edge delete failed: %s", exc)
