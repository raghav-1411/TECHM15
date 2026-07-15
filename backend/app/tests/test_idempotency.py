"""
Unit test: re-running redline generation for the same finding de-dupes to
the same redline_id; an ACCEPTED redline is never overwritten by regeneration.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.constants import RedlineStatus
from app.db.models import Base, ClauseRecord, Document, Finding, Playbook, PlaybookRule, ProposedRedline


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/test_idempotency.db")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


def _seed(db):
    db.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db.add(ClauseRecord(
        id="clause-1", document_id="doc-1", text="Payment shall be net 90 days.",
        page=1, char_start=0, char_end=29, extraction_confidence=0.9,
    ))
    db.add(Playbook(id="pb-1", name="Default", version=1, active=True))
    db.add(PlaybookRule(
        id="rule-1", playbook_id="pb-1", rule_key="payment-terms", category="PAYMENT",
        statement="Payment terms must not exceed Net-30.",
        preferred_language="Payment shall be net 30 days.",
        severity="CRITICAL", mandatory=True, version=1,
    ))
    db.add(Finding(id="finding-1", clause_id="clause-1", rule_id="rule-1", status="VIOLATING"))
    db.commit()


def test_regeneration_reuses_same_redline_id(db_session):
    from app.agents.redline_agent import RedlineGenerator

    _seed(db_session)
    fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})

    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        first_rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)
        db_session.commit()
        second_rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)
        db_session.commit()

    assert len(first_rows) == len(second_rows) == 1
    assert first_rows[0].redline_id == second_rows[0].redline_id

    all_rows = db_session.query(ProposedRedline).filter_by(finding_id="finding-1").all()
    assert len(all_rows) == 1  # no duplicate row created


def test_accepted_redline_not_overwritten_by_regeneration(db_session):
    from app.agents.redline_agent import RedlineGenerator

    _seed(db_session)
    fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})

    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)
        db_session.commit()

    row = rows[0]
    row.status = RedlineStatus.ACCEPTED.value
    db_session.commit()
    accepted_revised_text = row.revised_text

    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        regenerated_rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)
        db_session.commit()

    assert len(regenerated_rows) == 1
    assert regenerated_rows[0].redline_id == row.redline_id
    assert regenerated_rows[0].status == RedlineStatus.ACCEPTED.value
    assert regenerated_rows[0].revised_text == accepted_revised_text
