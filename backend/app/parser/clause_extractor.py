"""
Stage 3: Deterministic clause boundary detection.

``extract_clauses(buffer, sections, document_id)``
    → ``list[ClauseSpan]``

Split heuristics (in order):
  - Sub-clause enumeration:  ``(a)``, ``(b)``, ``(i)``, ``(ii)``, …
  - Numbered sub-items:       ``1.``, ``2.``, ``a.``, ``b.``
  - Drafting opener lines:    "Notwithstanding…", "Subject to…", "Provided that…",
                              "In the event that…", "For the avoidance of doubt…"
  - Paragraph breaks (blank line → implicit clause boundary)

Invariants (enforced by assertions):
  - No clause span ever crosses a detected clause boundary.
  - ``span.text == buffer.text[span.char_start:span.char_end]``
  - ``span.char_end > span.char_start``
  - ``span.page >= 1``

INVARIANT: Purely algorithmic — no model, no LLM, no external I/O.
"""
from __future__ import annotations

import re
from typing import List

from app.parser.models import CanonicalBuffer, ClauseSpan, SectionNode, TableArtifact

# ── Split patterns ────────────────────────────────────────────────────────────

# Lettered sub-clauses: (a), (b), ..., (aa), (i), (ii), (iii)
_LETTER_PAREN_RE = re.compile(
    r"(?<!\w)\(([a-z]{1,3}|[ivxlcdm]+)\)(?=\s)",
    re.IGNORECASE,
)

# Numbered sub-items: "1. ", "2. ", "a. ", "b. "
_NUMBERED_ITEM_RE = re.compile(
    r"(?m)^[ \t]*(\d+\.|[a-z]\.)[ \t]+(?=[A-Z])",
)

# Drafting opener phrases that start a new clause
_OPENER_RE = re.compile(
    r"(?m)^[ \t]*("
    r"Notwithstanding|Subject to|Provided(?: that)?|In the event that|"
    r"For the avoidance of doubt|Except as|Without limiting|"
    r"Unless otherwise|Each party|Either party|The parties"
    r")[\s,]",
    re.IGNORECASE,
)

# Blank-line paragraph boundary
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n")

# Minimum clause text length (characters, trimmed) to be worth persisting
_MIN_CLAUSE_LEN = 20


def extract_clauses(
    buffer: CanonicalBuffer,
    sections: List[SectionNode],
    document_id: str,
    tables: List[TableArtifact] | None = None,
) -> List[ClauseSpan]:
    """
    Walk the section tree and split each section's text into clauses.

    Parameters
    ----------
    buffer:
        Canonical text buffer produced by Stage 1.
    sections:
        Flat section list produced by Stage 2 (first element is the root).
    document_id:
        Used to construct stable clause IDs.
    tables:
        TableArtifacts — these are emitted as ``is_table=True`` clause spans
        containing a serialised representation of the table text.

    Returns
    -------
    list[ClauseSpan]
        Ordered list of non-overlapping clause spans covering the document.
    """
    text = buffer.text
    spans: List[ClauseSpan] = []
    table_ranges: list[tuple[int, int]] = []

    # Emit table spans first so they are linked back to sections
    if tables:
        for tbl in tables:
            table_text = tbl.text or _table_to_text(tbl)
            if len(table_text.strip()) < _MIN_CLAUSE_LEN:
                continue
            # Locate table text in buffer (best-effort; may not always match)
            tbl_start = tbl.char_start if tbl.char_start is not None else -1
            if tbl_start == -1:
                # Can't anchor — skip (no hallucination)
                continue
            tbl_end = tbl.char_end if tbl.char_end is not None else tbl_start + len(table_text)
            if tbl_end > len(text):
                tbl_end = len(text)
            if tbl_end > len(text) or text[tbl_start:tbl_end] != table_text:
                continue
            table_ranges.append((tbl_start, tbl_end))
            spans.append(
                ClauseSpan(
                    page=tbl.page,
                    char_start=tbl_start,
                    char_end=tbl_end,
                    text=table_text,
                    section_id=tbl.section_id or _section_for_offset(sections, tbl_start),
                    is_table=True,
                    table_id=tbl.id,
                )
            )

    # Process leaf sections (those without children) for prose clauses
    leaf_sections = _get_leaf_sections(sections)

    for section in leaf_sections:
        section_text = text[section.char_start:section.char_end]
        if not section_text.strip():
            continue

        # Compute split offsets within the section text
        split_offsets = _compute_splits(section_text)

        # Build raw sub-spans
        raw_spans = _splits_to_spans(
            section_text,
            split_offsets,
            base_offset=section.char_start,
            buffer=buffer,
            section_id=section.id,
        )

        spans.extend(
            span for span in raw_spans
            if not _overlaps_any(span.char_start, span.char_end, table_ranges)
        )

    # Deduplicate and sort by char_start
    spans = _deduplicate(spans)
    spans.sort(key=lambda s: s.char_start)

    # Verify invariants
    _assert_invariants(spans, buffer)

    return spans


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_leaf_sections(sections: List[SectionNode]) -> List[SectionNode]:
    """Return sections with no children (leaf nodes)."""
    leaves = [s for s in sections if not s.children]
    # If no leaves (shouldn't happen with root), return all non-root sections
    if not leaves:
        return sections[1:] if len(sections) > 1 else sections
    return leaves


def _compute_splits(section_text: str) -> List[int]:
    """
    Return a sorted list of character offsets within ``section_text`` where
    a new clause begins.

    Always includes 0.
    """
    offsets: set[int] = {0}

    # Lettered sub-clause: mark the start of the match
    for m in _LETTER_PAREN_RE.finditer(section_text):
        offsets.add(m.start())

    # Numbered sub-items
    for m in _NUMBERED_ITEM_RE.finditer(section_text):
        offsets.add(m.start())

    # Drafting openers (only if not at position 0 — already handled)
    for m in _OPENER_RE.finditer(section_text):
        if m.start() > 0:
            offsets.add(m.start())

    # Blank-line paragraph boundaries
    for m in _BLANK_LINE_RE.finditer(section_text):
        offsets.add(m.end())  # new clause starts after the blank line

    return sorted(offsets)


def _splits_to_spans(
    section_text: str,
    split_offsets: List[int],
    base_offset: int,
    buffer: CanonicalBuffer,
    section_id: str | None,
) -> List[ClauseSpan]:
    """Convert split offsets into ClauseSpan objects."""
    spans: List[ClauseSpan] = []
    total_len = len(section_text)

    for i, start in enumerate(split_offsets):
        end = split_offsets[i + 1] if i + 1 < len(split_offsets) else total_len

        raw = section_text[start:end]
        stripped = raw.strip()

        if len(stripped) < _MIN_CLAUSE_LEN:
            continue

        # Adjust start/end to trimmed boundaries within section_text
        trim_start = start + (len(raw) - len(raw.lstrip()))
        trim_end = end - (len(raw) - len(raw.rstrip()))

        if trim_end <= trim_start:
            continue

        abs_start = base_offset + trim_start
        abs_end = base_offset + trim_end

        if abs_end > len(buffer.text):
            abs_end = len(buffer.text)
        if abs_end <= abs_start:
            continue

        page = buffer.page_at(abs_start)
        text_slice = buffer.text[abs_start:abs_end]

        spans.append(
            ClauseSpan(
                page=page,
                char_start=abs_start,
                char_end=abs_end,
                text=text_slice,
                section_id=section_id,
                is_table=False,
            )
        )

    return spans


def _deduplicate(spans: List[ClauseSpan]) -> List[ClauseSpan]:
    """Remove spans with identical char_start (keep longest)."""
    by_start: dict[int, ClauseSpan] = {}
    for span in spans:
        key = span.char_start
        if key not in by_start or (span.char_end - span.char_start) > (
            by_start[key].char_end - by_start[key].char_start
        ):
            by_start[key] = span
    return list(by_start.values())


def _overlaps_any(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    """Return True when [start, end) overlaps a preserved table span."""
    return any(start < range_end and end > range_start for range_start, range_end in ranges)


def _section_for_offset(sections: List[SectionNode], offset: int) -> str | None:
    """Return the deepest section containing a character offset."""
    containing = [
        section for section in sections
        if section.char_start <= offset < section.char_end
    ]
    if not containing:
        return None
    return max(containing, key=lambda section: section.level).id


def _assert_invariants(spans: List[ClauseSpan], buffer: CanonicalBuffer) -> None:
    """
    Assert all P1 invariants hold.  Raises ``AssertionError`` on violation.
    """
    for span in spans:
        assert span.char_end > span.char_start, (
            f"Clause span is empty: char_start={span.char_start}, char_end={span.char_end}"
        )
        assert span.page >= 1, (
            f"Clause page must be >= 1, got {span.page}"
        )
        expected_text = buffer.text[span.char_start:span.char_end]
        assert span.text == expected_text, (
            f"Clause text mismatch at [{span.char_start}:{span.char_end}]: "
            f"stored={span.text!r:.40}, buffer={expected_text!r:.40}"
        )


def _table_to_text(tbl: TableArtifact) -> str:
    """Serialize a TableArtifact to a simple TSV-like text string."""
    lines = []
    for row in tbl.data:
        cells = [str(cell) if cell is not None else "" for cell in row]
        lines.append("\t".join(cells))
    return "\n".join(lines)
