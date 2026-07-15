# Implementation Plan: P2 · Clause Dependency Detection

**Associated Spec:** `.claude/specs/03-p2-clause-dependency-detection.md`
**Status:** Not Started

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** Append to `backend/requirements.txt` (all inference-only — ZERO training deps):
  * Graph algorithms: `networkx==3.4.2` (Tarjan SCC / DFS cycle detection; deterministic, no external service).
  * Reference parsing: no new dep — regex via stdlib `re`; reuse `pydantic==2.10.4` for edge/report schemas.
  * Reuse Foundations (spec 01) deps — **do not re-pin**: `neo4j==5.27.0` (edge persistence), `sqlalchemy==2.0.36` + `alembic==1.14.0` (relational edge table), `celery==5.4.0` + `redis==5.2.1` (async run), `anthropic==0.42.0`/`transformers`/`torch` (only via the shared `nli()` service — P2 never imports these directly).
  * Test/tooling (already present): `pytest==8.3.4`, `pytest-asyncio==0.25.0`, `httpx==0.28.1`.
  * Install: `cd backend && .venv\Scripts\activate && uv pip install -r requirements.txt`.
* [ ] **Environment Variables:** Append to `backend/.env.example` (mirror in `config.py` `Settings`; never read `os.environ`):
  * `P2_DEPENDENCY_DETECTION=false` — master enable; when off, all P2 endpoints return `501`.
  * `P2_ENABLE_IMPLICIT_NLI=false` — gates NLI-based implicit inference behind the deterministic spine (explicit refs + defined terms + cycles ship first).
  * `NLI_BACKEND=local` *(local|claude)* — **reused** from Foundations; overridable per-run via trigger payload.
  * `USE_NEO4J=false` — **reused**; when off, edges persist to the relational table only and graph reads degrade to limited mode.
  * `P2_NLI_SIM_THRESHOLD=0.60` — Legal-Embedding cosine floor for admitting a clause pair as an NLI candidate (pre-filter to avoid O(n²)).
  * `P2_NLI_MAX_PAIRS=500` — hard cap on NLI candidate pairs per document run (cost guardrail).
  * `P2_NLI_BATCH_SIZE=16` — batch size for shared `nli()` calls.
* [ ] **Containerization & Dev Ops:** No new services. P2 rides the existing `neo4j` + `redis` from `infra/docker-compose.yml`.
  * Confirm the `celery` worker service (or documented `celery -A app.workers worker` command) is present; P2's run executes on it.
  * No new ports. Neo4j Bolt `7687`, Redis `6379` already mapped by Foundations.
  * Backend must still boot with **zero infra** (SQLite + `USE_NEO4J=false`): edges land in the relational table, graph-only reads return limited/501.
* [ ] **Automation Scripts:** Add to `backend/scripts/`:
  * `seed_p2_fixtures.py` — writes a small deterministic clause set (payment §7.2 ↔ acceptance §5.4, circular {§4→§9→§12→§4}, contradictory retain-vs-delete, undefined "Sensitive Data") into the P1 Clause Store for local end-to-end demo; idempotent.
  * Extend `bootstrap_neo4j.py` (Foundations) — add uniqueness constraint on `Edge`/relationship natural key and indexes for the four P2 edge types; guard with `IF NOT EXISTS`.

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations:** Alembic revision against SQLite (`DATABASE_URL` switchable to Postgres, no call-site change):
  * `dependency_edges` — `edge_id` UUID PK, `document_id` UUID, `edge_type` enum(`DEPENDS_ON`|`EXPLICITLY_REFERENCES`|`DEFINES_TERM`|`CONFLICTS_WITH`), `source_clause_id` FK→`clauses.id`, `target_id` UUID, `target_kind` enum(`clause`|`section`|`term`), `circular_ref` bool NULL, `nli_label` enum(`entail`|`contradict`|`neutral`) NULL, `nli_score` float NULL, `resolution` enum(`rule`|`nli`), `created_at` ts. **Unique constraint** `(source_clause_id, target_id, edge_type)` for idempotent upsert.
  * `defined_terms` — `term_id` UUID PK, `document_id` UUID, `term` string, `aliases` JSON string[], `defining_clause_id` UUID NULL, `defined` bool, `duplicate` bool, `usage_clause_ids` JSON UUID[].
  * `conflict_reports` — `report_id` UUID PK, `document_id` UUID, `conflict_type` enum(`circular_reference`|`direct_contradiction`|`unresolved_reference`|`undefined_term`|`duplicate_definition`), `clause_ids` JSON UUID[], `edge_ids` JSON UUID[], `nli_label` enum NULL, `nli_score` float NULL, `detail` JSON, `created_at` ts.
  * Constraints: `nli_score` NULL or `0.0 <= nli_score <= 1.0`; `circular_ref` non-null only when `edge_type='CONFLICTS_WITH'`; `nli_label`/`nli_score` non-null only when `resolution='nli'`.
  * Indexes: `ix_dependency_edges_document_id`, `ix_dependency_edges_edge_type`, `ix_defined_terms_document_id`, `ix_conflict_reports_document_id`.
  * Neo4j (non-Alembic, `bootstrap_neo4j.py`): relationship-type registration for the four P2 edge types; P2 **only** writes its own edges, never mutates P1 `Clause`/`Section` nodes.
* [ ] **Data Structures & Models:**
  * `app/constants.py` — extend enums (single source of truth): add P2 `EdgeType` members (`DEPENDS_ON`, `EXPLICITLY_REFERENCES`, `DEFINES_TERM`, `CONFLICTS_WITH`), `TargetKind` (`clause`|`section`|`term`), `ConflictType` (5 members), `Resolution` (`rule`|`nli`). Reuse Foundations `NLILabel`.
  * `app/schemas/dependency.py` — Pydantic `DependencyEdge`, `DefinedTermRecord`, `ConflictReportRecord`, plus response contracts `DependencyGraphResponse{nodes, edges, is_dag}`, `ConflictsResponse{conflicts}`, `DefinedTermsResponse{terms}`. Validators enforce the span/score separation invariants above.
  * `app/graph/reference_parser.py` — `parse_references(clause) -> list[RawRef]` + `resolve(raw_ref, section_index, scope) -> ResolvedRef|Ambiguous`; regex grammar for `Section 4.2`, `§7`, `Exhibit B`, `Schedule 1`, `the foregoing clause`.
  * `app/graph/defined_terms.py` — `DefinedTermLinker.build_index(clauses, p1_terms) -> DefinedTermIndex`; canonical-form + alias matching; flags `undefined`, `duplicate`.
  * `app/graph/nli_adapter.py` — `NLIAdapter.infer(candidate_pairs) -> list[EdgeCandidate]`; synthesizes premise/hypothesis, pre-filters by embedding similarity + graph neighborhood, batches through the **shared Foundations `nli()`** — never calls Gemini/Claude inline.
  * `app/graph/cycle_detector.py` — `detect_cycles(edges) -> list[SCC]` via `networkx` Tarjan SCC over `DEPENDS_ON` + `EXPLICITLY_REFERENCES` subgraph.
  * `app/graph/edge_writer.py` — `upsert_edges(edges)` idempotent by `(source_clause_id, target_id, edge_type)` to Neo4j (when `USE_NEO4J`) + relational table.
  * `app/graph/dependency.py` — `DependencyResolver.run(document_id) -> DependencyResult`; the orchestrator, the **only** component that decides which edges are written.
  * `app/agents/dependency_agent.py` + wire into `app/agents/supervisor.py` topology (parse → **graph_builder/dependency** → …).
* [ ] **Algorithmic Breakdown:** Five deterministic stages inside `DependencyResolver.run`:
  1. **Load:** pull classified clauses (with `page/char_start/char_end`), defined terms, cross-ref candidates, and section index from the P1 Clause Store. Load the *full* clause set before resolution so forward references resolve identically to backward ones.
  2. **Explicit reference resolution:** for each clause, `parse_references` → normalize → `resolve` against the section index **scoped to the clause's document/exhibit**. Exactly-one-target ⇒ `EXPLICITLY_REFERENCES` edge, `resolution=rule`, confidence 1.0, provenance trace `(matched string → target section id)`. Multiple in-scope targets ⇒ **no edge**, emit `unresolved_reference` report with all candidates (never guess).
  3. **Defined-term linking:** build index from P1 terms (canonical + aliases); link each *use*→*definition* as `DEFINES_TERM`. Use with no definition ⇒ `defined=false` + `undefined_term` report (scoped refusal, no inferred meaning). >1 defining clause ⇒ `duplicate=true` + `duplicate_definition` report.
  4. **Implicit/conditional NLI inference** (gated by `P2_ENABLE_IMPLICIT_NLI`): pre-filter candidate pairs by embedding cosine ≥ `P2_NLI_SIM_THRESHOLD` ∩ graph neighborhood, cap at `P2_NLI_MAX_PAIRS`. Synthesize "if/then" hypotheses. `entail` ⇒ `DEPENDS_ON` (`resolution=nli`, store `nli_label`/`nli_score`); `contradict` between two obligation clauses ⇒ candidate `CONFLICTS_WITH {circular_ref: false}`. Raw score **never** blended into severity.
  5. **Cycle detection + DAG assembly:** run Tarjan SCC over `DEPENDS_ON`+`EXPLICITLY_REFERENCES`. Every edge in an SCC ⇒ flag `CONFLICTS_WITH {circular_ref: true}` + `circular_reference` report; exclude from the acyclic traversal set. Clean remainder = dependency DAG (`is_dag=true`). Persist via `edge_writer` (idempotent upsert). Regenerate conflict report + defined-term index keyed by `document_id`, replacing prior artifacts atomically.
* [ ] **Isolated Unit Tests:** (`backend/app/tests/`)
  * `test_reference_parser.py` — resolves `Section 4.2`/`§7`/`Exhibit B`/`Schedule 1`/`the foregoing`; scope-disambiguates two `§4.2` in different exhibits; ambiguous ⇒ no edge + unresolved-reference entry; forward reference resolves and is **not** a cycle.
  * `test_defined_terms.py` — links use→definition; "Sensitive Data" with no definition ⇒ `defined=false` + undefined-term report and **no** `DEFINES_TERM` edge; term defined twice ⇒ `duplicate=true`.
  * `test_cycle_detector.py` — {§4→§9→§12→§4} yields SCC `{§4,§9,§12}`, all participating edges flagged `circular_ref=true`, acyclic remainder is a DAG; acyclic input yields no cycles.
  * `test_nli_adapter.py` — with mocked shared `nli()`: entailment pair ⇒ `DEPENDS_ON` carrying `nli_label=entail`, `nli_score`; retain-vs-delete pair ⇒ `CONFLICTS_WITH {circular_ref:false, nli_label:contradict}`; asserts `nli_score` never written to any severity field; asserts no direct Gemini/Claude import.
  * `test_edge_writer.py` — re-running `upsert_edges` with identical edges produces no duplicates (natural-key upsert); relational-only path works with `USE_NEO4J=false`.
  * `test_dependency_resolver.py` — end-to-end over the seed fixture: expected DAG edges, conflict report contents, and defined-term index; deterministic across re-runs.

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:** `app/api/dependencies.py` router, mounted under `/api/v1` in `create_app()`:
  * `POST /api/v1/documents/{id}/dependencies` — body `{force?: bool, nli_backend?: "local"|"claude"|null}`; enqueues Celery run; `202 → {task_id, status:"queued"}`.
  * `GET /api/v1/documents/{id}/dependencies` — query `?edge_type=&include_conflicts=false`; `200 → {nodes, edges, is_dag}` (conflict edges excluded unless `include_conflicts=true`).
  * `GET /api/v1/documents/{id}/conflicts` — `200 → {conflicts: [...]}`.
  * `GET /api/v1/documents/{id}/defined-terms` — `200 → {terms: [...]}`.
  * When `P2_DEPENDENCY_DETECTION=false` or resolver stage unimplemented ⇒ **HTTP 501**, never fake data.
* [ ] **Middleware Integration:**
  * Request validation via Pydantic body/query models (`422` on malformed `nli_backend`/`edge_type`).
  * Guards: `404` document not found · `409` run already in progress unless `force` · `422` document not yet parsed by P1 · `503` "NLI backend unavailable" (never a fabricated result) · `500` unexpected.
  * Common error envelope `{ "error": { "code", "type", "message" } }`.
  * Per-run `nli_backend` override applied only to that run's resolver context; never mutates global `Settings`. API keys sourced via `get_settings()`; clause text never logged when `NLI_BACKEND=claude`.
  * P2 never sets `Citation.verified` / `Finding.grounding_verified` — those remain the grounding gate's exclusively.
* [ ] **Integration Tests:** (`httpx` + `pytest-asyncio`)
  * `test_dependencies_api.py` — with flag off: all four routes → `501`. With flag on + seed fixture: `POST` → `202` w/ `task_id`; second `POST` w/o `force` → `409`; `GET /dependencies` → `200` `is_dag:true`, payment→acceptance edge present; `?include_conflicts=true` surfaces circular + contradiction edges.
  * `GET /conflicts` → circular ref, direct contradiction, unresolved ref, undefined + duplicate term all present.
  * `GET /defined-terms` → "Sensitive Data" `defined:false`.
  * `POST` on P1-unparsed document → `422`; missing document → `404`; mocked NLI outage → `503`.

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:**
  * [ ] `python scripts/seed_p2_fixtures.py` → deterministic clause set present in Clause Store.
  * [ ] `POST /documents/{id}/dependencies` → `202`; Celery worker runs to completion.
  * [ ] `GET /dependencies` → §7.2 shows `DEPENDS_ON`→§5.4 with `nli_label=entail`; confidentiality obligations link to §1.3 via `DEFINES_TERM`; `is_dag:true`.
  * [ ] Circular {§4,§9,§12} appears only under `include_conflicts=true`, flagged `circular_ref:true`, excluded from DAG.
  * [ ] Contradiction retain-vs-delete surfaces in `/conflicts` as `direct_contradiction` with `nli_score`, and P2 does **not** pick a winner.
  * [ ] `/defined-terms` reports "Sensitive Data" undefined; no meaning inferred.
  * [ ] Re-run with `force=true` → no duplicate edges (idempotent upsert verified).
  * [ ] Backend boots with `USE_NEO4J=false` → edges in relational table, graph reads degrade gracefully (limited/501), no crash.
* [ ] **Feature Flag Guardrails:** All gates in `config.py` / `get_settings()`:
  * `if not settings.P2_DEPENDENCY_DETECTION:` → endpoints return `501` (no fake data).
  * `if settings.P2_ENABLE_IMPLICIT_NLI:` run stage 4; else ship deterministic spine (explicit refs + defined terms + cycle detection) only — zero egress, zero model cost.
  * `nli_backend = payload.nli_backend or settings.NLI_BACKEND` — per-run override; `claude` path requires the Foundations `ANTHROPIC_API_KEY`; default `local` keeps confidential clause text on-premise.
  * `if settings.USE_NEO4J:` write graph + relational; else relational only, graph-only reads return limited/501.
* [ ] **Rollback Checklist:**
  1. Flip `P2_DEPENDENCY_DETECTION=false` → all P2 endpoints return `501`; system degrades to "no dependency graph", never broken.
  2. If NLI egress/quality regressed: flip `P2_ENABLE_IMPLICIT_NLI=false` (keep deterministic spine) or `NLI_BACKEND=local` (privacy/offline) — pure config, no code change, instantly reversible.
  3. Scoped data delete: remove P2 edges (`DEPENDS_ON`, `EXPLICITLY_REFERENCES`, `DEFINES_TERM`, `CONFLICTS_WITH`) for the affected `document_id` from Neo4j + `dependency_edges`; regenerate on next run. P1 clauses/embeddings and P3/P4 data are untouched.
  4. Purge `conflict_reports` + `defined_terms` rows for the document (regenerated per run, safe to drop).
  5. Confirm `GET /documents/{id}/dependencies` returns `501` (flag off) or a clean re-run on the relational fallback before declaring rollback complete.