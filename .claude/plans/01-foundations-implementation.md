# Implementation Plan: Foundations (Infrastructure & Shared Artifacts)

**Associated Spec:** `.claude/specs/01-foundations.md`
**Status:** Not Started

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** Create/append `backend/requirements.txt` with pinned, inference-only deps:
  * Core API: `fastapi==0.115.6`, `uvicorn[standard]==0.34.0`, `pydantic==2.10.4`, `pydantic-settings==2.7.1`.
  * DB/ORM: `sqlalchemy==2.0.36`, `alembic==1.14.0` (SQLite default; Postgres in prod).
  * Graph: `neo4j==5.27.0` (official Python driver).
  * Vector store: `qdrant-client==1.12.1` (+ optional fallback `faiss-cpu==1.9.0`).
  * Embeddings: `sentence-transformers==3.3.1`, `torch==2.5.1` (CPU wheel), `transformers==4.47.1`, `huggingface-hub==0.27.0`.
  * NLI (local backend): reuses `transformers`/`torch` zero-shot pipeline; (Claude backend): `anthropic==0.42.0`.
  * Dataset acquisition: `datasets==3.2.0` (Hugging Face), `requests==2.32.3`.
  * Test/tooling: `pytest==8.3.4`, `pytest-asyncio==0.25.0`, `httpx==0.28.1`, `ruff==0.8.4`.
  * Install via `uv`: `cd backend && uv venv && .venv\Scripts\activate && uv pip install -r requirements.txt`.
* [ ] **Environment Variables:** Append to `backend/.env.example` (mirror in `config.py` `Settings`; never read `os.environ` directly):
  * `DATABASE_URL=sqlite:///./lexguard.db`
  * `USE_NEO4J=false`, `NEO4J_URI=bolt://localhost:7687`, `NEO4J_USER=neo4j`, `NEO4J_PASSWORD=lexguard_dev`
  * `USE_QDRANT=false`, `QDRANT_URL=http://localhost:6333`, `QDRANT_COLLECTION=clauses`
  * `EMBEDDING_MODEL=BAAI/bge-large-en-v1.5`, `EMBEDDING_DIM=1024`, `EMBEDDING_DEVICE=cpu`
  * `NLI_BACKEND=local`  *(local|claude)*, `NLI_MODEL=MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli`
  * `ANTHROPIC_API_KEY=` (only required when `NLI_BACKEND=claude`), `ANTHROPIC_MODEL=claude-opus-4-8`
  * `DATA_DIR=./data`, `HF_HOME=./.hf_cache`
* [ ] **Containerization & Dev Ops:** Author `infra/docker-compose.yml` (currently absent):
  * `neo4j` — image `neo4j:5.26-community`, ports `7474:7474` (HTTP) + `7687:7687` (Bolt), env `NEO4J_AUTH=neo4j/lexguard_dev`, named volume `neo4j_data:/data`, healthcheck `cypher-shell "RETURN 1"`.
  * `qdrant` — image `qdrant/qdrant:v1.12.1`, ports `6333:6333` (REST) + `6334:6334` (gRPC), named volume `qdrant_data:/qdrant/storage`, healthcheck `GET /readyz`.
  * Keep `postgres`, `redis`, `minio` service stubs for full-stack parity (not started by default).
  * Selective bring-up: `docker compose -f infra/docker-compose.yml up -d neo4j qdrant`.
* [ ] **Automation Scripts:** Add to `backend/scripts/`:
  * `download_datasets.py` — idempotent fetch of CUAD, LEDGAR, ContractNLI, Unfair ToS into `DATA_DIR/{cuad,ledgar,contractnli,unfair_tos}`; verifies expected layout before marking complete; skips if present.
  * `download_checkpoints.py` — pre-pull `EMBEDDING_MODEL` and `NLI_MODEL` into `HF_HOME` for offline/cold-start amortization.
  * `bootstrap_qdrant.py` — create `clauses` collection guarded by `EMBEDDING_DIM` (fail fast on mismatch).
  * `bootstrap_neo4j.py` — apply node-label constraints/indexes (uniqueness on `Clause.id`, `Document.id`, `Section.id`).

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations:** Alembic baseline against SQLite (`DATABASE_URL` switchable to Postgres, no call-site change):
  * `clauses` table mapping the Clause Store contract (`id` PK, `document_id`, `section_id`, `text`, `page`, `char_start`, `char_end`, `taxonomy_labels` JSON, `extraction_confidence` float, `embedding_id`).
  * Constraints: `char_end > char_start`, `page >= 1`, `char_start >= 0`, `0.0 <= extraction_confidence <= 1.0`.
  * Indexes: `ix_clauses_document_id`, `ix_clauses_section_id`.
  * Neo4j constraints (non-Alembic, via `bootstrap_neo4j.py`): `CREATE CONSTRAINT clause_id IF NOT EXISTS FOR (c:Clause) REQUIRE c.id IS UNIQUE`, same for `Document`, `Section`.
* [ ] **Data Structures & Models:**
  * `app/schemas/clause.py` — Pydantic `Clause` model enforcing spans (`page`, `char_start`, `char_end`), `extraction_confidence` (0.0–1.0), and `taxonomy_labels: list[{category, confidence}]` (reserved, set by P1). Validator: `char_end > char_start`.
  * `app/constants.py` — freeze enums as single source of truth: node labels (`Document`, `Section`, `Clause`, `Taxonomy_Category`, `Playbook_Rule`, `Structured_Table`), P1-owned edge types (`HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS`, `CONTAINS_TABLE_DATA`), `NLILabel` (`entail`, `contradict`, `neutral`), `NLIBackend` (`local`, `claude`).
  * `app/graph/schema.py` — canonical node-label registry + per-pipeline edge-type ownership map (P1 owns seed edges; P2–P5 reserve their own).
  * `app/db/clients.py` — lazy/optional Neo4j + Qdrant client factories gated by `USE_NEO4J`/`USE_QDRANT`; return `None`/unavailable when disabled so backend boots on SQLite.
  * `app/services/embedding.py` — `EmbeddingService.embed(texts: list[str]) -> list[Vector]`; loads checkpoint once at startup, resident model, batched; raises `ModelUnavailable` on load failure; exposes declared `dim`.
  * `app/services/nli.py` — `NLIService.nli(premise, hypothesis) -> {label, score}` with pluggable backend: `LocalNLIBackend` (zero-shot transformers) and `ClaudeNLIBackend` (structured output via a single LLM-call module); selected by `NLI_BACKEND`.
* [ ] **Algorithmic Breakdown:**
  1. **Startup wiring:** `get_settings()` resolves flags → conditionally instantiate Neo4j/Qdrant clients and load embedding/NLI models (once, resident).
  2. **Qdrant bootstrap:** if `USE_QDRANT`, ensure `clauses` collection exists with `vector.size == EMBEDDING_DIM` and cosine distance; assert dimension match against `EmbeddingService.dim` → fail fast on mismatch.
  3. **Neo4j bootstrap:** apply uniqueness constraints/indexes; verify connectivity with a `RETURN 1` smoke query.
  4. **Embedding path:** normalize → batch → `model.encode()` → return fixed-dim float vectors; point IDs = clause `id` (1:1 Clause Store ↔ Qdrant).
  5. **NLI path:** `local` → zero-shot entail/contradict/neutral over premise+hypothesis; `claude` → structured JSON `{label, score}` through the single LLM-call module (schema-constrained). Uniform output surface regardless of backend.
  6. **Graceful degradation:** any unavailable substrate reports `false` in health, never crashes boot.
* [ ] **Isolated Unit Tests:** (`backend/app/tests/`)
  * `test_clause_schema.py` — accepts valid spans; rejects `char_end <= char_start`, `page < 1`, confidence outside `[0,1]`.
  * `test_embedding_service.py` — `embed(["a","b"])` returns 2 vectors of length `EMBEDDING_DIM`; deterministic (same input → same vector); `ModelUnavailable` raised on forced load failure (mock).
  * `test_nli_service.py` — local backend maps a clear entailment/contradiction pair to expected labels; Claude backend (mocked) returns `{label ∈ enum, score ∈ [0,1]}`; both share identical output shape.
  * `test_graph_schema.py` — node labels + P1 edge types match `constants.py`; no pipeline redefines another's edge type.
  * `test_qdrant_dim_guard.py` — bootstrap raises on `EMBEDDING_DIM` ≠ collection dim (mocked client).

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:**
  * `app/main.py` `create_app()` factory: CORS + mount routers under `/api/v1`.
  * `app/api/health.py` → `GET /api/v1/health/foundations` returning `{neo4j, qdrant, embedding, nli}` readiness booleans (each probed lazily; `false` when disabled/unavailable).
  * All not-yet-implemented pipeline routes return **HTTP 501** — never fake data.
* [ ] **Middleware Integration:**
  * CORS middleware from `Settings`.
  * Global exception handlers: `ModelUnavailable` → `503`, Pydantic validation → `422`, unimplemented → `501`.
  * Startup/shutdown lifespan hooks: load resident models + open lazy clients on startup; close Neo4j/Qdrant sessions on shutdown.
  * Secrets sourced only via `get_settings()`; never log credentials or `ANTHROPIC_API_KEY`.
* [ ] **Integration Tests:** (`httpx` + `pytest-asyncio`)
  * `test_health.py` — with all flags off: `GET /health/foundations` → `200`, body `{neo4j:false, qdrant:false, embedding:*, nli:*}`; backend boots on SQLite regardless.
  * With `USE_QDRANT=true` + live container (marked `integration`): collection exists, health `qdrant:true`.
  * Any stub pipeline route → asserts `501`.

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:**
  * [ ] `docker compose -f infra/docker-compose.yml up -d neo4j qdrant` → both healthy.
  * [ ] `python scripts/download_datasets.py` → CUAD, LEDGAR, ContractNLI, Unfair ToS present at canonical paths; re-run is a no-op.
  * [ ] `python scripts/download_checkpoints.py` → embedding + NLI checkpoints cached.
  * [ ] `python scripts/bootstrap_qdrant.py` + `bootstrap_neo4j.py` → collection + constraints created, dimension guard passes.
  * [ ] `uvicorn app.main:app --reload --port 8000` → `GET /api/v1/health/foundations` reports all four `true`.
  * [ ] `embed()` returns fixed-dim vectors; `nli()` returns `{label, score}` for both backends.
  * [ ] Backend boots with **zero infra** (all flags off) on SQLite — no crash.
* [ ] **Feature Flag Guardrails:** Each substrate gated by a single env var in `config.py`:
  * `if settings.USE_NEO4J:` open driver else client is `None`; same for `if settings.USE_QDRANT:`.
  * `EMBEDDING_MODEL` / `EMBEDDING_DIM` drive load + collection dim (must agree).
  * `if settings.NLI_BACKEND == "claude":` require `ANTHROPIC_API_KEY` else use local checkpoint. Default `NLI_BACKEND=local` keeps confidential clause text off external services.
  * SQLite (`DATABASE_URL` default) remains the boot database; Neo4j/Qdrant stay lazy/optional.
* [ ] **Rollback Checklist:**
  1. `docker compose -f infra/docker-compose.yml down` (omit `-v` to preserve `neo4j_data`/`qdrant_data` volumes).
  2. Flip env flags to defaults (`USE_NEO4J=false`, `USE_QDRANT=false`, `NLI_BACKEND=local`) → reverts to SQLite/no-vector boot path with no call-site changes.
  3. Dataset + checkpoint downloads are additive/idempotent — removing `data/` and `.hf_cache/` only disables downstream steps, never corrupts state.
  4. If Qdrant dimension mismatch surfaced post-deploy: drop + recreate `clauses` collection at correct `EMBEDDING_DIM` (empty in Phase 1 — safe).
  5. Confirm `GET /api/v1/health/foundations` returns `200` on the SQLite fallback path before declaring rollback complete.
