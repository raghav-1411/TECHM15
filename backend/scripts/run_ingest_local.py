"""
Local ingest harness: run the full P1 pipeline synchronously on one file.

Bypasses Celery for fast local iteration and debugging.

Usage:
    python scripts/run_ingest_local.py path/to/document.pdf
    python scripts/run_ingest_local.py path/to/document.pdf --doc-type MSA
    python scripts/run_ingest_local.py path/to/document.pdf --verbose
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import uuid

# Add backend to sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _detect_mime(path: str) -> str:
    """Detect MIME type from file content or extension."""
    ext = os.path.splitext(path)[-1].lower()
    ext_map = {
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".htm": "text/html",
        ".html": "text/html",
    }
    if ext in ext_map:
        return ext_map[ext]

    # Try python-magic
    try:
        import magic
        with open(path, "rb") as fh:
            data = fh.read(4096)
        return magic.from_buffer(data, mime=True)
    except Exception:
        return "application/pdf"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run P1 ingest pipeline locally (no Celery)")
    parser.add_argument("file", help="Path to document to ingest")
    parser.add_argument("--doc-type", default=None, help="Document type hint (MSA, SOW, …)")
    parser.add_argument("--document-id", default=None, help="Use a specific document ID")
    parser.add_argument("--verbose", "-v", action="store_true", help="Debug logging")
    args = parser.parse_args()

    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)s  %(message)s",
    )

    if not os.path.exists(args.file):
        print(f"ERROR: File not found: {args.file}", file=sys.stderr)
        sys.exit(1)

    with open(args.file, "rb") as fh:
        data = fh.read()

    mime_type = _detect_mime(args.file)
    document_id = args.document_id or str(uuid.uuid4())
    filename = os.path.basename(args.file)

    print(f"File     : {args.file}")
    print(f"MIME     : {mime_type}")
    print(f"Size     : {len(data):,} bytes")
    print(f"Doc ID   : {document_id}")
    print()

    from app.workflows.ingest import run_ingest

    def progress(stage: str, pct: int) -> None:
        print(f"  [{pct:3d}%] {stage}")

    ctx = run_ingest(
        document_id=document_id,
        filename=filename,
        data=data,
        mime_type=mime_type,
        progress_cb=progress,
    )

    print()
    print("=== Ingest Result ===")
    print(json.dumps(ctx.model_dump(), indent=2, default=str))


if __name__ == "__main__":
    main()
