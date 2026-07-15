"""
Bootstrap Neo4j: apply node-label uniqueness constraints and indexes.

Constraints created:
  - Clause.id         IS UNIQUE
  - Document.id       IS UNIQUE
  - Section.id        IS UNIQUE

Usage:
    cd backend
    python scripts/bootstrap_neo4j.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import logging

from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)

CONSTRAINTS = [
    (
        "clause_id_unique",
        "CREATE CONSTRAINT clause_id IF NOT EXISTS FOR (c:Clause) REQUIRE c.id IS UNIQUE",
    ),
    (
        "document_id_unique",
        "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
    ),
    (
        "section_id_unique",
        "CREATE CONSTRAINT section_id IF NOT EXISTS FOR (s:Section) REQUIRE s.id IS UNIQUE",
    ),
]

# P2: relationship-type indexes for the four P2 edge types.
# Neo4j 5.x does not support relationship-type constraints via CREATE CONSTRAINT
# the same way as node constraints, so we use relationship-property indexes instead.
P2_REL_INDEXES = [
    (
        "ix_depends_on_edge_id",
        "CREATE INDEX ix_depends_on_edge_id IF NOT EXISTS "
        "FOR ()-[r:DEPENDS_ON]-() ON (r.edge_id)",
    ),
    (
        "ix_explicitly_references_edge_id",
        "CREATE INDEX ix_explicitly_references_edge_id IF NOT EXISTS "
        "FOR ()-[r:EXPLICITLY_REFERENCES]-() ON (r.edge_id)",
    ),
    (
        "ix_defines_term_edge_id",
        "CREATE INDEX ix_defines_term_edge_id IF NOT EXISTS "
        "FOR ()-[r:DEFINES_TERM]-() ON (r.edge_id)",
    ),
    (
        "ix_conflicts_with_edge_id",
        "CREATE INDEX ix_conflicts_with_edge_id IF NOT EXISTS "
        "FOR ()-[r:CONFLICTS_WITH]-() ON (r.edge_id)",
    ),
]

# P3: relationship-type indexes for the four P3 alignment edge types.
# Guards use IF NOT EXISTS — safe to run multiple times.
P3_REL_INDEXES = [
    (
        "ix_governed_by_edge_id",
        "CREATE INDEX ix_governed_by_edge_id IF NOT EXISTS "
        "FOR ()-[r:GOVERNED_BY]-() ON (r.edge_id)",
    ),
    (
        "ix_overrides_edge_id",
        "CREATE INDEX ix_overrides_edge_id IF NOT EXISTS "
        "FOR ()-[r:OVERRIDES]-() ON (r.edge_id)",
    ),
    (
        "ix_amends_edge_id",
        "CREATE INDEX ix_amends_edge_id IF NOT EXISTS "
        "FOR ()-[r:AMENDS]-() ON (r.edge_id)",
    ),
    (
        "ix_contains_exhibit_edge_id",
        "CREATE INDEX ix_contains_exhibit_edge_id IF NOT EXISTS "
        "FOR ()-[r:CONTAINS_EXHIBIT]-() ON (r.edge_id)",
    ),
    # Natural-key uniqueness on P3 edges: (edge_type, source_clause_id, target_clause_id)
    # Neo4j does not support multi-property relationship constraints in community edition,
    # so we index run_id for scoped deletion and leave dedup to the relational store.
    (
        "ix_governed_by_run_id",
        "CREATE INDEX ix_governed_by_run_id IF NOT EXISTS "
        "FOR ()-[r:GOVERNED_BY]-() ON (r.run_id)",
    ),
    (
        "ix_overrides_run_id",
        "CREATE INDEX ix_overrides_run_id IF NOT EXISTS "
        "FOR ()-[r:OVERRIDES]-() ON (r.run_id)",
    ),
    (
        "ix_amends_run_id",
        "CREATE INDEX ix_amends_run_id IF NOT EXISTS "
        "FOR ()-[r:AMENDS]-() ON (r.run_id)",
    ),
]


def main() -> None:
    settings = get_settings()

    if not settings.USE_NEO4J:
        logger.info("USE_NEO4J=false — nothing to bootstrap.")
        return

    try:
        from neo4j import GraphDatabase  # type: ignore[import]
    except ImportError:
        logger.error("neo4j package not installed.  Run: uv pip install neo4j")
        sys.exit(1)

    driver = GraphDatabase.driver(
        settings.NEO4J_URI,
        auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
    )

    # Smoke-test
    try:
        driver.verify_connectivity()
        logger.info("Connected to Neo4j at %s", settings.NEO4J_URI)
    except Exception as exc:
        logger.error("Cannot connect to Neo4j: %s", exc)
        sys.exit(1)

    with driver.session() as session:
        for name, cypher in CONSTRAINTS:
            try:
                session.run(cypher)
                logger.info("Applied constraint: %s", name)
            except Exception as exc:
                logger.warning("Constraint '%s' skipped: %s", name, exc)

        # P2 relationship-property indexes
        for name, cypher in P2_REL_INDEXES:
            try:
                session.run(cypher)
                logger.info("Applied P2 rel index: %s", name)
            except Exception as exc:
                logger.warning("P2 rel index '%s' skipped: %s", name, exc)

        # P3 relationship-property indexes (GOVERNED_BY, OVERRIDES, AMENDS, CONTAINS_EXHIBIT)
        for name, cypher in P3_REL_INDEXES:
            try:
                session.run(cypher)
                logger.info("Applied P3 rel index: %s", name)
            except Exception as exc:
                logger.warning("P3 rel index '%s' skipped: %s", name, exc)

    driver.close()
    logger.info("Done.")


if __name__ == "__main__":
    main()
