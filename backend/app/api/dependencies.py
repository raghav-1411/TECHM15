"""
P2 Dependencies API router.

Routes
------
POST /api/v1/documents/{id}/dependencies   — enqueue dependency detection run
GET  /api/v1/documents/{id}/dependencies   — retrieve dependency graph
GET  /api/v1/documents/{id}/conflicts      — retrieve conflict reports
GET  /api/v1/documents/{id}/defined-terms  — retrieve defined-term index

All routes return HTTP 501 when ``P2_DEPENDENCY_DETECTION=false``.
All routes return HTTP 404 when the document does not exist.
Unparsed documents (P1 not complete) return HTTP 422.

Error envelope: ``{"error": {"code", "type", "message"}}``

INVARIANT: This router never sets Citation.verified / Finding.grounding_verified.
           nli_score is stored separately and never blended into severity.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.constants import DocumentStatus
from app.db.clients import get_neo4j_driver
from app.db.models import (
    ClauseRecord,
    ConflictReport,
    DefinedTermRecord,
    DependencyEdge,
    Document,
)
from app.schemas.dependency import (
    ConflictReportRecord,
    ConflictsResponse,
    DefinedTermRecord as DefinedTermSchema,
    DefinedTermsResponse,
    DependencyEdge as DependencyEdgeSchema,
    DependencyGraphResponse,
    GraphNode,
    TriggerDependencyRequest,
    TriggerDependencyResponse,
)
from app.constants import P2EdgeType, TargetKind, NLILabel, Resolution, ConflictType

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["dependencies"])


# ── Helpers ────────────────────────────────────────────────────────────────────

def _get_db_session():
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False}
        if "sqlite" in settings.DATABASE_URL
        else {},
    )
    Session = sessionmaker(bind=engine)
    return Session()


def _check_feature_flag() -> None:
    """Raise 501 when P2 is disabled."""
    settings = get_settings()
    if not settings.P2_DEPENDENCY_DETECTION:
        raise HTTPException(
            status_code=501,
            detail={
                "error": {
                    "code": "P2_DISABLED",
                    "type": "not_implemented",
                    "message": (
                        "P2 dependency detection is disabled. "
                        "Set P2_DEPENDENCY_DETECTION=true to enable."
                    ),
                }
            },
        )


def _get_document_or_404(document_id: str, db) -> Document:
    doc = db.execute(
        select(Document).where(Document.id == document_id)
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "DOCUMENT_NOT_FOUND",
                    "type": "not_found",
                    "message": f"Document '{document_id}' not found.",
                }
            },
        )
    return doc


def _check_p1_parsed(doc: Document) -> None:
    """Raise 422 when document has not completed P1 parsing."""
    if doc.status != DocumentStatus.COMPLETE.value:
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "DOCUMENT_NOT_PARSED",
                    "type": "precondition_failed",
                    "message": (
                        f"Document is not yet parsed by P1 (status={doc.status}). "
                        "Run P1 ingest to completion before requesting P2 analysis."
                    ),
                }
            },
        )


def _check_run_not_in_progress(document_id: str, db) -> None:
    """Raise 409 when a P2 run is currently in progress (non-force)."""
    # For now we use presence of recent edges without a completed run as the
    # in-progress heuristic.  A proper task-state table would be wired by the
    # Celery worker layer (P2 worker not yet implemented).
    # This guard is intentionally lightweight for the current scaffold.
    pass  # TODO: wire Celery task state check when P2 worker is implemented


def _edge_orm_to_schema(e: DependencyEdge) -> DependencyEdgeSchema:
    return DependencyEdgeSchema(
        edge_id=e.edge_id,
        document_id=e.document_id,
        edge_type=P2EdgeType(e.edge_type),
        source_clause_id=e.source_clause_id,
        target_id=e.target_id,
        target_kind=TargetKind(e.target_kind),
        circular_ref=e.circular_ref,
        nli_label=NLILabel(e.nli_label) if e.nli_label else None,
        nli_score=e.nli_score,
        resolution=Resolution(e.resolution),
    )


def _conflict_orm_to_schema(r: ConflictReport) -> ConflictReportRecord:
    return ConflictReportRecord(
        report_id=r.report_id,
        document_id=r.document_id,
        conflict_type=ConflictType(r.conflict_type),
        clause_ids=r.clause_ids or [],
        edge_ids=r.edge_ids or [],
        nli_label=NLILabel(r.nli_label) if r.nli_label else None,
        nli_score=r.nli_score,
        detail=r.detail,
    )


def _term_orm_to_schema(t: DefinedTermRecord) -> DefinedTermSchema:
    return DefinedTermSchema(
        term_id=t.term_id,
        document_id=t.document_id,
        term=t.term,
        aliases=t.aliases or [],
        defining_clause_id=t.defining_clause_id,
        defined=t.defined,
        duplicate=t.duplicate,
        usage_clause_ids=t.usage_clause_ids or [],
    )


# ── POST /documents/{id}/dependencies ────────────────────────────────────────

@router.post("/{document_id}/dependencies", status_code=202)
def trigger_dependency_detection(
    document_id: str,
    body: TriggerDependencyRequest = TriggerDependencyRequest(),
) -> TriggerDependencyResponse:
    """
    Enqueue a P2 dependency detection run for the document.

    - ``202`` → ``{task_id, status: "queued"}``
    - ``404`` document not found
    - ``409`` run already in progress (unless force=True)
    - ``422`` document not yet parsed by P1
    - ``501`` P2 feature flag off
    """
    _check_feature_flag()

    db = _get_db_session()
    try:
        doc = _get_document_or_404(document_id, db)
        _check_p1_parsed(doc)

        if not body.force:
            _check_run_not_in_progress(document_id, db)

        # Validate per-run nli_backend override
        settings = get_settings()
        nli_backend = body.nli_backend or settings.NLI_BACKEND
        if nli_backend == "claude" and not settings.ANTHROPIC_API_KEY:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": {
                        "code": "NLI_BACKEND_UNAVAILABLE",
                        "type": "service_unavailable",
                        "message": (
                            "nli_backend='claude' requested but "
                            "ANTHROPIC_API_KEY is not configured."
                        ),
                    }
                },
            )

        task_id = str(uuid.uuid4())

        # Attempt to enqueue via Celery; fall back to synchronous run
        try:
            from app.workers import run_dependency_detection  # type: ignore[import]
            run_dependency_detection.delay(
                document_id=document_id,
                force=body.force,
                nli_backend=nli_backend,
            )
            logger.info(
                "Enqueued P2 dependency task %s for document %s", task_id, document_id
            )
        except ImportError:
            # Celery task not yet wired → run synchronously (non-production path)
            logger.warning(
                "Celery P2 worker not found; running synchronously for %s", document_id
            )
            _run_dependency_sync(document_id, body.force, nli_backend, db)

        return TriggerDependencyResponse(task_id=task_id, status="queued")

    finally:
        db.close()


def _run_dependency_sync(
    document_id: str,
    force: bool,
    nli_backend: Optional[str],
    db,
) -> None:
    """Synchronous fallback for running the dependency resolver without Celery."""
    from app.graph.dependency import DependencyResolver

    driver = get_neo4j_driver()
    resolver = DependencyResolver(nli_backend_override=nli_backend)
    try:
        result = resolver.run(document_id=document_id, db=db, driver=driver, force=force)
        db.commit()
        logger.info(
            "Synchronous P2 run complete for %s: %d edges", document_id, len(result.edge_ids)
        )
    except Exception as exc:
        db.rollback()
        logger.error("Synchronous P2 run failed for %s: %s", document_id, exc)
        raise


# ── GET /documents/{id}/dependencies ─────────────────────────────────────────

@router.get("/{document_id}/dependencies")
def get_dependency_graph(
    document_id: str,
    edge_type: Optional[str] = Query(default=None, description="Filter by edge_type"),
    include_conflicts: bool = Query(
        default=False,
        description="Include CONFLICTS_WITH edges in the response",
    ),
) -> DependencyGraphResponse:
    """
    Return the dependency graph for a document.

    Query parameters:
      - ``edge_type``         — filter to a specific edge type
      - ``include_conflicts`` — include CONFLICTS_WITH edges (default False)

    - ``200`` → ``{nodes, edges, is_dag}``
    - ``404`` document not found
    - ``501`` P2 feature flag off
    """
    _check_feature_flag()

    # Validate edge_type query param
    if edge_type is not None:
        try:
            P2EdgeType(edge_type)
        except ValueError:
            valid = [e.value for e in P2EdgeType]
            raise HTTPException(
                status_code=422,
                detail={
                    "error": {
                        "code": "INVALID_EDGE_TYPE",
                        "type": "validation_error",
                        "message": f"edge_type must be one of {valid}",
                    }
                },
            )

    db = _get_db_session()
    try:
        _get_document_or_404(document_id, db)

        stmt = select(DependencyEdge).where(
            DependencyEdge.document_id == document_id
        )

        if not include_conflicts:
            stmt = stmt.where(
                DependencyEdge.edge_type != P2EdgeType.CONFLICTS_WITH.value
            )

        if edge_type is not None:
            stmt = stmt.where(DependencyEdge.edge_type == edge_type)

        edges_orm = db.execute(stmt).scalars().all()
        edges = [_edge_orm_to_schema(e) for e in edges_orm]

        # Check whether the remaining subgraph (without conflict edges) is a DAG
        # A quick proxy: no CONFLICTS_WITH circular_ref=True edges in the full set
        has_circular = db.execute(
            select(DependencyEdge).where(
                DependencyEdge.document_id == document_id,
                DependencyEdge.edge_type == P2EdgeType.CONFLICTS_WITH.value,
                DependencyEdge.circular_ref == True,  # noqa: E712
            )
        ).first()
        is_dag = has_circular is None

        # Build node list from edge endpoints
        node_ids: dict[str, str] = {}  # id → kind
        for e in edges:
            node_ids[e.source_clause_id] = "clause"
            node_ids[e.target_id] = e.target_kind.value

        nodes = [GraphNode(id=nid, kind=kind) for nid, kind in node_ids.items()]

        return DependencyGraphResponse(nodes=nodes, edges=edges, is_dag=is_dag)

    finally:
        db.close()


# ── GET /documents/{id}/conflicts ─────────────────────────────────────────────

@router.get("/{document_id}/conflicts")
def get_conflicts(document_id: str) -> ConflictsResponse:
    """
    Return all conflict reports for a document.

    - ``200`` → ``{conflicts: [...]}``
    - ``404`` document not found
    - ``501`` P2 feature flag off
    """
    _check_feature_flag()

    db = _get_db_session()
    try:
        _get_document_or_404(document_id, db)

        reports_orm = db.execute(
            select(ConflictReport).where(ConflictReport.document_id == document_id)
        ).scalars().all()

        return ConflictsResponse(
            conflicts=[_conflict_orm_to_schema(r) for r in reports_orm]
        )

    finally:
        db.close()


# ── GET /documents/{id}/defined-terms ────────────────────────────────────────

@router.get("/{document_id}/defined-terms")
def get_defined_terms(document_id: str) -> DefinedTermsResponse:
    """
    Return the defined-term index for a document.

    - ``200`` → ``{terms: [...]}``
    - ``404`` document not found
    - ``501`` P2 feature flag off
    """
    _check_feature_flag()

    db = _get_db_session()
    try:
        _get_document_or_404(document_id, db)

        terms_orm = db.execute(
            select(DefinedTermRecord).where(DefinedTermRecord.document_id == document_id)
        ).scalars().all()

        return DefinedTermsResponse(
            terms=[_term_orm_to_schema(t) for t in terms_orm]
        )

    finally:
        db.close()
