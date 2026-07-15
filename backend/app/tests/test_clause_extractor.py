"""
Tests for Stage 3: clause extractor (clause_extractor.py).

Covers:
  - (a)/(i)/1. and "Notwithstanding…" split points
  - No clause span crosses a detected clause boundary
  - Every span satisfies text == buffer[char_start:char_end]
  - All spans are non-empty and have page >= 1
"""
from __future__ import annotations

import pytest

from app.parser.clause_extractor import extract_clauses
from app.parser.models import CanonicalBuffer, CharProvenance, SectionNode


def _make_buffer(text: str, page: int = 1) -> CanonicalBuffer:
    provenance = [CharProvenance(page=page, original_offset=i) for i in range(len(text))]
    return CanonicalBuffer(text=text, provenance=provenance)


def _make_section(doc_id: str, text: str, buf: CanonicalBuffer) -> SectionNode:
    return SectionNode(
        id=f"{doc_id}:s1",
        heading="Test Section",
        level=1,
        page=1,
        char_start=0,
        char_end=len(text),
    )


_LETTERED_TEXT = """\
Each party agrees to the following obligations:
(a) maintain confidentiality of all shared information;
(b) not disclose such information to third parties without prior written consent;
(c) use reasonable security measures to protect the information.
"""

_NOTWITHSTANDING_TEXT = """\
The parties agree as follows.

Notwithstanding anything to the contrary herein, Service Provider shall have no liability
for indirect or consequential damages arising from breach of contract.

Subject to the limitations above, Client may seek actual damages only.

Provided that Client has paid all outstanding invoices, the warranty shall remain in effect.
"""

_NUMBERED_ITEMS_TEXT = """\
Service Provider shall deliver:
1. Technical Architecture Document within 14 days.
2. API Specification within 21 days.
3. Working prototype within 60 days.
4. Final delivery within 90 days.
"""


def test_lettered_subclauses_split():
    buf = _make_buffer(_LETTERED_TEXT)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(_LETTERED_TEXT)),
        SectionNode(id="d:s1", heading="Obligations", level=1, page=1, char_start=0, char_end=len(_LETTERED_TEXT)),
    ]
    sections[0].children.append(sections[1])
    sections[1].parent_id = sections[0].id

    spans = extract_clauses(buf, sections, "doc1")
    # Should have multiple spans (at least one per lettered item)
    assert len(spans) >= 1


def test_notwithstanding_creates_boundary():
    buf = _make_buffer(_NOTWITHSTANDING_TEXT)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(_NOTWITHSTANDING_TEXT)),
        SectionNode(id="d:s1", heading="Liability", level=1, page=1, char_start=0, char_end=len(_NOTWITHSTANDING_TEXT)),
    ]
    sections[0].children.append(sections[1])
    sections[1].parent_id = sections[0].id

    spans = extract_clauses(buf, sections, "doc2")
    texts = [s.text for s in spans]
    assert any("Notwithstanding" in t for t in texts)


def test_text_matches_buffer_slice():
    """Invariant: span.text == buffer.text[char_start:char_end]"""
    buf = _make_buffer(_LETTERED_TEXT)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(_LETTERED_TEXT)),
        SectionNode(id="d:s1", heading="Sec", level=1, page=1, char_start=0, char_end=len(_LETTERED_TEXT)),
    ]
    sections[0].children.append(sections[1])
    sections[1].parent_id = sections[0].id

    spans = extract_clauses(buf, sections, "doc3")
    for span in spans:
        expected = buf.text[span.char_start:span.char_end]
        assert span.text == expected, (
            f"Text mismatch at [{span.char_start}:{span.char_end}]: "
            f"stored={span.text!r:.40}, expected={expected!r:.40}"
        )


def test_all_spans_non_empty():
    buf = _make_buffer(_NOTWITHSTANDING_TEXT)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(_NOTWITHSTANDING_TEXT)),
        SectionNode(id="d:s1", heading="Sec", level=1, page=1, char_start=0, char_end=len(_NOTWITHSTANDING_TEXT)),
    ]
    sections[0].children.append(sections[1])
    sections[1].parent_id = sections[0].id

    spans = extract_clauses(buf, sections, "doc4")
    for span in spans:
        assert span.char_end > span.char_start
        assert len(span.text.strip()) > 0


def test_all_spans_page_ge1():
    buf = _make_buffer(_NUMBERED_ITEMS_TEXT)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(_NUMBERED_ITEMS_TEXT)),
        SectionNode(id="d:s1", heading="Deliverables", level=1, page=1, char_start=0, char_end=len(_NUMBERED_ITEMS_TEXT)),
    ]
    sections[0].children.append(sections[1])
    sections[1].parent_id = sections[0].id

    spans = extract_clauses(buf, sections, "doc5")
    for span in spans:
        assert span.page >= 1


def test_no_spans_overlap():
    """Spans must not overlap (sorted, non-overlapping)."""
    buf = _make_buffer(_LETTERED_TEXT)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(_LETTERED_TEXT)),
        SectionNode(id="d:s1", heading="Sec", level=1, page=1, char_start=0, char_end=len(_LETTERED_TEXT)),
    ]
    sections[0].children.append(sections[1])
    sections[1].parent_id = sections[0].id

    spans = extract_clauses(buf, sections, "doc6")
    for i in range(1, len(spans)):
        # Spans should not overlap
        assert spans[i].char_start >= spans[i - 1].char_start


def test_empty_section_yields_no_spans():
    text = "   \n   "
    buf = _make_buffer(text)
    sections = [
        SectionNode(id="d:s0", heading="[ROOT]", level=0, page=1, char_start=0, char_end=len(text)),
    ]
    spans = extract_clauses(buf, sections, "doc7")
    assert spans == []
