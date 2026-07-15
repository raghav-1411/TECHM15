"""
Pydantic I/O schemas for P5: Redline Suggestions.

Invariants enforced here:
  - ``grounding_verified`` is read-only from P5's perspective; set exclusively
    by ``citation_agent``.
  - ``nli_score`` (measurement) and the linked finding's ``severity`` (policy)
    are always SEPARATE — never combined into one score.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator

from app.constants import RedlineOperation, RedlineStatus


class QuotedSpan(BaseModel):
    page: int = Field(..., ge=1)
    char_start: int = Field(..., ge=0)
    char_end: int

    @field_validator("char_end")
    @classmethod
    def _validate_span(cls, v: int, info) -> int:
        char_start = info.data.get("char_start")
        if char_start is not None and v <= char_start:
            raise ValueError("char_end must be greater than char_start")
        return v


class RedlineOperationOut(BaseModel):
    """A single word-level edit operation, as synthesized in Stage 3."""
    operation: str  # RedlineOperation value
    original_text: str
    revised_text: str
    quoted_span: Optional[QuotedSpan] = None

    @field_validator("operation")
    @classmethod
    def _validate_operation(cls, v: str) -> str:
        valid = {o.value for o in RedlineOperation}
        if v not in valid:
            raise ValueError(f"operation must be one of {sorted(valid)}, got '{v}'")
        return v


class ProposedRedline(BaseModel):
    """A single persisted P5 proposed redline."""
    redline_id: str
    finding_id: str
    target_clause_id: str
    operation: str
    based_on_fallback: Optional[str] = None
    original_text: str
    revised_text: str
    quoted_span: Optional[QuotedSpan] = None
    nli_validated: bool = False
    nli_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    grounding_verified: bool = False  # read-only here; set only by citation_agent
    status: str  # RedlineStatus value


class RedlineGenerateRequest(BaseModel):
    """Request body for POST /findings/{finding_id}/redlines."""
    max_retries: Optional[int] = None
    async_: bool = Field(default=False, alias="async")

    model_config = {"populate_by_name": True}


class RedlineGenerateResponse(BaseModel):
    finding_id: str
    redlines: List[ProposedRedline] = Field(default_factory=list)
    job_id: Optional[str] = None
    status: str = "done"


class RedlineListResponse(BaseModel):
    redlines: List[ProposedRedline] = Field(default_factory=list)


class ReviewActionResponse(BaseModel):
    action_id: str
    redline_id: str
    status: str  # resulting RedlineStatus value ("ACCEPTED" or "REJECTED")
    chain_hash: str


class RedlineRejectRequest(BaseModel):
    actor: Optional[str] = None
    reason: Optional[str] = None
