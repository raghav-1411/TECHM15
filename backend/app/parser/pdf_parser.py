"""
Stage 1 & 2 (partial): Document normalization → CanonicalBuffer.

``detect_format(mime_type)``    — maps MIME to SourceType
``to_canonical_buffer(bytes, mime_type)``
    → ``(CanonicalBuffer, list[TableArtifact], page_count)``

Supports:
  - ``text/plain``  — UTF-8 / latin-1 TXT; byte-offset preserving
  - ``text/html``   — BS4 HTM strip; block tags → newlines; offset map
  - ``application/pdf`` — pdfplumber primary; PyMuPDF fallback for text

Idempotent: identical input bytes → byte-identical CanonicalBuffer.

INVARIANT: This module NEVER calls the LLM API.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
from typing import List, Tuple

from app.constants import SourceType
from app.parser.models import CanonicalBuffer, CharProvenance, TableArtifact
from app.parser.table_extractor import build_table_artifact, serialize_table

logger = logging.getLogger(__name__)

# Page-break sentinel (replaces form-feed / PDF page boundaries)
_PAGE_BREAK = "\x0c"


def detect_format(mime_type: str) -> SourceType:
    """
    Map a MIME type string to a ``SourceType`` enum value.

    Raises
    ------
    ValueError
        If the MIME type is not in the allowed set.
    """
    mapping = {
        "application/pdf": SourceType.PDF,
        "text/plain": SourceType.TXT,
        "text/html": SourceType.HTM,
    }
    clean = mime_type.split(";")[0].strip().lower()
    if clean not in mapping:
        raise ValueError(
            f"Unsupported MIME type '{mime_type}'. "
            f"Allowed: {', '.join(mapping.keys())}"
        )
    return mapping[clean]


def to_canonical_buffer(
    data: bytes,
    mime_type: str,
    document_id: str = "unknown",
) -> Tuple[CanonicalBuffer, List[TableArtifact], int]:
    """
    Normalize raw document bytes into a UTF-8 CanonicalBuffer.

    Returns
    -------
    (CanonicalBuffer, tables, page_count)
        ``CanonicalBuffer`` — full UTF-8 text with per-char provenance.
        ``tables`` — list of TableArtifact (PDF only; empty for TXT/HTM).
        ``page_count`` — number of pages (1 for TXT/HTM, real count for PDF).

    Notes
    -----
    The output is deterministic: same bytes → same buffer (byte-identical).
    """
    fmt = detect_format(mime_type)

    if fmt == SourceType.TXT:
        return _normalize_txt(data)
    elif fmt == SourceType.HTM:
        return _normalize_htm(data)
    else:
        return _normalize_pdf(data, document_id)


# ── TXT normalization ─────────────────────────────────────────────────────────

def _normalize_txt(data: bytes) -> Tuple[CanonicalBuffer, List[TableArtifact], int]:
    """Decode TXT bytes; each character maps to page=1."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")

    provenance = [CharProvenance(page=1, original_offset=i) for i in range(len(text))]
    return CanonicalBuffer(text=text, provenance=provenance), [], 1


# ── HTM normalization ─────────────────────────────────────────────────────────

def _normalize_htm(data: bytes) -> Tuple[CanonicalBuffer, List[TableArtifact], int]:
    """
    Strip HTML to plain text preserving block-tag boundaries as newlines.

    Uses BS4 + lxml; falls back to html.parser if lxml is absent.
    """
    try:
        from bs4 import BeautifulSoup, NavigableString, Tag  # type: ignore[import]
    except ImportError as exc:
        raise RuntimeError(
            "beautifulsoup4 is required for HTML parsing. "
            "Run: uv pip install beautifulsoup4 lxml"
        ) from exc

    _BLOCK_TAGS = {
        "p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6",
        "tr", "td", "th", "section", "article", "header", "footer",
        "blockquote", "pre",
    }

    try:
        soup = BeautifulSoup(data, "lxml")
    except Exception:
        soup = BeautifulSoup(data, "html.parser")

    # Remove script/style
    for tag in soup(["script", "style"]):
        tag.decompose()

    parts: list[str] = []

    def _walk(node: object) -> None:
        from bs4 import NavigableString, Tag  # noqa: F811
        if isinstance(node, NavigableString):
            parts.append(str(node))
        elif isinstance(node, Tag):
            if node.name in _BLOCK_TAGS:
                parts.append("\n")
            for child in node.children:
                _walk(child)
            if node.name in _BLOCK_TAGS:
                parts.append("\n")

    _walk(soup)

    text = re.sub(r"\n{3,}", "\n\n", "".join(parts))
    provenance = [CharProvenance(page=1, original_offset=i) for i in range(len(text))]
    return CanonicalBuffer(text=text, provenance=provenance), [], 1


# ── PDF normalization ─────────────────────────────────────────────────────────

def _normalize_pdf(
    data: bytes,
    document_id: str,
) -> Tuple[CanonicalBuffer, List[TableArtifact], int]:
    """
    Extract text from a PDF with per-char page provenance.

    Primary: pdfplumber (also captures tables).
    Fallback: PyMuPDF (fitz) for difficult PDFs.

    Returns byte-identical output for identical input.
    """
    # Try pdfplumber first
    try:
        return _pdf_via_pdfplumber(data, document_id)
    except Exception as exc:
        logger.warning("pdfplumber extraction failed (%s); trying PyMuPDF fallback", exc)

    # Fallback to PyMuPDF
    try:
        return _pdf_via_pymupdf(data, document_id)
    except Exception as exc:
        logger.error("PyMuPDF extraction also failed: %s", exc)
        raise RuntimeError(f"Could not extract text from PDF: {exc}") from exc


def _pdf_via_pdfplumber(
    data: bytes,
    document_id: str,
) -> Tuple[CanonicalBuffer, List[TableArtifact], int]:
    """Extract text + tables using pdfplumber."""
    try:
        import pdfplumber  # type: ignore[import]
    except ImportError as exc:
        raise RuntimeError(
            "pdfplumber is required for PDF parsing. "
            "Run: uv pip install pdfplumber"
        ) from exc

    text_parts: list[str] = []
    provenance: list[CharProvenance] = []
    tables: list[TableArtifact] = []
    table_ordinal = 0

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        page_count = len(pdf.pages)

        for page_num, page in enumerate(pdf.pages, start=1):
            # Capture tables before text so we can preserve row/column structure
            # as first-class canonical spans on the same page.
            page_tables = page.extract_tables() or []
            page_table_artifacts: list[TableArtifact] = []
            for tbl in page_tables:
                if not tbl:
                    continue
                table_ordinal += 1
                artifact = build_table_artifact(
                    table_id=f"{document_id}:t{table_ordinal}",
                    page=page_num,
                    raw_rows=tbl,
                )
                if artifact is not None:
                    page_table_artifacts.append(artifact)

            page_text: str = page.extract_text(x_tolerance=3, y_tolerance=3) or ""

            # Add page text + page-break sentinel
            for i, ch in enumerate(page_text):
                provenance.append(CharProvenance(page=page_num, original_offset=i))
            text_parts.append(page_text)

            for artifact in page_table_artifacts:
                table_text = serialize_table(artifact)
                prefix = "\n\n"
                start = sum(len(part) for part in text_parts) + len(prefix)
                artifact.char_start = start
                artifact.char_end = start + len(table_text)
                artifact.text = table_text

                text_parts.append(prefix)
                provenance.extend(
                    CharProvenance(page=page_num, original_offset=len(page_text))
                    for _ in prefix
                )
                text_parts.append(table_text)
                provenance.extend(
                    CharProvenance(page=page_num, original_offset=len(page_text))
                    for _ in table_text
                )
                tables.append(artifact)

            if page_num < page_count:
                provenance.append(CharProvenance(page=page_num, original_offset=len(page_text)))
                text_parts.append(_PAGE_BREAK)

    full_text = "".join(text_parts)
    return CanonicalBuffer(text=full_text, provenance=provenance), tables, page_count


def _pdf_via_pymupdf(
    data: bytes,
    document_id: str,
) -> Tuple[CanonicalBuffer, List[TableArtifact], int]:
    """Extract text using PyMuPDF (fitz) as a fallback."""
    try:
        import fitz  # type: ignore[import]  # PyMuPDF
    except ImportError as exc:
        raise RuntimeError(
            "pymupdf is required as a PDF parsing fallback. "
            "Run: uv pip install pymupdf"
        ) from exc

    text_parts: list[str] = []
    provenance: list[CharProvenance] = []

    doc = fitz.open(stream=data, filetype="pdf")
    page_count = len(doc)

    for page_num in range(page_count):
        page = doc[page_num]
        page_text: str = page.get_text("text") or ""
        pg = page_num + 1  # 1-indexed

        for i, ch in enumerate(page_text):
            provenance.append(CharProvenance(page=pg, original_offset=i))
        text_parts.append(page_text)

        if pg < page_count:
            provenance.append(CharProvenance(page=pg, original_offset=len(page_text)))
            text_parts.append(_PAGE_BREAK)

    doc.close()
    full_text = "".join(text_parts)
    return CanonicalBuffer(text=full_text, provenance=provenance), [], page_count


# ── Text-layer guard ──────────────────────────────────────────────────────────

def has_text_layer(buffer: CanonicalBuffer, page_count: int, threshold: int) -> bool:
    """
    Return True if the document has a usable text layer.

    Checks: average extractable chars per page >= ``threshold``.
    Image-only / scanned PDFs fall below this → UNPROCESSABLE_NO_TEXT_LAYER.
    """
    if page_count == 0:
        return False
    # Count non-whitespace, non-sentinel chars
    text_chars = sum(
        1 for ch in buffer.text
        if ch not in ("\x0c", " ", "\t", "\n", "\r")
    )
    return (text_chars / page_count) >= threshold
