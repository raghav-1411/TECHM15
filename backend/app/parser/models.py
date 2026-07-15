"""
Internal dataclasses for the P1 parsing pipeline.

These are NOT Pydantic models — they are lightweight dataclasses used
internally by the parser modules and converted to Pydantic schemas before
leaving the parser layer.

No external API surfaces these types directly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CharProvenance:
    """
    Maps a single character in the canonical buffer to its source page and
    original byte offset within that page's text stream.
    """
    page: int          # 1-indexed page number
    original_offset: int  # byte offset within the per-page character sequence


@dataclass
class CanonicalBuffer:
    """
    The single UTF-8 text buffer produced by Stage 1 (normalize).

    ``text``       — full document text, page breaks represented as ``\x0c``.
    ``provenance`` — parallel list; ``provenance[i]`` describes ``text[i]``.

    Invariant: ``len(text) == len(provenance)``.
    """
    text: str
    provenance: List[CharProvenance]

    def __post_init__(self) -> None:
        if len(self.text) != len(self.provenance):
            raise ValueError(
                f"CanonicalBuffer text length ({len(self.text)}) "
                f"must match provenance length ({len(self.provenance)})"
            )

    def page_at(self, char_index: int) -> int:
        """Return the 1-indexed page number for a given character index."""
        return self.provenance[char_index].page


@dataclass
class SectionNode:
    """
    A node in the document section tree produced by Stage 2 (section parser).

    ``id``          — stable identifier: ``{document_id}:s{ordinal}``
    ``heading``     — raw heading text (may be empty for implicit root)
    ``level``       — nesting depth (0 = document root)
    ``page``        — 1-indexed page where the section heading appears
    ``char_start``  — inclusive start offset in the canonical buffer
    ``char_end``    — exclusive end offset in the canonical buffer
    ``children``    — ordered child sections
    """
    id: str
    heading: str
    level: int
    page: int
    char_start: int
    char_end: int
    children: List["SectionNode"] = field(default_factory=list)
    parent_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.char_end <= self.char_start:
            raise ValueError(
                f"SectionNode char_end ({self.char_end}) must be > char_start ({self.char_start})"
            )
        if self.page < 1:
            raise ValueError(f"SectionNode page must be >= 1, got {self.page}")


@dataclass
class ClauseSpan:
    """
    A single extractable clause span produced by Stage 3 (clause extractor).

    Invariant (enforced by ``__post_init__``):
      - ``char_end > char_start``
      - ``page >= 1``
      - ``text == canonical_buffer.text[char_start:char_end]``  (caller's responsibility)
    """
    page: int
    char_start: int
    char_end: int
    text: str
    section_id: Optional[str] = None
    is_table: bool = False
    table_id: Optional[str] = None

    def __post_init__(self) -> None:
        if self.char_end <= self.char_start:
            raise ValueError(
                f"ClauseSpan char_end ({self.char_end}) must be > char_start ({self.char_start})"
            )
        if self.page < 1:
            raise ValueError(f"ClauseSpan page must be >= 1, got {self.page}")


@dataclass
class TableArtifact:
    """
    A structured table captured by the PDF parser (pdfplumber table extraction).

    ``section_id`` links back to the enclosing SectionNode so the graph edge
    ``CONTAINS_TABLE_DATA`` can be written without re-scanning.
    """
    id: str                        # stable: ``{document_id}:t{ordinal}``
    page: int
    rows: int
    cols: int
    data: List[List[Any]]          # raw cell values (str | None)
    section_id: Optional[str] = None
    clause_id: Optional[str] = None  # set after clause extraction if table → clause
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    text: Optional[str] = None
    kind: str = "general"
    bbox: Optional[Dict[str, float]] = None  # pdfplumber bbox for debug
