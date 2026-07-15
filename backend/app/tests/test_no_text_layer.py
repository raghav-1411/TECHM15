"""
Tests for the no-text-layer guard (UNPROCESSABLE_NO_TEXT_LAYER).

Covers:
  - Image-only / sparse PDF → UNPROCESSABLE_NO_TEXT_LAYER, zero clauses persisted
  - Evidence Gap recorded in context
  - No fake clauses emitted
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.constants import DocumentStatus
from app.parser.models import CanonicalBuffer, CharProvenance
from app.parser.pdf_parser import has_text_layer


# ── has_text_layer guard ──────────────────────────────────────────────────────

def test_empty_buffer_fails_guard():
    buf = CanonicalBuffer(text="", provenance=[])
    assert has_text_layer(buf, 0, threshold=50) is False


def test_sparse_buffer_fails_guard():
    # 1 char across 10 pages → 0.1 chars/page < 50
    text = "A"
    prov = [CharProvenance(page=1, original_offset=0)]
    buf = CanonicalBuffer(text=text, provenance=prov)
    assert has_text_layer(buf, 10, threshold=50) is False


def test_whitespace_only_fails_guard():
    text = "   \n\n\t   " * 10
    prov = [CharProvenance(page=1, original_offset=i) for i in range(len(text))]
    buf = CanonicalBuffer(text=text, provenance=prov)
    assert has_text_layer(buf, 1, threshold=50) is False


def test_rich_buffer_passes_guard():
    text = "A" * 500
    prov = [CharProvenance(page=i // 100 + 1, original_offset=i % 100) for i in range(500)]
    buf = CanonicalBuffer(text=text, provenance=prov)
    assert has_text_layer(buf, 5, threshold=50) is True


# ── Full workflow: no-text-layer path ─────────────────────────────────────────

def test_no_text_layer_sets_unprocessable_status():
    """When buffer has no text layer, ingest returns UNPROCESSABLE status."""
    sparse_buffer = CanonicalBuffer(
        text="\x0c",  # only a page break
        provenance=[CharProvenance(page=1, original_offset=0)],
    )

    with patch("app.workflows.ingest.to_canonical_buffer", return_value=(sparse_buffer, [], 5)):
        with patch("app.workflows.ingest.has_text_layer", return_value=False):
            with patch("app.workflows.ingest._update_document"):
                with patch("app.workflows.ingest._finalize_document"):
                    from app.workflows.ingest import run_ingest

                    ctx = run_ingest(
                        document_id="test_doc_no_text",
                        filename="scanned.pdf",
                        data=b"%PDF-1.4 fake",
                        mime_type="application/pdf",
                    )

    assert ctx.status == DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value


def test_no_text_layer_writes_evidence_gap():
    """UNPROCESSABLE documents must emit at least one Evidence Gap."""
    sparse_buffer = CanonicalBuffer(
        text="\x0c",
        provenance=[CharProvenance(page=1, original_offset=0)],
    )

    with patch("app.workflows.ingest.to_canonical_buffer", return_value=(sparse_buffer, [], 5)):
        with patch("app.workflows.ingest.has_text_layer", return_value=False):
            with patch("app.workflows.ingest._update_document"):
                with patch("app.workflows.ingest._finalize_document"):
                    from app.workflows.ingest import run_ingest

                    ctx = run_ingest(
                        document_id="test_doc_no_text_2",
                        filename="scanned.pdf",
                        data=b"%PDF-1.4 fake",
                        mime_type="application/pdf",
                    )

    assert len(ctx.evidence_gaps) >= 1
    assert any("text layer" in eg.reason.lower() or "scanned" in eg.reason.lower()
               for eg in ctx.evidence_gaps)


def test_no_text_layer_zero_clauses():
    """UNPROCESSABLE documents must persist zero clauses."""
    sparse_buffer = CanonicalBuffer(
        text="\x0c",
        provenance=[CharProvenance(page=1, original_offset=0)],
    )

    with patch("app.workflows.ingest.to_canonical_buffer", return_value=(sparse_buffer, [], 5)):
        with patch("app.workflows.ingest.has_text_layer", return_value=False):
            with patch("app.workflows.ingest._update_document"):
                with patch("app.workflows.ingest._finalize_document"):
                    with patch("app.workflows.ingest._persist_clauses") as mock_persist:
                        from app.workflows.ingest import run_ingest

                        run_ingest(
                            document_id="test_doc_no_text_3",
                            filename="scanned.pdf",
                            data=b"%PDF-1.4 fake",
                            mime_type="application/pdf",
                        )

    # _persist_clauses must NOT have been called (no clauses to persist)
    mock_persist.assert_not_called()
