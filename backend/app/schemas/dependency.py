"""
Pydantic schemas for P2: Clause Dependency Detection.

Contracts used by the API layer and the dependency resolver.

Invariants enforced by validators:
  - nli_score is separate from severity; it MUST NOT appear on any finding.
  - nli_label/nli_score are present only when resolution='nli'.
  - circular_ref is non-null only when edge_type='CONFLICTS_WITH'.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, field_validator, model_validator

from app.constants import ConflictType, NLILabel, P2EdgeType, Resolution, TargetKind


# ── Edge & term schemas ───────────────────────────────────────────────────────

class DependencyEdge(BaseModel):
    """A single dependency graph edge produced by the P2 resolver."""

    edge_id: str
    document_id: str
    edge_type: P2EdgeType
    source_clause_id: str
    target_id: str
    target_kind: TargetKind
    circular_ref: Optional[bool] = None
    nli_label: Optional[NLILabel] = None
    nli_score: Optional[float] = None
    resolution: Resolution

    @field_validator("nli_score")
    @classmethod
    def _score_in_range(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and not (0.0 <= v <= 1.0):
            raise ValueError(f"nli_score must be in [0.0, 1.0], got {v}")
        return v

    @model_validator(mode="after")
    def _check_nli_consistency(self) -> "DependencyEdge":
        if self.resolution == Resolution.NLI:
            if self.nli_label is None or self.nli_score is None:
                raise ValueError(
                    "nli_label and nli_score must be set when resolution='nli'"
                )
        else:
            if self.nli_label is not None or self.nli_score is not None:
                raise ValueError(
                    "nli_label and nli_score must be None when resolution='rule'"
                )
        return self

    @model_validator(mode="after")
    def _check_circular_ref(self) -> "DependencyEdge":
        if self.edge_type == P2EdgeType.CONFLICTS_WITH and self.circular_ref is None:
            raise ValueError(
                "circular_ref must be set (True or False) for CONFLICTS_WITH edges"
            )
        if self.edge_type != P2EdgeType.CONFLICTS_WITH and self.circular_ref is not None:
            raise ValueError(
                "circular_ref must be None for non-CONFLICTS_WITH edges"
            )
        return self


class DefinedTermRecord(BaseModel):
    """A single entry in the document's defined-term index."""

    term_id: str
    document_id: str
    term: str
    aliases: List[str] = []
    defining_clause_id: Optional[str] = None
    defined: bool
    duplicate: bool = False
    usage_clause_ids: List[str] = []


class ConflictReportRecord(BaseModel):
    """A single conflict detected during dependency analysis."""

    report_id: str
    document_id: str
    conflict_type: ConflictType
    clause_ids: List[str] = []
    edge_ids: List[str] = []
    nli_label: Optional[NLILabel] = None
    nli_score: Optional[float] = None
    detail: Optional[Dict[str, Any]] = None

    @field_validator("nli_score")
    @classmethod
    def _score_in_range(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and not (0.0 <= v <= 1.0):
            raise ValueError(f"nli_score must be in [0.0, 1.0], got {v}")
        return v


# ── API response schemas ──────────────────────────────────────────────────────

class GraphNode(BaseModel):
    """A node summary in the dependency graph response."""
    id: str
    kind: str  # "clause" | "section" | "term"
    label: Optional[str] = None  # heading / term text for display


class DependencyGraphResponse(BaseModel):
    """Response for GET /documents/{id}/dependencies."""
    nodes: List[GraphNode]
    edges: List[DependencyEdge]
    is_dag: bool


class ConflictsResponse(BaseModel):
    """Response for GET /documents/{id}/conflicts."""
    conflicts: List[ConflictReportRecord]


class DefinedTermsResponse(BaseModel):
    """Response for GET /documents/{id}/defined-terms."""
    terms: List[DefinedTermRecord]


# ── Request schemas ───────────────────────────────────────────────────────────

class TriggerDependencyRequest(BaseModel):
    """Body for POST /documents/{id}/dependencies."""
    force: bool = False
    nli_backend: Optional[str] = None  # "local" | "claude" | null (inherit from settings)

    @field_validator("nli_backend")
    @classmethod
    def _valid_backend(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in {"local", "claude"}:
            raise ValueError(f"nli_backend must be 'local', 'claude', or null; got '{v}'")
        return v


class TriggerDependencyResponse(BaseModel):
    """202 response for POST /documents/{id}/dependencies."""
    task_id: str
    status: str = "queued"
