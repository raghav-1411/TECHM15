# P2 · Clause Dependency Detection Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):** _TBD_

## 1. Overview

P2 owns discovery of the logical, semantic, and legal dependencies **among clauses** within a contract and, where cross-document links exist, across related documents. It consumes the already-classified clause nodes, defined terms, and cross-references produced by P1 and produces a **dependency DAG** that governs interpretation and execution order: which obligations are prerequisites of others, which are activated by conditions, which references bind sections together, how definitions propagate meaning, and where the drafting contains conflicts or circular references.

P2 is one of three parallel consumers of the P1 Clause Store — it runs alongside **P3** (document-role / override semantics) and **P4** (compliance verdicts), and all three share the Foundations-layer **Legal Embeddings** and **NLI service**. P2 does not produce clauses (that is P1), does not decide document role or override precedence (P3), and does not render compliance verdicts (P4). Its single deliverable is a well-formed, deterministic dependency graph plus a conflict/circular-reference report and a defined-term index.

The design is deliberately **neuro-symbolic**: explicit reference resolution and defined-term linking are fully rule-based and deterministic; only genuinely implicit/conditional dependencies are inferred, and those go through the **shared off-the-shelf NLI service** — never a bespoke model, never a training run. Conflict and circular-reference detection is pure graph cycle detection over the assembled edges. This keeps the high-precision spine of the graph reproducible and auditable, and confines probabilistic reasoning to a single, clearly-labelled edge type.

## 2. Problem Statement

Clauses are not independent. A payment obligation in §7.2 may be conditioned on delivery acceptance in §5.4; the meaning of "Confidential Information" defined in §1.3 propagates into every confidentiality obligation; a limitation-of-liability clause may explicitly reference and cap an indemnity clause; and drafting loops or direct contradictions ("Notwithstanding §9, the parties agree…") hide in prose. Without an explicit dependency structure:

- **Interpretation fails** — a reviewer (or a downstream agent) reads §7.2 in isolation and misses that it is dormant until §5.4 is satisfied.
- **Execution ordering is unknown** — prerequisite obligations cannot be sequenced, so automation cannot tell what must happen first.
- **Definitions leak or contradict** — a term used in an obligation but never defined, or defined twice with different meanings, silently corrupts meaning.
- **Conflicts and loops stay hidden** — circular references (A references B references A) and directly contradictory obligations are exactly the drafting defects most costly at execution time, yet they are invisible to clause-at-a-time classification.

P2 exists to make this structure **explicit, machine-verifiable, and surfaced in real time**, so that P3/P4 and human reviewers reason over a graph rather than a flat list of clauses.

## 3. Proposed Solution

A five-stage pipeline that turns classified clauses into a dependency DAG with conflict edges. Three distinct mechanisms are used, each matched to the nature of the relationship being detected.

- **Core Mechanics:**
  - **Rule-based reference / defined-term resolution (deterministic).** Explicit cross-references ("Section 4.2", "Exhibit B", "the Term set forth in §2") are resolved by a reference parser + section index lookup. Defined terms are linked by matching the canonical defined-term surface form (and its declared aliases) against clause spans. Both produce edges with 1.0 confidence — they are string/structure matches, not judgments.
  - **NLI-based implicit / conditional inference.** For clause pairs where no explicit link exists but a logical dependency may hold (obligation-conditioned-on-condition, prerequisite, activation), P2 calls the **shared `nli(premise, hypothesis) -> {label, score}` service**. An `entail` between a synthesized "if/then" hypothesis and a candidate premise clause yields a `DEPENDS_ON` edge; a `contradict` between two obligation clauses is a candidate `CONFLICTS_WITH` edge. The raw `nli_label`/`nli_score` are stored on the edge and never blended into severity.
  - **Deterministic cycle detection.** Once all edges are written, the resolver runs graph cycle detection over the `DEPENDS_ON` / `EXPLICITLY_REFERENCES` subgraph. Any cycle is reported and its participating edges are flagged `CONFLICTS_WITH {circular_ref: true}`; direct NLI-detected contradictions are flagged `CONFLICTS_WITH {circular_ref: false}`. The clean acyclic remainder is the dependency DAG.

- **Key Decisions:**
  - **Why rule-based for explicit refs.** Cross-references and defined terms are *structural* facts in the document, not inferences. A rule-based parser resolves "Section 4.2" against P1's section index deterministically, at 1.0 precision, with a fully auditable trace (matched string → target section id). Using an LLM here would trade precision, determinism, and cost for nothing. The hackathon success criterion — "explicit cross-references resolved with **high precision**" — is a rules problem.
  - **Why shared off-the-shelf NLI (no training).** Implicit/conditional dependency is fundamentally an entailment/contradiction judgment, which is exactly what an MNLI-style model does zero-shot. Per the hard constraint there is **ZERO TRAINING**: P2 uses the Foundations-owned `nli()` interface backed by the local `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` checkpoint **or** the Claude API — both used purely at inference. Any accuracy gap versus a fine-tuned ContractNLI model is accepted as a zero-shot baseline. Sharing the single Foundations NLI service (vs. P2 owning its own) guarantees P2/P3/P4 render identical entailment/contradiction judgments — no per-pipeline drift.
  - **Why deterministic cycle detection.** Circular references and their detection must be exhaustive and reproducible — "**all** circular references surfaced". Tarjan/DFS cycle detection over the edge set is complete, deterministic, and cheap. There is no probabilistic component and no reason to introduce one.
  - **Why DAG-with-conflict-edges modeling.** The clean dependency structure must be a DAG so it can order execution and be traversed without infinite loops. But conflicts and cycles are first-class findings, not errors to discard. Modeling them as explicit `CONFLICTS_WITH` edges (with a `circular_ref` boolean) keeps the DAG acyclic for traversal **and** preserves the defect as a queryable, reportable artifact for real-time flagging.

## 4. Scope

### In Scope

- Loading classified clauses, defined terms, and cross-reference candidates from the P1 Clause Store.
- **Explicit reference resolution** — parsing in-text references ("Section 4.2", "§7", "Exhibit B", "Schedule 1", "the foregoing clause") and resolving them to target clause/section nodes via P1's section index.
- **Defined-term linking** — building a defined-term index and linking every clause that *uses* a term to the clause that *defines* it; detecting undefined-term usage and duplicate/conflicting definitions.
- **Implicit / conditional dependency inference** via the shared NLI service (prerequisite, activating-condition, and obligation-conditioned-on dependencies).
- **Conflict & circular-reference detection** — deterministic cycle detection plus NLI-based direct-contradiction detection.
- **Dependency-DAG assembly** and persistence of owned edges into the knowledge graph (Neo4j when enabled; edge records mirrored in the relational store).
- Generation of the **conflict/circular-reference report** and **defined-term index** artifacts.

### Out of Scope

- **Producing / classifying clauses** — owned by P1. P2 reasons over already-classified clause nodes only.
- **Document-role and override / precedence semantics** (e.g. MSA-vs-SOW governs-over) — owned by **P3**.
- **Compliance verdicts** (playbook rule evaluation, pass/fail) — owned by **P4**; P2 emits `nli_score`, never severity.
- **Training, fine-tuning, or adapting any model** — forbidden by hard constraint. No `.fit()`, `Trainer.train()`, LoRA/PEFT, or distillation anywhere in P2.
- **Owning or hosting the NLI or embedding model** — those are Foundations (spec 01) assets; P2 is a pure consumer.
- **Calling the LLM API directly** — P2 reaches probabilistic reasoning only through the shared `nli()` interface / `llm/gemini.py`; it never calls Gemini/Claude inline.

## 5. User Stories & Workflows

- **Happy path — reviewer builds the dependency graph.** As a contract reviewer, I upload a contract (parsed by P1), trigger `POST /api/v1/documents/{id}/dependencies`, and get back a dependency DAG in which §7.2 (payment) shows a `DEPENDS_ON` edge to §5.4 (acceptance) with `nli_label=entail, nli_score=0.91`, and every confidentiality obligation shows a `DEFINES_TERM`-derived link to the §1.3 definition — so I can see, at a glance, what governs what.

- **Ambiguous "Section 4.2" reference.** A clause says "as limited by Section 4.2" but the document has both a §4.2 and an Exhibit-local §4.2. The reference parser resolves against the section index scoped to the referencing clause's document/exhibit; if exactly one target matches it writes an `EXPLICITLY_REFERENCES` edge at 1.0 confidence. If the reference is genuinely ambiguous (multiple in-scope targets), it emits an **unresolved-reference** entry in the conflict report with all candidate targets — it does **not** guess and does **not** fabricate an edge.

- **Forward reference.** §3 references §9 which is defined later in the document. Because P2 loads the full clause set before resolution, forward references resolve identically to backward ones — order of appearance is irrelevant to the section-index lookup. The resulting `DEPENDS_ON`/`EXPLICITLY_REFERENCES` edge is still valid and, being a legitimate forward dependency, does **not** by itself constitute a cycle.

- **Circular reference.** §4 references §9, §9 references §12, §12 references §4. Cycle detection over the reference/dependency subgraph finds the strongly-connected component {§4, §9, §12}. Each participating edge is flagged `CONFLICTS_WITH {circular_ref: true}`, the loop is recorded in the conflict report, and the edges are excluded from the acyclic DAG traversal set so downstream consumers never loop.

- **Contradictory obligations.** §8 says "Vendor shall retain all Data for 7 years"; §14 says "Vendor shall delete all Data upon termination." NLI over the pair returns `contradict, 0.88`. P2 writes `CONFLICTS_WITH {circular_ref: false, nli_label: contradict, nli_score: 0.88}` and surfaces it in the conflict report for real-time flagging. P2 records the contradiction; it does **not** decide which clause wins (that is P3 override semantics / human review).

- **Undefined term usage.** A clause obligates protection of "Sensitive Data," but no clause defines "Sensitive Data" (only "Confidential Information" is defined). Defined-term linking finds a use with no matching definition and records an **undefined-term** entry in the defined-term index (flagged `defined=false`) and in the conflict report — no `DEFINES_TERM` edge is created, and no meaning is inferred for the missing definition (scoped refusal, not hallucination).

## 6. Technical Architecture

Layer placement follows the project diagram: `api/ → workflows/ → agents/ → domain modules (graph/ …) → db/`. P2's logic lives in the `graph/` domain module and is orchestrated by a dependency agent inside the supervisor topology; it never skips two layers.

- **Components:**
  - **`graph/dependency.py` — dependency resolver (orchestrator).** Drives the five stages, owns DAG assembly, and is the only component that decides which edges are written. Pure/deterministic given its inputs plus NLI responses.
  - **Reference parser (`graph/reference_parser.py`).** Regex/grammar-based extraction of in-text references ("Section 4.2", "§7", "Exhibit B", "Schedule 1", "the foregoing"), normalized and resolved against P1's section index. Emits `EXPLICITLY_REFERENCES` edges and unresolved-reference reports.
  - **Defined-term linker (`graph/defined_terms.py`).** Builds the defined-term index from P1's defined terms (canonical form + aliases), links uses→definitions as `DEFINES_TERM` edges, flags undefined and duplicate/conflicting definitions.
  - **NLI adapter (`graph/nli_adapter.py`).** The **only** P2 gateway to probabilistic reasoning. Synthesizes premise/hypothesis pairs for candidate clause pairs, calls the **shared Foundations `nli()` service**, batches requests, and maps `{label, score}` onto candidate `DEPENDS_ON` / `CONFLICTS_WITH` edges. Never calls Gemini/Claude directly — always through the shared interface / `llm/gemini.py`.
  - **Cycle detector (`graph/cycle_detector.py`).** Deterministic SCC / DFS cycle detection over the dependency+reference subgraph; annotates `circular_ref` and produces the circular-reference section of the report.
  - **Edge writer (`graph/edge_writer.py`).** Idempotent persistence of owned edges to Neo4j (when `USE_NEO4J`) and the relational edge table; upserts by `(source_clause_id, target_id, edge_type)` so re-runs are safe.

- **Dependencies:**
  - **P1 Clause Store** — classified clauses with `page/char_start/char_end` spans, defined terms, cross-reference candidates, and a section index. P2 reads; it never writes clause nodes.
  - **Shared NLI service (Foundations / spec 01)** — `nli(premise, hypothesis) -> {label, score}`, backend selected by `NLI_BACKEND=local|claude` in `get_settings()`. P2 is a consumer, not an owner.
  - **Neo4j** — persistence for the owned graph edges; **lazy/optional** via `get_settings()` (`USE_NEO4J`). Backend boots on SQLite; when Neo4j is off, edges live in the relational edge table only and graph queries degrade to 501/limited mode.
  - **Graph cycle-detection library** — `networkx` (or equivalent) for SCC/DFS; deterministic, no external service.
  - **Celery** — async execution of the (potentially NLI-heavy) dependency run.

## 7. Data Model

Spans carry `page/char_start/char_end` (inherited from P1 clauses) so every edge is traceable to citable source text. `nli_score` is an inference confidence and is kept strictly separate from any downstream severity (which is P4's, derived from playbook rules).

**Dependency edge record**

| Field | Type | Notes |
|---|---|---|
| `edge_id` | UUID | Primary key |
| `document_id` | UUID | Owning document |
| `edge_type` | enum | `DEPENDS_ON` \| `EXPLICITLY_REFERENCES` \| `DEFINES_TERM` \| `CONFLICTS_WITH` |
| `source_clause_id` | UUID | FK → P1 clause |
| `target_id` | UUID | FK → clause, section node, or term entity (per `edge_type`) |
| `target_kind` | enum | `clause` \| `section` \| `term` |
| `circular_ref` | bool \| null | Set only on `CONFLICTS_WITH`; `true` if part of a detected cycle |
| `nli_label` | enum \| null | `entail` \| `contradict` \| `neutral`; null for rule-based edges |
| `nli_score` | float \| null | 0.0–1.0 model confidence; **never** blended into severity; null for rule-based edges |
| `resolution` | enum | `rule` \| `nli` — provenance of the edge |
| `created_at` | timestamp | |

**Defined-term index**

| Field | Type | Notes |
|---|---|---|
| `term_id` | UUID | Primary key |
| `document_id` | UUID | |
| `term` | string | Canonical defined-term surface form |
| `aliases` | string[] | Declared alternate forms |
| `defining_clause_id` | UUID \| null | Clause that defines the term; null ⇒ undefined usage |
| `defined` | bool | `false` for used-but-undefined terms |
| `duplicate` | bool | `true` if the term is defined in >1 clause (conflicting definition) |
| `usage_clause_ids` | UUID[] | Clauses that use the term |

**Conflict report record**

| Field | Type | Notes |
|---|---|---|
| `report_id` | UUID | Primary key |
| `document_id` | UUID | |
| `conflict_type` | enum | `circular_reference` \| `direct_contradiction` \| `unresolved_reference` \| `undefined_term` \| `duplicate_definition` |
| `clause_ids` | UUID[] | Participating clauses (full SCC for cycles) |
| `edge_ids` | UUID[] | Related edge records |
| `nli_label` | enum \| null | For `direct_contradiction` only |
| `nli_score` | float \| null | For `direct_contradiction` only; separate from severity |
| `detail` | jsonb | Candidate targets (unresolved refs), cycle path, etc. |
| `created_at` | timestamp | |

## 8. API Interfaces

All endpoints under `/api/v1`. Unimplemented behavior returns **HTTP 501 / `NotImplementedError`** — never fake data. Triggers enqueue Celery work and return `202`; reads are synchronous.

**`POST /api/v1/documents/{id}/dependencies`** — trigger a dependency run.
- Body (optional): `{ "force": bool, "nli_backend": "local" | "claude" | null }` (`nli_backend` overrides the configured default for this run only).
- `202 Accepted` → `{ "task_id": "...", "status": "queued" }`
- `404` document not found · `409` run already in progress (unless `force`) · `422` document not yet parsed by P1 · `501` if the resolver stage is not yet implemented.

**`GET /api/v1/documents/{id}/dependencies`** — fetch the dependency DAG.
- Query: `?edge_type=DEPENDS_ON&include_conflicts=false`
- `200 OK` → `{ "nodes": [clause_id…], "edges": [dependency edge record…], "is_dag": true }` (conflict edges excluded from the acyclic set unless `include_conflicts=true`).
- `404` document / no completed run · `501` if graph read backend disabled and no relational fallback.

**`GET /api/v1/documents/{id}/conflicts`** — fetch the conflict / circular-reference report.
- `200 OK` → `{ "conflicts": [conflict report record…] }` including circular references, direct contradictions, unresolved references, undefined and duplicate terms.
- `404` document / no completed run.

**`GET /api/v1/documents/{id}/defined-terms`** — fetch the defined-term index.
- `200 OK` → `{ "terms": [defined-term index record…] }`.
- `404` document / no completed run.

**Common error envelope:** `{ "error": { "code": <int>, "type": <str>, "message": <str> } }`. `500` for unexpected failures; downstream NLI-service unavailability surfaces as `503` with a clear "NLI backend unavailable" message rather than a fabricated result.

## 9. Security & Performance

- **NLI data-egress caveat.** When `NLI_BACKEND=claude`, clause text (premise + hypothesis) is sent to an external API. This must be documented and gated for confidential contracts; the default for sensitive material is the **local `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` checkpoint**, which keeps all text on-premise. Backend selection and any API key live in `.env` / `get_settings()` — never `os.environ`, never committed.
- **Batching NLI calls.** Candidate clause pairs are filtered *before* NLI: rule-based edges never hit the model, and NLI candidates are pre-narrowed by shared Legal Embedding similarity + graph neighborhood so P2 does not run O(n²) pairwise entailment across all clauses. Remaining pairs are batched through the shared service to amortize model residency / API round-trips.
- **DAG size & complexity.** Cycle detection is linear in edges+nodes (Tarjan SCC). Reference resolution is index lookups (near-constant per reference). The dominant cost is NLI inference, bounded by the candidate-pair count after pre-filtering, so total cost scales with genuinely-ambiguous pairs, not document size squared.
- **Async Celery.** A dependency run executes on a Celery worker; the API stays responsive and reports progress. Long NLI batches never block the request thread. Re-runs are idempotent (edge upsert by `(source, target, edge_type)`), so retries are safe.
- **Auditability.** Every rule-based edge carries a deterministic provenance trace (matched string → target); every NLI edge carries `nli_label`/`nli_score`. Nothing in P2 sets `Citation.verified` / `Finding.grounding_verified` — those flags remain exclusively the grounding gate's.

## 10. Rollout & Rollback Strategy

- **Feature flags (via `config.py` / `get_settings()`).**
  - `P2_DEPENDENCY_DETECTION` — master enable; when off, endpoints return `501` (no fake data).
  - `NLI_BACKEND=local|claude` — backend switch, overridable per-run via the trigger payload.
  - `P2_ENABLE_IMPLICIT_NLI` — allows shipping the deterministic spine (explicit refs + defined terms + cycle detection) first, with NLI-based implicit inference gated behind a second flip. This lets the high-precision, zero-cost portion go live before any egress-bearing NLI.
  - `USE_NEO4J` — when off, edges persist to the relational store only and graph reads degrade gracefully.
- **NLI backend switch (local ⇄ Claude).** Purely configuration; the `nli()` interface is identical across backends, so switching requires no code change in P2. Roll forward to Claude for recall, roll back to local for privacy/offline — instantly and reversibly.
- **Idempotent re-run.** A dependency run is safe to re-execute: edges upsert by natural key, the conflict report and defined-term index are regenerated per run keyed by `document_id`, and prior artifacts are replaced atomically. `force=true` re-runs over an existing graph without duplication.
- **Safe rollback.** Because P2 only *writes its own edge types* (`DEPENDS_ON`, `EXPLICITLY_REFERENCES`, `DEFINES_TERM`, `CONFLICTS_WITH`) and never mutates P1 clause nodes or P3/P4 data, rollback is a scoped delete of P2 edges for a document (or a global flag flip to `501`). P1 clauses, embeddings, and downstream stores are untouched, so disabling P2 degrades the system to "no dependency graph" rather than breaking it.
