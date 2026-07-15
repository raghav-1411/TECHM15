"""
Tests for Stage 1: document normalization (pdf_parser.py).

Covers:
  - TXT normalization: idempotency, per-char provenance
  - HTM normalization: block tags stripped, per-char provenance
  - MIME detection: valid and invalid types
  - No-text-layer guard
"""
from __future__ import annotations

import pytest

from app.parser.pdf_parser import detect_format, has_text_layer, to_canonical_buffer
from app.constants import SourceType


# ── MIME detection ────────────────────────────────────────────────────────────

def test_detect_format_pdf():
    assert detect_format("application/pdf") == SourceType.PDF


def test_detect_format_txt():
    assert detect_format("text/plain") == SourceType.TXT


def test_detect_format_htm():
    assert detect_format("text/html") == SourceType.HTM


def test_detect_format_with_charset():
    assert detect_format("text/plain; charset=utf-8") == SourceType.TXT


def test_detect_format_unsupported():
    with pytest.raises(ValueError, match="Unsupported MIME type"):
        detect_format("application/msword")


# ── TXT normalization ─────────────────────────────────────────────────────────

_SAMPLE_TXT = b"Hello, World!\nThis is a test document."


def test_txt_canonical_buffer_content():
    buf, tables, page_count = to_canonical_buffer(_SAMPLE_TXT, "text/plain")
    assert buf.text == _SAMPLE_TXT.decode("utf-8")
    assert page_count == 1
    assert tables == []


def test_txt_provenance_length():
    buf, _, _ = to_canonical_buffer(_SAMPLE_TXT, "text/plain")
    assert len(buf.text) == len(buf.provenance)


def test_txt_provenance_all_page_1():
    buf, _, _ = to_canonical_buffer(_SAMPLE_TXT, "text/plain")
    for prov in buf.provenance:
        assert prov.page == 1


def test_txt_idempotency():
    buf1, _, _ = to_canonical_buffer(_SAMPLE_TXT, "text/plain")
    buf2, _, _ = to_canonical_buffer(_SAMPLE_TXT, "text/plain")
    assert buf1.text == buf2.text
    assert len(buf1.provenance) == len(buf2.provenance)


def test_txt_latin1_fallback():
    data = "café au lait".encode("latin-1")
    buf, _, _ = to_canonical_buffer(data, "text/plain")
    assert "caf" in buf.text


# ── HTM normalization ─────────────────────────────────────────────────────────

_SAMPLE_HTM = b"<html><body><h1>Heading</h1><p>First para.</p><p>Second para.</p></body></html>"


def test_htm_strips_tags():
    buf, tables, page_count = to_canonical_buffer(_SAMPLE_HTM, "text/html")
    assert "<html>" not in buf.text
    assert "<p>" not in buf.text
    assert "Heading" in buf.text
    assert "First para." in buf.text


def test_htm_page_count():
    _, _, page_count = to_canonical_buffer(_SAMPLE_HTM, "text/html")
    assert page_count == 1


def test_htm_provenance_all_page_1():
    buf, _, _ = to_canonical_buffer(_SAMPLE_HTM, "text/html")
    for prov in buf.provenance:
        assert prov.page == 1


def test_htm_provenance_length():
    buf, _, _ = to_canonical_buffer(_SAMPLE_HTM, "text/html")
    assert len(buf.text) == len(buf.provenance)


def test_htm_idempotency():
    buf1, _, _ = to_canonical_buffer(_SAMPLE_HTM, "text/html")
    buf2, _, _ = to_canonical_buffer(_SAMPLE_HTM, "text/html")
    assert buf1.text == buf2.text


# ── No-text-layer guard ───────────────────────────────────────────────────────

def test_has_text_layer_true():
    buf, _, _ = to_canonical_buffer(_SAMPLE_TXT, "text/plain")
    assert has_text_layer(buf, 1, threshold=10) is True


def test_has_text_layer_false_empty():
    from app.parser.models import CanonicalBuffer, CharProvenance
    # Empty buffer
    buf = CanonicalBuffer(text="", provenance=[])
    assert has_text_layer(buf, 0, threshold=50) is False


def test_has_text_layer_below_threshold():
    from app.parser.models import CanonicalBuffer, CharProvenance
    # Only 5 chars, threshold is 50 per page
    text = "Hello"
    prov = [CharProvenance(page=1, original_offset=i) for i in range(len(text))]
    buf = CanonicalBuffer(text=text, provenance=prov)
    assert has_text_layer(buf, 1, threshold=50) is False


def test_has_text_layer_above_threshold():
    text = "A" * 100
    from app.parser.models import CanonicalBuffer, CharProvenance
    prov = [CharProvenance(page=1, original_offset=i) for i in range(len(text))]
    buf = CanonicalBuffer(text=text, provenance=prov)
    assert has_text_layer(buf, 1, threshold=50) is True
