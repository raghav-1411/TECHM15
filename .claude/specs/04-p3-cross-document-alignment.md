# P3 · Cross-Document Alignment (MSA ↔ SOW) Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):** _TBD_

---

## 1. Overview

P3 owns the identification and alignment of semantically related clauses **across document boundaries** within a related contract family (e.g. a Master Service Agreement and its Statements of Work, exhibits, and amendments). It produces an **inter-document alignment graph** in which each edge encodes a governing, override, amendment, or exhibit-containment relationship, annotated with a deterministic authority priority.

The pipeline is strictly **zero-training**. Every model invocation is either (a) a hosted API call or (b) a downloaded pre-trained checkpoint used purely at inference. No fine-tuning occurs anywhere in P3. Specifically:

- **Document-role classification** (MSA / SOW / exhibit / amendment) is heuristic + zero-shot: filename cues, header/first-page cues, and a zero-shot text-classification label from the shared inference service.
- **Cross-document candidate pairing** reuses the **shared pre-trained embedding vectors** already produced by P1, retrieved via **Qdrant** — P3 never re-embeds.
- **Relationship classification** (GOVERNED_BY / OVERRIDES / AMENDS) delegates to the **shared off-the-shelf NLI service** (Foundations, spec 01).
- **Conflict resolution & priority assignment** are **deterministic rules** — no model in the loop.

P3 runs **in parallel** with P2 (intra-document dependencies) and P4 (compliance), all consuming P1 clauses and the shared embedding/vector index. Accuracy gaps are accepted as honest zero-shot baselines.

The single most load-bearing invariant in P3 is the **exhibit-completeness gate**: before any cross-document evaluation is allowed to proceed, every referenced exhibit/schedule must be present and linked in the family. When a referenced document is **missing**, dependent clauses are marked `UNEVALUABLE` and an **Evidence Gap Report** is emitted. P3 does **not** estimate, infer, or hallucinate the contents of a missing document — this is scoped refusal, not guesswork.

---

## 2. Problem Statement

Contractual obligations rarely live in a single document. A SOW inherits general terms from its MSA, overrides specific ones ("Notwithstanding Section 9 of the Master Agreement, the payment term for this SOW shall be Net-90"), and references exhibits and amendments that further modify the base agreement. Analyzing any one document in isolation produces **incorrect conclusions**: it misses the governing hierarchy, applies superseded terms, and reports obligations that a downstream SOW has already overridden.

Concretely, isolated analysis fails in four recurring ways:

1. **Missed inheritance** — a SOW is silent on indemnification, so the governing MSA clause applies, but a single-document view reports "no indemnification clause found."
2. **Missed override** — the SOW's Net-90 term silently overrides the MSA's Net-30; single-document analysis of the MSA reports the wrong risk exposure.
3. **Amendment drift** — Amendment No. 2 changed the liability cap, but the base MSA clause is still analyzed as if in force.
4. **Silent incompleteness** — a SOW references "Exhibit C — Security Requirements" that was never uploaded. Any evaluation performed without Exhibit C is quietly wrong. This is precisely where hallucination is most tempting and most dangerous.

P3 exists to reconstruct the governing hierarchy across the whole family so that P4 (compliance) and the risk engine reason over the **effective** obligation set, and to **refuse, loudly and traceably**, when the family is incomplete.

---

## 3. Proposed Solution

### Core Mechanics

```
role classification  ->  vector candidate pairing  ->  NLI relationship classification
      ->  deterministic priority resolution  ->  alignment graph assembly
                                    ^
                        (exhibit-completeness gate must PASS
                         before relationship classification proceeds)
```

1. **Stage 1 — Document-role classification.** Each document in the family is labeled MSA / SOW / EXHIBIT / AMENDMENT / UNKNOWN via a heuristic + zero-shot ensemble (filename cues + header cues + zero-shot label). Confidence and per-signal evidence are retained.
2. **Stage 2 — Cross-document candidate pairing.** For each SOW/exhibit/amendment clause, retrieve top-k nearest MSA clauses from Qdrant using P1's shared embeddings, **pre-filtered to the document family** and scoped by the P2 dependency neighborhood. This yields candidate cross-document clause pairs cheaply, before any NLI call.
3. **Completeness gate.** Before relationship classification, the completeness gate verifies every referenced exhibit/schedule resolves to a present document. Unresolved references produce `CONTAINS_EXHIBIT` gaps, mark dependent clauses `UNEVALUABLE`, and emit an Evidence Gap Report. Evaluation of the affected subgraph does not proceed.
4. **Stage 3 — Relationship classification.** For each surviving candidate pair, the shared NLI service classifies the inter-document relationship into GOVERNED_BY / OVERRIDES / AMENDS / (none), combined with lexical override triggers ("notwithstanding", "supersedes", "in lieu of").
5. **Stage 4 — Conflict resolution & priority assignment.** Deterministic rules assign an authority priority (SOW override > SOW inherit > amendment-modified MSA > base MSA), resolve conflicts, and produce the override/priority resolution report.
6. **Stage 5 — Alignment-graph assembly.** Edges are written to Neo4j: `GOVERNED_BY`, `OVERRIDES {priority}`, `AMENDS`, `CONTAINS_EXHIBIT`. The graph is exported via the canonical `EXPORT_FAMILY_GRAPH` Cypher.

### Key Decisions

- **Zero-shot role classification.** No labeled corpus of MSA/SOW documents is required; filename + header heuristics carry most of the signal, and a zero-shot label breaks ties. Cheap, explainable, retrainable-free.
- **Embedding retrieval scoped by graph neighborhood.** Candidate pairing is pre-filtered to the family and to P2's dependency subgraph, cutting the NLI call volume by orders of magnitude and raising precision (we never compare a payment clause against an IP-assignment clause in an unrelated exhibit).
- **Exhibit-completeness gate + scoped refusal.** When a referenced document is missing, P3 marks dependents `UNEVALUABLE` and emits an Evidence Gap Report rather than inferring content. The gate must **pass** for a subgraph before that subgraph is evaluated. This is the defining correctness guarantee of P3.
- **Deterministic override priority.** Authority ranking and conflict resolution are pure rules over role + relationship + amendment date, not a model. Given the same edges, priority assignment is fully reproducible and auditable.

---

## 4. Scope

### In Scope

- Document-role classification: MSA / SOW / EXHIBIT / AMENDMENT / UNKNOWN (heuristic + zero-shot).
- Cross-document candidate clause pairing via Qdrant retrieval over P1 shared embeddings, family-scoped.
- Inter-document relationship classification: `GOVERNED_BY`, `OVERRIDES`, `AMENDS`, `CONTAINS_EXHIBIT`.
- Exhibit/schedule **completeness gate**; `UNEVALUABLE` marking; **Evidence Gap Report** generation.
- Deterministic conflict resolution and authority-priority assignment; override/priority resolution report.
- Alignment-graph assembly and write to Neo4j; export via `EXPORT_FAMILY_GRAPH`.
- Registering related document families (MSA/SOW/exhibit bundles).
- Consuming P2 intra-document dependency context to scope retrieval and identify inherited/overridden obligations.

### Out of Scope

- **Clause extraction / span offsets** — owned by P1. P3 consumes clauses with `page`, `char_start`, `char_end` already attached.
- **Intra-document dependency reasoning** (override chains *within* one document, cycles, blast radius) — owned by P2. P3 addresses relationships *between* documents.
- **Compliance evaluation and risk scoring** — owned by P4 / risk engine, which consume P3's effective-obligation view.
- **Embedding model / vector index ownership and the NLI model** — owned by Foundations (spec 01). P3 calls the shared interfaces only; it does not host, tune, or version these models.
- **Any direct LLM API call** — P3 uses only the shared NLI + embedding services and, where unavoidable, `llm/gemini.py`. It never calls the model API directly.
- **Model training / fine-tuning of any kind.**

---

## 5. User Stories & Workflows

**Happy path — MSA + SOW alignment.**
An analyst uploads an MSA and two SOWs, registers them as a family via `POST /api/v1/families`, and triggers `POST /api/v1/families/{id}/alignment`. P3 labels the roles, pairs SOW clauses to MSA clauses via Qdrant, classifies each pair via NLI, applies override priorities, and returns an alignment graph. The analyst sees that SOW-1 §4.2 (Net-90) **OVERRIDES** MSA §9.1 (Net-30) with `priority: high`, and that SOW-1's indemnification is **GOVERNED_BY** MSA §12.

**Edge case — missing exhibit (scoped refusal / Evidence Gap Report).**
SOW-2 references "Exhibit C — Security Requirements," but Exhibit C was never uploaded. The completeness gate fails for the affected subgraph: dependent clauses are marked `UNEVALUABLE`, a `CONTAINS_EXHIBIT` gap edge is recorded against the missing reference, and an Evidence Gap Report is emitted listing `missing_document_ref = "Exhibit C — Security Requirements"` and the dependent clause IDs. `GET /api/v1/families/{id}/alignment` returns HTTP 409 for a blocking gate failure (or 200 with a `partial` flag when only a subgraph is affected); `GET .../evidence-gaps` lists the gap. **No security requirement is inferred.**

**Edge case — "Notwithstanding" override.**
A SOW clause opens "Notwithstanding Section 9 of the Master Agreement…". The lexical override trigger fires and the NLI relationship confirms contradiction/override against MSA §9. P3 records `OVERRIDES {priority: high}` and surfaces the override in the priority resolution report.

**Edge case — amendment chains.**
Amendment No. 1 modifies MSA §7; Amendment No. 2 further modifies §7. P3 creates `AMENDS` edges (Amendment-2 → Amendment-1 → MSA §7) and priority resolution selects the **latest** amendment (by amendment effective date) as the effective clause, demoting the base MSA clause.

**Edge case — mis-labeled document roles.**
A file named `contract_final_v3.pdf` gives no filename cue. Header cues ("STATEMENT OF WORK No. 4") and the zero-shot label converge on SOW with high confidence; the label carries evidence for each signal. Where signals disagree and confidence is low, the role is `UNKNOWN` and the document is flagged for human confirmation rather than silently assumed.

**Edge case — orphan SOW with no MSA.**
A family contains a SOW but no MSA. P3 labels the SOW, finds no MSA to govern it, and produces an alignment graph with **no** `GOVERNED_BY` edges plus a warning ("orphan SOW: no governing MSA in family"). Inherited obligations are reported as unresolved rather than fabricated.

---

## 6. Technical Architecture

### Components

| Component | Location | Responsibility |
|---|---|---|
| Cross-doc orchestrator | `app/compare/msa_vs_sow.py` | Drives the 5-stage pipeline; entry point from the workflow layer. |
| Role classifier | `app/compare/role_classifier.py` | Heuristic (filename + header) + zero-shot label ensemble → document-role label. |
| Candidate pairer | `app/compare/candidate_pairer.py` | Qdrant top-k retrieval over P1 embeddings, family- and neighborhood-scoped. |
| Relationship classifier | `app/agents/contradiction_agent.py` + `app/compare/relationship_classifier.py` | Calls shared NLI service; combines with lexical override triggers. |
| Completeness gate | `app/compare/completeness_gate.py` | Resolves referenced exhibits; marks `UNEVALUABLE`; emits Evidence Gap Report. |
| Priority resolver | `app/compare/priority_resolver.py` | Deterministic authority ranking + conflict resolution. |
| Graph writer | `app/graph/graph_builder.py` (edge writers) | Writes `GOVERNED_BY` / `OVERRIDES` / `AMENDS` / `CONTAINS_EXHIBIT` edges to Neo4j. |

**Canonical Cypher.** P3 relies on `app/graph/queries.py`:
- **`BLAST_RADIUS`** — the missing-exhibit refusal traversal: given a missing/`UNEVALUABLE` node, enumerate every dependent clause across the family so the Evidence Gap Report is complete and no dependent is silently evaluated.
- **`EXPORT_FAMILY_GRAPH`** — serializes the full inter-document alignment graph (nodes + edges + priorities) for the API `GET .../alignment` response and downstream consumers.

### Dependencies

- **P1** — clause sets (with `page`/`char_start`/`char_end`), shared legal embeddings, and the Qdrant vector index.
- **P2** — intra-document dependency context, used to scope retrieval and identify inherited/overridden obligations.
- **Shared NLI service** (Foundations / spec 01) — off-the-shelf, hosted or checkpoint; relationship classification.
- **Shared embedding service** (Foundations / spec 01) — reused, never re-embedded by P3.
- **Neo4j** — alignment graph storage (lazy/optional; enabled via `get_settings()`).
- **Qdrant** — candidate retrieval (lazy/optional; enabled via `get_settings()`).
- **Celery** — async execution of alignment runs.

The backend boots on SQLite with Neo4j/Qdrant lazy — P3 endpoints return HTTP 501 while unimplemented and degrade to a clear error (not fake data) when a required optional service is disabled.

---

## 7. Data Model

### Document-role labels

| Field | Type | Notes |
|---|---|---|
| `document_id` | UUID | FK → `documents`. |
| `role` | enum | `MSA` \| `SOW` \| `EXHIBIT` \| `AMENDMENT` \| `UNKNOWN`. |
| `confidence` | float | 0–1; extraction/classification confidence (kept separate from severity). |
| `signals` | json | Per-signal evidence: `{filename_cue, header_cue, zeroshot_label, zeroshot_score}`. |
| `needs_human_confirmation` | bool | True when signals disagree / low confidence. |

### Alignment edge records

| Field | Type | Notes |
|---|---|---|
| `edge_id` | UUID | Primary key. |
| `type` | enum | `GOVERNED_BY` \| `OVERRIDES` \| `AMENDS` \| `CONTAINS_EXHIBIT`. |
| `source_clause_id` | UUID | e.g. SOW clause (with span offsets). |
| `target_clause_id` | UUID | e.g. MSA clause; null for document-level `CONTAINS_EXHIBIT`. |
| `source_document_id` | UUID | Family member. |
| `target_document_id` | UUID | Family member (or missing-ref placeholder). |
| `priority` | enum | `high` \| `normal` \| `null`; set by deterministic resolver. |
| `nli_label` | enum | `entailment` \| `contradiction` \| `neutral` — provenance of classification. |
| `nli_score` | float | Model confidence (never blended into priority). |
| `lexical_trigger` | string \| null | e.g. `"notwithstanding"`, `"supersedes"`. |

### Evidence Gap Report record

| Field | Type | Notes |
|---|---|---|
| `gap_id` | UUID | Primary key. |
| `family_id` | UUID | Family under evaluation. |
| `missing_document_ref` | string | Verbatim reference text, e.g. `"Exhibit C — Security Requirements"`. |
| `referencing_clause_id` | UUID | Clause that names the missing document. |
| `dependent_clause_ids` | UUID[] | From `BLAST_RADIUS` — every clause blocked by the gap. |
| `status` | enum | `UNEVALUABLE` (fixed for open gaps). |
| `created_at` | datetime | For audit ledger. |

### Override / priority resolution report

| Field | Type | Notes |
|---|---|---|
| `resolution_id` | UUID | Primary key. |
| `winning_clause_id` | UUID | The effective clause after resolution. |
| `superseded_clause_id` | UUID | Demoted clause. |
| `rule_applied` | enum | `SOW_OVERRIDE` \| `LATEST_AMENDMENT` \| `SOW_INHERIT` \| `BASE_MSA`. |
| `priority` | enum | `high` \| `normal`. |
| `rationale` | string | Human-readable deterministic explanation. |

---

## 8. API Interfaces

All endpoints are mounted under `/api/v1`. Unimplemented endpoints return **HTTP 501** and never fabricate data.

### `POST /api/v1/families` — register a document family

Request:
```json
{ "name": "Acme MSA Family 2026", "document_ids": ["<msa>", "<sow-1>", "<sow-2>"] }
```
Responses: `201 Created` → `{ "family_id": "..." }`; `422` invalid/empty document set; `404` unknown document id; `501` if unimplemented.

### `POST /api/v1/families/{family_id}/alignment` — trigger alignment

Enqueues an async Celery alignment run. Responses: `202 Accepted` → `{ "task_id": "..." }`; `404` unknown family; `409` if the completeness gate blocks (see below); `501` if unimplemented.

### `GET /api/v1/families/{family_id}/alignment` — fetch alignment graph

Returns the `EXPORT_FAMILY_GRAPH` serialization: roles, edges, priorities. Responses: `200 OK` (with `"partial": true` when only a subgraph is `UNEVALUABLE`); `409 Conflict` when a **blocking** completeness-gate failure prevents family-wide evaluation, body includes `{ "reason": "completeness_gate_failed", "evidence_gaps_url": ".../evidence-gaps" }`; `404` unknown family; `501` if unimplemented.

### `GET /api/v1/families/{family_id}/evidence-gaps` — list Evidence Gap Reports

Responses: `200 OK` → array of Evidence Gap Report records (`missing_document_ref`, `dependent_clause_ids`, `status: "UNEVALUABLE"`); `404` unknown family; `501` if unimplemented.

**Completeness-gate failure semantics.** The gate failure is a first-class, non-500 outcome: `409` on trigger/fetch for a blocking gap, or `200` + `partial` when the gap is contained to a subgraph. In both cases the response links to `evidence-gaps`. The gate failure is **never** masked, never retried into a guess, and never returns inferred content.

---

## 9. Security & Performance

- **NLI / embedding data-egress caveat.** Clause text is sent to the shared NLI service (and originally to the embedding service). If either is a hosted API, clause content leaves the trust boundary. P3 must honor the family/tenant data-residency setting from `get_settings()` and MUST only route through the shared interfaces (spec 01), which own egress controls, redaction, and provider selection. P3 never calls a model API directly.
- **Completeness-gate correctness.** The gate is the security-critical control against silent-incompleteness errors. It fails **closed**: any unresolved exhibit reference blocks evaluation of its dependent subgraph. Correctness is enforced by `BLAST_RADIUS` computing the *complete* dependent set — a partial blast radius would let a dependent clause be evaluated against missing evidence, which is treated as a bug, not a performance trade-off.
- **Batch retrieval.** Candidate pairing issues batched Qdrant queries (top-k per source clause, family- and neighborhood-filtered), and NLI calls are batched per candidate group to bound API round-trips. Retrieval scoping keeps NLI volume near-linear in clause count rather than quadratic across documents.
- **Async Celery.** Alignment is a long-lived job run on Celery workers; the API returns `202` + `task_id` and streams progress, keeping the API responsive. Runs are bounded by per-family clause counts; large families are chunked by document pair.

---

## 10. Rollout & Rollback Strategy

- **Feature flags.** `p3_cross_document_alignment_enabled` gates the whole pipeline; sub-flags `p3_completeness_gate_enabled` (default **on**, cannot be disabled in production) and `p3_zeroshot_role_classifier_enabled` allow staged enablement. With P3 disabled, family/alignment endpoints return **HTTP 501**.
- **Safe rollback.** Alignment edges and Evidence Gap Reports are written under a `run_id`; rolling back deletes the run's derived edges/reports and leaves P1 clauses, embeddings, and P2 dependencies untouched. No source data is mutated by P3.
- **Idempotent re-alignment.** Re-running alignment for a family is keyed by `(family_id, content_hash)`; identical inputs produce identical edges and priorities (role and priority logic are deterministic; NLI/embedding outputs are cached per input hash). Re-runs upsert by `edge_id` derived from `(type, source_clause_id, target_clause_id)`, so replays never duplicate edges.
- **How the completeness gate fails safe.** If any input, service, or reference is missing or ambiguous, the gate **blocks** the affected subgraph (`UNEVALUABLE`) and emits an Evidence Gap Report rather than proceeding. A gate failure is a successful, expected outcome — surfaced via `409`/`partial` — not an error to be swallowed. Under rollback or disablement, the safe state is "no alignment asserted," never "alignment inferred from incomplete evidence."
