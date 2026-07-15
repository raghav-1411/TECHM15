"""
Citation & evidence grounding for Findings and ProposedRedlines.

The ONLY module allowed to set ``Finding.grounding_verified`` /
``ProposedRedline.grounding_verified`` (see the invariant comments in
``app/db/models.py``, ``app/agents/compliance_agent.py``, and
``app/agents/redline_agent.py``). Verification is deterministic string
matching against the anchored ``ClauseRecord`` — never an LLM call — so a
citation is a factual claim ("this text is really at this offset"), not a
semantic judgment.

Never raises on bad/missing input (scoped refusal): a citation that can't be
verified is recorded as unverified with a reason, not silently dropped or
hallucinated as valid.
"""
from __future__ import annotations

import re
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Citation, ClauseRecord, Finding, ProposedRedline, SectionRecord
from app.schemas.citation import CitationResponse

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def verify_finding(finding_id: str, db: Session) -> Citation:
    """Verify a Finding's clause span is anchored to real, in-bounds text."""
    finding = db.get(Finding, finding_id)
    clause = db.get(ClauseRecord, finding.clause_id) if finding else None

    verified = False
    reason: Optional[str] = "clause span invalid or clause missing"
    if clause is not None and 0 <= clause.char_start < clause.char_end <= len(clause.text):
        verified = True
        reason = None

    citation = _upsert_citation(
        db,
        citation_id=f"{finding_id}:cite",
        finding_id=finding_id,
        redline_id=None,
        clause_id=clause.id if clause is not None else (finding.clause_id if finding else ""),
        verified=verified,
        mismatch_reason=reason,
    )

    if finding is not None:
        finding.grounding_verified = verified

    db.flush()
    return citation


def verify_redline(redline_id: str, db: Session) -> Citation:
    """Verify a ProposedRedline's original_text is really present in its target clause."""
    redline = db.get(ProposedRedline, redline_id)
    clause = db.get(ClauseRecord, redline.target_clause_id) if redline else None

    verified = False
    reason: Optional[str] = "target clause missing"
    if redline is not None and clause is not None:
        clause_norm = _normalize(clause.text)
        original_norm = _normalize(redline.original_text)
        if original_norm and original_norm in clause_norm:
            span = redline.quoted_span
            if span is None:
                verified = True
                reason = None
            else:
                quoted = clause.text[span.get("char_start", 0):span.get("char_end", 0)]
                if _normalize(quoted) == original_norm:
                    verified = True
                    reason = None
                else:
                    reason = "quoted_span does not match original_text"
        else:
            reason = "original_text no longer found in clause"

    citation = _upsert_citation(
        db,
        citation_id=f"{redline_id}:cite",
        finding_id=None,
        redline_id=redline_id,
        clause_id=clause.id if clause is not None else (redline.target_clause_id if redline else ""),
        verified=verified,
        mismatch_reason=reason,
    )

    if redline is not None:
        redline.grounding_verified = verified

    db.flush()
    return citation


def resolve_citation(kind: str, obj_id: str, db: Session) -> Optional[CitationResponse]:
    """Resolve a finding/redline/clause id to its full evidence payload."""
    clause: Optional[ClauseRecord] = None
    grounding_verified = False
    mismatch_reason: Optional[str] = None

    if kind == "clause":
        clause = db.get(ClauseRecord, obj_id)
        grounding_verified = True  # a raw clause is its own ground truth
    elif kind == "finding":
        finding = db.get(Finding, obj_id)
        if finding is None:
            return None
        clause = db.get(ClauseRecord, finding.clause_id)
        grounding_verified = finding.grounding_verified
        citation = db.execute(
            select(Citation).where(Citation.finding_id == obj_id)
        ).scalar_one_or_none()
        mismatch_reason = citation.mismatch_reason if citation else None
    elif kind == "redline":
        redline = db.get(ProposedRedline, obj_id)
        if redline is None:
            return None
        clause = db.get(ClauseRecord, redline.target_clause_id)
        grounding_verified = redline.grounding_verified
        citation = db.execute(
            select(Citation).where(Citation.redline_id == obj_id)
        ).scalar_one_or_none()
        mismatch_reason = citation.mismatch_reason if citation else None
    else:
        return None

    if clause is None:
        return None

    return CitationResponse(
        clause_id=clause.id,
        document_id=clause.document_id,
        page=clause.page,
        char_start=clause.char_start,
        char_end=clause.char_end,
        text=clause.text,
        section_breadcrumb=_section_breadcrumb(clause.section_id, db),
        grounding_verified=grounding_verified,
        mismatch_reason=mismatch_reason,
    )


def _section_breadcrumb(section_id: Optional[str], db: Session) -> List[str]:
    """Walk SectionRecord.parent_section_id up to the root, root-first."""
    breadcrumb: List[str] = []
    seen = set()
    current_id = section_id
    while current_id and current_id not in seen:
        seen.add(current_id)
        section = db.get(SectionRecord, current_id)
        if section is None:
            break
        if section.heading:
            breadcrumb.append(section.heading)
        current_id = section.parent_section_id
    breadcrumb.reverse()
    return breadcrumb


def _upsert_citation(
    db: Session,
    *,
    citation_id: str,
    finding_id: Optional[str],
    redline_id: Optional[str],
    clause_id: str,
    verified: bool,
    mismatch_reason: Optional[str],
) -> Citation:
    row = db.get(Citation, citation_id)
    if row is None:
        row = Citation(id=citation_id, finding_id=finding_id, redline_id=redline_id, clause_id=clause_id)
        db.add(row)
    row.clause_id = clause_id
    row.verified = verified
    row.mismatch_reason = mismatch_reason
    return row
