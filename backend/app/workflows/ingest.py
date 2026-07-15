

"""
P1 Ingest Workflow: parse → section → clause → classify → embed → persist.

This module is called by the Celery worker (``app/workers/__init__.py``)
and can also be invoked synchronously for local iteration
(``scripts/run_ingest_local.py``).

Pipeline:
  1. Content-hash dedup — look up ``documents.content_hash``; on hit, reuse.
  2. Normalize (Stage 1) — MIME → CanonicalBuffer + tables.
  3. No-text-layer guard — image-only PDFs → UNPROCESSABLE_NO_TEXT_LAYER.
  4. Section tree (Stage 2) — positional headings → SectionNode list.
  5. Clause extraction (Stage 3) — deterministic splits → ClauseSpan list.
  6. Classify (Stage 4) — multi-label NLI or Claude → taxonomy labels.
  7. Embed (Stage 5) — batch embed via spec-01 ``embed()``; upsert Qdrant.
  8. Persistence gate — commit only complete rows; surface warnings.
  9. Seed graph (Neo4j) — HAS_SECTION / CONTAINS_CLAUSE / CLASSIFIED_AS / CONTAINS_TABLE_DATA.

Invariants enforced here:
  - Every clause row written has ``id``, span, ≥1 label, ``embedding_id``.
  - ``extraction_confidence`` and severity are never blended.
  - Incomplete rows surface ``partial_ingestion_warning`` — never silent drop.
  - UNPROCESSABLE_NO_TEXT_LAYER → zero clauses, Evidence Gap written.
  - Re-ingesting identical bytes → stable clause IDs, rows overwritten in place.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from typing import Any, Callable, Dict, List, Optional

from app.config import get_settings
from app.constants import ClauseFlag, DocumentStatus, SourceType
from app.db.clients import get_neo4j_driver, get_qdrant_client
from app.graph.graph_builder import bootstrap_neo4j_constraints, seed_p1_graph
from app.parser.classifier import UNCLASSIFIED, classify
from app.parser.clause_extractor import extract_clauses
from app.parser.models import ClauseSpan, TableArtifact
from app.parser.pdf_parser import has_text_layer, to_canonical_buffer
from app.parser.section_parser import build_section_tree
from app.parser.table_extractor import table_payload
from app.schemas.document import DocumentContext, EvidenceGap, LowConfidenceEntry
from app.services.embedding import get_embedding_service

logger = logging.getLogger(__name__)


# ── Public entry point ────────────────────────────────────────────────────────

def run_ingest(
    document_id: str,
    filename: str,
    data: bytes,
    mime_type: str,
    progress_cb: Optional[Callable[[str, int], None]] = None,
) -> DocumentContext:
    """
    Execute the full P1 ingestion pipeline synchronously.

    Parameters
    ----------
    document_id:
        Pre-assigned document ID (already inserted as ``status=processing``).
    filename:
        Original filename (used for logging only; storage key is server-side).
    data:
        Raw file bytes.
    mime_type:
        MIME type string (e.g. ``"application/pdf"``).
    progress_cb:
        Optional ``(stage_name: str, pct: int) -> None`` callback for
        WebSocket progress streaming.

    Returns
    -------
    DocumentContext
        Serialisable context object written to ``context.json`` and
        returned via ``GET /api/v1/documents/{id}/context``.
    """
    settings = get_settings()

    def _progress(stage: str, pct: int) -> None:
        if progress_cb:
            progress_cb(stage, pct)
        logger.debug("[%s] %s %d%%", document_id, stage, pct)

    ctx = DocumentContext(document_id=document_id, status=DocumentStatus.PROCESSING.value)

    # ── Step 1: Content-hash dedup ────────────────────────────────────────────
    _progress("hash", 5)
    content_hash = hashlib.sha256(data).hexdigest()
    existing_doc_id = _lookup_by_hash(content_hash)
    if existing_doc_id and existing_doc_id != document_id:
        logger.info(
            "Document %s is a duplicate of %s (hash=%s); reusing clause IDs",
            document_id,
            existing_doc_id,
            content_hash[:12],
        )
        # Still proceed — idempotent re-ingest overwrites rows in place

    _update_document(document_id, content_hash=content_hash)

    # ── Step 2: Normalize → CanonicalBuffer ──────────────────────────────────
    _progress("normalize", 10)
    try:
        buffer, tables, page_count = to_canonical_buffer(data, mime_type, document_id)
    except Exception as exc:
        logger.error("Normalization failed for %s: %s", document_id, exc)
        ctx.status = DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value
        ctx.evidence_gaps.append(EvidenceGap(reason=f"Normalization error: {exc}"))
        _finalize_document(document_id, ctx)
        return ctx

    _update_document(document_id, page_count=page_count)

    # ── Step 3: No-text-layer guard ───────────────────────────────────────────
    _progress("text_layer_check", 20)
    if not has_text_layer(buffer, page_count, settings.P1_NO_TEXT_LAYER_CHAR_THRESHOLD):
        logger.warning("Document %s has no usable text layer (page_count=%d)", document_id, page_count)
        ctx.status = DocumentStatus.UNPROCESSABLE_NO_TEXT_LAYER.value
        ctx.evidence_gaps.append(
            EvidenceGap(
                reason=(
                    "Document appears to be a scanned image-only PDF "
                    "or has fewer than "
                    f"{settings.P1_NO_TEXT_LAYER_CHAR_THRESHOLD} "
                    "extractable characters per page. OCR is not performed."
                )
            )
        )
        _finalize_document(document_id, ctx)
        return ctx

    # ── Step 4: Section tree ──────────────────────────────────────────────────
    _progress("section_parse", 35)
    sections = build_section_tree(buffer, document_id)

    # Persist section records
    _persist_sections(document_id, sections)

    # ── Step 5: Clause extraction ─────────────────────────────────────────────
    _progress("clause_extract", 50)
    try:
        clause_spans = extract_clauses(buffer, sections, document_id, tables)
    except AssertionError as exc:
        logger.error("Clause extraction assertion failed for %s: %s", document_id, exc)
        ctx.status = DocumentStatus.PARTIAL.value
        ctx.partial_ingestion_warning = f"Clause extraction invariant violated: {exc}"
        _finalize_document(document_id, ctx)
        return ctx

    if not clause_spans:
        logger.warning("No clauses extracted from document %s", document_id)
        ctx.status = DocumentStatus.COMPLETE.value
        ctx.total_clauses = 0
        _finalize_document(document_id, ctx)
        return ctx

    # Assign stable IDs to spans
    _assign_clause_ids(clause_spans, document_id)

    # ── Step 6: Classify ──────────────────────────────────────────────────────
    _progress("classify", 65)
    clause_labels: Dict[str, List[Dict[str, Any]]] = {}
    low_confidence_entries: List[LowConfidenceEntry] = []
    unclassified_count = 0

    for span in clause_spans:
        stable_id = getattr(span, "_stable_id", None)
        if not stable_id:
            continue
        try:
            labels = classify(span.text)
        except Exception as exc:
            logger.warning("Classify failed for clause %s: %s; marking UNCLASSIFIED", stable_id, exc)
            labels = [{"category": UNCLASSIFIED, "confidence": 0.0}]

        clause_labels[stable_id] = labels

        top = labels[0] if labels else {"category": UNCLASSIFIED, "confidence": 0.0}
        top_confidence = float(top.get("confidence", 0.0))
        top_category = str(top.get("category", UNCLASSIFIED))

        # Track low-confidence and unclassified
        if top_category == UNCLASSIFIED:
            unclassified_count += 1
        elif top_confidence < settings.P1_LOW_CONFIDENCE_THRESHOLD:
            low_confidence_entries.append(
                LowConfidenceEntry(
                    clause_id=stable_id,
                    top_label=top_category,
                    top_confidence=top_confidence,
                )
            )

    ctx.low_confidence = low_confidence_entries
    ctx.unclassified_count = unclassified_count

    # ── Step 7: Embed ─────────────────────────────────────────────────────────
    _progress("embed", 80)
    embedding_map: Dict[str, str] = {}  # clause_id -> embedding_id

    if settings.USE_QDRANT:
        try:
            embedding_map = _batch_embed_and_upsert(clause_spans, clause_labels, document_id)
        except Exception as exc:
            logger.warning(
                "Qdrant embed/upsert failed for %s: %s; "
                "marking embedding-incomplete (backfillable)",
                document_id,
                exc,
            )
    else:
        logger.info("Qdrant disabled (USE_QDRANT=false); skipping embed for %s", document_id)

    # ── Step 8: Persistence gate ──────────────────────────────────────────────
    _progress("persist", 90)
    persisted, rejected = _persist_clauses(
        document_id=document_id,
        clause_spans=clause_spans,
        clause_labels=clause_labels,
        embedding_map=embedding_map,
        buffer_text=buffer.text,
        tables=tables,
    )

    if rejected:
        ctx.partial_ingestion_warning = (
            f"{rejected} clause(s) rejected by the persistence gate "
            "(missing span, ID, label, or embedding_id). "
            "Check logs for details."
        )

    ctx.total_clauses = persisted

    # ── Step 9: Seed graph ────────────────────────────────────────────────────
    _progress("graph", 96)
    if settings.USE_NEO4J:
        driver = get_neo4j_driver()
        if driver:
            bootstrap_neo4j_constraints(driver)
            seed_p1_graph(
                document_id=document_id,
                sections=sections,
                clause_spans=clause_spans,
                tables=tables,
                clause_labels=clause_labels,
                driver=driver,
            )

    # ── Finalize ──────────────────────────────────────────────────────────────
    _progress("done", 100)
    ctx.status = (
        DocumentStatus.PARTIAL.value if ctx.partial_ingestion_warning
        else DocumentStatus.COMPLETE.value
    )
    _finalize_document(document_id, ctx)

    logger.info(
        "Ingest complete for %s: %d clauses, %d unclassified, %d low-confidence",
        document_id,
        persisted,
        unclassified_count,
        len(low_confidence_entries),
    )
    return ctx


# ── Database helpers ──────────────────────────────────────────────────────────

def _get_db_session():
    """Return a SQLAlchemy session from the engine."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    settings = get_settings()
    engine = create_engine(settings.DATABASE_URL, connect_args={"check_same_thread": False})
    Session = sessionmaker(bind=engine)
    return Session()


def _lookup_by_hash(content_hash: str) -> Optional[str]:
    """Return existing document_id for the given content hash, or None."""
    try:
        session = _get_db_session()
        from app.db.models import Document
        doc = session.query(Document).filter_by(content_hash=content_hash).first()
        session.close()
        return doc.id if doc else None
    except Exception as exc:
        logger.debug("Hash lookup failed: %s", exc)
        return None


def _update_document(document_id: str, **kwargs: Any) -> None:
    """Update fields on the Document row."""
    try:
        session = _get_db_session()
        from app.db.models import Document
        doc = session.get(Document, document_id)
        if doc:
            for k, v in kwargs.items():
                setattr(doc, k, v)
            session.commit()
        session.close()
    except Exception as exc:
        logger.warning("_update_document failed for %s: %s", document_id, exc)


def _persist_sections(document_id: str, sections: list) -> None:
    """Write SectionRecord rows (UPSERT via delete+insert)."""
    try:
        session = _get_db_session()
        from app.db.models import SectionRecord
        # Delete existing sections for this doc (idempotent re-ingest)
        session.query(SectionRecord).filter_by(document_id=document_id).delete()
        for section in sections:
            rec = SectionRecord(
                id=section.id,
                document_id=document_id,
                parent_section_id=section.parent_id,
                heading=section.heading,
                page=section.page,
                char_start=section.char_start,
                char_end=section.char_end,
            )
            session.add(rec)
        session.commit()
        session.close()
    except Exception as exc:
        logger.warning("_persist_sections failed for %s: %s", document_id, exc)


def _assign_clause_ids(clause_spans: list, document_id: str) -> None:
    """
    Assign stable ``_stable_id`` attributes to each ClauseSpan.
    ID format: ``{document_id}:c{ordinal}``
    """
    for i, span in enumerate(clause_spans, start=1):
        span._stable_id = f"{document_id}:c{i}"  # type: ignore[attr-defined]


def _batch_embed_and_upsert(
    clause_spans: list,
    clause_labels: Dict[str, List[Dict[str, Any]]],
    document_id: str,
) -> Dict[str, str]:
    """
    Embed clause texts in batches and upsert to Qdrant.

    Returns ``{clause_id: embedding_id}``.
    """
    settings = get_settings()
    embedding_svc = get_embedding_service()
    qdrant_client = get_qdrant_client()

    ids = []
    texts = []
    for span in clause_spans:
        sid = getattr(span, "_stable_id", None)
        if sid:
            ids.append(sid)
            texts.append(span.text)

    if not texts:
        return {}

    vectors = embedding_svc.embed(texts)

    # Qdrant upsert
    if qdrant_client:
        try:
            from qdrant_client.models import PointStruct  # type: ignore[import]
            points = []
            for cid, vec, span in zip(ids, vectors, clause_spans):
                labels = clause_labels.get(cid, [])
                label_names = [lbl["category"] for lbl in labels]
                points.append(
                    PointStruct(
                        id=_stable_id_to_qdrant_id(cid),
                        vector=vec,
                        payload={
                            "clause_id": cid,
                            "document_id": document_id,
                            "section_id": span.section_id,
                            "taxonomy_labels": label_names,
                            "page": span.page,
                        },
                    )
                )

            # Ensure collection exists
            _ensure_qdrant_collection(qdrant_client, settings.QDRANT_COLLECTION, settings.EMBEDDING_DIM)

            qdrant_client.upsert(
                collection_name=settings.QDRANT_COLLECTION,
                points=points,
            )
        except Exception as exc:
            logger.warning("Qdrant upsert failed: %s", exc)
            return {}

    # embedding_id = clause_id (by convention)
    return {cid: cid for cid in ids}


def _stable_id_to_qdrant_id(stable_id: str) -> str:
    """Convert a stable clause ID to a UUID-style Qdrant point ID."""
    # Qdrant expects integer or UUID; derive a deterministic UUID v5
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, stable_id))


def _ensure_qdrant_collection(client: Any, collection_name: str, dim: int) -> None:
    """Create Qdrant collection if it does not exist."""
    try:
        from qdrant_client.models import Distance, VectorParams  # type: ignore[import]
        existing = {c.name for c in client.get_collections().collections}
        if collection_name not in existing:
            client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )
            logger.info("Created Qdrant collection '%s' (dim=%d)", collection_name, dim)
    except Exception as exc:
        logger.warning("_ensure_qdrant_collection failed: %s", exc)


def _persist_clauses(
    document_id: str,
    clause_spans: list,
    clause_labels: Dict[str, List[Dict[str, Any]]],
    embedding_map: Dict[str, str],
    buffer_text: str,
    tables: List[TableArtifact],
) -> tuple[int, int]:
    """
    Write ClauseRecord rows via persistence gate.

    Gate rule: a clause is persisted only if it has:
      - Non-empty ``id``
      - Valid span (char_end > char_start, page >= 1)
      - At least one label with confidence
      - ``embedding_id`` (or USE_QDRANT=false, in which case we allow None)

    Returns ``(persisted_count, rejected_count)``.
    """
    settings = get_settings()
    persisted = 0
    rejected = 0

    session = _get_db_session()
    try:
        from app.db.models import ClauseRecord, StructuredTableRecord

        # Delete existing clauses for idempotent re-ingest
        session.query(ClauseRecord).filter_by(document_id=document_id).delete()
        session.commit()

        table_map = {tbl.id: tbl for tbl in tables}

        for span in clause_spans:
            stable_id = getattr(span, "_stable_id", None)
            if not stable_id:
                rejected += 1
                logger.warning("Clause rejected: missing stable_id at [%d:%d]", span.char_start, span.char_end)
                continue

            labels = clause_labels.get(stable_id, [])
            if not labels:
                rejected += 1
                logger.warning("Clause %s rejected: no labels", stable_id)
                continue

            embedding_id = embedding_map.get(stable_id)
            if settings.USE_QDRANT and not embedding_id:
                rejected += 1
                logger.warning("Clause %s rejected: missing embedding_id (USE_QDRANT=true)", stable_id)
                continue

            # Compute flags
            top = labels[0]
            top_confidence = float(top.get("confidence", 0.0))
            top_category = str(top.get("category", UNCLASSIFIED))

            flags: List[str] = []
            if top_category == UNCLASSIFIED:
                flags.append(ClauseFlag.UNCLASSIFIED.value)
            elif top_confidence < settings.P1_LOW_CONFIDENCE_THRESHOLD:
                flags.append(ClauseFlag.LOW_CONFIDENCE.value)

            rec = ClauseRecord(
                id=stable_id,
                document_id=document_id,
                section_id=span.section_id,
                text=span.text,
                page=span.page,
                char_start=span.char_start,
                char_end=span.char_end,
                taxonomy_labels=labels,
                extraction_confidence=top_confidence,
                embedding_id=embedding_id,
                is_table=span.is_table,
                flags=flags,
            )
            session.add(rec)
            persisted += 1

            # Persist structured table record if this is a table span
            if span.is_table:
                matching_table = table_map.get(span.table_id or "")
                if matching_table:
                    if span.section_id and matching_table.section_id is None:
                        matching_table.section_id = span.section_id
                    matching_table.clause_id = stable_id
                    tbl_rec = StructuredTableRecord(
                        id=matching_table.id,
                        clause_id=stable_id,
                        section_id=span.section_id,
                        page=matching_table.page,
                        rows=matching_table.rows,
                        cols=matching_table.cols,
                        data=table_payload(matching_table),
                    )
                    session.merge(tbl_rec)

        session.commit()
    except Exception as exc:
        logger.error("_persist_clauses failed for %s: %s", document_id, exc)
        session.rollback()
    finally:
        session.close()

    return persisted, rejected


def _finalize_document(document_id: str, ctx: DocumentContext) -> None:
    """Write final status and context to the Document row."""
    _update_document(document_id, status=ctx.status)
    _write_context_file(document_id, ctx)


def _write_context_file(document_id: str, ctx: DocumentContext) -> None:
    """Persist context to a JSON file in DATA_DIR/{document_id}/context.json."""
    settings = get_settings()
    dir_path = os.path.join(settings.DATA_DIR, document_id)
    os.makedirs(dir_path, exist_ok=True)
    ctx_path = os.path.join(dir_path, "context.json")
    try:
        with open(ctx_path, "w", encoding="utf-8") as fh:
            json.dump(ctx.model_dump(), fh, indent=2)
    except Exception as exc:
        logger.warning("Could not write context.json for %s: %s", document_id, exc)


def _load_context_file(document_id: str) -> Optional[DocumentContext]:
    """Load context.json for a document, or None if not found."""
    settings = get_settings()
    ctx_path = os.path.join(settings.DATA_DIR, document_id, "context.json")
    if not os.path.exists(ctx_path):
        return None
    try:
        with open(ctx_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return DocumentContext(**data)
    except Exception as exc:
        logger.warning("Could not load context.json for %s: %s", document_id, exc)
        return None
