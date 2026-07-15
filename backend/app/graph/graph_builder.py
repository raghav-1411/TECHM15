"""
Graph builder: seed-edge writer for P1 (Clause Detection & Classification).

``seed_p1_graph(document_id, sections, clause_spans, tables, driver)``
    Writes edges to Neo4j:
        Document -[:HAS_SECTION]-> Section
        Section  -[:CONTAINS_CLAUSE]-> Clause
        Clause   -[:CLASSIFIED_AS {confidence}]-> Taxonomy_Category
        Section  -[:CONTAINS_TABLE_DATA]-> Structured_Table

All writes are idempotent (MERGE-based): re-ingesting the same document
overwrites existing edges rather than creating duplicates.

No-op when ``driver`` is None (``USE_NEO4J=false``).

INVARIANT: This module NEVER calls the LLM API.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.constants import NodeLabel, P1EdgeType
from app.parser.models import ClauseSpan, SectionNode, TableArtifact

logger = logging.getLogger(__name__)


def seed_p1_graph(
    document_id: str,
    sections: List[SectionNode],
    clause_spans: List[ClauseSpan],
    tables: List[TableArtifact],
    clause_labels: Dict[str, List[Dict[str, Any]]],
    driver: Optional[Any] = None,
) -> None:
    """
    Write P1 seed edges to Neo4j.

    Parameters
    ----------
    document_id:
        Unique document identifier.
    sections:
        Section nodes produced by Stage 2.
    clause_spans:
        Clause spans produced by Stage 3 (with stable IDs already assigned).
    tables:
        Table artifacts produced by Stage 1.
    clause_labels:
        Mapping of ``clause_id -> [{category, confidence}]`` from Stage 4.
    driver:
        Active Neo4j driver, or None if Neo4j is disabled.
    """
    if driver is None:
        logger.debug("Neo4j disabled (USE_NEO4J=false); skipping seed graph for %s", document_id)
        return

    try:
        _write_graph(document_id, sections, clause_spans, tables, clause_labels, driver)
        logger.info("P1 seed graph written for document %s", document_id)
    except Exception as exc:
        logger.error("Failed to write P1 seed graph for %s: %s", document_id, exc)
        # Non-fatal: Clause Store remains the source of truth
        # Edges can be backfilled when Neo4j returns


def _write_graph(
    document_id: str,
    sections: List[SectionNode],
    clause_spans: List[ClauseSpan],
    tables: List[TableArtifact],
    clause_labels: Dict[str, List[Dict[str, Any]]],
    driver: Any,
) -> None:
    """Execute all MERGE writes in a single transaction."""
    with driver.session() as session:
        # Ensure Document node exists
        session.run(
            f"MERGE (d:{NodeLabel.DOCUMENT.value} {{id: $id}})",
            id=document_id,
        )

        # Section nodes + HAS_SECTION edges
        for section in sections:
            if section.id.endswith(":s0"):
                # Root node — no edge from document needed, it IS the document scope
                continue
            session.run(
                f"""
                MERGE (s:{NodeLabel.SECTION.value} {{id: $id}})
                SET s.heading = $heading, s.page = $page,
                    s.char_start = $char_start, s.char_end = $char_end
                WITH s
                MATCH (d:{NodeLabel.DOCUMENT.value} {{id: $doc_id}})
                MERGE (d)-[:{P1EdgeType.HAS_SECTION.value}]->(s)
                """,
                id=section.id,
                heading=section.heading,
                page=section.page,
                char_start=section.char_start,
                char_end=section.char_end,
                doc_id=document_id,
            )

        # Clause nodes + CONTAINS_CLAUSE edges
        for span in clause_spans:
            clause_id = getattr(span, "_stable_id", None)
            if clause_id is None:
                continue  # not yet assigned

            section_id = span.section_id or f"{document_id}:s0"
            session.run(
                f"""
                MERGE (c:{NodeLabel.CLAUSE.value} {{id: $id}})
                SET c.page = $page, c.char_start = $char_start, c.char_end = $char_end,
                    c.is_table = $is_table
                WITH c
                MATCH (s:{NodeLabel.SECTION.value} {{id: $section_id}})
                MERGE (s)-[:{P1EdgeType.CONTAINS_CLAUSE.value}]->(c)
                """,
                id=clause_id,
                page=span.page,
                char_start=span.char_start,
                char_end=span.char_end,
                is_table=span.is_table,
                section_id=section_id,
            )

            # CLASSIFIED_AS edges
            labels = clause_labels.get(clause_id, [])
            for lbl in labels:
                category = lbl.get("category", "")
                confidence = float(lbl.get("confidence", 0.0))
                if not category:
                    continue
                session.run(
                    f"""
                    MERGE (t:{NodeLabel.TAXONOMY_CATEGORY.value} {{name: $name}})
                    WITH t
                    MATCH (c:{NodeLabel.CLAUSE.value} {{id: $clause_id}})
                    MERGE (c)-[r:{P1EdgeType.CLASSIFIED_AS.value}]->(t)
                    SET r.confidence = $confidence
                    """,
                    name=category,
                    clause_id=clause_id,
                    confidence=confidence,
                )

        # Table nodes + CONTAINS_TABLE_DATA edges
        for tbl in tables:
            section_id = tbl.section_id or f"{document_id}:s0"
            session.run(
                f"""
                MERGE (t:{NodeLabel.STRUCTURED_TABLE.value} {{id: $id}})
                SET t.page = $page, t.rows = $rows, t.cols = $cols
                WITH t
                MATCH (s:{NodeLabel.SECTION.value} {{id: $section_id}})
                MERGE (s)-[:{P1EdgeType.CONTAINS_TABLE_DATA.value}]->(t)
                """,
                id=tbl.id,
                page=tbl.page,
                rows=tbl.rows,
                cols=tbl.cols,
                section_id=section_id,
            )


# ── Neo4j bootstrap: uniqueness constraints ────────────────────────────────────

def bootstrap_neo4j_constraints(driver: Any) -> None:
    """
    Ensure Neo4j uniqueness constraints for P1 node labels.

    Safe to call multiple times (IF NOT EXISTS).
    Call this once at startup when USE_NEO4J=true.
    """
    if driver is None:
        return

    constraints = [
        (NodeLabel.SECTION.value, "id"),
        (NodeLabel.TAXONOMY_CATEGORY.value, "name"),
        (NodeLabel.STRUCTURED_TABLE.value, "id"),
        (NodeLabel.DOCUMENT.value, "id"),
        (NodeLabel.CLAUSE.value, "id"),
    ]

    with driver.session() as session:
        for label, prop in constraints:
            try:
                session.run(
                    f"CREATE CONSTRAINT IF NOT EXISTS "
                    f"FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE"
                )
                logger.debug("Ensured constraint: %s.%s IS UNIQUE", label, prop)
            except Exception as exc:
                logger.warning(
                    "Could not create constraint for %s.%s: %s", label, prop, exc
                )
