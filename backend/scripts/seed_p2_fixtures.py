"""
Seed script for P2: Clause Dependency Detection.

Writes a small, deterministic clause set into the P1 Clause Store for
local end-to-end demo and testing.  Idempotent: running it twice produces
the same rows (detects existing document by a sentinel content_hash).

Fixture includes:
  - payment §7.2 clause that EXPLICITLY REFERENCES acceptance §5.4
  - acceptance §5.4 clause (target of the above reference)
  - circular dependency ring: §4 → §9 → §12 → §4
  - contradictory retain-vs-delete clause pair (for NLI contradiction demo)
  - "Sensitive Data" used but not defined (undefined term demo)
  - "Confidential Information" defined in §1.3 and used in §7.2

Usage:
    cd backend
    .venv\Scripts\activate
    python scripts/seed_p2_fixtures.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

# Ensure the backend package is importable when run from the scripts/ directory
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db.models import Base, ClauseRecord, Document, SectionRecord

# Sentinel hash to detect existing seed
_SEED_CONTENT_HASH = "p2_fixture_seed_v1"
_SEED_DOCUMENT_ID = "p2-fixture-doc-0001"


def main() -> None:
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False}
        if "sqlite" in settings.DATABASE_URL
        else {},
    )
    Base.metadata.create_all(engine)  # ensure tables exist
    Session = sessionmaker(bind=engine)
    db = Session()

    try:
        # Idempotency check
        existing = db.execute(
            select(Document).where(Document.id == _SEED_DOCUMENT_ID)
        ).scalar_one_or_none()

        if existing is not None:
            print(f"[seed_p2] Fixture already present (document_id={_SEED_DOCUMENT_ID}). Skipping.")
            return

        print("[seed_p2] Inserting P2 fixture document and clauses...")

        # ── Document ──────────────────────────────────────────────────────────
        doc = Document(
            id=_SEED_DOCUMENT_ID,
            filename="p2_fixture_contract.txt",
            doc_type="MSA",
            source_type="txt",
            content_hash=_SEED_CONTENT_HASH,
            status="complete",
            page_count=5,
            char_count=5000,
        )
        db.add(doc)
        db.flush()

        # ── Sections ──────────────────────────────────────────────────────────
        sections = [
            {"ordinal": 1, "heading": "Section 1.3 Definitions",  "page": 1, "cs": 0,    "ce": 500},
            {"ordinal": 4, "heading": "Section 4 Payment Terms",   "page": 2, "cs": 501,  "ce": 1000},
            {"ordinal": 5, "heading": "Section 5.4 Acceptance",    "page": 2, "cs": 1001, "ce": 1500},
            {"ordinal": 7, "heading": "Section 7.2 Invoicing",     "page": 3, "cs": 1501, "ce": 2000},
            {"ordinal": 9, "heading": "Section 9 Data Retention",  "page": 3, "cs": 2001, "ce": 2500},
            {"ordinal": 12,"heading": "Section 12 Termination",    "page": 4, "cs": 2501, "ce": 3000},
        ]

        section_ids: dict[int, str] = {}
        for s in sections:
            sid = f"{_SEED_DOCUMENT_ID}:s{s['ordinal']}"
            section_ids[s["ordinal"]] = sid
            db.add(SectionRecord(
                id=sid,
                document_id=_SEED_DOCUMENT_ID,
                heading=s["heading"],
                page=s["page"],
                char_start=s["cs"],
                char_end=s["ce"],
            ))
        db.flush()

        # ── Clauses ───────────────────────────────────────────────────────────
        # Each clause needs page, char_start, char_end (P1 invariant)
        clauses_data = [
            # §1.3 Definitions — defines "Confidential Information"
            {
                "id": f"{_SEED_DOCUMENT_ID}:c1",
                "section_id": section_ids[1],
                "text": (
                    '"Confidential Information" means any information disclosed by '
                    'one party to the other that is designated as confidential or '
                    'that reasonably should be understood to be confidential given '
                    'the nature of the information and circumstances of disclosure.'
                ),
                "page": 1, "cs": 10, "ce": 380,
            },
            # §4 Payment Terms — part of the circular ring: references §9 and §12
            {
                "id": f"{_SEED_DOCUMENT_ID}:c4",
                "section_id": section_ids[4],
                "text": (
                    'Payment obligations under this Agreement are conditioned on '
                    'the data retention obligations set forth in Section 9 and '
                    'the termination procedures in Section 12.'
                ),
                "page": 2, "cs": 510, "ce": 720,
            },
            # §5.4 Acceptance — target of §7.2 explicit reference
            {
                "id": f"{_SEED_DOCUMENT_ID}:c5",
                "section_id": section_ids[5],
                "text": (
                    'Client shall provide written acceptance of each Deliverable '
                    'within ten (10) business days of receipt. Acceptance shall '
                    'not be unreasonably withheld or delayed.'
                ),
                "page": 2, "cs": 1010, "ce": 1260,
            },
            # §7.2 Invoicing — EXPLICITLY_REFERENCES §5.4; uses "Confidential Information"
            {
                "id": f"{_SEED_DOCUMENT_ID}:c7",
                "section_id": section_ids[7],
                "text": (
                    'Vendor shall invoice Client within thirty (30) days of '
                    'acceptance as set forth in Section 5.4. Invoices shall not '
                    'include Confidential Information. Sensitive Data must be '
                    'redacted from all invoices.'
                ),
                "page": 3, "cs": 1510, "ce": 1820,
            },
            # §9 Data Retention — part of circular ring: references §12 and §4
            {
                "id": f"{_SEED_DOCUMENT_ID}:c9",
                "section_id": section_ids[9],
                "text": (
                    'All data collected under this Agreement shall be retained '
                    'for a period of seven (7) years as required by Section 12. '
                    'Retention schedules are governed by the payment terms in Section 4.'
                ),
                "page": 3, "cs": 2010, "ce": 2300,
            },
            # §9 contradiction clause — contradicts §9 retention (retain-vs-delete)
            {
                "id": f"{_SEED_DOCUMENT_ID}:c9b",
                "section_id": section_ids[9],
                "text": (
                    'Upon termination, Vendor shall immediately delete all Client '
                    'data and shall not retain any copies of data beyond thirty '
                    '(30) days of the termination date.'
                ),
                "page": 3, "cs": 2310, "ce": 2490,
            },
            # §12 Termination — part of circular ring: references §4
            {
                "id": f"{_SEED_DOCUMENT_ID}:c12",
                "section_id": section_ids[12],
                "text": (
                    'Either party may terminate this Agreement for convenience '
                    'upon thirty (30) days written notice, provided that all '
                    'payment obligations under Section 4 have been fulfilled.'
                ),
                "page": 4, "cs": 2510, "ce": 2780,
            },
        ]

        for c in clauses_data:
            db.add(ClauseRecord(
                id=c["id"],
                document_id=_SEED_DOCUMENT_ID,
                section_id=c["section_id"],
                text=c["text"],
                page=c["page"],
                char_start=c["cs"],
                char_end=c["ce"],
                taxonomy_labels=[],
                extraction_confidence=1.0,
                is_table=False,
                flags=[],
            ))

        db.commit()
        print(f"[seed_p2] Done. document_id={_SEED_DOCUMENT_ID}")
        print(f"[seed_p2] Inserted {len(clauses_data)} clauses and {len(sections)} sections.")
        print()
        print("Next step — run P2 analysis:")
        print(f"  curl -X POST http://localhost:8000/api/v1/documents/{_SEED_DOCUMENT_ID}/dependencies")

    except Exception as exc:
        db.rollback()
        print(f"[seed_p2] ERROR: {exc}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
