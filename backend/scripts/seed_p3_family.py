"""
Seed script for P3: Cross-Document Alignment.

Creates a deterministic family for the happy-path + scoped-refusal + amendment-chain demo:

  - MSA: Master Service Agreement (base)
    - §9.1: Payment terms Net-30
    - §12:  Indemnification obligations
    - §7:   Data Protection requirements

  - SOW-1 (overrides §4.2 Net-90):
    - §4.2: "Notwithstanding Section 9.1 of the MSA, payment shall be Net-90."
    - Indemnification clause inheriting from MSA §12

  - SOW-2 (references MISSING "Exhibit C — Security Requirements"):
    - §4:   "All security requirements are specified in Exhibit C — Security Requirements."
    - §5:   "Audit logs per Exhibit C requirements."

  - Amendment No. 2 (modifies MSA §7, has effective date 2024-03-01):
    - §7:   "Data Protection terms supersede the base MSA §7 as of 2024-03-01."

  - Amendment No. 1 (modifies MSA §7, has effective date 2024-01-15 — superseded by No. 2):
    - §7:   "Data retention amended per Amendment No. 1 as of 2024-01-15."

Run: python scripts/seed_p3_family.py
Idempotent: re-running produces the same family (skips if already present).
"""
from __future__ import annotations

import hashlib
import sys
import os

# Add the backend directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import uuid
from datetime import datetime, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db.models import (
    Base,
    ClauseRecord,
    Document,
    DocumentFamily,
    FamilyMember,
)


def _make_id(seed: str) -> str:
    """Create a deterministic UUID from a seed string."""
    return str(uuid.UUID(hashlib.md5(seed.encode()).hexdigest()))


def main() -> None:
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    family_id = _make_id("p3-seed-family-v1")

    # ── Idempotency check ─────────────────────────────────────────────────────
    existing = db.get(DocumentFamily, family_id)
    if existing is not None:
        print(f"P3 seed family already present: {family_id}")
        db.close()
        return

    print("Creating P3 seed family...")

    # ── Documents ─────────────────────────────────────────────────────────────

    docs = {
        "msa": {
            "id": _make_id("p3-msa-doc"),
            "filename": "Master_Service_Agreement_v1.pdf",
            "doc_type": "MSA",
        },
        "sow1": {
            "id": _make_id("p3-sow1-doc"),
            "filename": "SOW_1_Cloud_Migration.pdf",
            "doc_type": "SOW",
        },
        "sow2": {
            "id": _make_id("p3-sow2-doc"),
            "filename": "SOW_2_Security_Project.pdf",
            "doc_type": "SOW",
        },
        "amend1": {
            "id": _make_id("p3-amendment1-doc"),
            "filename": "Amendment_No_1_DataProtection.pdf",
            "doc_type": "AMENDMENT",
        },
        "amend2": {
            "id": _make_id("p3-amendment2-doc"),
            "filename": "Amendment_No_2_DataProtection.pdf",
            "doc_type": "AMENDMENT",
        },
    }

    for key, doc_data in docs.items():
        existing_doc = db.get(Document, doc_data["id"])
        if existing_doc is None:
            db.add(Document(
                id=doc_data["id"],
                filename=doc_data["filename"],
                doc_type=doc_data["doc_type"],
                status="complete",
                content_hash=_make_id(f"hash-{doc_data['id']}"),
            ))

    # ── Clauses ───────────────────────────────────────────────────────────────

    clauses = [
        # MSA clauses
        {
            "id": _make_id("msa-clause-9-1"),
            "document_id": docs["msa"]["id"],
            "text": "Section 9.1 Payment Terms. Invoices shall be paid within thirty (30) days of the invoice date (Net-30). Late payments shall accrue interest at 1.5% per month.",
            "page": 9,
            "char_start": 0,
            "char_end": 180,
            "extraction_confidence": 0.95,
        },
        {
            "id": _make_id("msa-clause-12"),
            "document_id": docs["msa"]["id"],
            "text": "Section 12 Indemnification. Vendor shall defend, indemnify, and hold harmless Client and its affiliates against any third-party claims arising from Vendor's acts, omissions, or breach of this Agreement.",
            "page": 12,
            "char_start": 0,
            "char_end": 210,
            "extraction_confidence": 0.95,
        },
        {
            "id": _make_id("msa-clause-7"),
            "document_id": docs["msa"]["id"],
            "text": "Section 7 Data Protection. Vendor shall maintain all Client data in accordance with applicable data protection laws and shall not retain data beyond the term of this Agreement.",
            "page": 7,
            "char_start": 0,
            "char_end": 190,
            "extraction_confidence": 0.95,
        },
        # SOW-1 clauses
        {
            "id": _make_id("sow1-clause-4-2"),
            "document_id": docs["sow1"]["id"],
            "text": "Section 4.2 Payment Terms. Notwithstanding Section 9.1 of the Master Service Agreement, payment for services rendered under this Statement of Work shall be Net-90 from invoice receipt.",
            "page": 4,
            "char_start": 0,
            "char_end": 200,
            "extraction_confidence": 0.94,
        },
        {
            "id": _make_id("sow1-indemnification"),
            "document_id": docs["sow1"]["id"],
            "text": "Indemnification obligations under this SOW are as set forth in Section 12 of the Master Service Agreement and are incorporated herein by reference.",
            "page": 8,
            "char_start": 0,
            "char_end": 160,
            "extraction_confidence": 0.92,
        },
        # SOW-2 clauses (references MISSING Exhibit C)
        {
            "id": _make_id("sow2-clause-sec-4"),
            "document_id": docs["sow2"]["id"],
            "text": "Section 4 Security Requirements. All security requirements applicable to this project are specified in Exhibit C — Security Requirements, which is incorporated herein by reference.",
            "page": 4,
            "char_start": 0,
            "char_end": 195,
            "extraction_confidence": 0.93,
        },
        {
            "id": _make_id("sow2-clause-sec-5"),
            "document_id": docs["sow2"]["id"],
            "text": "Section 5 Audit Logs. Vendor shall maintain audit logs in the format and retention period specified in Exhibit C — Security Requirements.",
            "page": 5,
            "char_start": 0,
            "char_end": 155,
            "extraction_confidence": 0.91,
        },
        # Amendment No. 1 (older — superseded by No. 2)
        {
            "id": _make_id("amend1-clause-7"),
            "document_id": docs["amend1"]["id"],
            "text": "Amendment No. 1 to Section 7 of the Master Service Agreement (effective January 15, 2024). Data retention period is extended to 7 years for regulated data categories.",
            "page": 1,
            "char_start": 0,
            "char_end": 195,
            "extraction_confidence": 0.93,
        },
        # Amendment No. 2 (newer — supersedes No. 1)
        {
            "id": _make_id("amend2-clause-7"),
            "document_id": docs["amend2"]["id"],
            "text": "Amendment No. 2 to Section 7 of the Master Service Agreement (effective March 1, 2024). This Amendment supersedes Amendment No. 1 and restates the data protection terms in full.",
            "page": 1,
            "char_start": 0,
            "char_end": 210,
            "extraction_confidence": 0.94,
        },
    ]

    for clause_data in clauses:
        existing_clause = db.get(ClauseRecord, clause_data["id"])
        if existing_clause is None:
            db.add(ClauseRecord(
                id=clause_data["id"],
                document_id=clause_data["document_id"],
                text=clause_data["text"],
                page=clause_data["page"],
                char_start=clause_data["char_start"],
                char_end=len(clause_data["text"]),
                extraction_confidence=clause_data["extraction_confidence"],
                is_table=False,
            ))

    # ── Family + members ──────────────────────────────────────────────────────

    db.add(DocumentFamily(
        family_id=family_id,
        name="TechM Hackathon Demo Family (MSA + 2 SOWs + 2 Amendments)",
    ))

    for key, doc_data in docs.items():
        db.add(FamilyMember(family_id=family_id, document_id=doc_data["id"]))

    db.commit()
    db.close()

    print(f"P3 seed family created: {family_id}")
    print(f"  MSA:          {docs['msa']['id']}")
    print(f"  SOW-1:        {docs['sow1']['id']}")
    print(f"  SOW-2:        {docs['sow2']['id']}  (references MISSING Exhibit C)")
    print(f"  Amendment-1:  {docs['amend1']['id']}  (effective 2024-01-15, superseded)")
    print(f"  Amendment-2:  {docs['amend2']['id']}  (effective 2024-03-01, wins)")
    print()
    print("Run alignment:")
    print(f"  POST /api/v1/families/{family_id}/alignment")


if __name__ == "__main__":
    main()
