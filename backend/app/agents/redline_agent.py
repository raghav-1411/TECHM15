"""
Redline generator for P5: Redline Suggestions.

``RedlineGenerator.generate(finding_id, db, ...) -> list[ProposedRedline ORM rows]``

Five-stage pipeline (plan `.claude/plans/06-p5-redline-suggestions-implementation.md`):
  Stage 1 — Fallback retrieval        (Playbook_Rule.preferred_language via finding.rule_id)
  Stage 2 — Word-level diff planning  (app/compare/word_diff.py, deterministic)
  Stage 3 — Redline synthesis         (app/llm/gemini.py::generate_structured, gated)
  Stage 4 — NLI hard gate             (shared NLI service, bounded retries)
  Stage 5 — Render + persist          (ProposedRedline row + Neo4j edges)

INVARIANT: This module NEVER calls the LLM API directly (routes through
app.llm.gemini.generate_structured). It NEVER sets ``grounding_verified``
(citation_agent only). It always edits the P3-effective governing clause.
Missing fallback standard → UNEVALUABLE, no speculative edit (scoped refusal).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from sqlalchemy import select, or_
from sqlalchemy.orm import Session

from app.agents import citation_agent
from app.compare.word_diff import plan_word_diff
from app.config import get_settings
from app.constants import ComplianceStatus, NLILabel, RedlineOperation, RedlineStatus
from app.db.models import (
    AlignmentEdge,
    ClauseRecord,
    DependencyEdge,
    Finding,
    PlaybookRule,
    ProposedRedline,
)
from app.services.nli import get_nli_service
from app.llm.gemini import LLMRefusal, generate_structured

logger = logging.getLogger(__name__)

_REDLINE_OPS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "operations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "operation": {"type": "string", "enum": ["insert", "delete", "replace"]},
                    "original_text": {"type": "string"},
                    "revised_text": {"type": "string"},
                },
                "required": ["operation", "original_text", "revised_text"],
            },
        }
    },
    "required": ["operations"],
}


@dataclass
class _Candidate:
    operation: str
    original_text: str
    revised_text: str


class RedlineGenerator:
    """Orchestrates P5 redline generation for a single finding."""

    def generate(
        self,
        finding_id: str,
        db: Session,
        max_retries: Optional[int] = None,
        qdrant_client: Optional[Any] = None,
        driver: Optional[Any] = None,
    ) -> List[ProposedRedline]:
        settings = get_settings()
        max_retries = settings.P5_MAX_REDLINE_RETRIES if max_retries is None else max_retries

        finding = db.get(Finding, finding_id)
        if finding is None:
            raise ValueError(f"Finding not found: {finding_id}")

        clause = db.get(ClauseRecord, finding.clause_id)
        if clause is None:
            raise ValueError(f"Clause not found for finding: {finding_id}")

        rule = db.get(PlaybookRule, finding.rule_id) if finding.rule_id else None

        # Stage 1 — fallback retrieval. No fallback standard → scoped refusal.
        if rule is None or not rule.preferred_language:
            row = self._persist(
                db=db,
                finding=finding,
                clause=clause,
                based_on_fallback=rule.id if rule else None,
                candidate=_Candidate(
                    operation=RedlineOperation.REPLACE.value,
                    original_text=clause.text,
                    revised_text=clause.text,
                ),
                status=RedlineStatus.UNEVALUABLE.value,
                nli_validated=False,
                nli_score=None,
            )
            return [row]

        fallback_text = rule.preferred_language
        diff_skeleton = plan_word_diff(clause.text, fallback_text)

        candidates = self._synthesize(
            settings=settings,
            clause_text=clause.text,
            fallback_text=fallback_text,
            rule_statement=rule.statement,
            diff_skeleton=diff_skeleton,
            max_retries=max_retries,
        )

        if candidates is None:
            # LLM refusal, or synthesis disabled with an empty deterministic
            # skeleton (identical clause vs. fallback — nothing to propose).
            row = self._persist(
                db=db,
                finding=finding,
                clause=clause,
                based_on_fallback=rule.id,
                candidate=_Candidate(
                    operation=RedlineOperation.REPLACE.value,
                    original_text=clause.text,
                    revised_text=clause.text,
                ),
                status=RedlineStatus.UNRESOLVED.value,
                nli_validated=False,
                nli_score=None,
            )
            return [row]

        neighbor_texts = self._neighbor_texts(db, clause.id)

        rows: List[ProposedRedline] = []
        for candidate in candidates:
            status, nli_validated, nli_score = self._gate(
                settings=settings,
                clause_text=clause.text,
                candidate=candidate,
                rule_statement=rule.statement,
                neighbor_texts=neighbor_texts,
                max_retries=max_retries,
                synthesize_retry=lambda feedback: self._synthesize(
                    settings=settings,
                    clause_text=clause.text,
                    fallback_text=fallback_text,
                    rule_statement=rule.statement,
                    diff_skeleton=diff_skeleton,
                    max_retries=0,
                    feedback=feedback,
                ),
            )
            row = self._persist(
                db=db,
                finding=finding,
                clause=clause,
                based_on_fallback=rule.id,
                candidate=candidate,
                status=status,
                nli_validated=nli_validated,
                nli_score=nli_score,
            )
            rows.append(row)

        db.flush()

        if settings.USE_NEO4J and driver is not None:
            self._write_neo4j_edges(rows, driver)

        return rows

    # ── Stage 2/3 — diff skeleton + synthesis ────────────────────────────────

    def _synthesize(
        self,
        settings,
        clause_text: str,
        fallback_text: str,
        rule_statement: str,
        diff_skeleton,
        max_retries: int,
        feedback: Optional[str] = None,
    ) -> Optional[List[_Candidate]]:
        """
        Returns a list of candidate operations, or ``None`` on refusal / no
        actionable diff. Never raises for a model refusal (Stage 3 invariant).
        """
        if not settings.P5_LLM_SYNTHESIS_ENABLED:
            if not diff_skeleton:
                return None
            return [
                _Candidate(
                    operation=op.operation,
                    original_text=op.original_text,
                    revised_text=op.revised_text,
                )
                for op in diff_skeleton
            ]

        skeleton_desc = "; ".join(
            f"{op.operation}: '{op.original_text}' -> '{op.revised_text}'" for op in diff_skeleton
        ) or "(no lexical diff detected between clause and fallback standard)"

        prompt = (
            "You are proposing a minimal, faithful redline to a contract clause so it "
            "complies with a playbook standard. Only edit what is necessary.\n\n"
            f"Governing clause:\n{clause_text}\n\n"
            f"Playbook standard (fallback):\n{fallback_text}\n\n"
            f"Playbook rule statement:\n{rule_statement}\n\n"
            f"Deterministic diff skeleton (anchor, do not deviate structurally):\n{skeleton_desc}\n"
        )
        if feedback:
            prompt += f"\nPrevious attempt was rejected: {feedback}\nRevise accordingly.\n"

        try:
            result = generate_structured(prompt=prompt, schema=_REDLINE_OPS_SCHEMA)
        except LLMRefusal:
            logger.info("P5 redline synthesis refused by model — marking UNRESOLVED.")
            return None
        except Exception as exc:
            logger.error("P5 redline synthesis failed: %s", exc)
            return None

        ops = result.get("operations", [])
        if not ops:
            return None
        return [
            _Candidate(
                operation=op["operation"],
                original_text=op["original_text"],
                revised_text=op["revised_text"],
            )
            for op in ops
        ]

    # ── Stage 4 — NLI hard gate ───────────────────────────────────────────────

    def _apply_candidate(self, clause_text: str, candidate: _Candidate) -> str:
        if candidate.operation == RedlineOperation.INSERT.value:
            if candidate.original_text and candidate.original_text in clause_text:
                return clause_text.replace(candidate.original_text, candidate.revised_text, 1)
            return f"{clause_text} {candidate.revised_text}".strip()
        if candidate.original_text and candidate.original_text in clause_text:
            return clause_text.replace(candidate.original_text, candidate.revised_text, 1)
        return candidate.revised_text or clause_text

    def _neighbor_texts(self, db: Session, clause_id: str, limit: int = 5) -> List[str]:
        dep_rows = db.execute(
            select(DependencyEdge.target_id).where(
                DependencyEdge.source_clause_id == clause_id,
                DependencyEdge.edge_type.in_(["DEPENDS_ON", "CONFLICTS_WITH"]),
                DependencyEdge.target_kind == "clause",
            )
        ).scalars().all()
        align_rows = db.execute(
            select(AlignmentEdge.target_clause_id, AlignmentEdge.source_clause_id).where(
                or_(
                    AlignmentEdge.source_clause_id == clause_id,
                    AlignmentEdge.target_clause_id == clause_id,
                ),
                AlignmentEdge.edge_type.in_(["OVERRIDES", "GOVERNED_BY"]),
            )
        ).all()
        neighbor_ids = set(dep_rows)
        for target, source in align_rows:
            if target and target != clause_id:
                neighbor_ids.add(target)
            if source and source != clause_id:
                neighbor_ids.add(source)
        neighbor_ids.discard(None)
        neighbor_ids.discard(clause_id)

        if not neighbor_ids:
            return []
        neighbor_clauses = db.execute(
            select(ClauseRecord.text).where(ClauseRecord.id.in_(list(neighbor_ids)[:limit]))
        ).scalars().all()
        return list(neighbor_clauses)

    def _gate(
        self,
        settings,
        clause_text: str,
        candidate: _Candidate,
        rule_statement: str,
        neighbor_texts: List[str],
        max_retries: int,
        synthesize_retry,
    ) -> tuple[str, bool, Optional[float]]:
        """Fail-closed: any exception from the NLI service → UNRESOLVED."""
        attempts = 0
        current = candidate
        reason = None

        while True:
            revised_full_text = self._apply_candidate(clause_text, current)
            try:
                nli = get_nli_service()
                result = nli.nli(premise=revised_full_text, hypothesis=rule_statement)
            except Exception as exc:
                logger.error("P5 NLI gate unavailable: %s", exc)
                return RedlineStatus.UNRESOLVED.value, False, None

            label = result["label"]
            score = float(result["score"])

            contradicts_neighbor = False
            for neighbor_text in neighbor_texts:
                try:
                    neighbor_result = nli.nli(premise=revised_full_text, hypothesis=neighbor_text)
                except Exception as exc:
                    logger.error("P5 neighbor-contradiction check failed: %s", exc)
                    continue
                if neighbor_result["label"] == NLILabel.CONTRADICT.value:
                    contradicts_neighbor = True
                    break

            passed = (
                label == NLILabel.ENTAIL.value
                and score >= settings.P5_NLI_THRESHOLD
                and not contradicts_neighbor
            )
            if passed:
                return RedlineStatus.VALIDATED.value, True, score

            if attempts >= max_retries:
                # A clean single-shot failure (no regeneration attempted) is a
                # definite REJECTED; exhausting retries after actually trying
                # to regenerate is UNRESOLVED (the model never converged).
                if attempts == 0:
                    return RedlineStatus.REJECTED.value, False, score
                return RedlineStatus.UNRESOLVED.value, False, score

            attempts += 1
            reason = (
                f"proposed text did not entail the required standard (label={label}, score={score:.2f})"
                if not contradicts_neighbor
                else "proposed text contradicts a related governing/overridden clause"
            )
            retried = synthesize_retry(reason)
            if not retried:
                return RedlineStatus.UNRESOLVED.value, False, score
            current = retried[0]

    # ── Stage 5 — persist ─────────────────────────────────────────────────────

    def _persist(
        self,
        db: Session,
        finding: Finding,
        clause: ClauseRecord,
        based_on_fallback: Optional[str],
        candidate: _Candidate,
        status: str,
        nli_validated: bool,
        nli_score: Optional[float],
    ) -> ProposedRedline:
        existing = db.execute(
            select(ProposedRedline).where(
                ProposedRedline.finding_id == finding.id,
                ProposedRedline.target_clause_id == clause.id,
                ProposedRedline.based_on_fallback == based_on_fallback,
                ProposedRedline.operation == candidate.operation,
                ProposedRedline.revised_text == candidate.revised_text,
            )
        ).scalar_one_or_none()

        if existing is not None and existing.status == RedlineStatus.ACCEPTED.value:
            # ACCEPTED redlines are frozen against overwrite/regeneration.
            return existing

        quoted_span = self._quote_span(clause, candidate.original_text)

        row = existing or ProposedRedline(
            redline_id=str(uuid.uuid4()),
            finding_id=finding.id,
            target_clause_id=clause.id,
        )
        row.operation = candidate.operation
        row.based_on_fallback = based_on_fallback
        row.original_text = candidate.original_text
        row.revised_text = candidate.revised_text
        row.quoted_span = quoted_span
        row.nli_validated = nli_validated
        row.nli_score = nli_score
        row.status = status
        # INVARIANT: grounding_verified is never touched here — citation_agent only.

        if existing is None:
            db.add(row)
        db.flush()

        citation_agent.verify_redline(row.redline_id, db)
        return row

    def _quote_span(self, clause: ClauseRecord, original_text: str) -> Optional[Dict[str, Any]]:
        if not original_text:
            return None
        idx = clause.text.find(original_text)
        if idx < 0:
            return None
        return {
            "page": clause.page,
            "char_start": clause.char_start + idx,
            "char_end": clause.char_start + idx + len(original_text),
        }

    # ── Neo4j edge writer ─────────────────────────────────────────────────────

    def _write_neo4j_edges(self, rows: List[ProposedRedline], driver: Any) -> None:
        from app.constants import P5EdgeType

        try:
            with driver.session() as session:
                for row in rows:
                    session.run(
                        f"""
                        MATCH (c:Clause {{id: $clause_id}})
                        MERGE (r:Proposed_Redline {{id: $redline_id}})
                        SET r.operation = $operation, r.status = $status
                        MERGE (r)-[e:{P5EdgeType.MODIFIES.value} {{operation: $operation}}]->(c)
                        """,
                        clause_id=row.target_clause_id,
                        redline_id=row.redline_id,
                        operation=row.operation,
                        status=row.status,
                    )
                    if row.based_on_fallback:
                        session.run(
                            f"""
                            MATCH (r:Proposed_Redline {{id: $redline_id}})
                            MATCH (rule:Playbook_Rule {{id: $rule_id}})
                            MERGE (r)-[:{P5EdgeType.BASED_ON_FALLBACK.value}]->(rule)
                            """,
                            redline_id=row.redline_id,
                            rule_id=row.based_on_fallback,
                        )
        except Exception as exc:
            logger.error("Neo4j P5 edge write failed: %s", exc)
            # Non-fatal: relational store is source of truth
