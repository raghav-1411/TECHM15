"""
Pydantic I/O schemas for citation & evidence grounding.

Invariant: ``grounding_verified``/``mismatch_reason`` here are read-only —
they reflect what ``app.agents.citation_agent`` already wrote to the
Citation ledger; this schema never drives a write.
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel


class CitationResponse(BaseModel):
    """Resolved evidence for a Finding, ProposedRedline, or ClauseRecord."""

    clause_id: str
    document_id: str
    page: int
    char_start: int
    char_end: int
    text: str
    section_breadcrumb: List[str]
    grounding_verified: bool
    mismatch_reason: Optional[str] = None
