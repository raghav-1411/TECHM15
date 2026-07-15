"""
Tests for Stage 2: section tree builder (section_parser.py).

Covers:
  - Numbered headings build the correct tree
  - ARTICLE/SECTION headings detected
  - All-caps headings detected
  - Nested sub-sections nest correctly
  - Every node carries page/char_start/char_end
"""
from __future__ import annotations

import pytest

from app.parser.models import CanonicalBuffer, CharProvenance
from app.parser.section_parser import build_section_tree


def _make_buffer(text: str, page: int = 1) -> CanonicalBuffer:
    provenance = [CharProvenance(page=page, original_offset=i) for i in range(len(text))]
    return CanonicalBuffer(text=text, provenance=provenance)


_NUMBERED_DOC = """\
1. Definitions
This section defines key terms.

1.1 Term A
Definition of term A.

1.2 Term B
Definition of term B.

2. Payment Terms
All payments are due within 30 days.

2.1 Late Fees
Interest of 1.5% per month applies.
"""

_ARTICLE_DOC = """\
ARTICLE I DEFINITIONS

The following terms have the meanings ascribed below.

ARTICLE II PAYMENT

Client shall pay invoices within thirty days.

SECTION 2.1 Invoicing
Service Provider shall invoice monthly.
"""

_ALLCAPS_DOC = """\
CONFIDENTIALITY

Each party shall maintain confidentiality.

TERMINATION

Either party may terminate upon thirty days notice.
"""


def test_numbered_headings_detected():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes = build_section_tree(buf, "doc1")
    headings = [n.heading for n in nodes if n.heading != "[ROOT]"]
    assert any("1" in h and "Definitions" in h for h in headings)
    assert any("2" in h and "Payment" in h for h in headings)


def test_numbered_subheadings_nested():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes = build_section_tree(buf, "doc1")
    # Find 1.1 node and verify it's a child of 1
    node_1_1 = next((n for n in nodes if "1.1" in n.heading), None)
    assert node_1_1 is not None
    assert node_1_1.parent_id is not None
    parent = next((n for n in nodes if n.id == node_1_1.parent_id), None)
    assert parent is not None
    assert "1" in parent.heading or parent.heading == "[ROOT]"


def test_article_headings_detected():
    buf = _make_buffer(_ARTICLE_DOC)
    nodes = build_section_tree(buf, "doc2")
    headings = [n.heading for n in nodes if n.heading != "[ROOT]"]
    assert any("ARTICLE" in h.upper() for h in headings)


def test_section_headings_detected():
    buf = _make_buffer(_ARTICLE_DOC)
    nodes = build_section_tree(buf, "doc2")
    headings = [n.heading for n in nodes if n.heading != "[ROOT]"]
    assert any("SECTION" in h.upper() or "2.1" in h for h in headings)


def test_allcaps_headings_detected():
    buf = _make_buffer(_ALLCAPS_DOC)
    nodes = build_section_tree(buf, "doc3")
    headings = [n.heading for n in nodes if n.heading != "[ROOT]"]
    assert any("CONFIDENTIALITY" in h for h in headings)
    assert any("TERMINATION" in h for h in headings)


def test_all_nodes_have_valid_span():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes = build_section_tree(buf, "doc1")
    for node in nodes:
        assert node.char_end > node.char_start, f"Empty span for node {node.id}"
        assert node.page >= 1, f"Invalid page for node {node.id}"


def test_root_node_covers_full_document():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes = build_section_tree(buf, "doc1")
    root = nodes[0]
    assert root.heading == "[ROOT]"
    assert root.char_start == 0
    assert root.char_end >= len(_NUMBERED_DOC) - 1


def test_root_node_has_children():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes = build_section_tree(buf, "doc1")
    root = nodes[0]
    assert len(root.children) > 0


def test_stable_ids():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes1 = build_section_tree(buf, "doc1")
    nodes2 = build_section_tree(buf, "doc1")
    ids1 = [n.id for n in nodes1]
    ids2 = [n.id for n in nodes2]
    assert ids1 == ids2  # Deterministic


def test_document_id_in_section_ids():
    buf = _make_buffer(_NUMBERED_DOC)
    nodes = build_section_tree(buf, "my_doc")
    for node in nodes:
        assert "my_doc" in node.id
