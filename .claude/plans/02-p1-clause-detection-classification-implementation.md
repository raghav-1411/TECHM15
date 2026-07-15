# Implementation Plan: P1 · Clause Detection & Classification

**Associated Spec:** `.claude/specs/02-p1-clause-detection-classification.md`
**Status:** Not Started

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** Append to `backend/requirements.txt` (inference-only, builds on the Foundations layer — no fine-tuning deps):
  * Layout/parse: `pdfplumber==0.11.4`, `pymupdf==1.24.14` (imports as `fitz`), `python-magic-bin==0.4.14` (Windows MIME sniffing; `python-magic==0.4.27` on Linux workers).
  * HTM normalization: `beautifulsoup4==4.12.3`, `lxml==5.3.0`.
  * Zero-shot NLI head (Stage 4 local backend): reuses `transformers`/`torch`/`sentence-transformers` already pinned by spec 01; adds no new model download beyond `NLI_MODEL`.
  * Async workers: `celery==5.4.0`, `redis==5.2.1` (broker/back-end), `websockets==14.1` (progress stream).
  * Content hashing/util: stdlib `hashlib` (no dep).
  * Test fixtures: `pytest==8.3.4` (already pinned), `pytest-asyncio`, `httpx`.
  * Install: `cd backend && .venv\Scripts\activate && uv pip install -r requirements.txt`.
* [ ] **Environment Variables:** Append to `backend/.env.example` (mirror in `config.py` `Settings`; read only via `get_settings()`):
  * `P1_CLASSIFIER_BACKEND=nli`  *(nli|claude — nli is local, zero-egress default)*
  * `P1_LABEL_THRESHOLD=0.35`  *(min per-label confidence to attach a taxonomy label)*
  * `P1_LOW_CONFIDENCE_THRESHOLD=0.50`  *(top-label confidence below → `low_confidence` flag)*
  * `P1_NO_TEXT_LAYER_CHAR_THRESHOLD=50`  *(chars/page below over N pages → `UNPROCESSABLE_NO_TEXT_LAYER`)*
  * `P1_MAX_UPLOAD_MB=25`, `P1_ALLOWED_MIME=application/pdf,text/plain,text/html`
  * `P1_TAXONOMY_PATH=./data/taxonomy/ledgar_cuad_labels.json`
  * `CELERY_BROKER_URL=redis://localhost:6379/0`, `CELERY_RESULT_BACKEND=redis://localhost:6379/1`
  * `ANTHROPIC_MODEL=claude-opus-4-8` (reused when `P1_CLASSIFIER_BACKEND=claude`, via `llm/gemini.py` only)
* [ ] **Containerization & Dev Ops:** Extend `infra/docker-compose.yml` (Neo4j/Qdrant from spec 01):
  * Ensure `redis` service (image `redis:7.4-alpine`, port `6379:6379`) is started for the Celery broker/back-end.
  * Add a `worker` service: same backend image, command `celery -A app.workers worker --loglevel=info`, depends_on `redis`; mounts `DATA_DIR` read-only. Isolates untrusted PDF parsing from the API process.
  * API service exposes WebSocket on the existing `8000` port (no new mapping).
  * Selective bring-up: `docker compose -f infra/docker-compose.yml up -d neo4j qdrant redis worker`.
* [ ] **Automation Scripts:** Add to `backend/scripts/`:
  * `build_taxonomy.py` — derive the LEDGAR ∪ CUAD label set from `DATA_DIR/{ledgar,cuad}` into `P1_TAXONOMY_PATH`; idempotent, appends reserved `UNCLASSIFIED`.
  * `seed_sample_docs.py` — copy a small MSA/SOW PDF, a TXT, an HTM, and a scanned image-only PDF into `DATA_DIR/samples/` for E2E and edge-case runs.
  * `run_ingest_local.py` — CLI harness to run the full parse→classify→embed→persist pipeline on one file synchronously (bypasses Celery) for fast local iteration.

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations:** Alembic revision on top of the spec-01 `clauses` baseline:
  * Extend `clauses`: add `is_table BOOLEAN DEFAULT false`, `flags JSON DEFAULT '[]'`. (`taxonomy_labels`, `extraction_confidence`, `embedding_id` already exist.)
  * New `documents` table: `id` PK, `source_type`, `content_hash` (unique — idempotent re-ingestion key), `status` (`processing|complete|UNPROCESSABLE_NO_TEXT_LAYER|partial`), `page_count`, `created_at`.
  * New `sections` table: `id` PK, `document_id` FK, `parent_section_id` (nullable, self-FK for the tree), `heading`, `page`, `char_start`, `char_end`.
  * New `structured_tables` table: `id` PK, `clause_id`/`section_id` FK, `page`, `rows` INT, `cols` INT, `data` JSON.
  * Constraints: `char_end > char_start`, `page >= 1` on `sections`; unique `documents.content_hash`.
  * Indexes: `ix_clauses_document_id`, `ix_sections_document_id`, `ix_documents_content_hash`.
  * Neo4j (non-Alembic, via a P1 bootstrap step): uniqueness on `Section.id`, `Taxonomy_Category.name`, `Structured_Table.id`.
* [ ] **Data Structures & Models:**
  * `app/schemas/document.py` — `IngestRequest`, `IngestResponse` (`document_id`, `status`), `DocumentContext` (`context.json`: `evidence_gaps[]`, `low_confidence[]`, `unclassified_count`, `partial_ingestion_warning`).
  * `app/schemas/clause.py` — extend spec-01 `Clause` with `is_table: bool`, `flags: list[str]`; keep validator `char_end > char_start` and machine-verifiable-span invariant.
  * `app/parser/models.py` — internal dataclasses: `CanonicalBuffer(text: str, provenance: list[CharProvenance])`, `SectionNode`, `ClauseSpan(page, char_start, char_end, text)`, `TableArtifact`.
  * `app/constants.py` — add `SourceType` (`pdf|txt|htm`), `DocumentStatus`, `ClauseFlag` (`low_confidence`, `unclassified`), and freeze the taxonomy category enum loader. Reuse existing `EdgeType` (`HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS`, `CONTAINS_TABLE_DATA`).
  * `app/parser/pdf_parser.py` — Stage 1–2: `detect_format()`, `to_canonical_buffer()` (byte-offset-preserving TXT reader; BS4 HTM strip → block tags to newlines with offset map; pdfplumber/PyMuPDF PDF extract with page/bbox/word coords + table capture). Idempotent: same bytes → byte-identical buffer.
  * `app/parser/section_parser.py` — Stage 2: rule-based section tree from font-size jumps, indentation, vertical whitespace, and heading regexes (`^\s*(\d+(\.\d+)*)\s`, `ARTICLE [IVXLC]+`, `SECTION \d+`, all-caps short lines). Each node carries `page`/`char_start`/`char_end`.
  * `app/parser/clause_extractor.py` — Stage 3: walk section tree, split on drafting conventions (`(a)`, `(i)`, `1.`, "Notwithstanding…", "Subject to…"). **Never split mid-clause.** Emit `ClauseSpan` with exact offsets. Deterministic — no model.
  * `app/parser/classifier.py` — Stage 4: `classify(clause_text) -> list[{category, confidence}]` with backend selector; `NLIClassifierBackend` (entailment "This clause is a `<label>` clause" over `nli()` from spec 01) and `ClaudeClassifierBackend` (strict JSON-schema label list, routed **exclusively** through `app/llm/gemini.py` `generate_structured()`). Below-threshold → `UNCLASSIFIED`.
  * `app/graph/graph_builder.py` — seed-edge writer: `HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS {confidence}`, `CONTAINS_TABLE_DATA`. No-op when `USE_NEO4J=false`.
  * `app/workflows/ingest.py` + `app/workers/__init__.py` — Celery task orchestrating parse → section → clause → classify → embed (batched via spec-01 `embed()`) → persistence gate → persist Clause Store + seed graph; streams progress over WebSocket.
* [ ] **Algorithmic Breakdown:**
  1. **Content-hash key:** `sha256(bytes)` → look up `documents.content_hash`; on hit, reuse stable clause IDs and overwrite rows/vectors/edges in place (idempotent re-ingest).
  2. **Normalize (Stage 1):** MIME sniff → per-format reader → single UTF-8 canonical buffer + per-char provenance (`page`, original offset).
  3. **No-text-layer guard:** if extractable chars/page `< P1_NO_TEXT_LAYER_CHAR_THRESHOLD` across the doc → mark `UNPROCESSABLE_NO_TEXT_LAYER`, write Evidence Gap to `context.json`, persist **no** clauses (scoped refusal, no OCR-hallucination).
  4. **Section tree (Stage 2):** positional/font cues → `Document → Section*`; capture pdfplumber tables as `TableArtifact` linked to enclosing section.
  5. **Clause boundaries (Stage 3):** deterministic split; assign stable `id = {document_id}:{section}:{ordinal}`; record `page`/`char_start`/`char_end`. Assert `text == canonical_buffer[char_start:char_end]`.
  6. **Classify (Stage 4):** multi-label zero-shot; attach `taxonomy_labels` (≥1) with per-label `confidence`; compute `extraction_confidence` (top-label) — **never blended with severity**. Below `P1_LABEL_THRESHOLD` → `UNCLASSIFIED`; below `P1_LOW_CONFIDENCE_THRESHOLD` → `low_confidence` flag.
  7. **Embed (Stage 5):** batch clause texts through spec-01 `embed()`; upsert Qdrant `clauses` collection keyed by clause `id` (payload: `document_id`, `section_id`, `taxonomy_labels`, `page`).
  8. **Persistence gate:** commit a clause only if it has `id` + span + ≥1 label-with-confidence + `embedding_id`; else surface `partial_ingestion_warning` in `context.json` — never write incomplete rows.
* [ ] **Isolated Unit Tests:** (`backend/app/tests/`)
  * `test_ingestion_normalize.py` — TXT/HTM/PDF → canonical buffer; re-ingesting identical bytes yields byte-identical output (idempotency); provenance maps every char to a page.
  * `test_section_parser.py` — numbered/`ARTICLE`/all-caps headings build the expected tree; nested sub-sections nest correctly.
  * `test_clause_extractor.py` — `(a)/(i)/1.` and "Notwithstanding…" split points produce expected clauses; **assert no clause span crosses a detected clause boundary** (never split mid-clause); every span satisfies `text == buffer[char_start:char_end]`.
  * `test_classifier.py` — NLI backend maps a clear indemnification clause to `Indemnification` above threshold; below-threshold clause → `UNCLASSIFIED` (never dropped); Claude backend (mocked `generate_structured`) returns schema-valid `[{category, confidence}]`; both backends share output shape.
  * `test_persistence_gate.py` — clause missing `embedding_id` or span is rejected and raises a partial-ingestion warning, not a silent drop.
  * `test_no_text_layer.py` — image-only PDF → `UNPROCESSABLE_NO_TEXT_LAYER`, zero clauses persisted, Evidence Gap recorded.
  * `test_severity_separation.py` — assert `extraction_confidence` and any severity field are never combined in the Clause model.

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:** New router `app/api/documents.py`, mounted under `/api/v1` by `create_app()`:
  * `POST /api/v1/documents` — multipart upload; validate → store server-side key → enqueue Celery ingest task → `202 { document_id, status: "processing" }`.
  * `GET /api/v1/documents/{id}/clauses` — return persisted Clause Store rows (or `status: processing` when incomplete).
  * `GET /api/v1/documents/{id}/context` — return `context.json` (evidence gaps, low-confidence list, `UNCLASSIFIED` count).
  * `WS /api/v1/documents/{id}/progress` — stream parse/classify/embed progress from the worker.
  * Any not-yet-wired branch returns **HTTP 501** — never fake clauses.
* [ ] **Middleware Integration:**
  * Upload sanitization: enforce `P1_MAX_UPLOAD_MB` (`413`) and `P1_ALLOWED_MIME` allowlist (`415`), both from `get_settings()`; filenames treated as opaque, storage keys derived server-side.
  * Parse untrusted PDFs defensively in the **Celery worker** (isolated from API); malformed/oversized docs fail the job cleanly, never crash the API.
  * Auth: all routes behind the platform auth layer; clause retrieval authorized against the owning `users` row/tenant.
  * Exception handlers: unprocessable-but-recognized (scanned/no-text-layer) → `422` with Evidence Gap reason; unknown `document_id` → `404`; unimplemented → `501`.
  * Data-egress guard: only when `P1_CLASSIFIER_BACKEND=claude` does clause text leave via `llm/gemini.py`; gate/log this boundary; default `nli` stays fully local.
* [ ] **Integration Tests:** (`httpx` + `pytest-asyncio`)
  * `test_upload_document.py` — valid PDF → `202` + `document_id`; oversized → `413`; `.exe`/unsupported MIME → `415`; missing file → `400`.
  * `test_get_clauses.py` — after ingest completes, `GET …/clauses` → `200` with spans, labels, confidence, page anchors; unknown id → `404`; mid-ingest → `status: processing`.
  * `test_get_context.py` — scanned-PDF ingest → `context` reports `UNPROCESSABLE_NO_TEXT_LAYER`; low-confidence run lists flagged clauses.
  * `test_stub_501.py` — any unimplemented branch asserts `501`, never placeholder data.

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:**
  * [ ] `docker compose -f infra/docker-compose.yml up -d neo4j qdrant redis worker` → all healthy.
  * [ ] `python scripts/build_taxonomy.py` → LEDGAR ∪ CUAD labels written; re-run is a no-op.
  * [ ] Upload sample MSA PDF → `202` → WebSocket streams progress → `GET …/clauses` returns classified clauses, each with `page`/`char_start`/`char_end` and `text == buffer[start:end]`.
  * [ ] Fee-schedule/SLA table preserved as a `Structured_Table` linked via `CONTAINS_TABLE_DATA`, not smeared into prose.
  * [ ] Upload scanned image-only PDF → `422`/`UNPROCESSABLE_NO_TEXT_LAYER`, Evidence Gap in `context.json`, zero fabricated clauses.
  * [ ] Re-upload identical file → clause IDs stable, prior rows/vectors/edges overwritten in place (no duplicates).
  * [ ] Clause with no label above threshold → persisted `UNCLASSIFIED` with span + embedding (never dropped).
  * [ ] Backend boots with `USE_NEO4J=false`/`USE_QDRANT=false` on SQLite — pipeline degrades to Clause-Store-only, no crash.
* [ ] **Feature Flag Guardrails:** Gated in `config.py` via `get_settings()`:
  * `if settings.P1_CLASSIFIER_BACKEND == "claude":` route through `llm/gemini.py` (require `ANTHROPIC_API_KEY`) else use the local NLI head — default `nli` keeps confidential clause text off external services.
  * `P1_LABEL_THRESHOLD` / `P1_LOW_CONFIDENCE_THRESHOLD` tunable without redeploy.
  * `if settings.USE_QDRANT:` upsert vectors else mark run embedding-incomplete (`embedding_id` placeholder, reconcilable) — never fabricate vectors; `if settings.USE_NEO4J:` write seed edges else skip (Clause Store remains source of truth, edges backfillable).
  * `EMBEDDING_MODEL` inherited from spec 01; Qdrant collection dimension must match — fail fast on mismatch.
* [ ] **Rollback Checklist:**
  1. Flip `P1_CLASSIFIER_BACKEND=claude → nli` to instantly remove LLM egress — no schema change.
  2. If a bad parse/classify model shipped: revert config, then re-ingest affected docs (content-hash keying overwrites rows/vectors/edges in place — safe retry).
  3. If Qdrant is down/misbehaving: set `USE_QDRANT=false` → P1 persists Clause Store, marks run embedding-incomplete; backfill vectors when Qdrant returns.
  4. If Neo4j is down: set `USE_NEO4J=false` → seed-graph writes skipped; backfill edges from Clause Store once Neo4j returns.
  5. `docker compose -f infra/docker-compose.yml down` (omit `-v` to preserve data volumes); stop the `worker` service to halt in-flight parsing.
  6. Confirm `GET /api/v1/documents/{id}/clauses` and `…/context` return `200` on the SQLite fallback path before declaring rollback complete.
