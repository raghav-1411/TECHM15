"""
Unit tests for app.agents.citation_agent — the only module allowed to set
Finding.grounding_verified / ProposedRedline.grounding_verified.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    Base,
    ClauseRecord,
    Document,
    Finding,
    ProposedRedline,
    SectionRecord,
)


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/test_citation_agent.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


def _seed_document_and_clause(db, text="Payment shall be net 90 days.", char_end=None):
    db.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db.add(ClauseRecord(
        id="clause-1", document_id="doc-1", text=text,
        page=3, char_start=0, char_end=char_end or len(text), extraction_confidence=0.9,
    ))
    db.commit()


def test_verify_finding_marks_grounded_when_clause_span_valid(db_session):
    from app.agents import citation_agent

    _seed_document_and_clause(db_session)
    db_session.add(Finding(id="finding-1", clause_id="clause-1", status="VIOLATING"))
    db_session.commit()

    citation = citation_agent.verify_finding("finding-1", db_session)
    db_session.commit()

    assert citation.verified is True
    assert citation.mismatch_reason is None
    finding = db_session.get(Finding, "finding-1")
    assert finding.grounding_verified is True


def test_verify_finding_refuses_when_clause_missing(db_session):
    from app.agents import citation_agent

    db_session.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db_session.add(Finding(id="finding-1", clause_id="clause-does-not-exist", status="VIOLATING"))
    db_session.commit()

    citation = citation_agent.verify_finding("finding-1", db_session)
    db_session.commit()

    assert citation.verified is False
    assert citation.mismatch_reason
    finding = db_session.get(Finding, "finding-1")
    assert finding.grounding_verified is False


def test_verify_redline_marks_grounded_when_original_text_matches_clause(db_session):
    from app.agents import citation_agent

    _seed_document_and_clause(db_session)
    db_session.add(Finding(id="finding-1", clause_id="clause-1", status="VIOLATING"))
    db_session.add(ProposedRedline(
        redline_id="redline-1", finding_id="finding-1", target_clause_id="clause-1",
        operation="replace", original_text="90", revised_text="30", status="VALIDATED",
    ))
    db_session.commit()

    citation = citation_agent.verify_redline("redline-1", db_session)
    db_session.commit()

    assert citation.verified is True
    redline = db_session.get(ProposedRedline, "redline-1")
    assert redline.grounding_verified is True


def test_verify_redline_flags_mismatch_when_clause_text_changed(db_session):
    from app.agents import citation_agent

    _seed_document_and_clause(db_session)
    db_session.add(Finding(id="finding-1", clause_id="clause-1", status="VIOLATING"))
    db_session.add(ProposedRedline(
        redline_id="redline-1", finding_id="finding-1", target_clause_id="clause-1",
        operation="replace", original_text="90", revised_text="30", status="VALIDATED",
    ))
    db_session.commit()

    citation_agent.verify_redline("redline-1", db_session)
    db_session.commit()
    assert db_session.get(ProposedRedline, "redline-1").grounding_verified is True

    clause = db_session.get(ClauseRecord, "clause-1")
    clause.text = "This clause was rewritten entirely."
    db_session.commit()

    citation = citation_agent.verify_redline("redline-1", db_session)
    db_session.commit()

    assert citation.verified is False
    assert citation.mismatch_reason == "original_text no longer found in clause"
    redline = db_session.get(ProposedRedline, "redline-1")
    assert redline.grounding_verified is False


def test_resolve_citation_builds_section_breadcrumb(db_session):
    from app.agents import citation_agent

    db_session.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db_session.add(SectionRecord(
        id="sec-root", document_id="doc-1", heading="4. Payment Terms",
        page=3, char_start=0, char_end=500,
    ))
    db_session.add(SectionRecord(
        id="sec-child", document_id="doc-1", parent_section_id="sec-root",
        heading="4.2 Invoicing", page=3, char_start=100, char_end=300,
    ))
    db_session.add(ClauseRecord(
        id="clause-1", document_id="doc-1", section_id="sec-child",
        text="Payment shall be net 90 days.", page=3, char_start=100, char_end=130,
        extraction_confidence=0.9,
    ))
    db_session.commit()

    result = citation_agent.resolve_citation("clause", "clause-1", db_session)

    assert result is not None
    assert result.section_breadcrumb == ["4. Payment Terms", "4.2 Invoicing"]
    assert result.grounding_verified is True


def test_citation_agent_never_raises_on_bad_input(db_session):
    from app.agents import citation_agent

    citation = citation_agent.verify_finding("does-not-exist", db_session)
    assert citation.verified is False

    citation = citation_agent.verify_redline("does-not-exist", db_session)
    assert citation.verified is False

    assert citation_agent.resolve_citation("finding", "does-not-exist", db_session) is None
    assert citation_agent.resolve_citation("bogus-kind", "anything", db_session) is None
