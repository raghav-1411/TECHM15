"""
Unit tests for P4: Legal Playbook Alignment.

Covers:
  (a) NLI label mapping -> ComplianceStatus
  (b) below-threshold retrieval -> NO_RULE
  (c) risk table: contradict + mandatory=true -> mandatory-severity VIOLATING
  (d) severity and extraction_confidence remain separate columns
  (e) superseded MSA vs governing SOW -> effective clause is evaluated
  (f) unmet P2 condition -> CONDITIONAL with condition_clause_id
  (g) unresolved reference -> UNEVALUABLE
  (h) idempotent re-eval keyed by (clause_id, rule_id) -> upsert, no duplicates
"""
from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.constants import ComplianceStatus, NLILabel, Severity


# ── (a) label mapping ─────────────────────────────────────────────────────────

class TestRiskScoring:
    def test_entail_maps_to_compliant(self):
        from app.risk_engine.scoring import score

        tag = score(
            nli_label=NLILabel.ENTAIL.value,
            rule_severity=Severity.HIGH.value,
            mandatory=False,
            rule_category="PAYMENT",
        )
        assert tag.status == ComplianceStatus.COMPLIANT.value
        assert tag.severity is None  # no violation severity on a compliant verdict

    def test_contradict_maps_to_violating(self):
        from app.risk_engine.scoring import score

        tag = score(
            nli_label=NLILabel.CONTRADICT.value,
            rule_severity=Severity.CRITICAL.value,
            mandatory=False,
            rule_category="LIABILITY",
        )
        assert tag.status == ComplianceStatus.VIOLATING.value
        assert tag.severity == Severity.CRITICAL.value

    def test_neutral_maps_to_deviating(self):
        from app.risk_engine.scoring import score

        tag = score(
            nli_label=NLILabel.NEUTRAL.value,
            rule_severity=Severity.MEDIUM.value,
            mandatory=False,
            rule_category="TERMINATION",
        )
        assert tag.status == ComplianceStatus.DEVIATING.value

    # ── (c) mandatory violation ────────────────────────────────────────────

    def test_mandatory_contradiction_yields_mandatory_violation_risk_level(self):
        from app.risk_engine.scoring import score

        tag = score(
            nli_label=NLILabel.CONTRADICT.value,
            rule_severity=Severity.CRITICAL.value,
            mandatory=True,
            rule_category="PAYMENT",
        )
        assert tag.status == ComplianceStatus.VIOLATING.value
        assert tag.risk_level == "mandatory-violation"

    def test_non_mandatory_contradiction_yields_standard_violation_risk_level(self):
        from app.risk_engine.scoring import score

        tag = score(
            nli_label=NLILabel.CONTRADICT.value,
            rule_severity=Severity.HIGH.value,
            mandatory=False,
            rule_category="PAYMENT",
        )
        assert tag.risk_level == "standard-violation"

    # ── (f) unmet condition ────────────────────────────────────────────────

    def test_unmet_condition_yields_conditional_regardless_of_label(self):
        from app.risk_engine.scoring import score

        tag = score(
            nli_label=NLILabel.CONTRADICT.value,
            rule_severity=Severity.HIGH.value,
            mandatory=True,
            rule_category="PAYMENT",
            condition_met=False,
            condition_clause_id="clause-precondition",
        )
        assert tag.status == ComplianceStatus.CONDITIONAL.value

    def test_unknown_category_falls_back_to_other(self):
        from app.risk_engine.scoring import score
        from app.constants import RiskCategory

        tag = score(
            nli_label=NLILabel.NEUTRAL.value,
            rule_severity=Severity.LOW.value,
            mandatory=False,
            rule_category="NOT_A_REAL_CATEGORY",
        )
        assert tag.risk_category == RiskCategory.OTHER.value


# ── (b) retrieval threshold ────────────────────────────────────────────────────

class TestRuleRetrieval:
    def test_below_threshold_returns_none(self):
        from app.risk_engine import retrieval

        mock_embedder = MagicMock()
        # clause vector orthogonal to rule vector -> cosine ~ 0
        mock_embedder.embed.return_value = [[1.0, 0.0], [0.0, 1.0]]

        with patch("app.risk_engine.retrieval.get_embedding_service", return_value=mock_embedder):
            with patch("app.risk_engine.retrieval.get_settings") as mock_settings:
                mock_settings.return_value.PLAYBOOK_RETRIEVAL_THRESHOLD = 0.62
                result = retrieval.retrieve_governing_rule(
                    clause_text="Payment is due within 90 days.",
                    category="PAYMENT",
                    rules=[{"id": "r1", "category": "PAYMENT", "statement": "Net-30 terms only."}],
                )
        assert result is None

    def test_above_threshold_returns_rule(self):
        from app.risk_engine import retrieval

        mock_embedder = MagicMock()
        # identical vectors -> cosine == 1.0
        mock_embedder.embed.return_value = [[1.0, 1.0], [1.0, 1.0]]

        with patch("app.risk_engine.retrieval.get_embedding_service", return_value=mock_embedder):
            with patch("app.risk_engine.retrieval.get_settings") as mock_settings:
                mock_settings.return_value.PLAYBOOK_RETRIEVAL_THRESHOLD = 0.62
                result = retrieval.retrieve_governing_rule(
                    clause_text="Payment is due within 30 days.",
                    category="PAYMENT",
                    rules=[{"id": "r1", "category": "PAYMENT", "statement": "Net-30 terms only."}],
                )
        assert result is not None
        assert result.rule_id == "r1"

    def test_no_rules_returns_none(self):
        from app.risk_engine import retrieval

        result = retrieval.retrieve_governing_rule(
            clause_text="Some clause.", category="PAYMENT", rules=[]
        )
        assert result is None


# ── (d) severity / confidence separation ──────────────────────────────────────

def test_finding_columns_keep_severity_and_confidence_separate():
    from app.db.models import Finding

    cols = {c.key for c in Finding.__table__.columns}
    assert "severity" in cols
    assert "confidence" in cols
    # extraction_confidence is a Clause concept — Finding must not duplicate it
    assert "extraction_confidence" not in cols
    assert "severity" != "confidence"


def test_finding_never_sets_grounding_verified_from_p4():
    """P4's persistence helper must never flip grounding_verified."""
    import inspect
    from app.agents import compliance_agent as ca

    source = inspect.getsource(ca.ComplianceEvaluator._persist_finding)
    assert "row.grounding_verified =" not in source


# ── Agent-level fixture ────────────────────────────────────────────────────────

@pytest.fixture
def db_session(tmp_path):
    from app.db.models import Base

    db_url = f"sqlite:///{tmp_path}/test_p4.db"
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


def _seed_document_with_clause(db, doc_id, clause_id, text="Payment is due within 90 days.", taxonomy=None):
    from app.db.models import ClauseRecord, Document

    db.add(Document(id=doc_id, filename="SOW.pdf", status="complete"))
    db.add(
        ClauseRecord(
            id=clause_id,
            document_id=doc_id,
            text=text,
            page=1,
            char_start=0,
            char_end=len(text),
            taxonomy_labels=taxonomy or [{"category": "PAYMENT", "confidence": 0.9}],
            extraction_confidence=0.9,
        )
    )
    db.commit()


def _seed_playbook(db, playbook_id, rule_id, mandatory=True, approver_role="head_of_legal"):
    from app.db.models import Playbook, PlaybookRule

    db.add(Playbook(id=playbook_id, name="Default", version=1, active=True))
    db.add(
        PlaybookRule(
            id=rule_id,
            playbook_id=playbook_id,
            rule_key="payment-terms",
            category="PAYMENT",
            statement="Payment terms must not exceed Net-30.",
            severity=Severity.CRITICAL.value,
            mandatory=mandatory,
            approver_role=approver_role,
            version=1,
        )
    )
    db.commit()


class TestComplianceEvaluator:
    def test_mandatory_violation_routes_for_approval(self, db_session):
        from app.agents.compliance_agent import ComplianceEvaluator

        _seed_document_with_clause(db_session, "doc-1", "clause-1")
        _seed_playbook(db_session, "pb-1", "pb-1:payment-terms")

        mock_nli = MagicMock()
        mock_nli.nli.return_value = {"label": NLILabel.CONTRADICT.value, "score": 0.91}

        with patch("app.agents.compliance_agent.get_nli_service", return_value=mock_nli):
            with patch(
                "app.risk_engine.retrieval.retrieve_governing_rule",
                return_value=MagicMock(rule_id="pb-1:payment-terms", similarity=0.95),
            ):
                evaluator = ComplianceEvaluator()
                with patch("app.agents.compliance_agent.get_settings") as mock_settings:
                    mock_settings.return_value.USE_NEO4J = False
                    mock_settings.return_value.UNFAIR_TOS_SCREENING = False
                    result = evaluator.run(
                        document_id="doc-1", db=db_session,
                        playbook_id="pb-1", playbook_version=1,
                    )

        assert len(result.findings) == 1
        finding = result.findings[0]
        assert finding.status == ComplianceStatus.VIOLATING.value
        assert finding.risk_level == "mandatory-violation"
        assert len(result.approvals) == 1
        assert result.approvals[0].approver_role == "head_of_legal"
        assert result.approvals[0].state == "PENDING"

        # (d) severity and confidence remain distinct
        assert finding.severity == Severity.CRITICAL.value
        assert finding.confidence == pytest.approx(0.91)
        assert finding.extraction_confidence == pytest.approx(0.9)
        assert finding.severity != finding.confidence

    def test_idempotent_reeval_upserts_no_duplicates(self, db_session):
        """(h) Re-running evaluation for the same clause/rule upserts, not duplicates."""
        from app.agents.compliance_agent import ComplianceEvaluator
        from app.db.models import Finding

        _seed_document_with_clause(db_session, "doc-2", "clause-2")
        _seed_playbook(db_session, "pb-2", "pb-2:payment-terms", mandatory=False)

        mock_nli = MagicMock()
        mock_nli.nli.return_value = {"label": NLILabel.NEUTRAL.value, "score": 0.5}

        evaluator = ComplianceEvaluator()
        with patch("app.agents.compliance_agent.get_nli_service", return_value=mock_nli):
            with patch(
                "app.risk_engine.retrieval.retrieve_governing_rule",
                return_value=MagicMock(rule_id="pb-2:payment-terms", similarity=0.9),
            ):
                with patch("app.agents.compliance_agent.get_settings") as mock_settings:
                    mock_settings.return_value.USE_NEO4J = False
                    mock_settings.return_value.UNFAIR_TOS_SCREENING = False
                    evaluator.run(document_id="doc-2", db=db_session, playbook_id="pb-2", playbook_version=1)
                    evaluator.run(document_id="doc-2", db=db_session, playbook_id="pb-2", playbook_version=1)

        rows = db_session.execute(
            select(Finding).where(Finding.clause_id == "clause-2")
        ).scalars().all()
        assert len(rows) == 1  # upserted, not duplicated

    def test_unresolved_reference_yields_unevaluable(self, db_session):
        """(g) A clause dependent on a missing referenced document -> UNEVALUABLE."""
        from app.agents.compliance_agent import ComplianceEvaluator
        from app.db.models import DocumentFamily, EvidenceGap, FamilyMember

        _seed_document_with_clause(db_session, "doc-3", "clause-3")
        _seed_playbook(db_session, "pb-3", "pb-3:payment-terms")

        db_session.add(DocumentFamily(family_id="fam-3", name="Family 3"))
        db_session.add(FamilyMember(family_id="fam-3", document_id="doc-3"))
        db_session.add(
            EvidenceGap(
                gap_id=str(uuid.uuid4()),
                family_id="fam-3",
                run_id="run-3",
                missing_document_ref="Exhibit C",
                referencing_clause_id="clause-3",
                dependent_clause_ids=["clause-3"],
                status="UNEVALUABLE",
            )
        )
        db_session.commit()

        evaluator = ComplianceEvaluator()
        with patch("app.agents.compliance_agent.get_settings") as mock_settings:
            mock_settings.return_value.USE_NEO4J = False
            mock_settings.return_value.UNFAIR_TOS_SCREENING = False
            result = evaluator.run(document_id="doc-3", db=db_session, playbook_id="pb-3", playbook_version=1)

        assert len(result.findings) == 1
        assert result.findings[0].status == ComplianceStatus.UNEVALUABLE.value

    def test_unmet_p2_condition_yields_conditional(self, db_session):
        """(f) unresolved_reference conflict report -> CONDITIONAL with condition_clause_id."""
        from app.agents.compliance_agent import ComplianceEvaluator
        from app.db.models import ConflictReport

        _seed_document_with_clause(db_session, "doc-4", "clause-4")
        _seed_playbook(db_session, "pb-4", "pb-4:payment-terms")

        db_session.add(
            ConflictReport(
                report_id=str(uuid.uuid4()),
                document_id="doc-4",
                conflict_type="unresolved_reference",
                clause_ids=["clause-4", "clause-precondition"],
            )
        )
        db_session.commit()

        mock_nli = MagicMock()
        mock_nli.nli.return_value = {"label": NLILabel.CONTRADICT.value, "score": 0.9}

        evaluator = ComplianceEvaluator()
        with patch("app.agents.compliance_agent.get_nli_service", return_value=mock_nli):
            with patch(
                "app.risk_engine.retrieval.retrieve_governing_rule",
                return_value=MagicMock(rule_id="pb-4:payment-terms", similarity=0.9),
            ):
                with patch("app.agents.compliance_agent.get_settings") as mock_settings:
                    mock_settings.return_value.USE_NEO4J = False
                    mock_settings.return_value.UNFAIR_TOS_SCREENING = False
                    result = evaluator.run(document_id="doc-4", db=db_session, playbook_id="pb-4", playbook_version=1)

        assert result.findings[0].status == ComplianceStatus.CONDITIONAL.value
        assert result.findings[0].condition_clause_id == "clause-4"

    def test_no_rule_still_screens_unfair_tos(self, db_session):
        """(b) NO_RULE clause still runs Stage 4 unfair-term screening."""
        from app.agents.compliance_agent import ComplianceEvaluator

        _seed_document_with_clause(db_session, "doc-5", "clause-5")
        _seed_playbook(db_session, "pb-5", "pb-5:payment-terms")

        with patch("app.risk_engine.retrieval.retrieve_governing_rule", return_value=None):
            with patch(
                "app.agents.compliance_agent.unfair_tos.screen",
                return_value=["Unilateral termination"],
            ):
                with patch("app.agents.compliance_agent.get_settings") as mock_settings:
                    mock_settings.return_value.USE_NEO4J = False
                    mock_settings.return_value.UNFAIR_TOS_SCREENING = True
                    evaluator = ComplianceEvaluator()
                    result = evaluator.run(document_id="doc-5", db=db_session, playbook_id="pb-5", playbook_version=1)

        assert result.findings[0].status == ComplianceStatus.NO_RULE.value
        assert result.findings[0].unfair_labels == ["Unilateral termination"]

    def test_superseded_clause_excluded_effective_clause_evaluated(self, db_session):
        """(e) A superseded MSA clause is skipped; the SOW override is evaluated."""
        from app.agents.compliance_agent import ComplianceEvaluator
        from app.db.models import ClauseRecord, Document, PriorityResolution

        db_session.add(Document(id="doc-msa", filename="MSA.pdf", status="complete"))
        db_session.add(
            ClauseRecord(
                id="clause-msa",
                document_id="doc-msa",
                text="Payment is due within 90 days.",
                page=1, char_start=0, char_end=10,
                taxonomy_labels=[{"category": "PAYMENT", "confidence": 0.9}],
                extraction_confidence=0.9,
            )
        )
        db_session.add(
            ClauseRecord(
                id="clause-sow",
                document_id="doc-msa",
                text="Notwithstanding the MSA, payment is due within 30 days.",
                page=1, char_start=20, char_end=40,
                taxonomy_labels=[{"category": "PAYMENT", "confidence": 0.9}],
                extraction_confidence=0.95,
            )
        )
        db_session.add(
            PriorityResolution(
                resolution_id=str(uuid.uuid4()),
                run_id="run-x",
                winning_clause_id="clause-sow",
                superseded_clause_id="clause-msa",
                rule_applied="SOW_OVERRIDE",
                priority="high",
                rationale="SOW overrides MSA payment terms.",
            )
        )
        db_session.commit()

        _seed_playbook(db_session, "pb-6", "pb-6:payment-terms", mandatory=False)

        mock_nli = MagicMock()
        mock_nli.nli.return_value = {"label": NLILabel.ENTAIL.value, "score": 0.9}

        evaluator = ComplianceEvaluator()
        with patch("app.agents.compliance_agent.get_nli_service", return_value=mock_nli):
            with patch(
                "app.risk_engine.retrieval.retrieve_governing_rule",
                return_value=MagicMock(rule_id="pb-6:payment-terms", similarity=0.9),
            ):
                with patch("app.agents.compliance_agent.get_settings") as mock_settings:
                    mock_settings.return_value.USE_NEO4J = False
                    mock_settings.return_value.UNFAIR_TOS_SCREENING = False
                    result = evaluator.run(document_id="doc-msa", db=db_session, playbook_id="pb-6", playbook_version=1)

        evaluated_ids = {f.clause_id for f in result.findings}
        assert evaluated_ids == {"clause-sow"}
        assert result.findings[0].effective_source == "override:SOW_OVERRIDE"
