"""
Stage 2: Rule-based section tree builder.

``build_section_tree(buffer, document_id)``
    → ``list[SectionNode]``  (flat list; children linked via ``children`` attribute)

Detection heuristics (in order of priority):
  1. Numbered headings: ``1.``, ``1.1``, ``1.1.1``, …
  2. Roman-numeral articles: ``ARTICLE I``, ``ARTICLE II``, …
  3. Numbered sections: ``SECTION 1``, ``SECTION 2``, …
  4. All-caps short lines (≤ 60 chars, ≥ 3 words)

Each ``SectionNode`` carries ``page``/``char_start``/``char_end`` so every
downstream clause span is anchored to a named section.

INVARIANT: Purely algorithmic — no model, no LLM, no external I/O.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from app.parser.models import CanonicalBuffer, SectionNode

# ── Heading patterns (ordered by priority) ───────────────────────────────────

_NUMBERED_RE = re.compile(
    r"^[ \t]*(\d+(?:\.\d+)*)\.?[ \t]+(.+?)[ \t]*$",
    re.MULTILINE,
)

_ARTICLE_RE = re.compile(
    r"^[ \t]*(ARTICLE\s+[IVXLCDM]+)[ \t]*[:\-–—]?[ \t]*(.*)$",
    re.MULTILINE | re.IGNORECASE,
)

_SECTION_RE = re.compile(
    r"^[ \t]*(SECTION\s+\d+(?:\.\d+)*)[ \t]*[:\-–—]?[ \t]*(.*)$",
    re.MULTILINE | re.IGNORECASE,
)

_ALLCAPS_RE = re.compile(
    r"^[ \t]*([A-Z][A-Z\s\-&/,\.]{2,59})[ \t]*$",
    re.MULTILINE,
)

# ── Level derivation ──────────────────────────────────────────────────────────

def _level_from_number(num_str: str) -> int:
    """``1`` → 1, ``1.2`` → 2, ``1.2.3`` → 3"""
    return len(num_str.split("."))


# ── Main entry point ──────────────────────────────────────────────────────────

def build_section_tree(
    buffer: CanonicalBuffer,
    document_id: str,
) -> List[SectionNode]:
    """
    Parse the canonical buffer into a flat ordered list of ``SectionNode``
    objects with parent/child linkage.

    Returns a list where the first element is an implicit root node covering
    the entire document, and subsequent elements are detected headings.
    """
    text = buffer.text

    # Collect all candidate heading matches
    candidates: List[Tuple[int, int, str, int]] = []
    # (char_start, char_end_of_line, heading_text, level)

    seen_spans: set[int] = set()

    def _add(match: re.Match, heading: str, level: int) -> None:
        start = match.start()
        end = match.end()
        if start in seen_spans:
            return
        seen_spans.add(start)
        candidates.append((start, end, heading.strip(), level))

    for m in _NUMBERED_RE.finditer(text):
        num = m.group(1)
        label = m.group(2).strip()
        _add(m, f"{num} {label}", _level_from_number(num))

    for m in _ARTICLE_RE.finditer(text):
        _add(m, m.group(0).strip(), 1)

    for m in _SECTION_RE.finditer(text):
        _add(m, m.group(0).strip(), 2)

    for m in _ALLCAPS_RE.finditer(text):
        heading = m.group(1).strip()
        # Filter noise: must be ≥ 3 chars and contain at least one letter
        if len(heading) >= 3 and re.search(r"[A-Z]", heading):
            # Skip if already covered by a numbered heading at the same offset
            if m.start() not in seen_spans:
                seen_spans.add(m.start())
                candidates.append((m.start(), m.end(), heading, 2))

    # Sort by char offset
    candidates.sort(key=lambda x: x[0])

    # ── Build flat node list ──────────────────────────────────────────────────

    nodes: List[SectionNode] = []
    ordinal = 0

    # Implicit root node
    root = SectionNode(
        id=f"{document_id}:s0",
        heading="[ROOT]",
        level=0,
        page=1,
        char_start=0,
        char_end=max(len(text), 1),
    )
    nodes.append(root)

    for i, (start, line_end, heading, level) in enumerate(candidates):
        # char_end = start of next candidate (or end of buffer)
        if i + 1 < len(candidates):
            char_end = candidates[i + 1][0]
        else:
            char_end = len(text)

        # Ensure non-empty span: skip degenerate entries
        if char_end <= start:
            char_end = start + 1

        page = buffer.page_at(start)
        ordinal += 1
        node = SectionNode(
            id=f"{document_id}:s{ordinal}",
            heading=heading,
            level=level,
            page=page,
            char_start=start,
            char_end=char_end,
        )
        nodes.append(node)

    # ── Wire parent/child relationships ──────────────────────────────────────

    stack: List[SectionNode] = [root]

    for node in nodes[1:]:
        # Pop stack until we find a parent with lower level
        while len(stack) > 1 and stack[-1].level >= node.level:
            stack.pop()
        parent = stack[-1]
        node.parent_id = parent.id
        parent.children.append(node)
        stack.append(node)

    return nodes
