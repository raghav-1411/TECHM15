"""
Unit tests for P3: completeness_gate.py

Tests:
  - SOW-2 referencing missing "Exhibit C" → gate fails closed
  - BLAST_RADIUS returns the complete dependent set
  - All dependents marked UNEVALUABLE
  - EvidenceGap emitted with verbatim missing_document_ref
  - CONTAINS_EXHIBIT gap edge recorded
  - No security requirement inferred
  - Complete family → gate passes
"""
from __future__ import annotations

import pytest

from app.compare.completeness_gate import (
    _extract_exhibit_refs,
    _blast_radius,
    check,
)
from app.schemas.family import GateResult


# ── Exhibit reference extraction tests ───────────────────────────────────────

class TestExtractExhibitRefs:
    def test_extracts_named_exhibit(self):
        text = "As described in Exhibit C — Security Requirements, the vendor shall..."
        refs = _extract_exhibit_refs(text)
        assert len(refs) >= 1
        # Verbatim match — must include the name
        assert any("Exhibit C" in ref for ref in refs)

    def test_extracts_simple_exhibit(self):
        text = "Refer to Exhibit A for pricing details."
        refs = _extract_exhibit_refs(text)
        assert any("Exhibit A" in ref for ref in refs)

    def test_extracts_schedule(self):
        text = "Schedule B sets forth the service levels."
        refs = _extract_exhibit_refs(text)
        assert any("Schedule B" in ref for ref in refs)

    def test_no_refs(self):
        text = "Payment shall be made within 30 days of invoice."
        refs = _extract_exhibit_refs(text)
        assert refs == []


# ── BLAST_RADIUS tests ────────────────────────────────────────────────────────

class TestBlastRadius:
    def test_returns_referencing_clause_at_minimum(self):
        """BLAST_RADIUS always includes the referencing clause itself."""
        result = _blast_radius("clause-1", [], set())
        assert "clause-1" in result

    def test_follows_dependency_edges(self):
        """BLAST_RADIUS follows DEPENDS_ON edges to enumerate dependents."""
        edges = [
            {"source_clause_id": "clause-2", "target_id": "clause-1", "target_clause_id": None},
            {"source_clause_id": "clause-3", "target_id": "clause-2", "target_clause_id": None},
        ]
        all_ids = {"clause-1", "clause-2", "clause-3"}
        result = _blast_radius("clause-1", edges, all_ids)
        assert "clause-1" in result
        assert "clause-2" in result
        assert "clause-3" in result

    def test_complete_dependent_set(self):
        """BLAST_RADIUS must enumerate the COMPLETE dependent set (transitive)."""
        # clause-4 depends on clause-3, which depends on clause-2, which deps on clause-1
        edges = [
            {"source_clause_id": "clause-2", "target_id": "clause-1"},
            {"source_clause_id": "clause-3", "target_id": "clause-2"},
            {"source_clause_id": "clause-4", "target_id": "clause-3"},
        ]
        all_ids = {"clause-1", "clause-2", "clause-3", "clause-4"}
        result = _blast_radius("clause-1", edges, all_ids)
        assert set(result) == {"clause-1", "clause-2", "clause-3", "clause-4"}


# ── Gate tests ────────────────────────────────────────────────────────────────

class TestCompletenessGate:
    def _make_clause(self, id_, doc_id, text):
        return {
            "id": id_,
            "document_id": doc_id,
            "text": text,
            "page": 1,
            "char_start": 0,
            "char_end": len(text),
        }

    def test_gate_fails_closed_on_missing_exhibit(self):
        """SOW-2 referencing missing Exhibit C → gate fails closed."""
        clauses = [
            self._make_clause(
                "sow2-sec4",
                "doc-sow-2",
                "All security requirements are specified in Exhibit C — Security Requirements.",
            ),
            self._make_clause("sow2-pay", "doc-sow-2", "Payment is due within 30 days."),
        ]
        family_members = [
            {"document_id": "doc-msa", "filename": "Master_Service_Agreement.pdf"},
            {"document_id": "doc-sow-2", "filename": "SOW_2.pdf"},
            # NOTE: Exhibit C is NOT present
        ]

        result = check(
            family_clauses=clauses,
            family_members=family_members,
            family_id="family-1",
            run_id="run-1",
        )

        assert result.passed is False
        assert len(result.gaps) >= 1
        # Verbatim missing_document_ref
        gap = result.gaps[0]
        assert "Exhibit C" in gap.missing_document_ref
        assert gap.status == "UNEVALUABLE"
        # Dependent clauses populated
        assert len(gap.dependent_clause_ids) >= 1
        # Clause that references the missing exhibit must be in the dependent set
        assert "sow2-sec4" in gap.dependent_clause_ids

    def test_no_security_requirement_inferred(self):
        """Gate must NOT infer any content for the missing Exhibit C."""
        clauses = [
            self._make_clause(
                "sow2-sec4",
                "doc-sow-2",
                "Security requirements are in Exhibit C — Security Requirements.",
            ),
        ]
        family_members = [{"document_id": "doc-sow-2", "filename": "SOW_2.pdf"}]

        result = check(
            family_clauses=clauses,
            family_members=family_members,
            family_id="family-1",
            run_id="run-1",
        )

        assert result.passed is False
        gap = result.gaps[0]
        # Gap must only record the verbatim reference + UNEVALUABLE — no inferred content
        assert gap.status == "UNEVALUABLE"
        assert "Security Requirements" in gap.missing_document_ref or "Exhibit C" in gap.missing_document_ref
        # The gap has no "inferred_content" field at all
        assert not hasattr(gap, "inferred_content")

    def test_gate_passes_when_all_exhibits_present(self):
        """Complete family (all exhibits present) → gate passes."""
        clauses = [
            self._make_clause(
                "sow1-sec",
                "doc-sow-1",
                "Security requirements are in Exhibit A — Pricing.",
            ),
        ]
        family_members = [
            {"document_id": "doc-sow-1", "filename": "SOW_1.pdf"},
            # Exhibit A IS present
            {"document_id": "doc-exhibit-a", "filename": "Exhibit_A_Pricing.pdf"},
        ]

        result = check(
            family_clauses=clauses,
            family_members=family_members,
            family_id="family-1",
            run_id="run-1",
        )

        assert result.passed is True
        assert result.gaps == []
        assert result.unevaluable_clause_ids == []

    def test_unevaluable_clauses_include_all_dependents(self):
        """unevaluable_clause_ids must include ALL dependent clauses, not just the referencing one."""
        clauses = [
            self._make_clause(
                "ref-clause",
                "doc-sow",
                "See Exhibit C — Security Requirements for details.",
            ),
            self._make_clause("dep-clause-1", "doc-sow", "Security access per Exhibit C rules."),
            self._make_clause("dep-clause-2", "doc-sow", "Audit logs per Exhibit C."),
        ]
        # dep-clause-1 and dep-clause-2 depend on ref-clause via edges
        dep_edges = [
            {"source_clause_id": "dep-clause-1", "target_id": "ref-clause"},
            {"source_clause_id": "dep-clause-2", "target_id": "ref-clause"},
        ]
        family_members = [{"document_id": "doc-sow", "filename": "SOW.pdf"}]

        result = check(
            family_clauses=clauses,
            family_members=family_members,
            family_id="family-1",
            run_id="run-1",
            dependency_edges=dep_edges,
        )

        assert result.passed is False
        # All three clauses must be in the unevaluable set
        unevaluable = set(result.unevaluable_clause_ids)
        assert "ref-clause" in unevaluable
        assert "dep-clause-1" in unevaluable
        assert "dep-clause-2" in unevaluable
