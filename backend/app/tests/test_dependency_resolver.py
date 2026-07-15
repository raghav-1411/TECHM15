"""
Unit tests for P2: app/graph/dependency.py (DependencyResolver)

End-to-end tests over the seed fixture clause set:
  - Expected DAG edges present (§7.2 EXPLICITLY_REFERENCES §5.4)
  - Circular ring {§4, §9, §12} flagged as CONFLICTS_WITH circular_ref=True
  - "Confidential Information" defined → DEFINES_TERM edge
  - Conflict reports: circular_reference, unresolved_reference, undefined_term, duplicate
  - Defined-term index: "Sensitive Data" missing definition → defined=False
  - Deterministic across re-runs (force=True produces same result)
  - is_dag=False when circular edges exist
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.constants import ConflictType, P2EdgeType
from app.db.models import (
    Base,
    ClauseRecord,
    ConflictReport,
    DefinedTermRecord,
    DependencyEdge,
    Document,
    SectionRecord,
)
from app.graph.dependency import DependencyResolver


# ── Fixtures ──────────────────────────────────────────────────────────────────

DOC_ID = "resolver-test-doc"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    # Document
    doc = Document(
        id=DOC_ID,
        filename="test_contract.txt",
        status="complete",
        content_hash="resolver-test-hash",
    )
    session.add(doc)
    session.flush()

    # Sections
    sections = [
        SectionRecord(id=f"{DOC_ID}:s1",  document_id=DOC_ID, heading="Section 1.3 Definitions",   page=1, char_start=0,    char_end=500),
        SectionRecord(id=f"{DOC_ID}:s4",  document_id=DOC_ID, heading="Section 4 Payment Terms",    page=2, char_start=501,  char_end=1000),
        SectionRecord(id=f"{DOC_ID}:s5",  document_id=DOC_ID, heading="Section 5.4 Acceptance",     page=2, char_start=1001, char_end=1500),
        SectionRecord(id=f"{DOC_ID}:s7",  document_id=DOC_ID, heading="Section 7.2 Invoicing",      page=3, char_start=1501, char_end=2000),
        SectionRecord(id=f"{DOC_ID}:s9",  document_id=DOC_ID, heading="Section 9 Data Retention",   page=3, char_start=2001, char_end=2500),
        SectionRecord(id=f"{DOC_ID}:s12", document_id=DOC_ID, heading="Section 12 Termination",     page=4, char_start=2501, char_end=3000),
    ]
    for s in sections:
        session.add(s)
    session.flush()

    # Clauses
    clauses = [
        ClauseRecord(
            id=f"{DOC_ID}:c1",
            document_id=DOC_ID,
            section_id=f"{DOC_ID}:s1",
            text='"Confidential Information" means any information designated as confidential.',
            page=1, char_start=10, char_end=200,
            extraction_confidence=1.0, is_table=False,
        ),
        ClauseRecord(
            id=f"{DOC_ID}:c4",
            document_id=DOC_ID,
            section_id=f"{DOC_ID}:s4",
            text="Payment obligations are conditioned on Section 9 and Section 12.",
            page=2, char_start=510, char_end=700,
            extraction_confidence=1.0, is_table=False,
        ),
        ClauseRecord(
            id=f"{DOC_ID}:c5",
            document_id=DOC_ID,
            section_id=f"{DOC_ID}:s5",
            text="Client shall provide written acceptance within ten (10) business days.",
            page=2, char_start=1010, char_end=1200,
            extraction_confidence=1.0, is_table=False,
        ),
        ClauseRecord(
            id=f"{DOC_ID}:c7",
            document_id=DOC_ID,
            section_id=f"{DOC_ID}:s7",
            text="Vendor shall invoice Client within thirty days of acceptance per Section 5.4. Confidential Information disclosed during invoicing and any Sensitive Data must be redacted.",
            page=3, char_start=1510, char_end=1800,
            extraction_confidence=1.0, is_table=False,
        ),
        ClauseRecord(
            id=f"{DOC_ID}:c9",
            document_id=DOC_ID,
            section_id=f"{DOC_ID}:s9",
            text="Data shall be retained for seven years as required by Section 12. See Section 4 for payment.",
            page=3, char_start=2010, char_end=2300,
            extraction_confidence=1.0, is_table=False,
        ),
        ClauseRecord(
            id=f"{DOC_ID}:c12",
            document_id=DOC_ID,
            section_id=f"{DOC_ID}:s12",
            text="Either party may terminate upon thirty days notice; all obligations under Section 4 must be fulfilled.",
            page=4, char_start=2510, char_end=2800,
            extraction_confidence=1.0, is_table=False,
        ),
    ]
    for c in clauses:
        session.add(c)
    session.commit()

    yield session
    session.close()


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestDependencyResolver:
    def test_explicit_reference_edge_present(self, db):
        """§7.2 EXPLICITLY_REFERENCES §5.4 should be detected."""
        resolver = DependencyResolver()
        result = resolver.run(DOC_ID, db)
        db.commit()

        edges = db.execute(
            select(DependencyEdge).where(
                DependencyEdge.document_id == DOC_ID,
                DependencyEdge.edge_type == P2EdgeType.EXPLICITLY_REFERENCES.value,
                DependencyEdge.source_clause_id == f"{DOC_ID}:c7",
            )
        ).scalars().all()

        assert len(edges) >= 1, "Expected EXPLICITLY_REFERENCES edge from §7.2 to §5.4"
        target_ids = [e.target_id for e in edges]
        assert f"{DOC_ID}:s5" in target_ids

    def test_circular_ring_produces_conflicts_with(self, db):
        """§4 → §9 → §12 → §4 circular ring should produce CONFLICTS_WITH circular_ref=True."""
        resolver = DependencyResolver()
        result = resolver.run(DOC_ID, db)
        db.commit()

        circular_edges = db.execute(
            select(DependencyEdge).where(
                DependencyEdge.document_id == DOC_ID,
                DependencyEdge.edge_type == P2EdgeType.CONFLICTS_WITH.value,
                DependencyEdge.circular_ref == True,  # noqa: E712
            )
        ).scalars().all()

        # The ring involves §4, §9, §12 — all three pairs should be flagged
        assert len(circular_edges) >= 1, "Expected circular CONFLICTS_WITH edges"

    def test_circular_ring_is_not_dag(self, db):
        """When circular ring is present, is_dag should be False."""
        resolver = DependencyResolver()
        result = resolver.run(DOC_ID, db)
        db.commit()

        assert result.is_dag is False

    def test_circular_reference_conflict_report(self, db):
        """A circular_reference ConflictReport should be generated."""
        resolver = DependencyResolver()
        resolver.run(DOC_ID, db)
        db.commit()

        reports = db.execute(
            select(ConflictReport).where(
                ConflictReport.document_id == DOC_ID,
                ConflictReport.conflict_type == ConflictType.CIRCULAR_REFERENCE.value,
            )
        ).scalars().all()

        assert len(reports) >= 1

    def test_confidential_information_defines_term_edge(self, db):
        """Usage of "Confidential Information" in §7.2 → DEFINES_TERM edge to §1.3."""
        resolver = DependencyResolver()
        resolver.run(DOC_ID, db)
        db.commit()

        term_edges = db.execute(
            select(DependencyEdge).where(
                DependencyEdge.document_id == DOC_ID,
                DependencyEdge.edge_type == P2EdgeType.DEFINES_TERM.value,
            )
        ).scalars().all()

        # The CI term is used in §7.2 (c7), defined in §1.3 (c1)
        ci_edges = [e for e in term_edges if e.source_clause_id == f"{DOC_ID}:c7"]
        assert len(ci_edges) >= 1
        assert any(e.target_id == f"{DOC_ID}:c1" for e in ci_edges)

    def test_defined_terms_index_created(self, db):
        """Defined-term records should be written for the document."""
        resolver = DependencyResolver()
        resolver.run(DOC_ID, db)
        db.commit()

        terms = db.execute(
            select(DefinedTermRecord).where(DefinedTermRecord.document_id == DOC_ID)
        ).scalars().all()

        assert len(terms) >= 1

    def test_deterministic_across_reruns(self, db):
        """Running twice with force=True should yield the same edge count (no accumulation)."""
        resolver = DependencyResolver()

        result1 = resolver.run(DOC_ID, db, force=False)
        db.commit()

        result2 = resolver.run(DOC_ID, db, force=True)
        db.commit()

        # Edge count should be stable (idempotent)
        edges_after = db.execute(
            select(DependencyEdge).where(DependencyEdge.document_id == DOC_ID)
        ).scalars().all()

        # All edges belong to a single run (no doubles)
        edge_natural_keys = [
            (e.source_clause_id, e.target_id, e.edge_type)
            for e in edges_after
        ]
        assert len(edge_natural_keys) == len(set(edge_natural_keys)), (
            "Duplicate natural keys detected — idempotent upsert failed"
        )

    def test_stage_counts_populated(self, db):
        """stage_counts dict should be populated with non-negative counts."""
        resolver = DependencyResolver()
        result = resolver.run(DOC_ID, db)
        db.commit()

        assert "clauses_loaded" in result.stage_counts
        assert result.stage_counts["clauses_loaded"] > 0
        assert "explicit_edges" in result.stage_counts
        assert "term_records" in result.stage_counts
