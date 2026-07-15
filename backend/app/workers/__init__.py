"""
Celery application and task definitions for LexGuard AI.

Tasks are dispatched from ``app/api/documents.py`` (via ``ingest_document.delay()``).
Progress is streamed to the WebSocket endpoint.

Celery config is sourced from ``get_settings()`` — never from ``os.environ`` directly.

Usage:
    celery -A app.workers worker --loglevel=info
"""
from __future__ import annotations

import logging
from typing import Any

from celery import Celery

from app.config import get_settings

logger = logging.getLogger(__name__)

_settings = get_settings()

# ── Celery app ────────────────────────────────────────────────────────────────

celery_app = Celery(
    "lexguard",
    broker=_settings.CELERY_BROKER_URL,
    backend=_settings.CELERY_RESULT_BACKEND,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,  # Re-queue on worker crash
    worker_prefetch_multiplier=1,  # One task at a time per worker (PDF parsing is CPU-heavy)
)


# ── Tasks ─────────────────────────────────────────────────────────────────────

@celery_app.task(
    name="lexguard.run_alignment",
    bind=True,
    max_retries=2,
    default_retry_delay=30,
)
def run_alignment(self: Any, family_id: str) -> dict:
    """
    Celery task: run the full P3 cross-document alignment for a family.

    Parameters
    ----------
    family_id:
        Family ID to align.

    Returns
    -------
    dict
        Serialised AlignmentResult.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.compare.msa_vs_sow import CrossDocAligner
    from app.db.clients import get_neo4j_driver, get_qdrant_client

    logger.info("Celery run_alignment task started: family_id=%s", family_id)

    settings = get_settings()
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {},
    )
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _progress(stage: str, pct: int) -> None:
        self.update_state(
            state="PROGRESS",
            meta={"stage": stage, "pct": pct, "family_id": family_id},
        )

    db = SessionLocal()
    try:
        aligner = CrossDocAligner()
        qdrant_client = get_qdrant_client()
        neo4j_driver = get_neo4j_driver()

        result = aligner.run(
            family_id=family_id,
            db=db,
            driver=neo4j_driver,
            qdrant_client=qdrant_client,
        )
        db.commit()
        logger.info(
            "Celery run_alignment complete: family_id=%s edges=%d gaps=%d",
            family_id,
            len(result.edges),
            len(result.gaps),
        )
        return result.model_dump()
    except Exception as exc:
        db.rollback()
        logger.error("run_alignment task failed for %s: %s", family_id, exc)
        raise self.retry(exc=exc)
    finally:
        db.close()


@celery_app.task(
    name="lexguard.ingest_document",
    bind=True,
    max_retries=2,
    default_retry_delay=30,
)
def ingest_document(
    self: Any,
    document_id: str,
    filename: str,
    data_b64: str,
    mime_type: str,
) -> dict:
    """
    Celery task: run the full P1 ingest pipeline for a document.

    Parameters
    ----------
    document_id:
        Pre-assigned document ID.
    filename:
        Original filename (for logging).
    data_b64:
        Base64-encoded raw file bytes (JSON-serialisable).
    mime_type:
        MIME type string.

    Returns
    -------
    dict
        Serialised ``DocumentContext`` (same as ``GET …/context`` response).
    """
    import base64

    from app.workflows.ingest import run_ingest

    logger.info("Celery ingest_document task started: document_id=%s", document_id)

    try:
        data = base64.b64decode(data_b64)
    except Exception as exc:
        logger.error("Failed to decode document bytes for %s: %s", document_id, exc)
        raise

    def _progress(stage: str, pct: int) -> None:
        # Update Celery task state so the WebSocket endpoint can poll
        self.update_state(
            state="PROGRESS",
            meta={"stage": stage, "pct": pct, "document_id": document_id},
        )

    try:
        ctx = run_ingest(
            document_id=document_id,
            filename=filename,
            data=data,
            mime_type=mime_type,
            progress_cb=_progress,
        )
        logger.info(
            "Celery ingest_document complete: document_id=%s status=%s clauses=%d",
            document_id,
            ctx.status,
            ctx.total_clauses,
        )
        return ctx.model_dump()
    except Exception as exc:
        logger.error("ingest_document task failed for %s: %s", document_id, exc)
        raise self.retry(exc=exc)
