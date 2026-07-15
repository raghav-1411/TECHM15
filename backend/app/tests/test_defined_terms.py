"""
Unit tests for P2: app/graph/defined_terms.py

Coverage:
  - DefinedTermLinker.build_index: extracts defined terms
  - DefinedTermIndex.link_clause: use→definition linking
  - Undefined term → defined=False (no DEFINES_TERM edge should be emitted)
  - Duplicate definition → duplicate=True
"""
from __future__ import annotations

import pytest

from app.graph.defined_terms import DefinedTermLinker


# ── Helpers ───────────────────────────────────────────────────────────────────

def _clause(id: str, text: str) -> dict:
    return {"id": id, "text": text}


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestDefinedTermLinker:
    def test_extracts_defined_term(self):
        clauses = [
            _clause(
                "c1",
                '"Confidential Information" means any data disclosed under NDA.',
            )
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses)

        entry = idx.get("confidential information")
        assert entry is not None
        assert entry.defined is True
        assert "c1" in entry.defining_clause_ids

    def test_undefined_term_defined_false(self):
        """'Sensitive Data' used but not defined → defined=False."""
        clauses = [
            _clause("c1", '"Confidential Information" means any disclosed data.'),
            _clause("c2", "All Sensitive Data must be redacted from invoices."),
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses)

        # "Sensitive Data" should NOT appear in the index at all
        # (it's not in quotes in a definition context)
        entry = idx.get("sensitive data")
        assert entry is None or entry.defined is False

    def test_undefined_term_from_p1_terms(self):
        """P1 pre-extracted term with no defining clause → defined=False."""
        clauses = [
            _clause("c1", "Sensitive Data must be protected at all times."),
        ]
        p1_terms = [
            {"term": "Sensitive Data", "aliases": [], "clause_id": None}
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses, p1_terms=p1_terms)

        entry = idx.get("sensitive data")
        assert entry is not None
        assert entry.defined is False

    def test_duplicate_definition(self):
        """Term defined in two clauses → duplicate=True."""
        clauses = [
            _clause("c1", '"Agreement" means this contract executed between the parties.'),
            _clause("c2", '"Agreement" means the Master Services Agreement dated herein.'),
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses)

        entry = idx.get("agreement")
        assert entry is not None
        assert entry.duplicate is True
        assert len(entry.defining_clause_ids) == 2

    def test_use_links_to_definition(self):
        """Usage of a defined term links back to the defining clause."""
        clauses = [
            _clause("c1", '"Confidential Information" means any disclosed data.'),
            _clause(
                "c2",
                "Vendor shall protect all Confidential Information during the Term."
            ),
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses)

        links = idx.link_clause("c2", clauses[1]["text"])
        assert len(links) >= 1
        link = next((l for l in links if l.term_canonical == "confidential information"), None)
        assert link is not None
        assert link.defining_clause_id == "c1"

    def test_no_self_link(self):
        """Defining clause itself should not emit a self-link."""
        clauses = [
            _clause("c1", '"Payment Terms" means the payment schedule in Schedule 1.'),
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses)

        links = idx.link_clause("c1", clauses[0]["text"])
        # No self-link emitted (clause defines the term, not uses it externally)
        defining_links = [l for l in links if l.defining_clause_id == "c1"]
        assert len(defining_links) == 0

    def test_p1_terms_alias_matching(self):
        """Aliases from P1 terms are indexed and matchable."""
        clauses = [
            _clause("c1", '"Confidential Information" means any disclosed data.'),
            _clause("c2", "All CI must be protected under the NDA."),
        ]
        p1_terms = [
            {
                "term": "Confidential Information",
                "aliases": ["CI"],
                "clause_id": "c1",
            }
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses, p1_terms=p1_terms)

        # Both "confidential information" and "ci" should resolve to same entry
        entry_full = idx.get("confidential information")
        entry_alias = idx.get("ci")
        assert entry_full is not None
        assert entry_alias is not None
        # Both should point to same defining clause
        assert "c1" in entry_full.defining_clause_ids

    def test_no_terms_empty_index(self):
        """Clause with no quoted definitions → empty index."""
        clauses = [
            _clause("c1", "Payment shall be made within 30 days of invoice."),
        ]
        linker = DefinedTermLinker()
        idx = linker.build_index(clauses)
        assert idx.all_terms() == []
