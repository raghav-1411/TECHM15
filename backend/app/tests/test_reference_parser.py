"""
Unit tests for P2: app/graph/reference_parser.py

Coverage:
  - parse_references: all supported grammar variants
  - resolve: exact match, scope disambiguation, forward reference, ambiguous → no edge
  - build_section_index: heading normalization
"""
from __future__ import annotations

import pytest

from app.graph.reference_parser import (
    AmbiguousRef,
    ResolvedRef,
    build_section_index,
    parse_references,
    resolve,
)


# ── parse_references ──────────────────────────────────────────────────────────

class TestParseReferences:
    def test_section_numeric(self):
        refs = parse_references("Payment is due as per Section 4.2 of this Agreement.")
        assert len(refs) == 1
        assert refs[0].ref_type == "section"
        assert refs[0].identifier == "4.2"
        assert refs[0].matched_text == "Section 4.2"

    def test_section_symbol(self):
        refs = parse_references("Refer to §7.2.1 for details.")
        assert len(refs) == 1
        assert refs[0].ref_type == "section"
        assert refs[0].identifier == "7.2.1"

    def test_section_symbol_with_space(self):
        refs = parse_references("See § 7 for the payment schedule.")
        assert len(refs) == 1
        assert refs[0].identifier == "7"

    def test_exhibit(self):
        refs = parse_references("As described in Exhibit B hereto.")
        assert len(refs) == 1
        assert refs[0].ref_type == "exhibit"
        assert refs[0].identifier == "B"

    def test_exhibit_with_number(self):
        refs = parse_references("Subject to Exhibit A-1.")
        assert len(refs) == 1
        assert refs[0].identifier == "A"  # only single char + optional dash-num captured

    def test_schedule(self):
        refs = parse_references("See Schedule 1 for the list of deliverables.")
        assert len(refs) == 1
        assert refs[0].ref_type == "schedule"
        assert refs[0].identifier == "1"

    def test_foregoing(self):
        refs = parse_references("Notwithstanding the foregoing clause, payment shall proceed.")
        assert len(refs) == 1
        assert refs[0].ref_type == "foregoing"

    def test_multiple_refs(self):
        text = "Subject to Section 4.2 and Exhibit B, as per §7."
        refs = parse_references(text)
        types = {r.ref_type for r in refs}
        assert "section" in types
        assert "exhibit" in types
        assert len(refs) == 3

    def test_no_refs(self):
        refs = parse_references("This is a standalone obligation with no cross-references.")
        assert refs == []

    def test_clause_keyword(self):
        refs = parse_references("As stated in clause 9.1 of this Agreement.")
        assert len(refs) == 1
        assert refs[0].ref_type == "section"
        assert refs[0].identifier == "9.1"

    def test_article_roman(self):
        refs = parse_references("Rights under Article III shall survive termination.")
        assert len(refs) == 1
        assert refs[0].ref_type == "section"
        assert refs[0].identifier == "3"  # Roman to Arabic


# ── build_section_index ────────────────────────────────────────────────────────

class TestBuildSectionIndex:
    def _make_section(self, doc_id: str, ordinal: int, heading: str) -> dict:
        return {"id": f"{doc_id}:s{ordinal}", "heading": heading}

    def test_section_numeric_heading(self):
        sections = [self._make_section("doc1", 4, "Section 4.2 Payment Terms")]
        idx = build_section_index(sections)
        assert "doc1:s4" in idx.get("section_4.2", [])

    def test_exhibit_heading(self):
        sections = [self._make_section("doc1", 10, "Exhibit B Statement of Work")]
        idx = build_section_index(sections)
        assert "doc1:s10" in idx.get("exhibit_B", [])

    def test_empty_heading_skipped(self):
        sections = [self._make_section("doc1", 1, "")]
        idx = build_section_index(sections)
        # No entries for blank headings
        assert all("doc1:s1" not in v for v in idx.values())


# ── resolve ───────────────────────────────────────────────────────────────────

class TestResolve:
    def _make_index(self, doc_id: str) -> dict:
        sections = [
            {"id": f"{doc_id}:s4",  "heading": "Section 4.2 Payment Terms"},
            {"id": f"{doc_id}:s7",  "heading": "Section 7 Acceptance"},
            {"id": f"other_doc:s4", "heading": "Section 4.2 Different Exhibit"},
        ]
        return build_section_index(sections)

    def test_exact_single_match(self):
        idx = self._make_index("doc1")
        refs = parse_references("See Section 4.2 for payment terms.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        assert isinstance(result, ResolvedRef)
        assert result.section_id == "doc1:s4"
        assert result.document_id == "doc1"

    def test_scope_disambiguation(self):
        """Two §4.2 headings exist but only one in scope."""
        idx = self._make_index("doc1")
        refs = parse_references("Refer to Section 4.2.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        assert isinstance(result, ResolvedRef)
        assert result.section_id == "doc1:s4"

    def test_out_of_scope_returns_ambiguous(self):
        """Reference to a section that exists in another document → AmbiguousRef."""
        sections = [{"id": "other_doc:s4", "heading": "Section 4.2 Other"}]
        idx = build_section_index(sections)
        refs = parse_references("See Section 4.2.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        assert isinstance(result, AmbiguousRef)
        assert result.reason == "out_of_scope"

    def test_not_found_returns_ambiguous(self):
        idx: dict = {}
        refs = parse_references("Refer to Section 99.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        assert isinstance(result, AmbiguousRef)
        assert result.reason == "not_found"
        assert result.candidates == []

    def test_ambiguous_multiple_in_scope(self):
        """Two sections with same number key → AmbiguousRef."""
        sections = [
            {"id": "doc1:s1", "heading": "Section 4.2 Part A"},
            {"id": "doc1:s2", "heading": "Section 4.2 Part B"},
        ]
        idx = build_section_index(sections)
        refs = parse_references("See Section 4.2.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        assert isinstance(result, AmbiguousRef)
        assert result.reason == "ambiguous"
        assert len(result.candidates) == 2

    def test_forward_reference_resolves(self):
        """Forward references resolve identically to backward ones (full index pre-loaded)."""
        sections = [
            {"id": "doc1:s1", "heading": "Section 1.1 Definitions"},
            {"id": "doc1:s9", "heading": "Section 9 Termination"},
        ]
        idx = build_section_index(sections)
        refs = parse_references("This agreement terminates per Section 9.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        # Should resolve even when §9 appears after §1.1 in the document
        assert isinstance(result, ResolvedRef)
        assert result.section_id == "doc1:s9"

    def test_forward_reference_is_not_a_cycle(self):
        """A forward reference alone should NOT trigger cycle detection."""
        sections = [{"id": "doc1:s5", "heading": "Section 5 Acceptance"}]
        idx = build_section_index(sections)
        refs = parse_references("Invoicing is subject to Section 5 Acceptance.")
        result = resolve(refs[0], idx, scope_document_id="doc1")
        # Resolves cleanly
        assert isinstance(result, ResolvedRef)
        # cycle detection happens at a higher layer — parser itself doesn't flag it

    def test_foregoing_resolves_to_preceding_section(self):
        refs = parse_references("Notwithstanding the foregoing clause, fees apply.")
        result = resolve(
            refs[0],
            section_index={},
            scope_document_id="doc1",
            preceding_clause_section_id="doc1:s3",
        )
        assert isinstance(result, ResolvedRef)
        assert result.section_id == "doc1:s3"

    def test_foregoing_no_preceding_returns_not_found(self):
        refs = parse_references("Subject to the foregoing clause.")
        result = resolve(refs[0], section_index={}, scope_document_id="doc1")
        assert isinstance(result, AmbiguousRef)
        assert result.reason == "not_found"
