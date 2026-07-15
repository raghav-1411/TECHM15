"""
Integration test: P5 accept/reject write an append-only, hash-chained
audit ledger. Accepting one redline and rejecting two others appends three
entries whose chain_hash values verify against app.utils.helpers.chain_hash;
tampering one payload breaks every subsequent link.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_p5_enabled(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.main import create_app

    db_url = f"sqlite:///{tmp_path}/test_p5_ledger.db"

    get_settings.cache_clear()
    monkeypatch.setenv("P5_REDLINE_ENABLED", "true")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("USE_NEO4J", "false")
    monkeypatch.setenv("USE_QDRANT", "false")

    from sqlalchemy import create_engine
    from app.db.models import Base
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)

    app = create_app()
    yield TestClient(app), engine
    get_settings.cache_clear()


def _seed_redlines(engine):
    from sqlalchemy.orm import sessionmaker
    from app.db.models import ClauseRecord, Document, Finding, ProposedRedline

    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Document(id="doc-1", filename="msa.pdf", status="complete"))
    db.add(ClauseRecord(
        id="clause-1", document_id="doc-1", text="Payment shall be net 90 days.",
        page=1, char_start=0, char_end=29, extraction_confidence=0.9,
    ))
    db.add(Finding(id="finding-1", clause_id="clause-1", status="VIOLATING"))
    for rid in ("redline-A", "redline-B", "redline-C"):
        db.add(ProposedRedline(
            redline_id=rid, finding_id="finding-1", target_clause_id="clause-1",
            operation="replace", original_text="90", revised_text="30",
            nli_validated=True, nli_score=0.95, grounding_verified=True,
            status="VALIDATED",
        ))
    db.commit()
    db.close()


def test_accept_and_reject_append_hash_chained_ledger_entries(app_p5_enabled):
    client, engine = app_p5_enabled
    _seed_redlines(engine)

    resp_a = client.post("/api/v1/redlines/redline-A/accept")
    assert resp_a.status_code == 200
    resp_b = client.post("/api/v1/redlines/redline-B/reject", json={"reason": "not preferred"})
    assert resp_b.status_code == 200
    resp_c = client.post("/api/v1/redlines/redline-C/reject", json={"reason": "still off"})
    assert resp_c.status_code == 200

    from sqlalchemy.orm import sessionmaker
    from sqlalchemy import select
    from app.db.models import AuditEvent
    from app.utils.helpers import GENESIS_HASH, chain_hash

    Session = sessionmaker(bind=engine)
    db = Session()
    events = db.execute(select(AuditEvent).order_by(AuditEvent.id.asc())).scalars().all()
    p5_events = [e for e in events if e.event_type.startswith("P5_REDLINE_")]
    assert len(p5_events) == 3

    prev_hash = GENESIS_HASH
    for event in p5_events:
        assert event.chain_hash == chain_hash(prev_hash, event.payload)
        prev_hash = event.chain_hash

    # Tamper the middle event's payload directly and show the chain no longer verifies.
    tampered = p5_events[1]
    original_prev_for_next = tampered.chain_hash
    tampered.payload = {**tampered.payload, "reason": "TAMPERED"}
    db.commit()

    db.close()
    db2 = Session()
    events2 = db2.execute(select(AuditEvent).order_by(AuditEvent.id.asc())).scalars().all()
    p5_events2 = [e for e in events2 if e.event_type.startswith("P5_REDLINE_")]

    recomputed_middle = chain_hash(p5_events2[0].chain_hash, p5_events2[1].payload)
    assert recomputed_middle != p5_events2[1].chain_hash  # stored hash predates the tamper
    # And the next stored hash was computed against the ORIGINAL (untampered) payload's hash,
    # so it no longer matches a recomputation from the tampered chain — tamper is detectable.
    assert original_prev_for_next == p5_events2[1].chain_hash
    assert chain_hash(recomputed_middle, p5_events2[2].payload) != p5_events2[2].chain_hash
    db2.close()
