# P1 · Clause Detection & Classification Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):** _TBD — Parser/Ingestion owner_

## 1. Overview

P1 is the foundational pipeline of LexGuard AI: it transforms heterogeneous, unstructured legal documents (PDF/TXT/HTM) into a structured, classified **Clause Store** and seeds the Contract Knowledge Graph. It runs one document at a time and produces, for every clause, a stable ID, a machine-verifiable span (`page`, `char_start`, `char_end`), one or more taxonomy labels with a separate extraction-confidence score, and an embedding — the exact contract every downstream pipeline (P2 dependencies, P3 alignment, P4 compliance, P5 redlines) depends on. Every model in P1 is a **downloaded pre-trained checkpoint used at inference or a hosted API call** — there is **zero training** anywhere in this pipeline; accuracy gaps are reported as-is against a zero-shot baseline.

## 2. Problem Statement

Raw contracts and SOWs arrive as heterogeneous PDF/TXT/HTM with no reliable clause boundaries and no labels. Text extracted naively from a PDF loses section structure, splits clauses mid-sentence, mangles tables (fee schedules, SLAs), and carries no offsets back to the source page. Downstream reasoning is impossible in that state: P2 cannot build a dependency DAG over clauses that don't exist as discrete, addressable nodes; P3 cannot align an MSA clause to a SOW clause without a stable clause identity and embedding; P4 cannot judge compliance against a playbook rule it cannot retrieve; and P5 cannot emit a redline it cannot cite back to an exact source span.

The core difficulty is that the two hard sub-problems — **where does each clause start and end** (boundary detection) and **what kind of clause is it** (classification) — must both be solved without any labeled training on the target distribution, and every extracted span must remain machine-verifiable by string comparison against the source bytes so that no downstream LLM citation is trusted on recall alone.

## 3. Proposed Solution

A five-stage, deterministic-first pipeline. Layout and boundaries are handled by rule/heuristic logic over pre-trained parsers; classification is zero-shot; embeddings are a frozen pre-trained model. No component is fine-tuned.

### Core Mechanics — the five stages

**Stage 1 — Ingestion & format normalization.** The uploaded artifact is sniffed by MIME type and extension. PDFs go to the layout parser; TXT is read directly with a byte-offset-preserving reader; HTM is stripped to a normalized text stream (scripts/style removed, block-level tags mapped to newlines) while preserving a source-offset map. Output of this stage is a single canonical UTF-8 text buffer plus a per-character provenance map (`page`, original offset). Normalization is idempotent: re-ingesting the same bytes yields byte-identical output.

**Stage 2 — Layout parse & section segmentation.** Using **pdfplumber / PyMuPDF only — no LayoutLM, no training** — we extract text with positional metadata (page number, bounding boxes, line/word coordinates) and tables. Word coordinates and font-size/indentation cues drive a rule-based section-tree builder: heading detection keys on numbered-heading regexes (`^\s*(\d+(\.\d+)*)\s`, `ARTICLE [IVXLC]+`, `SECTION \d+`, all-caps short lines), font-size jumps, and vertical whitespace. Tables detected by pdfplumber are captured as `Structured_Table` artifacts and linked to their enclosing section rather than being flattened into prose (preserving fee/SLA data with context). The output is a `Document → Section*` tree with each node carrying its `page` and `char_start`/`char_end` in the canonical buffer.

**Stage 3 — Clause boundary detection.** Deterministic heuristics walk the section tree and split section bodies into clauses on drafting conventions: enumerated sub-clauses (`(a)`, `(i)`, `1.`), sentence/semantic breaks at defined-term introductions, and "Notwithstanding …" / "Subject to …" boundary markers. **Chunking is clause-boundary-respecting — a clause is never split mid-clause.** Each detected clause records its exact `char_start`/`char_end` in the canonical buffer and the `page` it begins on. This is a rule engine, not a model — reproducible and auditable.

**Stage 4 — Zero-shot multi-label classification + span/metadata capture.** Each clause text is classified **multi-label, zero-shot** against the standardized taxonomy (LEDGAR provision types ∪ CUAD categories). Two interchangeable backends, selected by config:
- **Zero-shot NLI head** — a pre-trained NLI model (e.g. a DeBERTa-MNLI checkpoint) loaded via `sentence-transformers` / `transformers`, scoring each candidate label as an entailment hypothesis ("This clause is a `<label>` clause"). Loaded as-is; **no `.fit()`, no `Trainer.train()`**.
- **Claude structured output** — routed **exclusively through `app/llm/gemini.py`** (the only file permitted to call the LLM API), requesting a strict JSON-schema response listing applicable taxonomy labels with per-label confidence.

Each classification attaches `taxonomy_labels` (≥1, each with its own model confidence) and captures the span metadata (`page`, `char_start`, `char_end`) alongside it. **Severity is never computed here** — that is P4's playbook concern; P1 emits only *extraction confidence*, kept strictly separate from any future severity score. Clauses with no label above threshold are labeled with a reserved `UNCLASSIFIED` category at low confidence (never dropped, never faked).

**Stage 5 — Embedding generation → Legal Embeddings + Vector Index.** Every persisted clause text is embedded via the **shared `embed(texts) -> vectors` service** (from the Foundations layer, spec 01), backed by a pre-trained, frozen `BAAI/bge-large-en-v1.5` or `nlpaueb/legal-bert-base-uncased` loaded through `sentence-transformers`. Vectors are upserted into the Qdrant collection keyed by clause `id`. Then the Clause Store row is persisted and the seed KG edges are written.

**Persistence gate (enforced before commit):** every persisted clause **must** carry a stable `id`, a span (`page`, `char_start`, `char_end`), ≥1 taxonomy label with confidence, and an `embedding_id`. A clause failing the gate is not written; the document surfaces a partial-ingestion warning rather than silently dropping data.

### Key Decisions

- **Zero-shot / off-the-shelf over training.** The hackathon constraint is explicit and it is also good engineering here: labeled fine-tuning on CUAD/LEDGAR would blow the timebox, invite overfitting to a narrow distribution, and make results non-reproducible. A zero-shot NLI head plus Claude structured output gives a defensible, reproducible baseline we report honestly. Any accuracy gap versus a fine-tuned SOTA is accepted and documented, not papered over.
- **Clause-boundary chunking (never split mid-clause).** Because RAG chunks map 1:1 to citable clause IDs, a chunk that split a clause would produce a retrieved fragment that cannot be cited back cleanly, breaking P3/P4/P5 grounding. Boundaries are drawn once, deterministically, in Stage 3 and every downstream artifact inherits them.
- **Neo4j for the seed graph, not Postgres recursion.** P1's edges (`HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS`) are the base of multi-hop traversals that P2/P3 extend (override chains, blast-radius). Those are one-line Cypher traversals versus recursive CTEs in SQL. P1 writes the seed nodes/edges so the graph substrate exists from document ingestion onward. Neo4j is lazy/optional in dev; the pipeline degrades to "Clause Store only, no graph" when it's not configured.
- **Deterministic-first.** Stages 1–3 are pure rule/heuristic logic — no model, no network, fully reproducible and auditable. The LLM is introduced only at Stage 4 and only for language understanding that genuinely requires it, and even then behind a swappable NLI alternative.

## 4. Scope

### In Scope
- Ingestion and format normalization of PDF/TXT/HTM into a canonical, offset-preserving text buffer.
- Layout parsing and section segmentation via pdfplumber / PyMuPDF (positional metadata + tables).
- Rule/heuristic clause boundary detection over the section tree.
- Zero-shot multi-label classification against the LEDGAR ∪ CUAD taxonomy (NLI head or Claude structured output).
- Span + metadata capture (`page`, `char_start`, `char_end`) and extraction-confidence scoring per clause.
- Embedding generation via the shared `embed()` service and upsert into the Qdrant vector index.
- Persistence of the Clause Store (JSON contract) and seed KG nodes/edges; per-document `context.json` metadata.
- Table capture as `Structured_Table` artifacts linked to their section.

### Out of Scope
- **Inter-clause dependencies** — cross-references, defined-term propagation, conditional/circular dependencies (→ **P2**).
- **Cross-document relationships** — MSA↔SOW governing/override/amend/exhibit alignment (→ **P3**).
- **Compliance judgments** — playbook alignment, deviation scoring, **severity** (→ **P4**).
- **Edit generation** — word-level redlines and track-changes (→ **P5**).
- **Any model training/fine-tuning** — no `.fit()`, no `Trainer.train()`, no LoRA/PEFT/distillation. Every model is a pre-trained checkpoint at inference or a hosted call.
- **OCR of scanned/image-only PDFs** — detected and flagged as an evidence gap; not transcribed in this iteration (see §5).

## 5. User Stories & Workflows

**Happy path.** *As a contract reviewer, I need to upload an MSA PDF and get back a clean list of classified clauses each linked to its exact page and character span, so that I can start review immediately and trust every citation.* The reviewer uploads the PDF; ingestion normalizes it; pdfplumber extracts layout; the section tree and clause boundaries are built; each clause is classified zero-shot and embedded; the Clause Store, vector index, and seed graph are written; the UI shows clauses with labels, confidence, and page anchors.

**Scanned / OCR-only PDF (edge case).** *As a reviewer, I need to be told when a document has no extractable text layer, so that I'm not handed fabricated results.* Stage 2 detects near-zero extractable characters over a page-count threshold and marks the document `UNPROCESSABLE_NO_TEXT_LAYER`. Per the scoped-refusal invariant, P1 does **not** guess or OCR-hallucinate; it emits an Evidence Gap entry in `context.json` and the endpoint reports the document as needing OCR upstream. No fake clauses are persisted.

**Tables — fee schedules and SLAs (edge case).** *As a reviewer, I need fee/SLA tables preserved as structured data, not smeared into prose.* pdfplumber-detected tables become `Structured_Table` artifacts linked via `CONTAINS_TABLE_DATA` to their clause/section, retaining rows/columns and the source page.

**No taxonomy match (edge case).** *As a reviewer, I need clauses that don't match any known category to still be captured, so that nothing silently disappears.* When no label scores above the configured threshold, the clause is persisted with the reserved `UNCLASSIFIED` label at its (low) confidence. It still carries a span and an embedding — it is a first-class, retrievable clause.

**Low-confidence clauses (edge case).** *As a reviewer, I need low-confidence classifications flagged for my attention.* Clauses whose top label confidence falls below the review threshold are persisted with a `low_confidence` flag in `context.json`, surfaced for human-in-the-loop review. Confidence here is **extraction confidence only** and is never blended with any severity number.

**Re-upload of the same document (edge case).** *As an operator, I need re-ingesting an identical file to be safe and idempotent.* Ingestion is content-hash keyed; re-ingesting the same bytes reuses stable clause IDs and overwrites the prior Clause Store rows and vectors rather than duplicating them.

## 6. Technical Architecture

Layering (strict — never skip two layers): `api/ → workflows/ → agents/ → domain modules (parser/ graph/ rag/) → db/`. P1 is driven by a workflow that invokes the parser domain modules and the citation-adjacent span capture, then the graph seed writer.

### Components
- **`app/parser/pdf_parser.py`** — Stage 1–2: format detection, pdfplumber/PyMuPDF extraction, canonical buffer + per-char provenance map, table capture.
- **`app/parser/section_parser.py`** — Stage 2: rule-based section-tree construction from positional/font cues.
- **`app/parser/clause_extractor.py`** — Stage 3: heuristic clause boundary detection; emits clause records with `page`/`char_start`/`char_end`. Guarantees no mid-clause splits.
- **Classifier (`app/parser/classifier.py` or `app/agents/*`)** — Stage 4: zero-shot multi-label backend selector (NLI head vs Claude structured output), attaches `taxonomy_labels` + `extraction_confidence`.
- **Embedding call** — Stage 5: invokes the shared `embed(texts) -> vectors` service; no model instantiated locally in P1.
- **Graph seed writer (`app/graph/graph_builder.py`)** — writes `HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS {confidence}`, `CONTAINS_TABLE_DATA` seed edges.
- **Clause Store writer (`app/db/…`)** — persists the JSON Clause Store contract and `context.json`.

### Dependencies
- **Foundations layer (spec 01):** the shared `embed(texts) -> vectors` service, the Qdrant vector store, the Neo4j graph and its shared node space (`Document`, `Section`, `Clause`, `Taxonomy_Category`, `Structured_Table`), and the Clause Store JSON contract (stable `id`, span fields, confidence fields).
- **`pdfplumber` / `PyMuPDF`** — layout parsing only; no LayoutLM, no training.
- **`sentence-transformers` / `transformers`** — loading the frozen embedding model (`BAAI/bge-large-en-v1.5` or `nlpaueb/legal-bert-base-uncased`) and, for the NLI backend, a pre-trained NLI checkpoint. All loaded as-is at inference.
- **`app/llm/gemini.py`** — the **only** module that calls the LLM API. When the Claude structured-output classification backend is selected, it goes through `generate_structured()` here, requesting a strict JSON-schema label list. Per project + claude-api guidance this uses `claude-opus-4-8` with adaptive thinking (`{type: "adaptive"}`), `output_config.format` for the JSON schema, and no `budget_tokens`/`temperature`/`top_p`. No other P1 module touches the network for inference.
- **`app/config.py` / `get_settings()`** — all toggles (classifier backend, thresholds, whether Neo4j/Qdrant are enabled) read via `get_settings()`; never `os.environ` directly.
- **Datasets on disk:** CUAD (`cuad/CUAD_v1/`) for span/boundary evaluation and defined-term/obligation reference; LEDGAR (`ledgar/ledgar/`) for the classification taxonomy and multi-label F1 evaluation.

## 7. Data Model

### Clause Store record (canonical JSON contract)

| Field | Type | Notes |
|---|---|---|
| `id` | string (stable) | Deterministic, content-derived; stable across idempotent re-ingestion. Primary key everywhere downstream. |
| `document_id` | string | Owning document. |
| `section_id` | string | Enclosing `Section` node. |
| `text` | string | Normalized clause text (never split mid-clause). |
| `page` | int | 1-indexed source page where the clause begins. **Required.** |
| `char_start` | int | Start offset in the canonical text buffer. **Required.** |
| `char_end` | int | End offset (exclusive) in the canonical buffer. **Required.** |
| `taxonomy_labels` | array of `{category: string, confidence: float}` | ≥1 entry. Multi-label. `category` ∈ LEDGAR ∪ CUAD ∪ `{UNCLASSIFIED}`. |
| `extraction_confidence` | float [0,1] | Overall extraction/classification confidence. **Separate from severity — never blended.** |
| `embedding_id` | string | Handle into the Qdrant collection. **Required.** |
| `is_table` | bool | True if the clause is/contains a captured `Structured_Table`. |
| `flags` | array of string | e.g. `low_confidence`, `unclassified`. |

Span fields (`page`, `char_start`, `char_end`) make every citation **machine-verifiable by string comparison**: `text == canonical_buffer[char_start:char_end]`. Extraction confidence and (future, P4) severity are stored in disjoint fields and must never be combined into a single number.

### Qdrant collection

| Property | Value |
|---|---|
| Collection | `clauses` |
| Vector dim | Model-dependent (1024 for `bge-large-en-v1.5`; 768 for `legal-bert-base-uncased`). Set once in Foundations config. |
| Distance | Cosine |
| Point ID | Clause `id` (1:1 with Clause Store). |
| Payload | `document_id`, `section_id`, `taxonomy_labels`, `page`. Enables graph-neighborhood-scoped retrieval downstream. |

### Neo4j seed nodes & edges (owned by P1)

| Element | Shape | Notes |
|---|---|---|
| `Document` node | `{id, source_type, hash}` | Shared node space. |
| `Section` node | `{id, page, char_start, char_end, heading}` | Structural hierarchy. |
| `Clause` node | `{id, page, char_start, char_end, extraction_confidence}` | Mirrors Clause Store key + span + confidence. |
| `Taxonomy_Category` node | `{name}` | LEDGAR ∪ CUAD ∪ `UNCLASSIFIED`. |
| `Structured_Table` node | `{id, page, rows, cols}` | Preserved table. |
| `(Document)-[:HAS_SECTION]->(Section)` | edge | Document structure. |
| `(Section)-[:CONTAINS_CLAUSE]->(Clause)` | edge | Clause containment. |
| `(Clause)-[:CLASSIFIED_AS {confidence: float}]->(Taxonomy_Category)` | edge | One per label; `confidence` is extraction confidence, **not** severity. |
| `(Clause)-[:CONTAINS_TABLE_DATA]->(Structured_Table)` | edge | Table linkage. |

## 8. API Interfaces

All endpoints under `/api/v1`. Unimplemented behavior returns **HTTP 501** / `NotImplementedError` — never fake data.

### `POST /api/v1/documents` — upload & ingest
Multipart upload of a PDF/TXT/HTM. Enqueues a Celery ingestion job (parse → classify → embed → persist). Responds `202 Accepted` with a job/document handle.

```
Request:  multipart/form-data { file: <binary>, filename: string }
Response 202: { "document_id": "doc_…", "status": "processing" }
```

Error/status codes:
- `400` — malformed request / missing file.
- `413` — file exceeds the configured size limit.
- `415` — unsupported MIME type.
- `422` — recognized type but unprocessable (e.g. scanned/no-text-layer → `UNPROCESSABLE_NO_TEXT_LAYER`); response carries the Evidence Gap reason. No clauses are fabricated.
- `501` — endpoint stub not yet implemented (returns `NotImplementedError`, never placeholder clauses).

### `GET /api/v1/documents/{id}/clauses` — retrieve classified clauses
Returns the persisted Clause Store rows for a document.

```
Response 200: {
  "document_id": "doc_…",
  "clauses": [
    {
      "id": "cl_…", "section_id": "sec_…",
      "text": "...", "page": 12, "char_start": 40233, "char_end": 40881,
      "taxonomy_labels": [{"category": "Indemnification", "confidence": 0.81}],
      "extraction_confidence": 0.81, "embedding_id": "cl_…", "flags": []
    }
  ]
}
```

Error/status codes:
- `200` — clauses returned (may be empty for a still-processing document, with a `status` field).
- `404` — unknown `document_id`.
- `409` / `202`-style `status: processing` — ingestion not yet complete.
- `501` — stub not implemented.

### `GET /api/v1/documents/{id}/context` — evidence gaps & warnings
Returns `context.json`: per-document metadata, `low_confidence` clause list, `UNCLASSIFIED` counts, and any Evidence Gap entries (e.g. missing text layer). `404` on unknown document; `501` if unimplemented.

## 9. Security & Performance

**Auth.** All `/api/v1` endpoints sit behind the platform auth layer; `users` in the ORM scope document ownership. Clause retrieval is authorized against the owning user/tenant.

**Upload sanitization & limits.** Enforce a configured max upload size (`413` past it) and an allowlist of MIME types (PDF/TXT/HTM → `415` otherwise) read via `get_settings()`. Parse untrusted PDFs defensively — pdfplumber/PyMuPDF run in the Celery worker, isolated from the API process; malformed/oversized documents fail the job cleanly rather than crashing the API. Filenames are treated as opaque; storage keys are derived server-side.

**PII in contracts.** Legal documents routinely contain PII and commercially sensitive terms. Clause text and embeddings are stored in the tenant-scoped Postgres/SQLite + Qdrant + Neo4j; access is authorized per document.

**Claude-API data-egress caveat.** When (and only when) the **Claude structured-output classification backend** is enabled, clause text is sent to the hosted LLM API through `app/llm/gemini.py`. This is a data-egress boundary and must be gated by config for tenants with data-residency constraints; the **zero-shot NLI backend is fully local** and is the default for sensitive deployments. All other stages (ingestion, layout, boundaries, embeddings via the local frozen model) never leave the environment.

**Performance.**
- **Async Celery parsing.** The API returns `202` immediately; parse/classify/embed runs on workers and streams progress over WebSocket. The API stays responsive under long-lived parsing.
- **Batch embedding.** Clause texts for a document are embedded in batches via the shared `embed()` service to amortize model overhead, not one call per clause.
- **Latency expectations (indicative, single document):** deterministic Stages 1–3 are sub-second to a few seconds for typical contracts; Stage 4 zero-shot NLI scales with (clauses × taxonomy labels) and is the dominant cost on the local path; the Claude backend adds network round-trips (batched where possible). Stage 5 embedding is batched and typically sub-second-per-batch. End-to-end target for a typical MSA is well within an interactive review session; large documents are backgrounded.
- **Idempotent/cheap re-runs.** Content-hash keying avoids re-embedding unchanged documents.

## 10. Rollout & Rollback Strategy

**Feature flags via `config.py` (`get_settings()`).** Behavior is toggled without code changes:
- `P1_CLASSIFIER_BACKEND` = `nli` (default, local, no egress) | `claude` (hosted, via `llm/gemini.py`).
- `EMBEDDING_MODEL` = `bge-large-en-v1.5` | `legal-bert-base-uncased`.
- `NEO4J_ENABLED`, `QDRANT_ENABLED` — lazy/optional; when off, P1 degrades to Clause-Store-only.
- `P1_LOW_CONFIDENCE_THRESHOLD`, `P1_LABEL_THRESHOLD` — tunable without redeploy.

**Safe rollback path.** The backend boots on **SQLite by default with zero running infrastructure**. If Qdrant is unavailable, P1 can persist the Clause Store and skip vector upsert (clauses still carry `embedding_id` placeholders reconcilable later, or the run is marked embedding-incomplete — it never fabricates vectors). If Neo4j is unavailable, seed-graph writes are skipped and the Clause Store remains the source of truth; graph edges are backfillable from the Clause Store once Neo4j returns. Switching `P1_CLASSIFIER_BACKEND` from `claude` back to `nli` instantly removes the LLM egress dependency with no schema change.

**Idempotent re-ingestion.** Because clause IDs are content-derived and ingestion is content-hash keyed, re-running a document overwrites its Clause Store rows, vectors, and seed edges in place rather than duplicating them — a failed or partial run is safe to retry, and a rollback to a prior model/config can be followed by a clean re-ingest.

**Persistence gate as a guardrail.** No clause is committed unless it satisfies `id` + span + ≥1 label-with-confidence + `embedding_id`. A degraded run (e.g. Qdrant down) surfaces a partial-ingestion warning in `context.json` rather than persisting incomplete rows — keeping the invariant that downstream pipelines never see a malformed clause.
