"""
P3: Cross-Document Alignment API router.

Routes:
  POST   /api/v1/families                           → 201 {family_id}
  POST   /api/v1/families/{family_id}/alignment     → 202 {task_id}
  GET    /api/v1/families/{family_id}/alignment     → 200 AlignmentGraphResponse
  GET    /api/v1/families/{family_id}/evidence-gaps → 200 EvidenceGapsResponse

Feature-flag guard: all routes return HTTP 501 when
P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=false.

Error envelope: {"error": {"code", "type", "message"}}
"""
from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.clients import get_qdrant_client, get_neo4j_driver
from app.db.models import (
    AlignmentEdge,
    Document,
    DocumentFamily,
    DocumentRoleLabel,
    EvidenceGap,
    FamilyMember,
    PriorityResolution,
)
from app.schemas.family import (
    AlignmentEdgeSchema,
    AlignmentGraphResponse,
    EvidenceGapSchema,
    EvidenceGapsResponse,
    FamilyCreate,
    FamilyCreated,
    PriorityResolutionSchema,
    RoleLabel,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["families"])


# ── DB session dependency ────────────────────────────────────────────────────

def _get_db() -> Session:
    """Yield a SQLAlchemy session using the configured database."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    )
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ── Feature-flag guard ────────────────────────────────────────────────────────

def _require_p3_enabled() -> None:
    """Raise HTTP 501 when P3 is disabled."""
    settings = get_settings()
    if not settings.P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED:
        raise HTTPException(
            status_code=501,
            detail={
                "error": {
                    "code": "P3_DISABLED",
                    "type": "not_implemented",
                    "message": (
                        "Cross-document alignment (P3) is not enabled. "
                        "Set P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=true to enable."
                    ),
                }
            },
        )


# ── POST /families ────────────────────────────────────────────────────────────

@router.post("/families", status_code=201, response_model=FamilyCreated)
def create_family(
    body: FamilyCreate,
    db: Session = Depends(_get_db),
) -> FamilyCreated:
    """
    Create a new document family.

    Validates that all document_ids refer to known documents.
    Returns 201 with family_id on success.
    Returns 422 on invalid body (empty document_ids, missing name).
    Returns 404 if any document_id is unknown.
    Returns 501 if P3 is disabled.
    """
    _require_p3_enabled()

    # Validate all document IDs exist
    for doc_id in body.document_ids:
        doc = db.get(Document, doc_id)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "DOCUMENT_NOT_FOUND",
                        "type": "not_found",
                        "message": f"Document not found: {doc_id}",
                    }
                },
            )

    family_id = str(uuid.uuid4())
    family = DocumentFamily(family_id=family_id, name=body.name)
    db.add(family)

    for doc_id in body.document_ids:
        db.add(FamilyMember(family_id=family_id, document_id=doc_id))

    db.commit()
    logger.info("Created family %s with %d members", family_id, len(body.document_ids))

    return FamilyCreated(family_id=family_id)


# ── POST /families/{family_id}/alignment ─────────────────────────────────────

@router.post("/families/{family_id}/alignment", status_code=202)
def trigger_alignment(
    family_id: str,
    db: Session = Depends(_get_db),
) -> dict:
    """
    Enqueue an alignment run for the family.

    Returns 202 {task_id} immediately; the alignment runs asynchronously.
    Returns 404 if the family is not found.
    Returns 501 if P3 is disabled.
    """
    _require_p3_enabled()

    family = db.get(DocumentFamily, family_id)
    if family is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "FAMILY_NOT_FOUND",
                    "type": "not_found",
                    "message": f"Family not found: {family_id}",
                }
            },
        )

    # Enqueue Celery task
    try:
        from app.workers import celery_app

        task = celery_app.send_task(
            "lexguard.run_alignment",
            args=[family_id],
            kwargs={},
        )
        task_id = task.id
        logger.info("Enqueued alignment task %s for family %s", task_id, family_id)
    except Exception as exc:
        logger.warning(
            "Celery unavailable; running alignment synchronously for family %s: %s",
            family_id,
            exc,
        )
        # Graceful degradation: run synchronously (for dev without Redis)
        from app.compare.msa_vs_sow import CrossDocAligner

        aligner = CrossDocAligner()
        qdrant_client = get_qdrant_client()
        neo4j_driver = get_neo4j_driver()

        try:
            result = aligner.run(
                family_id=family_id,
                db=db,
                driver=neo4j_driver,
                qdrant_client=qdrant_client,
            )
            db.commit()
            task_id = result.run_id
        except Exception as run_exc:
            db.rollback()
            logger.error("Synchronous alignment failed for family %s: %s", family_id, run_exc)
            raise HTTPException(
                status_code=503,
                detail={
                    "error": {
                        "code": "ALIGNMENT_FAILED",
                        "type": "service_unavailable",
                        "message": str(run_exc),
                    }
                },
            )

    return {"task_id": task_id, "family_id": family_id}


# ── GET /families/{family_id}/alignment ──────────────────────────────────────

@router.get("/families/{family_id}/alignment", response_model=AlignmentGraphResponse)
def get_alignment(
    family_id: str,
    db: Session = Depends(_get_db),
) -> AlignmentGraphResponse:
    """
    Get the alignment graph for a family.

    Returns 200 AlignmentGraphResponse (with partial=true if the completeness
    gate failed for a subgraph).
    Returns 409 with {reason:"completeness_gate_failed", evidence_gaps_url} when
    a blocking gate failure prevents the full alignment from being served.
    Returns 404 if the family is not found.
    Returns 501 if P3 is disabled.
    """
    _require_p3_enabled()

    family = db.get(DocumentFamily, family_id)
    if family is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "FAMILY_NOT_FOUND",
                    "type": "not_found",
                    "message": f"Family not found: {family_id}",
                }
            },
        )

    run_id = family.run_id

    # Check for evidence gaps (blocking gate failure)
    gaps_rows = (
        db.execute(
            select(EvidenceGap).where(EvidenceGap.family_id == family_id)
        )
        .scalars()
        .all()
    )
    gaps = [
        EvidenceGapSchema(
            gap_id=g.gap_id,
            family_id=g.family_id,
            run_id=g.run_id,
            missing_document_ref=g.missing_document_ref,
            referencing_clause_id=g.referencing_clause_id,
            dependent_clause_ids=g.dependent_clause_ids or [],
            status=g.status,
        )
        for g in gaps_rows
    ]

    # Load alignment edges
    edges_rows = (
        db.execute(
            select(AlignmentEdge).where(AlignmentEdge.run_id == run_id)
        )
        .scalars()
        .all()
    ) if run_id else []

    edges = [
        AlignmentEdgeSchema(
            edge_id=e.edge_id,
            run_id=e.run_id,
            edge_type=e.edge_type,
            source_clause_id=e.source_clause_id,
            target_clause_id=e.target_clause_id,
            source_document_id=e.source_document_id,
            target_document_id=e.target_document_id,
            priority=e.priority,
            nli_label=e.nli_label,
            nli_score=e.nli_score,
            lexical_trigger=e.lexical_trigger,
        )
        for e in edges_rows
    ]

    # Load role labels
    role_rows = (
        db.execute(
            select(DocumentRoleLabel).where(DocumentRoleLabel.family_id == family_id)
        )
        .scalars()
        .all()
    )
    roles = [
        RoleLabel(
            document_id=r.document_id,
            family_id=r.family_id,
            role=r.role,
            confidence=r.confidence,
            signals=r.signals,
            needs_human_confirmation=r.needs_human_confirmation,
            amendment_effective_date=r.amendment_effective_date,
        )
        for r in role_rows
    ]

    # Load priority resolutions
    priority_rows = (
        db.execute(
            select(PriorityResolution).where(PriorityResolution.run_id == run_id)
        )
        .scalars()
        .all()
    ) if run_id else []

    priorities = [
        PriorityResolutionSchema(
            resolution_id=r.resolution_id,
            run_id=r.run_id,
            winning_clause_id=r.winning_clause_id,
            superseded_clause_id=r.superseded_clause_id,
            rule_applied=r.rule_applied,
            priority=r.priority,
            rationale=r.rationale,
        )
        for r in priority_rows
    ]

    # Determine partial vs blocking
    if gaps and not edges:
        # Blocking gate failure — no edges at all. Returned flat (not nested
        # under "detail") so callers can read `reason` directly off the body.
        return JSONResponse(
            status_code=409,
            content={
                "reason": "completeness_gate_failed",
                "evidence_gaps_url": f"/api/v1/families/{family_id}/evidence-gaps",
                "gap_count": len(gaps),
            },
        )

    partial = bool(gaps)  # has gaps but also has some edges

    return AlignmentGraphResponse(
        family_id=family_id,
        run_id=run_id,
        roles=roles,
        edges=edges,
        priorities=priorities,
        partial=partial,
        warnings=[],
    )


# ── GET /families/{family_id}/evidence-gaps ───────────────────────────────────

@router.get("/families/{family_id}/evidence-gaps", response_model=EvidenceGapsResponse)
def get_evidence_gaps(
    family_id: str,
    db: Session = Depends(_get_db),
) -> EvidenceGapsResponse:
    """
    List evidence gaps for a family.

    Returns 200 with the list of EvidenceGap records.
    Each gap has missing_document_ref (verbatim), dependent_clause_ids (complete),
    and status=UNEVALUABLE.
    Returns 404 if the family is not found.
    Returns 501 if P3 is disabled.
    """
    _require_p3_enabled()

    family = db.get(DocumentFamily, family_id)
    if family is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "FAMILY_NOT_FOUND",
                    "type": "not_found",
                    "message": f"Family not found: {family_id}",
                }
            },
        )

    gaps_rows = (
        db.execute(
            select(EvidenceGap).where(EvidenceGap.family_id == family_id)
        )
        .scalars()
        .all()
    )

    gaps = [
        EvidenceGapSchema(
            gap_id=g.gap_id,
            family_id=g.family_id,
            run_id=g.run_id,
            missing_document_ref=g.missing_document_ref,
            referencing_clause_id=g.referencing_clause_id,
            dependent_clause_ids=g.dependent_clause_ids or [],
            status=g.status,
        )
        for g in gaps_rows
    ]

    return EvidenceGapsResponse(family_id=family_id, gaps=gaps)
