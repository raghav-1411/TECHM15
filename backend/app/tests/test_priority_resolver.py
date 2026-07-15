"""
Unit tests for P3: priority_resolver.py

Tests:
  - SOW-1 §4.2 Net-90 vs MSA §9.1 Net-30 → SOW_OVERRIDE, priority=high, MSA superseded
  - Amendment-2 → Amendment-1 → MSA §7 → LATEST_AMENDMENT selects Amendment-2 by effective date
  - Fully deterministic across re-runs
"""
from __future__ import annotations

import pytest

from app.compare.priority_resolver import resolve
from app.constants import Priority, ResolutionRule
from app.schemas.family import AlignmentEdgeSchema, RoleLabel


def _make_edge(edge_id, run_id, edge_type, src_clause, tgt_clause, src_doc, tgt_doc):
    return AlignmentEdgeSchema(
        edge_id=edge_id,
        run_id=run_id,
        edge_type=edge_type,
        source_clause_id=src_clause,
        target_clause_id=tgt_clause,
        source_document_id=src_doc,
        target_document_id=tgt_doc,
        nli_label="contradict",
        nli_score=0.91,  # present as provenance — must never feed priority
    )


def _make_role(doc_id, family_id, role, amendment_date=None):
    return RoleLabel(
        document_id=doc_id,
        family_id=family_id,
        role=role,
        confidence=0.90,
        amendment_effective_date=amendment_date,
    )


class TestPriorityResolver:
    def test_sow_overrides_msa_high_priority(self):
        """
        SOW-1 §4.2 Net-90 OVERRIDES MSA §9.1 Net-30
        → rule=SOW_OVERRIDE, priority=high, MSA clause superseded.
        """
        edge = AlignmentEdgeSchema(
            edge_id="edge-1",
            run_id="run-1",
            edge_type="OVERRIDES",
            source_clause_id="sow1-4-2",  # SOW §4.2 Net-90
            target_clause_id="msa-9-1",   # MSA §9.1 Net-30
            source_document_id="doc-sow-1",
            target_document_id="doc-msa",
            nli_label="contradict",
            nli_score=0.95,  # PROVENANCE ONLY
            lexical_trigger="notwithstanding",
        )
        roles = [
            _make_role("doc-sow-1", "family-1", "SOW"),
            _make_role("doc-msa", "family-1", "MSA"),
        ]

        resolutions = resolve(edges=[edge], role_labels=roles)

        assert len(resolutions) >= 1
        res = resolutions[0]
        assert res.rule_applied == ResolutionRule.SOW_OVERRIDE.value
        assert res.priority == Priority.HIGH.value
        assert res.winning_clause_id == "sow1-4-2"
        assert res.superseded_clause_id == "msa-9-1"
        # Rationale must be human-readable and NOT include "nli_score is priority"
        assert "SOW_OVERRIDE" in res.rationale or "SOW" in res.rationale
        # Invariant: rationale must acknowledge nli_score is provenance only
        assert "provenance" in res.rationale.lower() or "nli_score" in res.rationale

    def test_latest_amendment_wins_by_date(self):
        """
        Amendment-2 (2024-03-01) → Amendment-1 (2024-01-15) → MSA §7
        LATEST_AMENDMENT selects Amendment-2 by effective date, demotes Amendment-1 and MSA.
        """
        edge_amend2_to_amend1 = AlignmentEdgeSchema(
            edge_id="edge-a2",
            run_id="run-1",
            edge_type="AMENDS",
            source_clause_id="amend2-sec7",  # Amendment No. 2 (newer)
            target_clause_id="msa-7",
            source_document_id="doc-amendment-2",
            target_document_id="doc-msa",
            nli_label="entail",
            nli_score=0.88,
        )
        edge_amend1_to_msa = AlignmentEdgeSchema(
            edge_id="edge-a1",
            run_id="run-1",
            edge_type="AMENDS",
            source_clause_id="amend1-sec7",  # Amendment No. 1 (older)
            target_clause_id="msa-7",
            source_document_id="doc-amendment-1",
            target_document_id="doc-msa",
            nli_label="entail",
            nli_score=0.82,
        )

        roles = [
            _make_role("doc-msa", "family-1", "MSA"),
            _make_role("doc-amendment-1", "family-1", "AMENDMENT", "2024-01-15"),
            _make_role("doc-amendment-2", "family-1", "AMENDMENT", "2024-03-01"),
        ]

        resolutions = resolve(
            edges=[edge_amend2_to_amend1, edge_amend1_to_msa],
            role_labels=roles,
        )

        # At least one LATEST_AMENDMENT resolution must exist
        latest_amend_res = [
            r for r in resolutions
            if r.rule_applied == ResolutionRule.LATEST_AMENDMENT.value
        ]
        assert len(latest_amend_res) >= 1

        # The winner should be Amendment-2 (newer date)
        winners = {r.winning_clause_id for r in latest_amend_res}
        assert "amend2-sec7" in winners

    def test_sow_inherit_normal_priority(self):
        """SOW clause GOVERNED_BY MSA → rule=SOW_INHERIT, priority=normal."""
        edge = AlignmentEdgeSchema(
            edge_id="edge-gov",
            run_id="run-1",
            edge_type="GOVERNED_BY",
            source_clause_id="sow-ind",
            target_clause_id="msa-12",
            source_document_id="doc-sow",
            target_document_id="doc-msa",
            nli_label="entail",
            nli_score=0.87,
        )
        roles = [
            _make_role("doc-sow", "family-1", "SOW"),
            _make_role("doc-msa", "family-1", "MSA"),
        ]

        resolutions = resolve(edges=[edge], role_labels=roles)

        inherit_res = [r for r in resolutions if r.rule_applied == ResolutionRule.SOW_INHERIT.value]
        assert len(inherit_res) >= 1
        res = inherit_res[0]
        assert res.priority == Priority.NORMAL.value

    def test_deterministic_across_reruns(self):
        """Same input must produce identical output across multiple runs."""
        edge = AlignmentEdgeSchema(
            edge_id="edge-1",
            run_id="run-1",
            edge_type="OVERRIDES",
            source_clause_id="sow-4-2",
            target_clause_id="msa-9-1",
            source_document_id="doc-sow",
            target_document_id="doc-msa",
            nli_label="contradict",
            nli_score=0.95,
        )
        roles = [
            _make_role("doc-sow", "family-1", "SOW"),
            _make_role("doc-msa", "family-1", "MSA"),
        ]

        res1 = resolve(edges=[edge], role_labels=roles)
        res2 = resolve(edges=[edge], role_labels=roles)

        # Same number of resolutions
        assert len(res1) == len(res2)
        # Same rules applied
        assert (
            [r.rule_applied for r in res1] ==
            [r.rule_applied for r in res2]
        )
        # Same priority decisions
        assert (
            [r.priority for r in res1] ==
            [r.priority for r in res2]
        )

    def test_nli_score_never_determines_priority(self):
        """Priority must be determined by role+relationship, not nli_score."""
        # Same GOVERNED_BY edge but different nli_scores — priority must be identical
        edge_high_score = AlignmentEdgeSchema(
            edge_id="edge-1",
            run_id="run-1",
            edge_type="GOVERNED_BY",
            source_clause_id="sow-1",
            target_clause_id="msa-1",
            source_document_id="doc-sow",
            target_document_id="doc-msa",
            nli_score=0.99,  # very high
        )
        edge_low_score = AlignmentEdgeSchema(
            edge_id="edge-2",
            run_id="run-1",
            edge_type="GOVERNED_BY",
            source_clause_id="sow-2",
            target_clause_id="msa-2",
            source_document_id="doc-sow",
            target_document_id="doc-msa",
            nli_score=0.55,  # low
        )
        roles = [
            _make_role("doc-sow", "family-1", "SOW"),
            _make_role("doc-msa", "family-1", "MSA"),
        ]

        res1 = resolve(edges=[edge_high_score], role_labels=roles)
        res2 = resolve(edges=[edge_low_score], role_labels=roles)

        # Both should have the same priority (nli_score is irrelevant)
        p1 = {r.priority for r in res1}
        p2 = {r.priority for r in res2}
        assert p1 == p2, f"Priority should not depend on nli_score: {p1} vs {p2}"
