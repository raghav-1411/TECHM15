"""
Pydantic schemas for Clause entities.

Invariant enforced here:
  - Every clause span must carry `page`, `char_start`, `char_end`.
  - `char_end > char_start` (non-empty span).
  - `page >= 1` (1-indexed).
  - `extraction_confidence` in [0.0, 1.0].
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


class TaxonomyLabel(BaseModel):
    """A single taxonomy classification with its confidence score."""
    category: str = Field(..., description="Taxonomy category name")
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Classification confidence in [0.0, 1.0]",
    )


class ClauseSpan(BaseModel):
    """Verifiable character-level span within a document page."""
    page: int = Field(..., ge=1, description="1-indexed page number")
    char_start: int = Field(..., ge=0, description="Inclusive character offset from document start")
    char_end: int = Field(..., description="Exclusive character offset from document start")

    @model_validator(mode="after")
    def _span_is_non_empty(self) -> "ClauseSpan":
        if self.char_end <= self.char_start:
            raise ValueError(
                f"char_end ({self.char_end}) must be greater than char_start ({self.char_start})"
            )
        return self


class Clause(BaseModel):
    """
    Canonical clause representation shared across all pipelines.

    Citation invariant: every Clause carries machine-verifiable span data
    (page, char_start, char_end) so the citation gate can string-match
    LLM-quoted text against source offsets without relying on LLM recall.
    """
    id: str = Field(..., description="Globally unique clause identifier (UUID or stable hash)")
    document_id: str = Field(..., description="Parent document identifier")
    section_id: Optional[str] = Field(None, description="Parent section identifier, if known")

    text: str = Field(..., min_length=1, description="Verbatim clause text")

    # Span (invariant: non-empty, page >= 1)
    page: int = Field(..., ge=1, description="1-indexed page number")
    char_start: int = Field(..., ge=0, description="Inclusive char offset from document start")
    char_end: int = Field(..., description="Exclusive char offset from document start")

    # Confidence scores (never blended with Severity)
    extraction_confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Model confidence in clause boundary detection, separate from risk severity",
    )

    # Taxonomy (set by P1; empty list is valid before classification)
    taxonomy_labels: List[TaxonomyLabel] = Field(
        default_factory=list,
        description="Taxonomy labels assigned by P1 (reserved — empty before P1 runs)",
    )

    # P1 additions
    is_table: bool = Field(
        default=False,
        description="True when this clause originates from a structured table cell",
    )
    flags: List[str] = Field(
        default_factory=list,
        description="P1 classifier flags (low_confidence, unclassified, …)",
    )

    # Optional embedding reference (set after Qdrant upsert)
    embedding_id: Optional[str] = Field(
        None,
        description="Qdrant point ID (equals clause id after upsert)",
    )

    # Extra fields passed through without validation (future-proofing)
    extra: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Unstructured extension data; not interpreted by core logic",
    )

    @model_validator(mode="after")
    def _span_is_non_empty(self) -> "Clause":
        if self.char_end <= self.char_start:
            raise ValueError(
                f"char_end ({self.char_end}) must be greater than char_start ({self.char_start})"
            )
        return self

    def span(self) -> ClauseSpan:
        """Return the span as a ClauseSpan object."""
        return ClauseSpan(page=self.page, char_start=self.char_start, char_end=self.char_end)
