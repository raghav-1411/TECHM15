"""
Defined-term linker for P2: Clause Dependency Detection.

``DefinedTermLinker.build_index(clauses, p1_terms) -> DefinedTermIndex``
    Build an index mapping term canonical forms → defining clause(s) and usage clauses.

``DefinedTermIndex.link_clause(clause_id, text) -> list[TermLink]``
    Return all term links (use→definition) present in a clause's text.

Design decisions:
  - Canonical-form matching: lower-cased, whitespace-normalized.
  - Alias matching: all aliases collapse to the same canonical form.
  - "Sensitive Data" with no definition → defined=False + undefined_term report.
  - Term defined twice → duplicate=True + duplicate_definition report.
  - No LLM calls; pure string matching over the P1-extracted term list.

INVARIANT: This module never calls the LLM API.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class TermEntry:
    """
    A single term known to the index (may or may not have a definition).
    """
    canonical: str                      # lower-cased, whitespace-normalized
    display: str                        # original case from defining clause
    aliases: List[str] = field(default_factory=list)
    defining_clause_ids: List[str] = field(default_factory=list)
    usage_clause_ids: List[str] = field(default_factory=list)

    @property
    def defined(self) -> bool:
        return len(self.defining_clause_ids) > 0

    @property
    def duplicate(self) -> bool:
        return len(self.defining_clause_ids) > 1


@dataclass
class TermLink:
    """A detected use→definition link inside a clause."""
    clause_id: str          # the clause that uses the term
    term_canonical: str     # canonical form of the term
    term_display: str       # original display form
    defining_clause_id: Optional[str]  # None when term is undefined


# ── Definition extraction ──────────────────────────────────────────────────────

# Patterns that indicate a term is being defined in quotes:
# - "Payment Terms" means …
# - "Sensitive Data" (as defined herein)
# - "Confidential Information" (the "Information") shall mean …
# - hereinafter referred to as "Service Provider"
_RE_QUOTED_TERM = re.compile(
    r'"([^"]{2,80})"',   # anything in double-quotes, 2–80 chars
)

_RE_DEFINITION_INDICATOR = re.compile(
    r"""
    (?:
        \bmeans?\b
        | \bshall\s+mean\b
        | \bshall\s+refer\s+to\b
        | \bas\s+defined\s+herein\b
        | \bhereinafter\s+referred\s+to\s+as\b
        | \bherein\s+defined\s+as\b
        | \bis\s+defined\s+as\b
        | \bdefined\s+term\b
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _extract_defined_terms_from_clause(text: str) -> List[str]:
    """
    Extract terms being defined in the given clause text.

    A term is considered "defined" in a clause when:
      1. It appears in double-quotes, AND
      2. A definition indicator ("means", "shall mean", etc.) appears
         within 200 chars of the quoted term.

    Returns a list of display-form term strings (still double-quoted text removed).
    """
    defined: List[str] = []
    for m in _RE_QUOTED_TERM.finditer(text):
        term = m.group(1).strip()
        if not term:
            continue
        # Check nearby context (100 chars before, 200 chars after)
        window_start = max(0, m.start() - 100)
        window_end = min(len(text), m.end() + 200)
        window = text[window_start:window_end]
        if _RE_DEFINITION_INDICATOR.search(window):
            defined.append(term)
    return defined


def _canonical(term: str) -> str:
    """Normalize a term to its canonical form for matching."""
    return re.sub(r"\s+", " ", term.lower().strip())


# ── Public API ────────────────────────────────────────────────────────────────

class DefinedTermIndex:
    """
    In-memory index of all defined terms for a document.

    Built by ``DefinedTermLinker.build_index()``.
    """

    def __init__(self, entries: Dict[str, TermEntry]) -> None:
        # canonical → TermEntry
        self._entries: Dict[str, TermEntry] = entries

        # Pre-compile a combined regex for all known terms
        # Sorted by length descending so longer terms match first
        sorted_canonicals = sorted(
            entries.keys(), key=lambda t: len(t), reverse=True
        )
        if sorted_canonicals:
            pattern = "|".join(
                r"\b" + re.escape(c) + r"\b" for c in sorted_canonicals
            )
            self._term_re: Optional[re.Pattern] = re.compile(
                pattern, re.IGNORECASE
            )
        else:
            self._term_re = None

    def all_terms(self) -> List[TermEntry]:
        return list(self._entries.values())

    def get(self, canonical: str) -> Optional[TermEntry]:
        return self._entries.get(canonical)

    def link_clause(self, clause_id: str, text: str) -> List[TermLink]:
        """
        Return all term links (usage→definition) found in the clause text.

        Parameters
        ----------
        clause_id:
            The ID of the clause being scanned.
        text:
            The raw text of the clause.

        Returns
        -------
        list[TermLink]
            One entry per term occurrence (uses the first defining clause when
            defined; None when the term has no definition).
        """
        if self._term_re is None:
            return []

        links: List[TermLink] = []
        seen_canonicals: Set[str] = set()  # one link per term per clause

        for m in self._term_re.finditer(text):
            matched = m.group(0)
            canon = _canonical(matched)
            if canon in seen_canonicals:
                continue
            entry = self._entries.get(canon)
            if entry is None:
                continue
            seen_canonicals.add(canon)
            defining_id = (
                entry.defining_clause_ids[0]
                if entry.defining_clause_ids
                else None
            )
            # Don't emit a self-link (clause defines its own term)
            if defining_id == clause_id:
                continue
            links.append(
                TermLink(
                    clause_id=clause_id,
                    term_canonical=canon,
                    term_display=entry.display,
                    defining_clause_id=defining_id,
                )
            )

        return links


class DefinedTermLinker:
    """
    Builds the DefinedTermIndex from the P1 Clause Store.

    Parameters
    ----------
    clauses:
        List of clause dicts with at least ``{id, text}``.
    p1_terms:
        Optional pre-extracted term list from the P1 term extractor
        (list of ``{term, aliases, clause_id}`` dicts).
        When provided, these augment the regex-based extraction.
    """

    def build_index(
        self,
        clauses: List[dict],
        p1_terms: Optional[List[dict]] = None,
    ) -> DefinedTermIndex:
        """
        Build and return the DefinedTermIndex for a document.

        Steps:
          1. Extract defined terms from each clause via regex.
          2. Merge in any pre-extracted P1 terms.
          3. Scan every clause for usage of each known term.
        """
        entries: Dict[str, TermEntry] = {}

        # Step 1: Regex-based extraction from clause text
        for clause in clauses:
            clause_id = clause["id"]
            text = clause.get("text", "")
            for term_display in _extract_defined_terms_from_clause(text):
                canon = _canonical(term_display)
                if canon not in entries:
                    entries[canon] = TermEntry(
                        canonical=canon,
                        display=term_display,
                    )
                entry = entries[canon]
                if clause_id not in entry.defining_clause_ids:
                    entry.defining_clause_ids.append(clause_id)

        # Step 2: Merge P1 pre-extracted terms
        if p1_terms:
            for pt in p1_terms:
                term_display = pt.get("term", "")
                if not term_display:
                    continue
                canon = _canonical(term_display)
                if canon not in entries:
                    entries[canon] = TermEntry(
                        canonical=canon,
                        display=term_display,
                        aliases=pt.get("aliases", []),
                    )
                entry = entries[canon]

                # Register aliases
                for alias in pt.get("aliases", []):
                    alias_canon = _canonical(alias)
                    if alias_canon not in entry.aliases:
                        entry.aliases.append(alias_canon)
                    # Also index aliases as canonical forms pointing to same entry
                    if alias_canon not in entries:
                        entries[alias_canon] = entry

                # Register defining clause
                defining_clause_id = pt.get("clause_id")
                if defining_clause_id and defining_clause_id not in entry.defining_clause_ids:
                    entry.defining_clause_ids.append(defining_clause_id)

        # Step 3: Scan for usage
        index = DefinedTermIndex(entries)
        for clause in clauses:
            clause_id = clause["id"]
            text = clause.get("text", "")
            for m_text in (index._term_re.finditer(text) if index._term_re else []):
                matched = m_text.group(0)
                canon = _canonical(matched)
                entry = entries.get(canon)
                if entry and clause_id not in entry.usage_clause_ids:
                    entry.usage_clause_ids.append(clause_id)

        return index
