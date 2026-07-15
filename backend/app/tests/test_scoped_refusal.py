"""
Unit test: missing fallback standard (no rule, or rule with no preferred_language)
-> UNEVALUABLE, no speculative revised_text (scoped refusal, not hallucination).
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.constants import RedlineStatus
from app.db.models import Base, ClauseRecord, Document, Finding, Playbook, PlaybookRule


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/test_scoped_refusal.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


def test_no_rule_linked_yields_unevaluable_no_speculative_edit(db_session):
    from app.agents.redline_agent import RedlineGenerator

    db_session.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db_session.add(ClauseRecord(
        id="clause-1", document_id="doc-1", text="Payment shall be net 90 days.",
        page=1, char_start=0, char_end=29, extraction_confidence=0.9,
    ))
    db_session.add(Finding(id="finding-1", clause_id="clause-1", rule_id=None, status="VIOLATING"))
    db_session.commit()

    rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)

    assert len(rows) == 1
    row = rows[0]
    assert row.status == RedlineStatus.UNEVALUABLE.value
    assert row.revised_text == row.original_text  # no speculative edit


def test_rule_without_preferred_language_yields_unevaluable(db_session):
    from app.agents.redline_agent import RedlineGenerator

    db_session.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db_session.add(ClauseRecord(
        id="clause-1", document_id="doc-1", text="Payment shall be net 90 days.",
        page=1, char_start=0, char_end=29, extraction_confidence=0.9,
    ))
    db_session.add(Playbook(id="pb-1", name="Default", version=1, active=True))
    db_session.add(PlaybookRule(
        id="rule-1", playbook_id="pb-1", rule_key="payment-terms", category="PAYMENT",
        statement="Payment terms must not exceed Net-30.",
        preferred_language=None,
        severity="CRITICAL", mandatory=True, version=1,
    ))
    db_session.add(Finding(id="finding-1", clause_id="clause-1", rule_id="rule-1", status="VIOLATING"))
    db_session.commit()

    rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)

    assert len(rows) == 1
    row = rows[0]
    assert row.status == RedlineStatus.UNEVALUABLE.value
    assert row.revised_text == row.original_text
