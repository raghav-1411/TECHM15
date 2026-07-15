"""
Canonical Cypher queries for LexGuard AI graph operations.

All Neo4j queries are defined here — no other module should define raw Cypher.
These are constants (strings) used by the various graph writers and readers.

P2 queries:
  BLAST_RADIUS — complete dependent clause set via P2 DEPENDS_ON edges

P3 queries:
  BLAST_RADIUS_P3 — complete dependent set via P2 + P3 GOVERNED_BY edges
  EXPORT_FAMILY_GRAPH — full alignment graph serialization for a family
"""
from __future__ import annotations


# ── P2: Dependency blast radius ───────────────────────────────────────────────

#: Find all clauses that transitively depend on a given clause via P2 edges.
#: Used by completeness gate for scoped-refusal Evidence Gap Reports.
BLAST_RADIUS = """
MATCH (src:Clause {id: $clause_id})
OPTIONAL MATCH path = (src)<-[:DEPENDS_ON|EXPLICITLY_REFERENCES*1..20]-(dep:Clause)
RETURN [src.id] + collect(DISTINCT dep.id) AS dependent_clause_ids
"""

#: Extended blast radius including P3 GOVERNED_BY edges.
#: When an exhibit is missing, governed clauses in SOW are also UNEVALUABLE.
BLAST_RADIUS_P3 = """
MATCH (src:Clause {id: $clause_id})
OPTIONAL MATCH path = (src)<-[:DEPENDS_ON|EXPLICITLY_REFERENCES|GOVERNED_BY*1..20]-(dep:Clause)
RETURN [src.id] + collect(DISTINCT dep.id) AS dependent_clause_ids
"""


# ── P3: Family graph export ───────────────────────────────────────────────────

#: Export the full alignment graph for a family.
#: Returns all nodes and P3 edges with their priorities and provenance.
#: Nodes reuse existing P1 Clause/Document structure.
EXPORT_FAMILY_GRAPH = """
MATCH (d:Document)
WHERE d.id IN $document_ids
OPTIONAL MATCH (d)-[:HAS_SECTION]->(:Section)-[:CONTAINS_CLAUSE]->(c:Clause)
OPTIONAL MATCH (c)-[r:GOVERNED_BY|OVERRIDES|AMENDS|CONTAINS_EXHIBIT]->(tgt:Clause)
WITH d, c, type(r) AS edge_type, tgt, r
RETURN
  d.id            AS document_id,
  d.role          AS document_role,
  c.id            AS source_clause_id,
  c.page          AS source_page,
  c.char_start    AS source_char_start,
  c.char_end      AS source_char_end,
  edge_type,
  tgt.id          AS target_clause_id,
  tgt.page        AS target_page,
  r.priority      AS priority,
  r.nli_label     AS nli_label,
  r.nli_score     AS nli_score,
  r.lexical_trigger AS lexical_trigger,
  r.run_id        AS run_id
ORDER BY document_id, source_clause_id
"""


#: Find all AMENDS chains for a set of documents, ordered by effective date.
#: Used by priority resolver for amendment chain selection.
AMENDMENT_CHAINS = """
MATCH (amend:Clause)-[r:AMENDS]->(base:Clause)
WHERE amend.document_id IN $document_ids
RETURN
  amend.id              AS amendment_clause_id,
  amend.document_id     AS amendment_document_id,
  r.run_id              AS run_id,
  base.id               AS base_clause_id,
  base.document_id      AS base_document_id
ORDER BY r.run_id
"""
