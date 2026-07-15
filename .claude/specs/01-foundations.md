# Foundations (Infrastructure & Shared Artifacts) Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):**

## 1. Overview

This spec defines **Phase 1 · Foundations** of the LexGuard AI ingestion pipeline: the infrastructure substrate and shared artifacts that every downstream pipeline (P1–P5) builds on. It provisions the graph database (Neo4j), the vector store (Qdrant), the on-disk datasets, and two shared inference services — a pre-trained embedding model and an off-the-shelf NLI provider — then freezes the shared **graph schema** and **Clause Store JSON contract**. Nothing here trains a model; it is provisioning, one-time checkpoint downloads, and contract definition only.

## 2. Problem Statement

No pipeline logic can run until the shared substrate exists. Today the backend boots on SQLite with lazy/optional Neo4j and Qdrant connections and no defined embedding/NLI services, no datasets on disk, and no frozen node/edge schema or clause contract. Without these, P1 cannot persist clauses, P2–P5 cannot reuse embeddings or reason over relationships, and every pipeline risks inventing incompatible node shapes and ID schemes. The time constraint forbids fine-tuning, so the foundation must deliver **inference-only, off-the-shelf** capabilities that unblock the critical path `Infra + Datasets + Checkpoints → P1 → P4 → P5`.

## 3. Proposed Solution

Stand up the four substrates and two services behind stable, minimal interfaces, then ratify the shared contracts.

*   **Core Mechanics:**
    *   **Graph substrate** — Neo4j via `infra/docker-compose.yml`, holding the shared Contract Knowledge Graph over a fixed node space (`Document`, `Section`, `Clause`, `Taxonomy_Category`, `Playbook_Rule`, …). Each pipeline writes only its owned edge types.
    *   **Vector store** — Qdrant ANN index over Legal Embeddings; one collection with a fixed vector dimension and payload schema keyed by stable `clause_id`.
    *   **Datasets on disk** — CUAD, LEDGAR, ContractNLI, Unfair ToS placed at their canonical paths for downstream consumption.
    *   **Embedding service** — `sentence-transformers` loading a downloaded checkpoint, wrapped as `embed(texts) -> vectors`. This is the single shared embedding artifact owned by P1 and reused by P2–P5.
    *   **NLI service** — one `nli(premise, hypothesis) -> {label, score}` interface with a pluggable backend: a local zero-shot checkpoint **or** the Claude API with structured output. Shared by P2/P3/P4/P5 reasoning.
    *   **Shared contracts** — the Neo4j graph schema and the Clause Store JSON contract with stable IDs, spans (`page`, `char_start`, `char_end`), and confidence fields.
*   **Key Decisions:**
    *   **Zero training** — every model is a downloaded checkpoint used at inference or a hosted API call. No `.fit()`, LoRA, PEFT, or distillation. Any accuracy gap is accepted as the zero-shot baseline.
    *   **Single embedding, single NLI interface** — one implementation each, so P2–P5 share vectors and reasoning verbatim; no per-pipeline drift.
    *   **Neo4j for the clause graph, not Postgres recursion** — override chains and blast-radius are multi-hop traversals; Cypher is one line where SQL needs a recursive CTE.
    *   **Contracts frozen before pipeline logic** — spans and stable IDs are locked now so citations remain machine-verifiable by string comparison, never by LLM recall.

## 4. Scope

### In Scope
*   Neo4j provisioning + connectivity smoke test (Step 1).
*   Qdrant (or FAISS/pgvector fallback) provisioning + collection bootstrap (Step 2).
*   Acquiring CUAD, LEDGAR, ContractNLI, Unfair ToS on disk at canonical paths (Step 3).
*   Pre-trained embedding model download + `embed(texts) -> vectors` service (Step 4).
*   Off-the-shelf NLI provider behind `nli(premise, hypothesis) -> {label, score}` (Step 5).
*   Frozen shared graph schema (node space + per-pipeline edge ownership) and the Clause Store JSON contract (Step 6).
*   `.env` / `config.py` wiring so the backend can enable each service via a single env var.

### Out of Scope
*   Any pipeline logic (P1 clause extraction, P2–P5) — separate specs.
*   Model fine-tuning, domain adaptation, calibration, or LexGLUE auxiliary training (removed under the time constraint).
*   The legal playbook content itself (consumed by P4) beyond reserving its node type.
*   Atticus Open Contracts (optional P3 asset).
*   Frontend, WebSocket progress streaming, and production hardening (autoscaling, HA).

## 5. User Stories & Workflows

*   **As a** pipeline engineer, **I need to** call `embed(texts)` and get deterministic vectors of a known dimension, **so that** P1 can index clauses and P3/P4/P5 can retrieve them without re-deriving the model.
*   **As a** reasoning-agent author, **I need to** call `nli(premise, hypothesis)` and get `{entail|contradict|neutral, score}`, **so that** P2/P3/P4/P5 share one contradiction/entailment judgment surface.
*   **As a** graph consumer, **I need to** trust that every `Clause` node carries `id`, `page`, `char_start`, `char_end`, **so that** citations are verifiable by string comparison.
*   **Happy path:** `docker compose up -d neo4j qdrant` → datasets present at canonical paths → embedding + NLI health checks pass → schema and Clause Store contract published → downstream specs unblocked.
*   **Edge cases:**
    *   *Infra down* — backend still boots on SQLite; services report unavailable via health check rather than crashing (lazy/optional connections).
    *   *Checkpoint download fails* — embedding/NLI service surfaces a clear "model unavailable" error; NLI can fall back to the Claude API backend.
    *   *Missing dataset* — acquisition step is idempotent and verifies expected directory layout before marking complete.
    *   *Dimension mismatch* — Qdrant collection creation is guarded by the embedding model's declared dimension; a mismatch fails fast at bootstrap.

## 6. Technical Architecture

*   **Components:**
    *   `infra/docker-compose.yml` — Neo4j, Qdrant services (Postgres/Redis/MinIO already present for full stack).
    *   Embedding service — `sentence-transformers` wrapper exposing `embed(texts) -> list[vector]`; owns the shared model artifact.
    *   NLI service — single `nli(premise, hypothesis) -> {label, score}` interface with two interchangeable backends (local zero-shot checkpoint or Claude API via `llm/gemini.py`-style structured call).
    *   Graph schema module — canonical node labels and per-pipeline edge-type registry.
    *   Clause Store contract — Pydantic/JSON schema for a persisted clause.
    *   `config.py` (`Settings` / `get_settings()`) — the only source of env-driven connection settings.
*   **Dependencies:**
    *   External: Neo4j, Qdrant, Docker; Hugging Face model hub (one-time download); Claude API (optional NLI backend / redline synthesis downstream).
    *   Internal: `app/config.py`, `app/constants.py` (domain enums — single source of truth), `app/db/` clients, `app/schemas/`.
    *   Datasets: CUAD, LEDGAR, ContractNLI, Unfair ToS.
    *   Candidate checkpoints: embeddings `BAAI/bge-large-en-v1.5` **or** `nlpaueb/legal-bert-base-uncased`; NLI `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` **or** `cross-encoder/nli-deberta-v3-base`.

## 7. Data Model

**Clause Store — persisted `Clause` record (JSON / `schemas/clause.py`):**

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | String | Primary Key, stable | Deterministic clause identifier (`{doc_id}:{section}:{ordinal}`) |
| document_id | String | FK → Document, Not Null | Owning document |
| section_id | String | FK → Section, Not Null | Structural container |
| text | Text | Not Null | Normalized clause text |
| page | Integer | Not Null, ≥ 1 | Source page number |
| char_start | Integer | Not Null, ≥ 0 | Start offset in normalized source |
| char_end | Integer | Not Null, > char_start | End offset in normalized source |
| taxonomy_labels | JSON array | ≥ 1 label downstream (P1) | `[{category, confidence}]` — set by P1, reserved here |
| extraction_confidence | Float | 0.0–1.0 | Parser confidence; **never blended with severity** |
| embedding_id | String | FK → Vector Index | Reference to the vector store point |

**Qdrant collection (`clauses`):**

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| point_id | String | Primary Key = clause `id` | 1:1 with Clause Store |
| vector | Float[] | dim = model dim (fixed) | Legal Embedding |
| payload.clause_id | String | Not Null | Back-reference to Clause Store |
| payload.document_id | String | Not Null | Filter key for graph-neighborhood scoping |
| payload.taxonomy | String[] | Nullable | Optional pre-filter labels |

**Neo4j node space (labels only; edges owned per pipeline):** `Document`, `Section`, `Clause`, `Taxonomy_Category`, `Playbook_Rule`, `Structured_Table`. P1 owns seed edges `HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS {confidence}`, `CONTAINS_TABLE_DATA`; P2–P5 own their respective edge types (defined in their specs) over this shared node space.

## 8. API Interfaces

Phase 1 exposes internal service interfaces, not public REST endpoints (pipeline endpoints arrive with P1+). Unimplemented HTTP routes must return **501**, never fake data.

*   **Embedding service (internal):** `embed(texts: list[str]) -> list[Vector]`
    *   **Payload:** list of normalized strings.
    *   **Response:** list of fixed-dimension float vectors; raises `ModelUnavailable` if the checkpoint failed to load.
*   **NLI service (internal):** `nli(premise: str, hypothesis: str) -> {label: "entail"|"contradict"|"neutral", score: float}`
    *   **Payload:** premise + hypothesis strings.
    *   **Response:** label + confidence in `[0,1]`; backend-agnostic (local checkpoint or Claude API).
*   **Health check (optional REST):** `GET /api/v1/health/foundations`
    *   **Response:** `200` with `{neo4j, qdrant, embedding, nli}` readiness booleans; degrades gracefully — backend boots on SQLite even if these are `false`.

## 9. Security & Performance

*   **Security:** Neo4j and Qdrant credentials and any Claude API key live only in `.env` / `get_settings()` — never read `os.environ` directly and never commit secrets. Dataset directories are local, read-only to services. When the NLI backend is the Claude API, clause text is sent to an external service — document and gate this for confidential contracts (prefer the local checkpoint backend for sensitive data).
*   **Performance:** Embedding and NLI models load once at startup (cold-start dominated by one-time checkpoint download). Batch `embed()` calls; keep the model resident to amortize load. Qdrant collection dimension is fixed at bootstrap to avoid re-index churn. No latency SLA is committed in Phase 1 — throughput targets belong to the P1+ specs; the goal here is correct, resident, reusable services.

## 10. Rollout & Rollback Strategy

*   **Feature Flags:** Each substrate is toggled by a single env var in `config.py` (e.g., `USE_NEO4J`, `USE_QDRANT`, `EMBEDDING_MODEL`, `NLI_BACKEND=local|claude`). SQLite remains the default database; Neo4j/Qdrant connections stay lazy/optional so the backend boots with zero running infrastructure.
*   **Rollback:** Bring services down with `docker compose -f infra/docker-compose.yml down` (data volumes preserved unless `-v`). Flip the env flags back to defaults to revert to the SQLite/no-vector boot path — no call-site changes required. Dataset acquisition and checkpoint downloads are additive and idempotent; re-running is safe, and removing them only disables downstream steps, never corrupts existing state.
