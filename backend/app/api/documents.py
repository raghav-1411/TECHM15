"""
P1 Documents API router.

Routes
------
POST   /api/v1/documents                    — multipart upload → 202 enqueue
GET    /api/v1/documents/{id}/clauses       — retrieve persisted clause store
GET    /api/v1/documents/{id}/context       — retrieve context.json
WS     /api/v1/documents/{id}/progress      — stream Celery task progress

All unimplemented branches return HTTP 501 — never fake data.

Middleware enforced here:
  - ``P1_MAX_UPLOAD_MB``   → 413
  - ``P1_ALLOWED_MIME``    → 415
  - Unknown document_id   → 404
  - UNPROCESSABLE_*        → 422

Auth: currently a stub (no-op) — the auth layer will be wired by P2.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import uuid
from typing import Any, Dict, List

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.constants import DocumentStatus
from app.schemas.document import DocumentContext, IngestResponse

logger = logging.getLogger(__name__)

try:
    from app.workers import ingest_document
except Exception:  # pragma: no cover — Celery/broker not installed in this env
    ingest_document = None

router = APIRouter(prefix="/documents", tags=["documents"])


# ── Upload: POST /documents ───────────────────────────────────────────────────

@router.post("", status_code=202)
async def upload_document(
    file: UploadFile = File(...),
    doc_type: str = Form(default=None),
) -> IngestResponse:
    """
    Accept a document upload, validate size + MIME, and enqueue the P1
    ingest task via Celery.

    Returns 202 with ``{document_id, status: "processing"}``.

    Error codes:
      - 400  Missing file or empty payload.
      - 413  File exceeds ``P1_MAX_UPLOAD_MB``.
      - 415  MIME type not in ``P1_ALLOWED_MIME``.
    """
    settings = get_settings()

    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="No file provided.")

    # Read bytes
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    # Size guard
    max_bytes = settings.P1_MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=(
                f"File size {len(data) // (1024*1024)} MB exceeds "
                f"the {settings.P1_MAX_UPLOAD_MB} MB limit."
            ),
        )

    # MIME guard — use python-magic if available, else trust Content-Type header
    detected_mime = _detect_mime(data, file.content_type or "")
    if detected_mime not in settings.P1_ALLOWED_MIME:
        raise HTTPException(
            status_code=415,
            detail=(
                f"Unsupported media type '{detected_mime}'. "
                f"Allowed: {', '.join(settings.P1_ALLOWED_MIME)}"
            ),
        )

    # Assign document ID and create a stub row
    document_id = _new_document_id()
    _create_document_stub(document_id, file.filename, detected_mime, doc_type)

    # Enqueue Celery task
    try:
        if ingest_document is None:
            raise RuntimeError("Celery task module unavailable")
        data_b64 = base64.b64encode(data).decode("ascii")
        ingest_document.delay(
            document_id=document_id,
            filename=file.filename,
            data_b64=data_b64,
            mime_type=detected_mime,
        )
        logger.info("Enqueued ingest task for document %s (%s)", document_id, file.filename)
    except Exception as exc:
        logger.error("Failed to enqueue ingest task for %s: %s", document_id, exc)
        # Fall back to synchronous ingest if Celery broker unavailable
        _run_ingest_sync(document_id, file.filename, data, detected_mime)

    return IngestResponse(document_id=document_id, status="processing")


# ── Clauses: GET /documents/{id}/clauses ─────────────────────────────────────

@router.get("/{document_id}/clauses")
def get_clauses(document_id: str) -> Dict[str, Any]:
    """
    Return the persisted Clause Store for a document.

    - ``200`` with clause list when ingest is complete.
    - ``200`` with ``{status: "processing"}`` when still in progress.
    - ``404`` if document_id not found.
    - ``422`` if document is UNPROCESSABLE (with Evidence Gap reason).
    """
    doc = _get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document '{document_id}' not found.")

    status = doc.get("status", DocumentStatus.PROCESSING.value)

    if status == DocumentStatus.PROCESSING.value:
        return {"document_id": document_id, "status": "processing", "clauses": []}

    if status == DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value:
        ctx = _load_context(document_id)
        raise HTTPException(
            status_code=422,
            detail={
                "error": "unprocessable_document",
                "reason": DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value,
                "evidence_gaps": [g for g in (ctx.get("evidence_gaps", []) if ctx else [])],
            },
        )

    clauses = _fetch_clauses(document_id)
    return {
        "document_id": document_id,
        "status": status,
        "clause_count": len(clauses),
        "clauses": clauses,
    }


# ── Context: GET /documents/{id}/context ─────────────────────────────────────

@router.get("/{document_id}/context")
def get_context(document_id: str) -> Dict[str, Any]:
    """
    Return the ``context.json`` for a document.

    - ``200`` with context object.
    - ``404`` if document not found.
    """
    doc = _get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document '{document_id}' not found.")

    ctx = _load_context(document_id)
    if ctx is None:
        # Document exists but context not yet written (still processing)
        return {
            "document_id": document_id,
            "status": doc.get("status", "processing"),
            "evidence_gaps": [],
            "low_confidence": [],
            "unclassified_count": 0,
            "total_clauses": 0,
            "partial_ingestion_warning": None,
        }

    return ctx


# ── WebSocket progress: WS /documents/{id}/progress ──────────────────────────

@router.websocket("/{document_id}/progress")
async def document_progress_ws(websocket: WebSocket, document_id: str) -> None:
    """
    Stream ingest progress events for a document.

    Sends JSON messages: ``{stage: str, pct: int, document_id: str}``.
    Closes when the task is complete or the client disconnects.
    """
    await websocket.accept()

    doc = _get_document(document_id)
    if not doc:
        await websocket.send_json({"error": "document_not_found", "document_id": document_id})
        await websocket.close(code=4004)
        return

    # Poll Celery task state (if available)
    try:
        from celery.result import AsyncResult
        from app.workers import celery_app

        task_id = doc.get("celery_task_id")
        if not task_id:
            # Nothing to stream — just send current status
            await websocket.send_json({
                "stage": "done",
                "pct": 100,
                "document_id": document_id,
                "status": doc.get("status", "unknown"),
            })
            await websocket.close()
            return

        import asyncio
        while True:
            result = AsyncResult(task_id, app=celery_app)
            state = result.state

            if state == "PROGRESS":
                meta = result.info or {}
                await websocket.send_json({
                    "stage": meta.get("stage", ""),
                    "pct": meta.get("pct", 0),
                    "document_id": document_id,
                })
            elif state in ("SUCCESS", "FAILURE", "REVOKED"):
                await websocket.send_json({
                    "stage": "done" if state == "SUCCESS" else "error",
                    "pct": 100,
                    "document_id": document_id,
                    "status": state,
                })
                break

            await asyncio.sleep(1)

    except WebSocketDisconnect:
        logger.debug("WebSocket disconnected for document %s", document_id)
    except Exception as exc:
        logger.warning("WebSocket error for document %s: %s", document_id, exc)
        try:
            await websocket.send_json({"error": str(exc), "document_id": document_id})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


# ── Private helpers ───────────────────────────────────────────────────────────

def _detect_mime(data: bytes, content_type_header: str) -> str:
    """
    Detect MIME type using python-magic (if available), else trust the header.

    Falls back gracefully to ``content_type_header`` if python-magic is absent
    or fails.
    """
    try:
        import magic  # type: ignore[import]  # python-magic-bin on Windows
        mime = magic.from_buffer(data, mime=True)
        return mime
    except Exception:
        # Strip parameters (e.g. "text/plain; charset=utf-8" → "text/plain")
        return content_type_header.split(";")[0].strip().lower() or "application/octet-stream"


def _new_document_id() -> str:
    """Generate a new UUID4-based document identifier."""
    return str(uuid.uuid4())


def _create_document_stub(
    document_id: str,
    filename: str,
    mime_type: str,
    doc_type: str | None,
) -> None:
    """Insert a minimal Document row with status=processing."""
    try:
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document

        settings = get_settings()
        engine = create_engine(settings.DATABASE_URL, connect_args={"check_same_thread": False})
        Session = sessionmaker(bind=engine)
        session = Session()

        # Map MIME to source_type
        mime_to_source = {
            "application/pdf": "pdf",
            "text/plain": "txt",
            "text/html": "htm",
        }
        source_type = mime_to_source.get(mime_type, "pdf")

        doc = Document(
            id=document_id,
            filename=filename,
            doc_type=doc_type,
            source_type=source_type,
            status=DocumentStatus.PROCESSING.value,
        )
        session.add(doc)
        session.commit()
        session.close()
    except Exception as exc:
        logger.error("Failed to create document stub for %s: %s", document_id, exc)


def _get_document(document_id: str) -> Dict[str, Any] | None:
    """Fetch a document row as a plain dict, or None if not found."""
    try:
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.db.models import Document

        settings = get_settings()
        engine = create_engine(settings.DATABASE_URL, connect_args={"check_same_thread": False})
        Session = sessionmaker(bind=engine)
        session = Session()

        doc = session.get(Document, document_id)
        if not doc:
            session.close()
            return None

        result = {
            "id": doc.id,
            "filename": doc.filename,
            "status": doc.status,
            "source_type": doc.source_type,
            "page_count": doc.page_count,
        }
        session.close()
        return result
    except Exception as exc:
        logger.warning("_get_document failed for %s: %s", document_id, exc)
        return None


def _fetch_clauses(document_id: str) -> List[Dict[str, Any]]:
    """Return clause rows for a document as a list of dicts."""
    try:
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.db.models import ClauseRecord

        settings = get_settings()
        engine = create_engine(settings.DATABASE_URL, connect_args={"check_same_thread": False})
        Session = sessionmaker(bind=engine)
        session = Session()

        records = (
            session.query(ClauseRecord)
            .filter_by(document_id=document_id)
            .order_by(ClauseRecord.char_start)
            .all()
        )

        clauses = []
        for rec in records:
            clauses.append({
                "id": rec.id,
                "document_id": rec.document_id,
                "section_id": rec.section_id,
                "text": rec.text,
                "page": rec.page,
                "char_start": rec.char_start,
                "char_end": rec.char_end,
                "extraction_confidence": rec.extraction_confidence,
                "taxonomy_labels": rec.taxonomy_labels or [],
                "embedding_id": rec.embedding_id,
                "is_table": rec.is_table,
                "flags": rec.flags or [],
            })

        session.close()
        return clauses
    except Exception as exc:
        logger.warning("_fetch_clauses failed for %s: %s", document_id, exc)
        return []


def _load_context(document_id: str) -> Dict[str, Any] | None:
    """Load context.json for a document, or None if not found."""
    settings = get_settings()
    ctx_path = os.path.join(settings.DATA_DIR, document_id, "context.json")
    if not os.path.exists(ctx_path):
        return None
    try:
        with open(ctx_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        logger.warning("_load_context failed for %s: %s", document_id, exc)
        return None


def _run_ingest_sync(
    document_id: str,
    filename: str,
    data: bytes,
    mime_type: str,
) -> None:
    """
    Synchronous ingest fallback when Celery broker is unavailable.

    Runs the pipeline inline in the API process (not recommended for production
    — Celery worker is preferred to isolate untrusted PDF parsing).
    """
    import threading
    from app.workflows.ingest import run_ingest

    def _run() -> None:
        try:
            run_ingest(
                document_id=document_id,
                filename=filename,
                data=data,
                mime_type=mime_type,
            )
        except Exception as exc:
            logger.error("Sync ingest failed for %s: %s", document_id, exc)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    logger.info("Sync ingest started in background thread for document %s", document_id)
