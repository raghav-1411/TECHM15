"""
P5: Redline Suggestions API router.

Routes:
  POST /api/v1/findings/{finding_id}/redlines                 → 200/202 RedlineGenerateResponse
  GET  /api/v1/findings/{finding_id}/redlines                 → 200 RedlineListResponse
  POST /api/v1/redlines/{redline_id}/accept                   → 200 ReviewActionResponse
  POST /api/v1/redlines/{redline_id}/reject                   → 200 ReviewActionResponse
  GET  /api/v1/findings/{finding_id}/redlines/export           → 200 track-changes/json export

Feature-flag guard: all routes return HTTP 501 when P5_REDLINE_ENABLED=false.
Error envelope: {"error": {"code", "type", "message"}}

INVARIANT: never sets ProposedRedline.grounding_verified (citation_agent only).
INVARIANT: severity (on the linked Finding) and nli_score stay separate fields.
"""
from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker, Session

from app.config import get_settings
from app.constants import RedlineStatus, ReviewActionType
from app.db.clients import get_neo4j_driver, get_qdrant_client
from app.db.models import AuditEvent, ClauseRecord, Finding, ProposedRedline, ReviewAction
from app.schemas.redline import (
    ProposedRedline as ProposedRedlineSchema,
    QuotedSpan,
    RedlineGenerateRequest,
    RedlineGenerateResponse,
    RedlineListResponse,
    RedlineRejectRequest,
    ReviewActionResponse,
)
from app.utils.helpers import GENESIS_HASH, chain_hash

logger = logging.getLogger(__name__)

router = APIRouter(tags=["redlines"])

_ACCEPTABLE_FOR_ACCEPT = {RedlineStatus.VALIDATED.value, RedlineStatus.REJECTED.value}


def _get_db_session() -> Session:
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    )
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return SessionLocal()


def _require_p5_enabled() -> None:
    if not get_settings().P5_REDLINE_ENABLED:
        raise HTTPException(
            status_code=501,
            detail={
                "error": {
                    "code": "P5_DISABLED",
                    "type": "not_implemented",
                    "message": "Redline suggestions (P5) is not enabled. Set P5_REDLINE_ENABLED=true.",
                }
            },
        )


def _get_finding_or_404(finding_id: str, db: Session) -> Finding:
    finding = db.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "FINDING_NOT_FOUND", "type": "not_found",
                              "message": f"Finding '{finding_id}' not found."}},
        )
    return finding


def _to_schema(row: ProposedRedline) -> ProposedRedlineSchema:
    return ProposedRedlineSchema(
        redline_id=row.redline_id,
        finding_id=row.finding_id,
        target_clause_id=row.target_clause_id,
        operation=row.operation,
        based_on_fallback=row.based_on_fallback,
        original_text=row.original_text,
        revised_text=row.revised_text,
        quoted_span=QuotedSpan(**row.quoted_span) if row.quoted_span else None,
        nli_validated=row.nli_validated,
        nli_score=row.nli_score,
        grounding_verified=row.grounding_verified,
        status=row.status,
    )


# ── POST /findings/{finding_id}/redlines ─────────────────────────────────────

@router.post("/findings/{finding_id}/redlines")
def generate_redlines(
    finding_id: str, body: RedlineGenerateRequest = RedlineGenerateRequest()
) -> RedlineGenerateResponse:
    _require_p5_enabled()

    db = _get_db_session()
    try:
        finding = _get_finding_or_404(finding_id, db)

        if finding.status not in ("VIOLATING", "DEVIATING"):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "FINDING_NOT_ACTIONABLE",
                        "type": "conflict",
                        "message": f"Finding '{finding_id}' has status '{finding.status}', "
                                   "expected VIOLATING or DEVIATING.",
                    }
                },
            )

        clause = db.get(ClauseRecord, finding.clause_id)
        if clause is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": {
                        "code": "GOVERNING_CLAUSE_MISSING",
                        "type": "unprocessable_entity",
                        "message": "No P3 governing clause / P1 spans available for this finding.",
                    }
                },
            )

        if body.async_:
            job_id = str(uuid.uuid4())
            try:
                from app.workers import run_redline_generation  # type: ignore[import]
                run_redline_generation.delay(
                    finding_id=finding_id, max_retries=body.max_retries
                )
                logger.info("Enqueued P5 redline task %s for finding %s", job_id, finding_id)
            except ImportError:
                logger.warning("Celery P5 worker not found; running synchronously for %s", finding_id)
                rows = _run_redline_sync(finding_id, body.max_retries, db)
                return RedlineGenerateResponse(
                    finding_id=finding_id,
                    redlines=[_to_schema(r) for r in rows],
                    job_id=job_id,
                    status="done",
                )
            return RedlineGenerateResponse(finding_id=finding_id, redlines=[], job_id=job_id, status="queued")

        rows = _run_redline_sync(finding_id, body.max_retries, db)
        return RedlineGenerateResponse(
            finding_id=finding_id, redlines=[_to_schema(r) for r in rows], status="done"
        )
    finally:
        db.close()


def _run_redline_sync(finding_id: str, max_retries: Optional[int], db: Session):
    from app.agents.redline_agent import RedlineGenerator

    generator = RedlineGenerator()
    try:
        rows = generator.generate(
            finding_id=finding_id,
            db=db,
            max_retries=max_retries,
            qdrant_client=get_qdrant_client(),
            driver=get_neo4j_driver(),
        )
        db.commit()
        return rows
    except Exception:
        db.rollback()
        raise


# ── GET /findings/{finding_id}/redlines ──────────────────────────────────────

@router.get("/findings/{finding_id}/redlines")
def list_redlines(finding_id: str) -> RedlineListResponse:
    _require_p5_enabled()

    db = _get_db_session()
    try:
        _get_finding_or_404(finding_id, db)
        rows = db.execute(
            select(ProposedRedline).where(ProposedRedline.finding_id == finding_id)
        ).scalars().all()
        return RedlineListResponse(redlines=[_to_schema(r) for r in rows])
    finally:
        db.close()


# ── POST /redlines/{redline_id}/accept ───────────────────────────────────────

def _last_audit_hash(db: Session) -> str:
    last = db.execute(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)).scalar_one_or_none()
    return last.chain_hash if last is not None else GENESIS_HASH


def _get_redline_or_404(redline_id: str, db: Session) -> ProposedRedline:
    row = db.get(ProposedRedline, redline_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "REDLINE_NOT_FOUND", "type": "not_found",
                              "message": f"Redline '{redline_id}' not found."}},
        )
    return row


def _append_review_action(
    db: Session, row: ProposedRedline, action: str, actor: Optional[str], reason: Optional[str]
) -> ReviewAction:
    prev_hash = _last_audit_hash(db)
    payload = {
        "event": f"P5_REDLINE_{action.upper()}ED",
        "redline_id": row.redline_id,
        "finding_id": row.finding_id,
        "actor": actor,
        "reason": reason,
    }
    audit = AuditEvent(
        event_type=f"P5_REDLINE_{action.upper()}ED",
        actor_id=actor,
        payload=payload,
        chain_hash=chain_hash(prev_hash, payload),
    )
    db.add(audit)
    db.flush()

    review_action = ReviewAction(
        id=str(uuid.uuid4()),
        finding_id=row.finding_id,
        redline_id=row.redline_id,
        actor_id=actor,
        action=action,
        reason=reason,
        audit_event_id=audit.id,
    )
    db.add(review_action)
    db.flush()
    return review_action


@router.post("/redlines/{redline_id}/accept")
def accept_redline(redline_id: str, body: Optional[dict] = None) -> ReviewActionResponse:
    _require_p5_enabled()
    actor = (body or {}).get("actor") if body else None

    db = _get_db_session()
    try:
        row = _get_redline_or_404(redline_id, db)

        if row.status == RedlineStatus.ACCEPTED.value:
            raise HTTPException(
                status_code=409,
                detail={"error": {"code": "REDLINE_ALREADY_DECIDED", "type": "conflict",
                                   "message": f"Redline '{redline_id}' already accepted."}},
            )
        if row.status not in _ACCEPTABLE_FOR_ACCEPT:
            raise HTTPException(
                status_code=409,
                detail={"error": {"code": "REDLINE_NOT_VALIDATED", "type": "conflict",
                                   "message": f"Redline '{redline_id}' has status '{row.status}', "
                                              "expected VALIDATED."}},
            )
        if not row.grounding_verified:
            raise HTTPException(
                status_code=422,
                detail={"error": {"code": "REDLINE_NOT_GROUNDED", "type": "unprocessable_entity",
                                   "message": f"Redline '{redline_id}' is not grounding-verified."}},
            )

        review_action = _append_review_action(
            db, row, ReviewActionType.ACCEPT.value, actor, reason=None
        )
        row.status = RedlineStatus.ACCEPTED.value
        db.commit()

        return ReviewActionResponse(
            action_id=review_action.id,
            redline_id=row.redline_id,
            status=row.status,
            chain_hash=_last_audit_hash(db),
        )
    finally:
        db.close()


# ── POST /redlines/{redline_id}/reject ───────────────────────────────────────

@router.post("/redlines/{redline_id}/reject")
def reject_redline(redline_id: str, body: RedlineRejectRequest = RedlineRejectRequest()) -> ReviewActionResponse:
    _require_p5_enabled()

    db = _get_db_session()
    try:
        row = _get_redline_or_404(redline_id, db)

        if row.status == RedlineStatus.ACCEPTED.value:
            raise HTTPException(
                status_code=409,
                detail={"error": {"code": "REDLINE_ALREADY_DECIDED", "type": "conflict",
                                   "message": f"Redline '{redline_id}' already accepted; cannot reject."}},
            )

        review_action = _append_review_action(
            db, row, ReviewActionType.REJECT.value, body.actor, body.reason
        )
        row.status = RedlineStatus.REJECTED.value
        db.commit()

        return ReviewActionResponse(
            action_id=review_action.id,
            redline_id=row.redline_id,
            status=row.status,
            chain_hash=_last_audit_hash(db),
        )
    finally:
        db.close()


# ── GET /findings/{finding_id}/redlines/export ───────────────────────────────

@router.get("/findings/{finding_id}/redlines/export")
def export_redlines(finding_id: str, format: str = Query(default="json")) -> dict:
    _require_p5_enabled()

    db = _get_db_session()
    try:
        _get_finding_or_404(finding_id, db)
        settings = get_settings()

        rows = db.execute(
            select(ProposedRedline).where(ProposedRedline.finding_id == finding_id)
        ).scalars().all()
        if not rows:
            raise HTTPException(
                status_code=404,
                detail={"error": {"code": "NO_REDLINES", "type": "not_found",
                                   "message": f"No redlines found for finding '{finding_id}'."}},
            )

        not_ready = [
            r for r in rows
            if r.status not in (RedlineStatus.VALIDATED.value, RedlineStatus.ACCEPTED.value)
            or (settings.P5_EXPORT_REQUIRE_GROUNDING and not r.grounding_verified)
        ]
        if not_ready:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "REDLINES_NOT_EXPORT_READY",
                        "type": "conflict",
                        "message": "One or more redlines are not VALIDATED/ACCEPTED and grounded.",
                    }
                },
            )

        if format == "track_changes":
            document_lines = [
                f"[{r.operation.upper()}] '{r.original_text}' -> '{r.revised_text}'" for r in rows
            ]
            return {"finding_id": finding_id, "format": "track_changes", "document": "\n".join(document_lines)}

        return {"finding_id": finding_id, "format": "json", "redlines": [_to_schema(r).model_dump() for r in rows]}
    finally:
        db.close()
