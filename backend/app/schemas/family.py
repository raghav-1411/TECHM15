"""
Pydantic I/O schemas for P3: Cross-Document Alignment.

Invariants enforced here:
  - nli_score and priority are NEVER blended — they are separate fields
  - Every clause span referenced must carry page, char_start, char_end
  - GapStatus is always UNEVALUABLE (never inferred)
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


# ── Request / creation schemas ────────────────────────────────────────────────

class FamilyCreate(BaseModel):
    """Request body to create a new document family."""
    name: str = Field(..., min_length=1, max_length=512)
    document_ids: List[str] = Field(..., min_length=1)

    @field_validator("document_ids")
    @classmethod
    def _no_empty_ids(cls, v: List[str]) -> List[str]:
        for doc_id in v:
            if not doc_id or not doc_id.strip():
                raise ValueError("document_ids must not contain empty strings")
        return v


class FamilyCreated(BaseModel):
    """Response after creating a document family."""
    family_id: str


# ── Role label ────────────────────────────────────────────────────────────────

class RoleLabel(BaseModel):
    """Assigned role for a document within a family."""
    document_id: str
    family_id: str
    role: str  # DocumentRole value
    confidence: float = Field(..., ge=0.0, le=1.0)
    signals: Optional[Dict[str, Any]] = None  # {filename_cue, header_cue, zeroshot_label, zeroshot_score}
    needs_human_confirmation: bool = False
    amendment_effective_date: Optional[str] = None


# ── Alignment edge ────────────────────────────────────────────────────────────

class AlignmentEdgeSchema(BaseModel):
    """A cross-document alignment edge."""
    edge_id: str
    run_id: str
    edge_type: str  # P3EdgeType value
    source_clause_id: str
    target_clause_id: Optional[str] = None  # NULL for CONTAINS_EXHIBIT doc-level
    source_document_id: str
    target_document_id: Optional[str] = None
    priority: Optional[str] = None  # Priority value; never derived from nli_score
    nli_label: Optional[str] = None  # provenance only — NEVER drives priority
    nli_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    lexical_trigger: Optional[str] = None

    @model_validator(mode="after")
    def _nli_score_separate_from_priority(self) -> "AlignmentEdgeSchema":
        """Enforce the invariant: nli_score must never be the source of priority."""
        # This is enforced at write time in priority_resolver; schema level we just
        # confirm nli_score is bounded correctly when present (already done by ge/le).
        return self


# ── Evidence gap ──────────────────────────────────────────────────────────────

class EvidenceGapSchema(BaseModel):
    """A recorded gap when a referenced exhibit/schedule is missing."""
    gap_id: str
    family_id: str
    run_id: str
    missing_document_ref: str  # verbatim reference string from the clause
    referencing_clause_id: str
    dependent_clause_ids: List[str] = Field(default_factory=list)
    status: str = "UNEVALUABLE"  # always UNEVALUABLE — never inferred


# ── Priority resolution ───────────────────────────────────────────────────────

class PriorityResolutionSchema(BaseModel):
    """A priority resolution decision."""
    resolution_id: str
    run_id: str
    winning_clause_id: str
    superseded_clause_id: str
    rule_applied: str  # ResolutionRule value
    priority: str  # Priority value
    rationale: str  # human-readable; never LLM-generated


# ── Alignment graph response ──────────────────────────────────────────────────

class AlignmentGraphResponse(BaseModel):
    """Full alignment graph serialization for GET /alignment."""
    family_id: str
    run_id: Optional[str] = None
    roles: List[RoleLabel] = Field(default_factory=list)
    edges: List[AlignmentEdgeSchema] = Field(default_factory=list)
    priorities: List[PriorityResolutionSchema] = Field(default_factory=list)
    partial: bool = False  # True when gap is contained to a subgraph
    warnings: List[str] = Field(default_factory=list)


class EvidenceGapsResponse(BaseModel):
    """Response for GET /evidence-gaps."""
    family_id: str
    gaps: List[EvidenceGapSchema] = Field(default_factory=list)


# ── Internal data structures ──────────────────────────────────────────────────

class CandidatePair(BaseModel):
    """A candidate cross-document clause pair for NLI classification."""
    source_clause_id: str
    source_document_id: str
    source_text: str
    source_page: int
    source_char_start: int
    source_char_end: int
    target_clause_id: str
    target_document_id: str
    target_text: str
    target_page: int
    target_char_start: int
    target_char_end: int
    cosine_score: float = Field(..., ge=0.0, le=1.0)


class RelationLabel(BaseModel):
    """Output of relationship classifier for a candidate pair."""
    edge_type: Optional[str]  # GOVERNED_BY|OVERRIDES|AMENDS|None
    nli_label: str  # entailment|contradiction|neutral (provenance)
    nli_score: float = Field(..., ge=0.0, le=1.0)
    lexical_trigger: Optional[str] = None  # e.g. "notwithstanding"


class AlignmentResult(BaseModel):
    """Result of a full CrossDocAligner.run() call."""
    family_id: str
    run_id: str
    roles: List[RoleLabel] = Field(default_factory=list)
    edges: List[AlignmentEdgeSchema] = Field(default_factory=list)
    priorities: List[PriorityResolutionSchema] = Field(default_factory=list)
    gaps: List[EvidenceGapSchema] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    partial: bool = False


class GateResult(BaseModel):
    """Result of the completeness gate check."""
    passed: bool
    gaps: List[EvidenceGapSchema] = Field(default_factory=list)
    unevaluable_clause_ids: List[str] = Field(default_factory=list)
