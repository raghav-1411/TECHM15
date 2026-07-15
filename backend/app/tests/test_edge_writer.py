"""
Unit tests for P2: app/graph/edge_writer.py

Coverage:
  - Idempotent upsert: running the same edges twice produces no duplicates
  - Relational-only path works without Neo4j (USE_NEO4J=false)
  - delete_document_edges removes all P2 data for a document
  - upsert_defined_terms / upsert_conflict_reports atomic replacement
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, ClauseRecord, ConflictReport, DefinedTermRecord, DependencyEdge, Document
from app.graph.edge_writer import (
    delete_document_edges,
    upsert_conflict_reports,
    upsert_defined_terms,
    upsert_edges,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def db():
    """In-memory SQLite session for each test."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    # Seed a minimal document + clause so FK constraints pass
    doc = Document(
        id="doc-test",
        filename="test.txt",
        status="complete",
        content_hash="test-hash",
    )
    session.add(doc)
    clause = ClauseRecord(
        id="clause-src",
        document_id="doc-test",
        text="Source clause text.",
        page=1,
        char_start=0,
        char_end=20,
        extraction_confidence=1.0,
        is_table=False,
    )
    session.add(clause)
    session.commit()

    yield session
    session.close()


def _make_edge(
    document_id: str = "doc-test",
    edge_type: str = "DEPENDS_ON",
    source_clause_id: str = "clause-src",
    target_id: str = "clause-tgt",
    target_kind: str = "clause",
    resolution: str = "rule",
    edge_id: str | None = None,
    circular_ref: bool | None = None,
    nli_label: str | None = None,
    nli_score: float | None = None,
) -> dict:
    return {
        "edge_id": edge_id or str(uuid.uuid4()),
        "document_id": document_id,
        "edge_type": edge_type,
        "source_clause_id": source_clause_id,
        "target_id": target_id,
        "target_kind": target_kind,
        "resolution": resolution,
        "circular_ref": circular_ref,
        "nli_label": nli_label,
        "nli_score": nli_score,
    }


# ── Tests: upsert_edges ───────────────────────────────────────────────────────

class TestUpsertEdges:
    def test_inserts_new_edge(self, db):
        edge = _make_edge()
        ids = upsert_edges([edge], db)
        db.commit()

        assert len(ids) == 1
        stored = db.execute(select(DependencyEdge)).scalars().all()
        assert len(stored) == 1

    def test_idempotent_no_duplicates(self, db):
        """Running the same edges twice produces no duplicate rows."""
        edge = _make_edge(edge_id="fixed-id-001")

        upsert_edges([edge], db)
        db.commit()

        upsert_edges([edge], db)
        db.commit()

        stored = db.execute(select(DependencyEdge)).scalars().all()
        assert len(stored) == 1, "Duplicate edges were created on re-run!"

    def test_natural_key_upsert_updates_fields(self, db):
        """Re-running with same natural key but different nli_score updates the row."""
        edge_v1 = _make_edge(resolution="rule")
        upsert_edges([edge_v1], db)
        db.commit()

        # Same natural key (source_clause_id, target_id, edge_type) but now NLI
        edge_v2 = {
            **edge_v1,
            "resolution": "nli",
            "nli_label": "entail",
            "nli_score": 0.88,
        }
        upsert_edges([edge_v2], db)
        db.commit()

        stored = db.execute(select(DependencyEdge)).scalars().all()
        assert len(stored) == 1
        assert stored[0].resolution == "nli"
        assert stored[0].nli_score == pytest.approx(0.88)

    def test_no_neo4j_relational_only(self, db):
        """When driver=None (USE_NEO4J=false), relational path works correctly."""
        edge = _make_edge()
        ids = upsert_edges([edge], db, driver=None)
        db.commit()

        assert len(ids) == 1
        stored = db.execute(select(DependencyEdge)).scalars().all()
        assert len(stored) == 1

    def test_conflicts_with_edge_circular_true(self, db):
        edge = _make_edge(
            edge_type="CONFLICTS_WITH",
            resolution="rule",
            circular_ref=True,
        )
        upsert_edges([edge], db)
        db.commit()

        stored = db.execute(select(DependencyEdge)).scalar_one()
        assert stored.circular_ref is True

    def test_nli_edge_stores_score(self, db):
        edge = _make_edge(
            edge_type="DEPENDS_ON",
            resolution="nli",
            nli_label="entail",
            nli_score=0.93,
        )
        upsert_edges([edge], db)
        db.commit()

        stored = db.execute(select(DependencyEdge)).scalar_one()
        assert stored.nli_score == pytest.approx(0.93)
        assert stored.nli_label == "entail"


# ── Tests: upsert_defined_terms ───────────────────────────────────────────────

class TestUpsertDefinedTerms:
    def test_inserts_terms(self, db):
        terms = [
            {
                "term_id": str(uuid.uuid4()),
                "term": "Confidential Information",
                "aliases": [],
                "defining_clause_id": "clause-src",
                "defined": True,
                "duplicate": False,
                "usage_clause_ids": [],
            }
        ]
        upsert_defined_terms(terms, "doc-test", db)
        db.commit()

        stored = db.execute(select(DefinedTermRecord)).scalars().all()
        assert len(stored) == 1
        assert stored[0].defined is True

    def test_atomic_replacement(self, db):
        """Re-running replaces all previous terms for the document."""
        terms_v1 = [
            {"term_id": str(uuid.uuid4()), "term": "Old Term", "aliases": [],
             "defining_clause_id": None, "defined": False, "duplicate": False,
             "usage_clause_ids": []},
        ]
        upsert_defined_terms(terms_v1, "doc-test", db)
        db.commit()

        terms_v2 = [
            {"term_id": str(uuid.uuid4()), "term": "New Term", "aliases": [],
             "defining_clause_id": "clause-src", "defined": True, "duplicate": False,
             "usage_clause_ids": []},
        ]
        upsert_defined_terms(terms_v2, "doc-test", db)
        db.commit()

        stored = db.execute(select(DefinedTermRecord)).scalars().all()
        assert len(stored) == 1
        assert stored[0].term == "New Term"


# ── Tests: upsert_conflict_reports ────────────────────────────────────────────

class TestUpsertConflictReports:
    def test_inserts_conflict(self, db):
        reports = [
            {
                "report_id": str(uuid.uuid4()),
                "conflict_type": "circular_reference",
                "clause_ids": ["clause-src"],
                "edge_ids": [],
                "nli_label": None,
                "nli_score": None,
                "detail": {"cycle_size": 3},
            }
        ]
        upsert_conflict_reports(reports, "doc-test", db)
        db.commit()

        stored = db.execute(select(ConflictReport)).scalars().all()
        assert len(stored) == 1
        assert stored[0].conflict_type == "circular_reference"

    def test_atomic_replacement(self, db):
        r1 = [{"report_id": str(uuid.uuid4()), "conflict_type": "undefined_term",
                "clause_ids": [], "edge_ids": [], "nli_label": None,
                "nli_score": None, "detail": {}}]
        upsert_conflict_reports(r1, "doc-test", db)
        db.commit()

        r2 = [{"report_id": str(uuid.uuid4()), "conflict_type": "circular_reference",
                "clause_ids": [], "edge_ids": [], "nli_label": None,
                "nli_score": None, "detail": {}}]
        upsert_conflict_reports(r2, "doc-test", db)
        db.commit()

        stored = db.execute(select(ConflictReport)).scalars().all()
        assert len(stored) == 1
        assert stored[0].conflict_type == "circular_reference"


# ── Tests: delete_document_edges ──────────────────────────────────────────────

class TestDeleteDocumentEdges:
    def test_removes_all_p2_data(self, db):
        edge = _make_edge()
        upsert_edges([edge], db)
        upsert_defined_terms(
            [{"term_id": str(uuid.uuid4()), "term": "T", "aliases": [],
              "defining_clause_id": None, "defined": False, "duplicate": False,
              "usage_clause_ids": []}],
            "doc-test", db
        )
        upsert_conflict_reports(
            [{"report_id": str(uuid.uuid4()), "conflict_type": "undefined_term",
              "clause_ids": [], "edge_ids": [], "nli_label": None,
              "nli_score": None, "detail": {}}],
            "doc-test", db
        )
        db.commit()

        delete_document_edges("doc-test", db, driver=None)
        db.commit()

        assert db.execute(select(DependencyEdge)).first() is None
        assert db.execute(select(DefinedTermRecord)).first() is None
        assert db.execute(select(ConflictReport)).first() is None

    def test_delete_without_neo4j_driver(self, db):
        """delete_document_edges with driver=None should not raise."""
        edge = _make_edge()
        upsert_edges([edge], db)
        db.commit()

        # Should complete without error
        delete_document_edges("doc-test", db, driver=None)
        db.commit()
