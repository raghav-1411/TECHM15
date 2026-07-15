"""
Reference parser for P2: Clause Dependency Detection.

``parse_references(text) -> list[RawRef]``
    Extract all cross-references from a clause's text using regex.

``resolve(raw_ref, section_index, scope) -> ResolvedRef | AmbiguousRef``
    Map a raw reference string to one (or more) section IDs in the given scope.

Grammar handled:
  - "Section 4.2", "Section 4", "section 7"
  - "§7", "§ 7.2.1"
  - "Exhibit B", "Exhibit A-1"
  - "Schedule 1", "Schedule A"
  - "the foregoing clause", "the foregoing paragraph"
  - "clause 9.1", "Article III"

Design decisions:
  - Regex-only: deterministic, zero external dependencies, zero LLM calls.
  - Forward references resolve identically to backward ones (full index pre-loaded).
  - Multiple in-scope matches → AmbiguousRef (no edge emitted, conflict report raised).
  - Out-of-scope reference (different exhibit) → AmbiguousRef.

INVARIANT: This module never calls the LLM API.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class RawRef:
    """A cross-reference string extracted from clause text."""
    matched_text: str       # the verbatim match, e.g. "Section 4.2"
    ref_type: str           # "section" | "exhibit" | "schedule" | "foregoing" | "article"
    identifier: str         # normalized identifier, e.g. "4.2", "B", "1", "A"
    char_start: int         # start offset within the clause text
    char_end: int           # end offset within the clause text


@dataclass
class ResolvedRef:
    """A raw reference successfully resolved to a single section node."""
    raw: RawRef
    section_id: str         # the resolved section node ID
    document_id: str        # owning document (scope)


@dataclass
class AmbiguousRef:
    """A raw reference that matched zero or multiple candidates — no edge emitted."""
    raw: RawRef
    candidates: List[str]   # list of section_ids that matched (empty = not found)
    reason: str             # "not_found" | "ambiguous" | "out_of_scope"


# ── Regex grammar ─────────────────────────────────────────────────────────────

# Match "Section 4.2", "section 7", "SECTION 4.2.1"
_RE_SECTION = re.compile(
    r"\b[Ss]ection\s+(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)

# Match "§7", "§ 7.2.1"
_RE_SECTION_SYMBOL = re.compile(
    r"§\s*(\d+(?:\.\d+)*)",
)

# Match "clause 9.1", "Clause 3"
_RE_CLAUSE = re.compile(
    r"\b[Cc]lause\s+(\d+(?:\.\d+)*)",
    re.IGNORECASE,
)

# Match "Article III", "Article 4", "ARTICLE II"
_RE_ARTICLE = re.compile(
    r"\b[Aa]rticle\s+([IVXLCDM]+|\d+)",
    re.IGNORECASE,
)

# Match "Exhibit B", "Exhibit A-1", "exhibit c" — identifier is just the
# letter/number; a trailing "-N" sub-index is consumed but not captured.
_RE_EXHIBIT = re.compile(
    r"\b[Ee]xhibit\s+([A-Z0-9])(?:-\d+)?",
    re.IGNORECASE,
)

# Match "Schedule 1", "Schedule A", "Schedule A-2"
_RE_SCHEDULE = re.compile(
    r"\b[Ss]chedule\s+([A-Z0-9](?:-\d+)?)",
    re.IGNORECASE,
)

# Match "the foregoing clause", "the foregoing paragraph", "the foregoing section"
_RE_FOREGOING = re.compile(
    r"\bthe\s+foregoing\s+(?:clause|paragraph|section|provision)\b",
    re.IGNORECASE,
)

_ROMAN_MAP = {
    "I": "1", "II": "2", "III": "3", "IV": "4", "V": "5",
    "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10",
    "XI": "11", "XII": "12", "XIII": "13", "XIV": "14", "XV": "15",
    "XVI": "16", "XVII": "17", "XVIII": "18", "XIX": "19", "XX": "20",
}


def _roman_to_arabic(s: str) -> str:
    """Convert a Roman numeral string to its Arabic equivalent, or return as-is."""
    return _ROMAN_MAP.get(s.upper(), s)


# ── Public API ────────────────────────────────────────────────────────────────

def parse_references(text: str) -> List[RawRef]:
    """
    Extract all cross-references from clause text.

    Parameters
    ----------
    text:
        The raw text of a single clause.

    Returns
    -------
    list[RawRef]
        All extracted references in order of appearance.
        Overlapping matches are deduplicated by character offset.
    """
    refs: List[RawRef] = []
    seen_starts: set[int] = set()

    def _add(m: re.Match, ref_type: str, identifier: str) -> None:
        if m.start() in seen_starts:
            return
        seen_starts.add(m.start())
        refs.append(
            RawRef(
                matched_text=m.group(0),
                ref_type=ref_type,
                identifier=identifier,
                char_start=m.start(),
                char_end=m.end(),
            )
        )

    for m in _RE_SECTION.finditer(text):
        _add(m, "section", m.group(1))

    for m in _RE_SECTION_SYMBOL.finditer(text):
        _add(m, "section", m.group(1))

    for m in _RE_CLAUSE.finditer(text):
        _add(m, "section", m.group(1))

    for m in _RE_ARTICLE.finditer(text):
        _add(m, "section", _roman_to_arabic(m.group(1)))

    for m in _RE_EXHIBIT.finditer(text):
        _add(m, "exhibit", m.group(1).upper())

    for m in _RE_SCHEDULE.finditer(text):
        _add(m, "schedule", m.group(1).upper())

    for m in _RE_FOREGOING.finditer(text):
        _add(m, "foregoing", "")

    # Sort by position
    refs.sort(key=lambda r: r.char_start)
    return refs


def resolve(
    raw_ref: RawRef,
    section_index: Dict[str, List[str]],
    scope_document_id: str,
    all_document_ids: Optional[Sequence[str]] = None,
    preceding_clause_section_id: Optional[str] = None,
) -> ResolvedRef | AmbiguousRef:
    """
    Resolve a raw reference to a section node.

    Parameters
    ----------
    raw_ref:
        The reference extracted by ``parse_references``.
    section_index:
        Mapping of ``normalized_heading -> list[section_id]``.
        A section_id encodes its document scope via the prefix
        ``"{document_id}:{section_ordinal}"``.
    scope_document_id:
        The document that owns the clause making the reference.
        Used to filter in-scope matches.
    all_document_ids:
        All document IDs in the workspace (for out-of-scope detection).
    preceding_clause_section_id:
        The section_id of the clause immediately preceding this one,
        used to resolve "the foregoing" references.

    Returns
    -------
    ResolvedRef | AmbiguousRef
        ResolvedRef when exactly one in-scope target is found.
        AmbiguousRef when zero or multiple candidates exist.
    """
    if raw_ref.ref_type == "foregoing":
        if preceding_clause_section_id is not None:
            return ResolvedRef(
                raw=raw_ref,
                section_id=preceding_clause_section_id,
                document_id=scope_document_id,
            )
        return AmbiguousRef(
            raw=raw_ref,
            candidates=[],
            reason="not_found",
        )

    # Build lookup key variants
    lookup_keys = _build_lookup_keys(raw_ref)

    # Collect all candidates
    candidates: List[str] = []
    for key in lookup_keys:
        candidates.extend(section_index.get(key, []))

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique_candidates: List[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            unique_candidates.append(c)

    # Filter to in-scope (same document)
    in_scope = [c for c in unique_candidates if c.startswith(scope_document_id + ":")]

    if len(in_scope) == 1:
        return ResolvedRef(
            raw=raw_ref,
            section_id=in_scope[0],
            document_id=scope_document_id,
        )
    elif len(in_scope) == 0:
        # Check if it exists but in a different document
        out_of_scope = [c for c in unique_candidates if not c.startswith(scope_document_id + ":")]
        if out_of_scope:
            return AmbiguousRef(
                raw=raw_ref,
                candidates=out_of_scope,
                reason="out_of_scope",
            )
        return AmbiguousRef(
            raw=raw_ref,
            candidates=[],
            reason="not_found",
        )
    else:
        return AmbiguousRef(
            raw=raw_ref,
            candidates=in_scope,
            reason="ambiguous",
        )


def _build_lookup_keys(raw_ref: RawRef) -> List[str]:
    """Return all normalized heading strings to try for this reference."""
    identifier = raw_ref.identifier
    ref_type = raw_ref.ref_type

    if ref_type == "section":
        return [
            f"section_{identifier}",
            f"sec_{identifier}",
            f"§{identifier}",
            identifier,  # bare number match
        ]
    elif ref_type == "exhibit":
        return [
            f"exhibit_{identifier}",
            f"exhibit_{identifier.lower()}",
        ]
    elif ref_type == "schedule":
        return [
            f"schedule_{identifier}",
            f"schedule_{identifier.lower()}",
        ]
    return []


def build_section_index(sections: List[dict]) -> Dict[str, List[str]]:
    """
    Build the lookup index from a list of section dicts.

    Parameters
    ----------
    sections:
        Each dict must have ``id`` (str) and ``heading`` (Optional[str]).
        The ``id`` must be in the form ``"{document_id}:{ordinal}"``.

    Returns
    -------
    dict[str, list[str]]
        Maps normalized key variants → list of section_ids.
    """
    index: Dict[str, List[str]] = {}

    def _add(key: str, section_id: str) -> None:
        index.setdefault(key, []).append(section_id)

    for s in sections:
        sid: str = s["id"]
        heading: str = (s.get("heading") or "").strip()

        if not heading:
            continue

        heading_lower = heading.lower()

        # Match "Section X.Y", "section X", etc.
        m = _RE_SECTION.search(heading)
        if m:
            num = m.group(1)
            _add(f"section_{num}", sid)
            _add(f"sec_{num}", sid)
            _add(f"§{num}", sid)
            _add(num, sid)
            continue

        m = _RE_SECTION_SYMBOL.search(heading)
        if m:
            num = m.group(1)
            _add(f"section_{num}", sid)
            _add(f"§{num}", sid)
            _add(num, sid)
            continue

        m = _RE_CLAUSE.search(heading)
        if m:
            num = m.group(1)
            _add(f"section_{num}", sid)
            _add(num, sid)
            continue

        m = _RE_ARTICLE.search(heading)
        if m:
            num = _roman_to_arabic(m.group(1))
            _add(f"section_{num}", sid)
            _add(num, sid)
            continue

        m = _RE_EXHIBIT.search(heading)
        if m:
            ident = m.group(1).upper()
            _add(f"exhibit_{ident}", sid)
            continue

        m = _RE_SCHEDULE.search(heading)
        if m:
            ident = m.group(1).upper()
            _add(f"schedule_{ident}", sid)
            continue

    return index
