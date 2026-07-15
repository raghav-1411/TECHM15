"""
Pydantic schemas for Document entities (P1 — Clause Detection & Classification).

IngestRequest   — multipart upload metadata
IngestResponse  — immediate 202 reply after upload
DocumentContext — context.json content (evidence gaps, warnings)
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class IngestRequest(BaseModel):
    """Optional metadata that accompanies a document upload."""
    doc_type: Optional[str] = Field(
        None,
        description="Hint for document type (MSA | SOW | NDA | …); optional",
    )


class IngestResponse(BaseModel):
    """Immediate 202 response after a successful document upload."""
    document_id: str = Field(..., description="Server-assigned document identifier")
    status: str = Field(
        ...,
        description="Initial processing status (always 'processing' on 202)",
    )


class EvidenceGap(BaseModel):
    """Records a single evidence gap discovered during ingestion."""
    reason: str = Field(..., description="Human-readable explanation of the gap")
    document_id: Optional[str] = Field(
        None,
        description="Related document_id if the gap is cross-document",
    )


class LowConfidenceEntry(BaseModel):
    """A clause that was classified below the low-confidence threshold."""
    clause_id: str
    top_label: Optional[str] = None
    top_confidence: Optional[float] = None


class DocumentContext(BaseModel):
    """
    context.json — enriched metadata written alongside the Clause Store.

    Consumers:
      - ``GET /api/v1/documents/{id}/context``
      - citation_agent / risk_agent in P2+
    """
    document_id: str
    status: str = Field(..., description="Final document status after ingestion")

    # Evidence gaps (scoped refusal — missing exhibits, no-text-layer, …)
    evidence_gaps: List[EvidenceGap] = Field(default_factory=list)

    # Low-confidence clauses
    low_confidence: List[LowConfidenceEntry] = Field(default_factory=list)

    # Counts
    unclassified_count: int = Field(
        0,
        description="Clauses that fell below P1_LABEL_THRESHOLD on all labels",
    )
    total_clauses: int = Field(0, description="Total clauses persisted")

    # Warnings
    partial_ingestion_warning: Optional[str] = Field(
        None,
        description="Set when ≥1 clause was rejected by the persistence gate",
    )
