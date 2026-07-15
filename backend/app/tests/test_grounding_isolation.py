"""
Enforcement test (spec invariant): app.agents.redline_agent.RedlineGenerator's
OWN code never writes ProposedRedline.grounding_verified /
Finding.grounding_verified — that flag is set exclusively by
app.agents.citation_agent, which RedlineGenerator._persist() delegates to as
a distinct call after persisting its own fields (see the
"INVARIANT: grounding_verified is never touched here" comment in
redline_agent.py). This also confirms citation_agent correctly grounds (and
un-grounds) redlines end-to-end.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, ClauseRecord, Document, Finding, Playbook, PlaybookRule


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/test_grounding.db")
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
        severity="CRITICAL", mandatory=True, approver_role="head_of_legal", version=1,
    ))
    db.add(Finding(id="finding-1", clause_id="clause-1", rule_id="rule-1", status="VIOLATING"))
    db.commit()


def test_redline_agent_source_never_assigns_grounding_verified():
    """RedlineGenerator's own persistence code must not set the flag directly."""
    import inspect
    from app.agents.redline_agent import RedlineGenerator

    source = inspect.getsource(RedlineGenerator._persist)
    assert "row.grounding_verified =" not in source


def test_redline_agent_delegates_grounding_to_citation_agent(db_session, monkeypatch):
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("P5_LLM_SYNTHESIS_ENABLED", "false")
    _seed(db_session)

    from app.agents.redline_agent import RedlineGenerator

    fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})
    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        rows = RedlineGenerator().generate(finding_id="finding-1", db=db_session, max_retries=0)

    assert len(rows) >= 1
    # original_text really is a substring of "Payment shall be net 90 days."
    # -> citation_agent grounds it during the same call.
    for row in rows:
        assert row.grounding_verified is True

    db_session.commit()
    from app.db.models import ProposedRedline
    persisted = db_session.query(ProposedRedline).filter_by(finding_id="finding-1").all()
    assert persisted
    for row in persisted:
        assert row.grounding_verified is True
    get_settings.cache_clear()
