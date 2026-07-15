"""
P4: Legal Playbook Alignment API router.

Routes:
  POST /api/v1/playbooks                          → 201 {playbook_id, version, rule_count}
  POST /api/v1/documents/{id}/compliance          → 202 {run_id, status}
  GET  /api/v1/documents/{id}/compliance          → 200 ComplianceReport
  GET  /api/v1/documents/{id}/approvals           → 200 ApprovalsResponse
  POST /api/v1/approvals/{id}/route               → 200 ApprovalDecisionResponse

Feature-flag guard: all routes return HTTP 501 when ENABLE_P4_COMPLIANCE=false.
Error envelope: {"error": {"code", "type", "message"}}

INVARIANT: never sets Finding.grounding_verified (citation_agent only).
INVARIANT: severity and confidence/extraction_confidence stay separate fields.
"""
from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker, Session

from app.config import get_settings
from app.constants import ComplianceStatus, ReviewActionState, Severity
from app.db.clients import get_neo4j_driver, get_qdrant_client
from app.db.models import (
    ClauseRecord,
    Document,
    Finding,
    Playbook,
    PlaybookRule,
    ReviewAction,
)
from app.schemas.compliance import (
    ApprovalDecision,
    ApprovalDecisionResponse,
    ApprovalsResponse,
    ApprovalTask,
    ComplianceFinding,
    ComplianceReport,
    ComplianceRunRequest,
    ComplianceRunResponse,
    ComplianceSummary,
    PlaybookCreated,
    PlaybookIn,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["compliance"])


# ── DB session dependency ────────────────────────────────────────────────────

def _get_db_session() -> Session:
    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    )
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return SessionLocal()


# ── Feature-flag guard ────────────────────────────────────────────────────────

def _require_p4_enabled() -> None:
    settings = get_settings()
    if not settings.ENABLE_P4_COMPLIANCE:
        raise HTTPException(
            status_code=501,
            detail={
                "error": {
                    "code": "P4_DISABLED",
                    "type": "not_implemented",
                    "message": (
                        "Legal playbook alignment (P4) is not enabled. "
                        "Set ENABLE_P4_COMPLIANCE=true to enable."
                    ),
                }
            },
        )


def _get_document_or_404(document_id: str, db: Session) -> Document:
    doc = db.execute(select(Document).where(Document.id == document_id)).scalar_one_or_none()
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


# ── POST /playbooks ───────────────────────────────────────────────────────────

@router.post("/playbooks", status_code=201, response_model=PlaybookCreated)
def register_playbook(body: PlaybookIn) -> PlaybookCreated:
    """
    Register/version a playbook.

    - ``201`` → {playbook_id, version, rule_count}
    - ``400`` invalid severity (validated at the schema layer → 422 in practice)
    - ``409`` version conflict (same name + version already registered)
    - ``501`` P4 disabled
    """
    _require_p4_enabled()

    db = _get_db_session()
    try:
        existing = db.execute(
            select(Playbook).where(
                Playbook.name == body.name, Playbook.version == body.version
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "PLAYBOOK_VERSION_CONFLICT",
                        "type": "conflict",
                        "message": f"Playbook '{body.name}' v{body.version} already exists.",
                    }
                },
            )

        playbook_id = str(uuid.uuid4())
        playbook = Playbook(id=playbook_id, name=body.name, version=body.version, active=True)
        db.add(playbook)

        for rule_in in body.rules:
            db.add(
                PlaybookRule(
                    id=f"{playbook_id}:{rule_in.rule_key}",
                    playbook_id=playbook_id,
                    rule_key=rule_in.rule_key,
                    category=rule_in.category,
                    statement=rule_in.statement,
                    preferred_language=rule_in.preferred_language,
                    severity=rule_in.severity,
                    mandatory=rule_in.mandatory,
                    approver_role=rule_in.approver_role,
                    version=body.version,
                )
            )

        db.commit()
        logger.info("Registered playbook %s v%d with %d rules", playbook_id, body.version, len(body.rules))

        return PlaybookCreated(playbook_id=playbook_id, version=body.version, rule_count=len(body.rules))
    finally:
        db.close()


# ── POST /documents/{id}/compliance ──────────────────────────────────────────

@router.post("/documents/{document_id}/compliance", status_code=202)
def trigger_compliance_run(
    document_id: str, body: ComplianceRunRequest = ComplianceRunRequest()
) -> ComplianceRunResponse:
    """
    Trigger a compliance run (async).

    - ``202`` → {run_id, status: "queued"}
    - ``404`` unknown document
    - ``409`` P1 clauses not ready
    - ``501`` P4 disabled
    """
    _require_p4_enabled()

    db = _get_db_session()
    try:
        _get_document_or_404(document_id, db)

        has_clauses = db.execute(
            select(ClauseRecord.id).where(ClauseRecord.document_id == document_id).limit(1)
        ).scalar_one_or_none()
        if has_clauses is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "P1_NOT_READY",
                        "type": "precondition_failed",
                        "message": "Document has no extracted clauses (P1 not complete).",
                    }
                },
            )

        playbook_id = body.playbook_id
        version = body.version
        if playbook_id is None:
            active = db.execute(
                select(Playbook).where(Playbook.active == True)  # noqa: E712
                .order_by(Playbook.version.desc())
                .limit(1)
            ).scalar_one_or_none()
            if active is None:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": {
                            "code": "NO_ACTIVE_PLAYBOOK",
                            "type": "precondition_failed",
                            "message": "No playbook_id given and no active playbook registered.",
                        }
                    },
                )
            playbook_id, version = active.id, active.version
        elif version is None:
            latest = db.execute(
                select(Playbook)
                .where(Playbook.id == playbook_id)
                .order_by(Playbook.version.desc())
                .limit(1)
            ).scalar_one_or_none()
            if latest is None:
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error": {
                            "code": "PLAYBOOK_NOT_FOUND",
                            "type": "not_found",
                            "message": f"Playbook '{playbook_id}' not found.",
                        }
                    },
                )
            version = latest.version

        run_id = str(uuid.uuid4())

        try:
            from app.workers import run_compliance_evaluation  # type: ignore[import]
            run_compliance_evaluation.delay(
                document_id=document_id, playbook_id=playbook_id, playbook_version=version
            )
            logger.info("Enqueued P4 compliance task %s for document %s", run_id, document_id)
        except ImportError:
            logger.warning("Celery P4 worker not found; running synchronously for %s", document_id)
            _run_compliance_sync(document_id, playbook_id, version, db)

        return ComplianceRunResponse(run_id=run_id, status="queued")
    finally:
        db.close()


def _run_compliance_sync(document_id: str, playbook_id: str, version: int, db: Session) -> None:
    from app.agents.compliance_agent import ComplianceEvaluator

    evaluator = ComplianceEvaluator()
    try:
        evaluator.run(
            document_id=document_id,
            db=db,
            playbook_id=playbook_id,
            playbook_version=version,
            qdrant_client=get_qdrant_client(),
            driver=get_neo4j_driver(),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise


# ── GET /documents/{id}/compliance ───────────────────────────────────────────

@router.get("/documents/{document_id}/compliance")
def get_compliance_report(document_id: str) -> ComplianceReport:
    """
    Fetch the structured compliance report.

    - ``200`` ComplianceReport (each finding carries severity and
      extraction_confidence/confidence as SEPARATE fields)
    - ``404`` no run for document
    - ``501`` P4 disabled
    """
    _require_p4_enabled()

    db = _get_db_session()
    try:
        _get_document_or_404(document_id, db)

        rows = (
            db.execute(
                select(Finding, ClauseRecord)
                .join(ClauseRecord, Finding.clause_id == ClauseRecord.id)
                .where(ClauseRecord.document_id == document_id, Finding.status.is_not(None))
            )
            .all()
        )
        if not rows:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "NO_COMPLIANCE_RUN",
                        "type": "not_found",
                        "message": f"No compliance run found for document '{document_id}'.",
                    }
                },
            )

        findings = [
            ComplianceFinding(
                id=f.id,
                clause_id=f.clause_id,
                rule_id=f.rule_id,
                status=f.status,
                severity=f.severity,
                extraction_confidence=_clause.extraction_confidence,
                risk_level=f.risk_level,
                risk_category=f.risk_category,
                confidence=f.confidence,
                nli_label=f.nli_label,
                unfair_labels=f.unfair_labels or [],
                condition_clause_id=f.condition_clause_id,
                effective_source=f.effective_source,
                grounding_verified=f.grounding_verified,
            )
            for f, _clause in rows
        ]

        summary = ComplianceSummary(
            compliant=sum(1 for f in findings if f.status == ComplianceStatus.COMPLIANT.value),
            deviating=sum(1 for f in findings if f.status == ComplianceStatus.DEVIATING.value),
            violating=sum(1 for f in findings if f.status == ComplianceStatus.VIOLATING.value),
            conditional=sum(1 for f in findings if f.status == ComplianceStatus.CONDITIONAL.value),
            no_rule=sum(1 for f in findings if f.status == ComplianceStatus.NO_RULE.value),
            unevaluable=sum(1 for f in findings if f.status == ComplianceStatus.UNEVALUABLE.value),
        )

        first = findings[0]
        return ComplianceReport(
            document_id=document_id,
            playbook_id=rows[0][0].playbook_id,
            playbook_version=rows[0][0].playbook_version,
            findings=findings,
            summary=summary,
        )
    finally:
        db.close()


# ── GET /documents/{id}/approvals ────────────────────────────────────────────

@router.get("/documents/{document_id}/approvals")
def list_approvals(document_id: str) -> ApprovalsResponse:
    """List approval-routing tasks for a document's findings."""
    _require_p4_enabled()

    db = _get_db_session()
    try:
        _get_document_or_404(document_id, db)

        rows = (
            db.execute(
                select(ReviewAction, Finding)
                .join(Finding, ReviewAction.finding_id == Finding.id)
                .join(ClauseRecord, Finding.clause_id == ClauseRecord.id)
                .where(
                    ClauseRecord.document_id == document_id,
                    ReviewAction.state.is_not(None),
                )
            )
            .all()
        )

        return ApprovalsResponse(
            approvals=[
                ApprovalTask(
                    id=ra.id,
                    finding_id=ra.finding_id,
                    rule_id=ra.rule_id,
                    approver_role=ra.approver_role or "unassigned",
                    state=ra.state,
                )
                for ra, _finding in rows
            ]
        )
    finally:
        db.close()


# ── POST /approvals/{id}/route ───────────────────────────────────────────────

@router.post("/approvals/{approval_id}/route")
def route_approval(approval_id: str, body: ApprovalDecision) -> ApprovalDecisionResponse:
    """
    Record an approver decision.

    - ``200`` {approval_id, state}
    - ``403`` caller is not the resolved approver
    - ``404`` unknown approval
    - ``409`` already decided
    - ``501`` P4 disabled
    """
    _require_p4_enabled()

    db = _get_db_session()
    try:
        row = db.get(ReviewAction, approval_id)
        if row is None or row.state is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "APPROVAL_NOT_FOUND",
                        "type": "not_found",
                        "message": f"Approval '{approval_id}' not found.",
                    }
                },
            )

        if row.state in (ReviewActionState.APPROVED.value, ReviewActionState.REJECTED.value):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": {
                        "code": "APPROVAL_ALREADY_DECIDED",
                        "type": "conflict",
                        "message": f"Approval '{approval_id}' already decided: {row.state}.",
                    }
                },
            )

        if body.approver_role is not None and body.approver_role != row.approver_role:
            raise HTTPException(
                status_code=403,
                detail={
                    "error": {
                        "code": "NOT_RESOLVED_APPROVER",
                        "type": "forbidden",
                        "message": (
                            f"Caller role '{body.approver_role}' does not match "
                            f"resolved approver role '{row.approver_role}'."
                        ),
                    }
                },
            )

        decision_state = {
            "approve": ReviewActionState.APPROVED.value,
            "reject": ReviewActionState.REJECTED.value,
            "reassign": ReviewActionState.REASSIGNED.value,
        }[body.decision]

        row.state = decision_state
        row.decided_by = body.approver_role
        row.action = body.decision
        row.note = body.note

        from app.db.models import AuditEvent
        from app.utils.helpers import GENESIS_HASH, chain_hash

        last = db.execute(
            select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)
        ).scalar_one_or_none()
        prev_hash = last.chain_hash if last is not None else GENESIS_HASH
        payload = {
            "event": "P4_APPROVAL_DECIDED",
            "approval_id": approval_id,
            "decision": body.decision,
            "decided_by": body.approver_role,
        }
        audit = AuditEvent(
            event_type="P4_APPROVAL_DECIDED",
            actor_id=body.approver_role,
            payload=payload,
            chain_hash=chain_hash(prev_hash, payload),
        )
        db.add(audit)
        db.flush()
        row.audit_event_id = audit.id

        db.commit()

        return ApprovalDecisionResponse(approval_id=approval_id, state=row.state)
    finally:
        db.close()
