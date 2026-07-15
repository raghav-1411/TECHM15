# Implementation Plan: P3 · Cross-Document Alignment (MSA ↔ SOW)

**Associated Spec:** `.claude/specs/04-p3-cross-document-alignment.md`
**Status:** Not Started

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** Append to `backend/requirements.txt` (all inference-only — ZERO training deps):
  * Reuse Foundations (spec 01) — **do not re-pin**: `qdrant-client==1.12.1` (candidate retrieval over P1 embeddings), `neo4j==5.27.0` (alignment-graph persistence), `sqlalchemy==2.0.36` + `alembic==1.14.0` (relational alignment tables), `celery==5.4.0` + `redis==5.2.1` (async alignment run), `pydantic==2.10.4` (edge/report schemas).
  * NLI + zero-shot role labels come **only** through the shared Foundations `nli()` / `zeroshot()` interfaces (spec 01) — P3 never imports `transformers`/`torch`/`anthropic` directly and never re-embeds (reuses P1 vectors).
  * Reference/date parsing: no new dep — stdlib `re` for exhibit-reference grammar and lexical override triggers; stdlib `datetime` for amendment-date ordering.
  * Test/tooling (already present): `pytest==8.3.4`, `pytest-asyncio==0.25.0`, `httpx==0.28.1`.
  * Install: `cd backend && .venv\Scripts\activate && uv pip install -r requirements.txt`.
* [ ] **Environment Variables:** Append to `backend/.env.example` (mirror in `config.py` `Settings`; never read `os.environ` directly — `get_settings()` is the only source):
  * `P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=false` — master enable; when off, all P3 endpoints return `501`.
  * `P3_COMPLETENESS_GATE_ENABLED=true` — default **on**, cannot be disabled in production; gates the exhibit-completeness fail-closed control.
  * `P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED=true` — allows staged enablement of the zero-shot role tiebreaker (heuristics still run when off).
  * `P3_CANDIDATE_TOP_K=10` — Qdrant top-k MSA clauses retrieved per SOW/exhibit/amendment clause.
  * `P3_PAIR_SIM_THRESHOLD=0.62` — Legal-Embedding cosine floor for admitting a cross-document pair as an NLI candidate (pre-filter to avoid quadratic NLI volume).
  * `P3_NLI_MAX_PAIRS=800` — hard cap on NLI candidate pairs per family run (cost guardrail).
  * `P3_NLI_BATCH_SIZE=16` — batch size for shared `nli()` calls.
  * `P3_ROLE_CONFIDENCE_FLOOR=0.55` — below this the role is `UNKNOWN` + `needs_human_confirmation=true`.
  * Reused from Foundations (do not redefine): `NLI_BACKEND=local` *(local|claude)*, `USE_NEO4J=false`, `USE_QDRANT=false`, `QDRANT_URL`, `NEO4J_URI`.
* [ ] **Containerization & Dev Ops:** No new services. P3 rides the existing `qdrant` + `neo4j` + `redis` from `infra/docker-compose.yml`.
  * Confirm the `celery` worker service (or documented `celery -A app.workers worker` command) is present; P3's alignment run executes on it.
  * No new ports. Qdrant `6333`, Neo4j Bolt `7687`, Redis `6379` already mapped by Foundations.
  * Backend must still boot with **zero infra** (SQLite + `USE_NEO4J=false` + `USE_QDRANT=false`): family registration persists relationally; alignment endpoints degrade to a clear error (not fake data), never crash.
* [ ] **Automation Scripts:** Add to `backend/scripts/`:
  * `seed_p3_family.py` — writes a deterministic family (MSA + SOW-1 with §4.2 Net-90 override + SOW-2 referencing a **missing** "Exhibit C — Security Requirements" + Amendment No. 2 modifying MSA §7) into the P1 Clause Store and registers the family; idempotent. Drives the full happy-path + scoped-refusal + amendment-chain demo.
  * Extend `bootstrap_neo4j.py` (Foundations) — register the four P3 relationship types (`GOVERNED_BY`, `OVERRIDES`, `AMENDS`, `CONTAINS_EXHIBIT`) and a uniqueness constraint on the edge natural key; guard with `IF NOT EXISTS`. P3 **only** writes its own edges, never mutates P1/P2 nodes.

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations:** Alembic revision against SQLite (`DATABASE_URL` switchable to Postgres, no call-site change):
  * `document_families` — `family_id` UUID PK, `name` string, `run_id` UUID NULL, `content_hash` string NULL, `created_at` ts.
  * `family_members` — `family_id` FK, `document_id` FK→`documents.id`, unique `(family_id, document_id)`.
  * `document_role_labels` — `document_id` FK PK, `family_id` FK, `role` enum(`MSA`|`SOW`|`EXHIBIT`|`AMENDMENT`|`UNKNOWN`), `confidence` float, `signals` JSON `{filename_cue, header_cue, zeroshot_label, zeroshot_score}`, `needs_human_confirmation` bool, `amendment_effective_date` date NULL.
  * `alignment_edges` — `edge_id` UUID PK, `run_id` UUID, `type` enum(`GOVERNED_BY`|`OVERRIDES`|`AMENDS`|`CONTAINS_EXHIBIT`), `source_clause_id` UUID, `target_clause_id` UUID NULL (null for doc-level `CONTAINS_EXHIBIT`), `source_document_id` UUID, `target_document_id` UUID NULL, `priority` enum(`high`|`normal`) NULL, `nli_label` enum(`entailment`|`contradiction`|`neutral`) NULL, `nli_score` float NULL, `lexical_trigger` string NULL, `created_at` ts. **Unique** `(type, source_clause_id, target_clause_id)` for idempotent upsert.
  * `evidence_gaps` — `gap_id` UUID PK, `family_id` FK, `run_id` UUID, `missing_document_ref` string, `referencing_clause_id` UUID, `dependent_clause_ids` JSON UUID[], `status` enum(`UNEVALUABLE`), `created_at` ts.
  * `priority_resolutions` — `resolution_id` UUID PK, `run_id` UUID, `winning_clause_id` UUID, `superseded_clause_id` UUID, `rule_applied` enum(`SOW_OVERRIDE`|`LATEST_AMENDMENT`|`SOW_INHERIT`|`BASE_MSA`), `priority` enum(`high`|`normal`), `rationale` string.
  * Constraints: `nli_score` NULL or `0.0 <= nli_score <= 1.0` (**never** blended into `priority`); `priority`/`nli_label` non-null only for their applicable edge types; `target_clause_id` NULL only when `type='CONTAINS_EXHIBIT'`.
  * Indexes: `ix_alignment_edges_run_id`, `ix_alignment_edges_type`, `ix_evidence_gaps_family_id`, `ix_priority_resolutions_run_id`, `ix_family_members_family_id`.
  * Neo4j (non-Alembic, `bootstrap_neo4j.py`): the four relationship types + natural-key constraint; nodes reuse existing P1 `Clause`/`Document`.
* [ ] **Data Structures & Models:**
  * `app/constants.py` — extend enums (single source of truth): `DocumentRole` (`MSA`|`SOW`|`EXHIBIT`|`AMENDMENT`|`UNKNOWN`), add P3 `EdgeType` members (`GOVERNED_BY`, `OVERRIDES`, `AMENDS`, `CONTAINS_EXHIBIT`), `Priority` (`high`|`normal`), `ResolutionRule` (`SOW_OVERRIDE`|`LATEST_AMENDMENT`|`SOW_INHERIT`|`BASE_MSA`), `GapStatus` (`UNEVALUABLE`). Reuse Foundations `NLILabel`.
  * `app/schemas/family.py` — Pydantic `FamilyCreate{name, document_ids}`, `FamilyCreated{family_id}`, `RoleLabel`, `AlignmentEdge`, `EvidenceGap`, `PriorityResolution`, response contracts `AlignmentGraphResponse{roles, edges, priorities, partial}`, `EvidenceGapsResponse{gaps}`. Validators enforce the `nli_score`↔`priority` separation and span-carrying invariants.
  * `app/compare/role_classifier.py` — `classify_role(document, first_page_text) -> RoleLabel`; filename-cue matcher + header-cue matcher + shared `zeroshot()` tiebreaker; converges signals, sets `needs_human_confirmation` when they disagree or confidence `< P3_ROLE_CONFIDENCE_FLOOR`.
  * `app/compare/candidate_pairer.py` — `pair(source_clauses, family_scope, neighborhood) -> list[CandidatePair]`; Qdrant top-k over **P1 shared vectors** (never re-embeds), pre-filtered to the family and scoped by P2's dependency neighborhood; drops pairs below `P3_PAIR_SIM_THRESHOLD`.
  * `app/compare/completeness_gate.py` — `check(family) -> GateResult`; resolves every referenced exhibit/schedule to a present member; for each unresolved ref runs `BLAST_RADIUS` to enumerate dependents, marks them `UNEVALUABLE`, emits an `EvidenceGap`, records a `CONTAINS_EXHIBIT` gap edge. Fails **closed**.
  * `app/compare/relationship_classifier.py` — `classify(pair) -> RelationLabel`; synthesizes premise/hypothesis, batches through shared `nli()`, and fuses with lexical override triggers (`notwithstanding`, `supersedes`, `in lieu of`) → `GOVERNED_BY`/`OVERRIDES`/`AMENDS`/`none`. Wired via `app/agents/contradiction_agent.py`.
  * `app/compare/priority_resolver.py` — `resolve(edges, role_labels) -> list[PriorityResolution]`; **pure deterministic rules** over role + relationship + amendment date: `SOW_OVERRIDE > SOW_INHERIT > LATEST_AMENDMENT > BASE_MSA`; no model in the loop.
  * `app/graph/graph_builder.py` (edge writers) — `upsert_alignment_edges(edges, run_id)` idempotent by `(type, source_clause_id, target_clause_id)` to Neo4j (when `USE_NEO4J`) + relational table.
  * `app/graph/queries.py` — confirm/extend canonical Cypher `BLAST_RADIUS` (complete dependent set for gap reports) and `EXPORT_FAMILY_GRAPH` (nodes + edges + priorities serialization).
  * `app/compare/msa_vs_sow.py` — `CrossDocAligner.run(family_id) -> AlignmentResult`; the 5-stage orchestrator, the **only** component that decides which edges are written; entry point from the workflow layer.
  * `app/agents/contradiction_agent.py` + wire into `app/agents/supervisor.py` topology (… → compare/**cross-doc** → contradiction → …).
* [ ] **Algorithmic Breakdown:** Five stages inside `CrossDocAligner.run` (gate sits between Stage 2 and Stage 3):
  1. **Stage 1 — Role classification.** For each family member: filename cues + first-page/header cues + `zeroshot()` label ensemble → `RoleLabel` with per-signal `signals` evidence and `confidence`. Disagreement/low confidence ⇒ `UNKNOWN` + `needs_human_confirmation=true` (flag for human, never silently assume). Orphan SOW (no MSA present) is recorded for a Stage-5 warning.
  2. **Stage 2 — Candidate pairing.** For each SOW/exhibit/amendment clause, Qdrant top-k nearest MSA clauses over P1 embeddings, **family-filtered** and **neighborhood-scoped** by P2. Drop pairs `< P3_PAIR_SIM_THRESHOLD`; cap at `P3_NLI_MAX_PAIRS`. Emits candidate pairs cheaply, before any NLI call.
  3. **Completeness gate (fail-closed, gated by `P3_COMPLETENESS_GATE_ENABLED`).** Resolve every referenced exhibit/schedule to a present member. Any unresolved ref ⇒ `BLAST_RADIUS` enumerates the **complete** dependent set, mark them `UNEVALUABLE`, emit an `EvidenceGap` (`missing_document_ref` verbatim + `dependent_clause_ids`), record the `CONTAINS_EXHIBIT` gap edge. The affected subgraph does **not** proceed to Stage 3. No content is inferred for the missing doc.
  4. **Stage 3 — Relationship classification.** For each surviving pair, shared `nli()` → `entailment`/`contradiction`/`neutral`, fused with lexical override triggers. Map to `GOVERNED_BY` (entail, SOW→MSA inherit), `OVERRIDES` (contradiction or `notwithstanding`/`supersedes` trigger), `AMENDS` (amendment→base), or drop (`neutral`, no trigger). Store `nli_label`/`nli_score` + `lexical_trigger` as provenance — score **never** feeds priority.
  5. **Stage 4 — Priority resolution + Stage 5 — graph assembly.** Deterministic resolver ranks authority (`SOW_OVERRIDE > SOW_INHERIT > LATEST_AMENDMENT > BASE_MSA`); amendment chains select the **latest** effective date, demoting base MSA; each decision emits a `PriorityResolution` with human-readable `rationale`. Write all edges via `graph_builder` (idempotent upsert, keyed by `run_id`), then serialize via `EXPORT_FAMILY_GRAPH`. Orphan SOW ⇒ no `GOVERNED_BY` edges + warning ("orphan SOW: no governing MSA in family"); inherited obligations reported unresolved, never fabricated.
* [ ] **Isolated Unit Tests:** (`backend/app/tests/`)
  * `test_role_classifier.py` — `contract_final_v3.pdf` with no filename cue but header "STATEMENT OF WORK No. 4" + zero-shot converges on `SOW` high-confidence; conflicting signals + low confidence ⇒ `UNKNOWN` + `needs_human_confirmation=true`; `signals` carries per-signal evidence.
  * `test_candidate_pairer.py` — with mocked Qdrant: retrieves top-k family-scoped pairs, drops sub-threshold pairs, caps at `P3_NLI_MAX_PAIRS`, never pairs across unrelated exhibits; asserts P3 issues **no** embedding calls (reuses vectors).
  * `test_completeness_gate.py` — SOW-2 referencing missing "Exhibit C" ⇒ gate fails closed, `BLAST_RADIUS` returns the **complete** dependent set, all dependents `UNEVALUABLE`, `EvidenceGap` emitted with verbatim `missing_document_ref`, `CONTAINS_EXHIBIT` gap edge recorded, and **no** security requirement inferred; complete family ⇒ gate passes.
  * `test_relationship_classifier.py` — with mocked `nli()`: "Notwithstanding Section 9…" ⇒ `OVERRIDES` with `lexical_trigger="notwithstanding"`; silent inheritance ⇒ `GOVERNED_BY`; asserts `nli_score` never written to `priority`; asserts no direct Gemini/Claude import.
  * `test_priority_resolver.py` — SOW-1 §4.2 Net-90 vs MSA §9.1 Net-30 ⇒ `SOW_OVERRIDE`, `priority=high`, MSA superseded; Amendment-2 → Amendment-1 → MSA §7 ⇒ `LATEST_AMENDMENT` selects Amendment-2 by effective date, demotes base; fully deterministic across re-runs.
  * `test_cross_doc_aligner.py` — end-to-end over the seed family: expected role labels, alignment edges, priorities, and the Exhibit-C evidence gap; idempotent (`run_id` upsert produces no duplicate edges); orphan-SOW family yields warning + no `GOVERNED_BY` edges.

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:** `app/api/families.py` router, mounted under `/api/v1` in `create_app()`:
  * `POST /api/v1/families` — body `{name, document_ids[]}`; `201 → {family_id}`.
  * `POST /api/v1/families/{family_id}/alignment` — enqueues Celery alignment run; `202 → {task_id}`.
  * `GET /api/v1/families/{family_id}/alignment` — `EXPORT_FAMILY_GRAPH` serialization; `200 → {roles, edges, priorities, partial?}`.
  * `GET /api/v1/families/{family_id}/evidence-gaps` — `200 → [EvidenceGap...]`.
  * When `P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=false` or a stage is unimplemented ⇒ **HTTP 501**, never fake data.
* [ ] **Middleware Integration:**
  * Request validation via Pydantic body models (`422` on empty/invalid `document_ids`; `404` on unknown `document_id` in the set).
  * Guards: `404` unknown family · `409 Conflict` **blocking** completeness-gate failure on trigger/fetch, body `{reason:"completeness_gate_failed", evidence_gaps_url:".../evidence-gaps"}` · `200` + `"partial": true` when the gap is contained to a subgraph · `503` "NLI/embedding backend unavailable" (never a fabricated result) · `500` unexpected.
  * Common error envelope `{ "error": { "code", "type", "message" } }`. Gate failure is a **first-class, non-500 outcome** — never masked, never retried into a guess.
  * Data-egress: clause text routes **only** through shared NLI/embedding interfaces (spec 01) which own redaction/provider selection; honor the family/tenant data-residency setting from `get_settings()`; clause text never logged when `NLI_BACKEND=claude`.
  * P3 never sets `Citation.verified` / `Finding.grounding_verified` — those remain the grounding gate's exclusively.
* [ ] **Integration Tests:** (`httpx` + `pytest-asyncio`)
  * `test_families_api.py` — flag off: all routes → `501`. Flag on + seed family: `POST /families` → `201` w/ `family_id`; empty `document_ids` → `422`; unknown doc id → `404`.
  * `POST /alignment` → `202` w/ `task_id`; worker runs to completion.
  * `GET /alignment` on the healthy subset → `200`, SOW-1 §4.2 `OVERRIDES` MSA §9.1 `priority:high`, indemnification `GOVERNED_BY` MSA §12.
  * `GET /alignment` with the Exhibit-C gap → `409` `{reason:"completeness_gate_failed", evidence_gaps_url}` for a blocking gate (or `200` + `"partial":true` for the contained-subgraph fixture).
  * `GET /evidence-gaps` → lists `missing_document_ref:"Exhibit C — Security Requirements"`, `dependent_clause_ids`, `status:"UNEVALUABLE"`.
  * Mocked NLI outage → `503`; unknown family on any route → `404`.

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:**
  * [ ] `python scripts/seed_p3_family.py` → deterministic MSA + 2 SOWs + Amendment family present and registered.
  * [ ] `POST /families` → `201`; `POST /families/{id}/alignment` → `202`; Celery worker completes.
  * [ ] `GET /alignment` → SOW-1 §4.2 (Net-90) `OVERRIDES` MSA §9.1 (Net-30) `priority:high`; SOW-1 indemnification `GOVERNED_BY` MSA §12.
  * [ ] Amendment No. 2 → No. 1 → MSA §7 produces `AMENDS` chain; priority resolution selects Amendment-2 (latest effective date), demotes base MSA.
  * [ ] Missing "Exhibit C" ⇒ gate fails closed: dependents `UNEVALUABLE`, `GET /evidence-gaps` lists the gap, `GET /alignment` returns `409`/`partial`; **no security requirement inferred**.
  * [ ] Orphan-SOW family ⇒ no `GOVERNED_BY` edges + warning; inherited obligations reported unresolved, not fabricated.
  * [ ] Mis-labeled `contract_final_v3.pdf` ⇒ role resolves via header + zero-shot with per-signal evidence, or `UNKNOWN` + `needs_human_confirmation`.
  * [ ] Re-run alignment for the family → identical edges/priorities, no duplicates (idempotent `run_id` + natural-key upsert).
  * [ ] Backend boots with `USE_NEO4J=false` + `USE_QDRANT=false` → family registration works; alignment endpoints degrade to a clear error/501, no crash.
* [ ] **Feature Flag Guardrails:** All gates in `config.py` / `get_settings()`:
  * `if not settings.P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED:` → all P3 endpoints return `501` (no fake data).
  * `if settings.P3_COMPLETENESS_GATE_ENABLED:` run the gate (default on; **must not** be disabled in production — a disabled gate would permit evaluation against missing evidence).
  * `if settings.P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED:` run the zero-shot tiebreaker; else rely on filename + header heuristics only (zero model egress).
  * `nli_backend = payload.nli_backend or settings.NLI_BACKEND` — per-run override; `claude` path requires the Foundations `ANTHROPIC_API_KEY`; default `local` keeps confidential clause text on-premise.
  * `if settings.USE_NEO4J:` write graph + relational; else relational only, `EXPORT_FAMILY_GRAPH` reads return limited/501.
* [ ] **Rollback Checklist:**
  1. Flip `P3_CROSS_DOCUMENT_ALIGNMENT_ENABLED=false` → all P3 endpoints return `501`; system degrades to "no alignment asserted", never broken — the safe state is never "alignment inferred from incomplete evidence".
  2. If NLI egress/quality regressed: flip `NLI_BACKEND=local` (privacy/offline) or `P3_ZEROSHOT_ROLE_CLASSIFIER_ENABLED=false` — pure config, no code change, instantly reversible. **Never** disable `P3_COMPLETENESS_GATE_ENABLED` in production.
  3. Scoped data delete by `run_id`: remove the run's `alignment_edges` (`GOVERNED_BY`/`OVERRIDES`/`AMENDS`/`CONTAINS_EXHIBIT`) from Neo4j + relational table, plus its `evidence_gaps` and `priority_resolutions`. P1 clauses/embeddings, P2 dependencies, and role labels are untouched (no source data mutated by P3).
  4. Confirm re-alignment is idempotent: re-run keyed by `(family_id, content_hash)` reproduces identical edges/priorities before declaring rollback complete.
  5. Confirm `GET /families/{id}/alignment` returns `501` (flag off) or a clean re-run on the relational fallback before closing out.
