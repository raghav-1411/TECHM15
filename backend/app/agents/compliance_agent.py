"""
Compliance evaluator for P4: Legal Playbook Alignment.

``ComplianceEvaluator.run(document_id, db, playbook, ...) -> ComplianceRunResult``

Five-stage pipeline (spec `.claude/specs/05-p4-legal-playbook-alignment.md`):
  Stage 1 — Playbook-rule retrieval  (risk_engine/retrieval.py)
  Stage 2 — Compliance classification (shared NLI service)
  Stage 3 — Deterministic risk tagging (risk_engine/scoring.py)
  Stage 4 — Unfair-ToS screening      (risk_engine/unfair_tos.py)
  Stage 5 — Approval routing          (review_actions + hash-chained audit_events)

INVARIANT: This module NEVER calls the LLM API directly (routes through the
shared NLI service, which itself routes through app.llm.gemini when needed).
INVARIANT: This module NEVER sets Finding.grounding_verified (citation_agent only).
INVARIANT: Always evaluates the P3 EFFECTIVE governing clause, never a
superseded one.  Missing referenced docs → UNEVALUABLE, never inferred.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents import citation_agent
from app.config import get_settings
from app.constants import ComplianceStatus, ReviewActionState
from app.db.models import (
    ClauseRecord,
    ConflictReport,
    Document,
    EvidenceGap,
    FamilyMember,
    Finding,
    Playbook,
    PlaybookRule,
    PriorityResolution,
    ReviewAction,
)
from app.risk_engine import retrieval as rule_retrieval
from app.risk_engine import scoring as risk_scoring
from app.risk_engine import unfair_tos
from app.schemas.compliance import ApprovalTask, ComplianceFinding, ComplianceRunResult
from app.services.nli import get_nli_service
from app.utils.helpers import GENESIS_HASH, chain_hash

logger = logging.getLogger(__name__)


@dataclass
class _ClauseContext:
    id: str
    text: str
    category: Optional[str]
    extraction_confidence: float
    effective_source: str


class ComplianceEvaluator:
    """Orchestrates P4 compliance evaluation for a single document."""

    def run(
        self,
        document_id: str,
        db: Session,
        playbook_id: str,
        playbook_version: int,
        qdrant_client: Optional[Any] = None,
        driver: Optional[Any] = None,
    ) -> ComplianceRunResult:
        settings = get_settings()

        doc = db.get(Document, document_id)
        if doc is None:
            raise ValueError(f"Document not found: {document_id}")

        rules_orm = (
            db.execute(
                select(PlaybookRule).where(
                    PlaybookRule.playbook_id == playbook_id,
                    PlaybookRule.version == playbook_version,
                )
            )
            .scalars()
            .all()
        )
        rules = [
            {
                "id": r.id,
                "category": r.category,
                "statement": r.statement,
                "severity": r.severity,
                "mandatory": r.mandatory,
                "approver_role": r.approver_role,
            }
            for r in rules_orm
        ]
        rules_by_id = {r["id"]: r for r in rules}

        clauses = self._resolve_effective_clauses(document_id, db)
        unevaluable_ids = self._unevaluable_clause_ids(document_id, db)
        conditional_ids = self._unmet_condition_clause_ids(document_id, db)

        findings: List[ComplianceFinding] = []
        approvals: List[ApprovalTask] = []

        for clause in clauses:
            if clause.id in unevaluable_ids:
                finding = self._persist_finding(
                    db=db,
                    clause=clause,
                    rule=None,
                    status=ComplianceStatus.UNEVALUABLE.value,
                    risk_tag=None,
                    nli_result=None,
                    unfair_labels=[],
                    condition_clause_id=None,
                    playbook_id=playbook_id,
                    playbook_version=playbook_version,
                )
                findings.append(finding)
                continue

            condition_clause_id = conditional_ids.get(clause.id)
            condition_met = condition_clause_id is None

            unfair_labels: List[str] = []
            if settings.UNFAIR_TOS_SCREENING:
                unfair_labels = unfair_tos.screen(clause.text)

            retrieved = rule_retrieval.retrieve_governing_rule(
                clause_text=clause.text,
                category=clause.category,
                rules=rules,
                qdrant_client=qdrant_client,
            )

            if retrieved is None:
                finding = self._persist_finding(
                    db=db,
                    clause=clause,
                    rule=None,
                    status=ComplianceStatus.NO_RULE.value,
                    risk_tag=None,
                    nli_result=None,
                    unfair_labels=unfair_labels,
                    condition_clause_id=None,
                    playbook_id=playbook_id,
                    playbook_version=playbook_version,
                )
                findings.append(finding)
                continue

            rule = rules_by_id[retrieved.rule_id]

            nli = get_nli_service()
            nli_result = nli.nli(premise=clause.text, hypothesis=rule["statement"])

            risk_tag = risk_scoring.score(
                nli_label=nli_result["label"],
                rule_severity=rule["severity"],
                mandatory=rule["mandatory"],
                rule_category=rule["category"],
                condition_met=condition_met,
                condition_clause_id=condition_clause_id,
            )

            finding = self._persist_finding(
                db=db,
                clause=clause,
                rule=rule,
                status=risk_tag.status,
                risk_tag=risk_tag,
                nli_result=nli_result,
                unfair_labels=unfair_labels,
                condition_clause_id=condition_clause_id,
                playbook_id=playbook_id,
                playbook_version=playbook_version,
            )
            findings.append(finding)

            # Stage 5 — approval routing for mandatory-constraint violations
            if risk_tag.status == ComplianceStatus.VIOLATING.value and rule["mandatory"]:
                approval = self._route_for_approval(db=db, finding=finding, rule=rule)
                approvals.append(approval)

        db.flush()

        if settings.USE_NEO4J and driver is not None:
            self._write_neo4j_edges(findings, rules_by_id, driver)

        logger.info(
            "P4 compliance run complete: document=%s playbook=%s v%d findings=%d approvals=%d",
            document_id, playbook_id, playbook_version, len(findings), len(approvals),
        )

        return ComplianceRunResult(
            document_id=document_id,
            playbook_id=playbook_id,
            playbook_version=playbook_version,
            findings=findings,
            approvals=approvals,
        )

    # ── Clause resolution helpers ────────────────────────────────────────────

    def _resolve_effective_clauses(self, document_id: str, db: Session) -> List[_ClauseContext]:
        """
        Return the clauses of ``document_id`` to evaluate, excluding any that
        a P3 PriorityResolution has marked as superseded.
        """
        clause_rows = (
            db.execute(select(ClauseRecord).where(ClauseRecord.document_id == document_id))
            .scalars()
            .all()
        )
        clause_ids = [c.id for c in clause_rows]
        if not clause_ids:
            return []

        superseded_ids: Set[str] = set(
            db.execute(
                select(PriorityResolution.superseded_clause_id).where(
                    PriorityResolution.superseded_clause_id.in_(clause_ids)
                )
            )
            .scalars()
            .all()
        )
        winning_resolutions = {
            row.winning_clause_id: row.rule_applied
            for row in db.execute(
                select(PriorityResolution).where(
                    PriorityResolution.winning_clause_id.in_(clause_ids)
                )
            ).scalars()
        }

        contexts: List[_ClauseContext] = []
        for c in clause_rows:
            if c.id in superseded_ids:
                continue  # superseded — the winning clause is evaluated instead
            top_category = None
            if c.taxonomy_labels:
                sorted_labels = sorted(
                    c.taxonomy_labels, key=lambda l: l.get("confidence", 0.0), reverse=True
                )
                if sorted_labels:
                    top_category = sorted_labels[0].get("category")

            effective_source = (
                f"override:{winning_resolutions[c.id]}"
                if c.id in winning_resolutions
                else "own"
            )
            contexts.append(
                _ClauseContext(
                    id=c.id,
                    text=c.text,
                    category=top_category,
                    extraction_confidence=c.extraction_confidence,
                    effective_source=effective_source,
                )
            )
        return contexts

    def _unevaluable_clause_ids(self, document_id: str, db: Session) -> Set[str]:
        """Clauses that depend on a missing referenced document (P3 EvidenceGap)."""
        family_id = db.execute(
            select(FamilyMember.family_id).where(FamilyMember.document_id == document_id)
        ).scalar_one_or_none()
        if family_id is None:
            return set()

        gaps = (
            db.execute(select(EvidenceGap).where(EvidenceGap.family_id == family_id))
            .scalars()
            .all()
        )
        unevaluable: Set[str] = set()
        for gap in gaps:
            unevaluable.update(gap.dependent_clause_ids or [])
        return unevaluable

    def _unmet_condition_clause_ids(self, document_id: str, db: Session) -> Dict[str, str]:
        """
        Clauses with an unresolved P2 reference (conditional compliance).

        Maps clause_id -> the depended-on clause id that triggered the
        unresolved-reference conflict (or the clause itself when unavailable).
        """
        reports = (
            db.execute(
                select(ConflictReport).where(
                    ConflictReport.document_id == document_id,
                    ConflictReport.conflict_type == "unresolved_reference",
                )
            )
            .scalars()
            .all()
        )
        conditional: Dict[str, str] = {}
        for report in reports:
            ids = report.clause_ids or []
            for cid in ids:
                conditional[cid] = ids[0] if ids else cid
        return conditional

    # ── Persistence ───────────────────────────────────────────────────────────

    def _persist_finding(
        self,
        db: Session,
        clause: _ClauseContext,
        rule: Optional[dict],
        status: str,
        risk_tag,
        nli_result: Optional[dict],
        unfair_labels: List[str],
        condition_clause_id: Optional[str],
        playbook_id: str,
        playbook_version: int,
    ) -> ComplianceFinding:
        """Idempotent upsert keyed by (clause_id, rule_id)."""
        rule_id = rule["id"] if rule else None

        existing = db.execute(
            select(Finding).where(
                Finding.clause_id == clause.id,
                Finding.rule_id == rule_id,
            )
        ).scalar_one_or_none()

        row = existing or Finding(id=str(uuid.uuid4()), clause_id=clause.id)
        row.rule_id = rule_id
        row.status = status
        row.category = rule["category"] if rule else clause.category
        row.severity = risk_tag.severity if risk_tag else None
        row.risk_level = risk_tag.risk_level if risk_tag else None
        row.risk_category = risk_tag.risk_category if risk_tag else None
        row.confidence = nli_result["score"] if nli_result else None
        row.nli_label = nli_result["label"] if nli_result else None
        row.unfair_labels = unfair_labels or None
        row.condition_clause_id = condition_clause_id
        row.effective_source = clause.effective_source
        row.playbook_id = playbook_id
        row.playbook_version = playbook_version
        # INVARIANT: grounding_verified is never touched here — citation_agent only.

        if existing is None:
            db.add(row)
        db.flush()

        citation_agent.verify_finding(row.id, db)

        return ComplianceFinding(
            id=row.id,
            clause_id=row.clause_id,
            rule_id=row.rule_id,
            status=row.status,
            severity=row.severity,
            extraction_confidence=clause.extraction_confidence,
            risk_level=row.risk_level,
            risk_category=row.risk_category,
            confidence=row.confidence,
            nli_label=row.nli_label,
            unfair_labels=row.unfair_labels or [],
            condition_clause_id=row.condition_clause_id,
            effective_source=row.effective_source,
            grounding_verified=row.grounding_verified,
        )

    def _route_for_approval(
        self, db: Session, finding: ComplianceFinding, rule: dict
    ) -> ApprovalTask:
        """Stage 5: open/refresh a PENDING approval task + hash-chained audit event."""
        existing = db.execute(
            select(ReviewAction).where(
                ReviewAction.finding_id == finding.id,
                ReviewAction.rule_id == rule["id"],
            )
        ).scalar_one_or_none()

        if existing is not None and existing.state in (
            ReviewActionState.APPROVED.value,
            ReviewActionState.REJECTED.value,
        ):
            # Already decided; effective clause text unchanged → do not reopen.
            return ApprovalTask(
                id=existing.id,
                finding_id=finding.id,
                rule_id=rule["id"],
                approver_role=existing.approver_role or rule["approver_role"],
                state=existing.state,
            )

        approver_role = rule["approver_role"] or "unassigned"
        row = existing or ReviewAction(
            id=str(uuid.uuid4()),
            finding_id=finding.id,
            action="escalate",
        )
        row.rule_id = rule["id"]
        row.approver_role = approver_role
        row.state = ReviewActionState.PENDING.value

        prev_hash = self._last_audit_hash(db)
        payload = {
            "event": "P4_APPROVAL_ROUTED",
            "finding_id": finding.id,
            "rule_id": rule["id"],
            "approver_role": approver_role,
        }
        new_hash = chain_hash(prev_hash, payload)
        from app.db.models import AuditEvent

        audit = AuditEvent(
            event_type="P4_APPROVAL_ROUTED",
            payload=payload,
            chain_hash=new_hash,
        )
        db.add(audit)
        db.flush()
        row.audit_event_id = audit.id

        if existing is None:
            db.add(row)
        db.flush()

        return ApprovalTask(
            id=row.id,
            finding_id=finding.id,
            rule_id=rule["id"],
            approver_role=approver_role,
            state=row.state,
        )

    def _last_audit_hash(self, db: Session) -> str:
        from app.db.models import AuditEvent

        last = db.execute(
            select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)
        ).scalar_one_or_none()
        return last.chain_hash if last is not None else GENESIS_HASH

    # ── Neo4j edge writer ─────────────────────────────────────────────────────

    def _write_neo4j_edges(
        self,
        findings: List[ComplianceFinding],
        rules_by_id: Dict[str, dict],
        driver: Any,
    ) -> None:
        """Idempotent upsert of COMPLIES_WITH / VIOLATES / DEVIATES_FROM edges."""
        from app.constants import P4EdgeType

        edge_map = {
            ComplianceStatus.COMPLIANT.value: P4EdgeType.COMPLIES_WITH.value,
            ComplianceStatus.VIOLATING.value: P4EdgeType.VIOLATES.value,
            ComplianceStatus.DEVIATING.value: P4EdgeType.DEVIATES_FROM.value,
        }
        try:
            with driver.session() as session:
                for f in findings:
                    if f.rule_id is None or f.status not in edge_map:
                        continue
                    rule = rules_by_id.get(f.rule_id)
                    if rule is None:
                        continue
                    edge_type = edge_map[f.status]
                    props: Dict[str, Any] = {}
                    if edge_type == P4EdgeType.COMPLIES_WITH.value:
                        props["confidence"] = f.confidence
                    elif edge_type == P4EdgeType.VIOLATES.value:
                        props["risk_level"] = f.risk_level
                    session.run(
                        f"""
                        MATCH (c:Clause {{id: $clause_id}})
                        MATCH (r:Playbook_Rule {{id: $rule_id}})
                        MERGE (c)-[e:{edge_type}]->(r)
                        SET e += $props
                        """,
                        clause_id=f.clause_id,
                        rule_id=f.rule_id,
                        props=props,
                    )
                    if rule.get("mandatory") and rule.get("approver_role"):
                        session.run(
                            """
                            MATCH (r:Playbook_Rule {id: $rule_id})
                            MERGE (role:Role {name: $approver_role})
                            MERGE (r)-[:REQUIRES_APPROVAL_FROM]->(role)
                            """,
                            rule_id=f.rule_id,
                            approver_role=rule["approver_role"],
                        )
        except Exception as exc:
            logger.error("Neo4j P4 edge write failed: %s", exc)
            # Non-fatal: relational store is source of truth
