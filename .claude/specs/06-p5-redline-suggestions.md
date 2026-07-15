# P5 · Redline Suggestions Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):**

## 1. Overview

**P5 · Redline Suggestions** is the **terminal pipeline** (schedule Step 11) of the LexGuard AI ingestion pipeline. It owns generation of precise, **word-level redline operations** — insert, delete, replace — that bring non-compliant or deviating clauses into line with legal best practices and playbook standards while preserving clause structure and legal consistency. P5 waits on P4 (risk & compliance findings) and consumes P1 (original clause spans + source citations) and P3 (the governing/overriding target clause), and it emits a structured redline operation set, a track-changes document, and a hash-chained audit trail that end users and document editors act on.

The design is hybrid neuro-symbolic in the spirit of the whole platform: **deterministic word-level diff/alignment** plans the mechanical edit; the **Claude (Opus 4.8) API — invoked only through `llm/gemini.py`** — synthesizes the legally-faithful revised clause language; and the **shared off-the-shelf NLI service** acts as a hard validation gate, confirming every proposed edit ENTAILS the target policy and introduces NO new contradiction. Nothing here is trained: every model is a downloaded pre-trained checkpoint used at inference (NLI) or a hosted API call (Claude). P5 never sets grounding-verification flags itself — those belong exclusively to the grounding gate (`citation_agent.py`).

## 2. Problem Statement

Flagging a problem is not enough. A negotiator who receives "§9.2 VIOLATES the payment-terms fallback" still has to hand-draft the fix, and a hand-drafted fix may (a) fail to actually satisfy the target policy, (b) introduce a *new* contradiction with a sibling clause, or (c) rewrite so much of the clause that structure and cross-references break. What negotiators need is a set of **concrete, minimal, structurally faithful edits they can accept or reject as track changes**, each one machine-verified to satisfy the fallback standard without regressing consistency.

Today the platform produces findings (P4) but no actionable edits. Three failure modes must be designed out:

1. **Unfaithful edits** — an LLM asked to "rewrite this clause to comply" rewrites freely, discarding structure, defined terms, and numbering. P5 constrains it to a deterministic word-level diff plan.
2. **Non-satisfying edits** — the revised clause reads plausibly but does not actually entail the target standard, or silently contradicts another clause. P5 gates every edit through NLI and rejects failures.
3. **Ungrounded citations** — a redline that quotes source text the model recalled rather than text that exists at the cited offsets. P5 emits quoted spans for the grounding gate to string-match against `char_start`/`char_end`; P5 may never mark them verified itself.

P5 is the last mile: without it, the pipeline stops at "here is what's wrong" instead of "here is the exact, validated, auditable change to make."

## 3. Proposed Solution

Turn each P4 finding into a validated, auditable redline through a fixed five-stage flow, and persist the result — operations plus audit trail — into the Knowledge Graph.

*   **Core Mechanics:** fallback-standard retrieval → deterministic word-level diff planning → Claude redline synthesis (via `llm/gemini.py`) → NLI validation gate → track-changes render + hash-chained audit persistence.
    *   **Stage 1 — Fallback-standard retrieval.** For each `VIOLATES` / `DEVIATES_FROM` finding, resolve the `Playbook_Standard` fallback text that the edit must satisfy (carried on the P4 finding, `BASED_ON_FALLBACK` target).
    *   **Stage 2 — Word-level diff planning.** Align the P3 governing clause text against the fallback/target intent with a deterministic word-level diff/alignment (LCS-based token alignment). This produces a candidate operation skeleton — which spans to insert, delete, replace — before any LLM call, so the edit stays minimal and structurally anchored.
    *   **Stage 3 — Redline generation.** `redline_agent` calls `llm/gemini.py` (Claude Opus 4.8) with the governing clause, the diff skeleton, and the fallback standard, requesting **structured JSON** redline operations. The LLM proposes the exact revised wording; the deterministic skeleton bounds it.
    *   **Stage 4 — NLI validation (hard gate).** Each proposed edit's resulting clause text is checked by the shared NLI service: it must **entail** the target policy (premise = revised clause, hypothesis = fallback standard) **and** introduce **no new contradiction** against neighboring clauses. Edits that fail are rejected — regenerated (bounded retries) or surfaced as unresolved.
    *   **Stage 5 — Track-changes render + review-trail persistence.** Passing operations are rendered as track changes / programmatic edits and written to the graph as `Proposed_Redline` nodes with `MODIFIES` / `BASED_ON_FALLBACK` edges, plus a hash-chained audit ledger of accept/reject actions.
*   **Key Decisions:**
    *   **Claude for synthesis, but the grounding gate owns verification.** Claude proposes wording; `citation_agent.py` is the sole authority that sets `Citation.verified` / `Finding.grounding_verified` after string-matching quoted spans against source char offsets. P5 sets neither flag directly.
    *   **NLI validation is a hard gate, not an advisory score.** A redline that does not entail the target policy, or that introduces a new contradiction, is **never** surfaced as an accepted/acceptable edit. Fail-closed.
    *   **Minimal, structurally faithful edits.** Deterministic diff planning anchors the edit to the smallest word-level change set; the LLM cannot free-rewrite the clause.
    *   **Edit the P3 governing clause.** When an override chain exists, P5 edits the *governing* clause identified by P3, not an overridden copy — so the change actually takes effect.
    *   **Hash-chained audit ledger.** Every accept/reject is an immutable, SHA-256-linked `review_actions` / `audit_events` record via `chain_hash()`, giving a tamper-evident trail per suggestion.

## 4. Scope

### In Scope

*   Fallback-standard retrieval for `VIOLATES` / `DEVIATES_FROM` findings from P4 (Stage 1).
*   Deterministic word-level diff/alignment planning of insert/delete/replace operations (Stage 2).
*   Redline generation via `redline_agent` calling Claude Opus 4.8 **through `llm/gemini.py`** with structured-JSON output (Stage 3).
*   NLI validation of every proposed edit — entailment of target policy + no-new-contradiction — as a hard reject gate (Stage 4).
*   Track-changes rendering (structured operation set → renderable track changes / programmatic edits) (Stage 5).
*   Persistence of `Proposed_Redline` nodes and owned edges into Neo4j, plus hash-chained accept/reject audit trail (`review_actions`, `audit_events`).
*   Emitting quoted spans (with `page`, `char_start`, `char_end`) for the grounding gate to verify.
*   API endpoints under `/api/v1` to generate, list, accept, reject, and export redlines.

### Out of Scope

*   **Deciding WHETHER a clause is non-compliant** — that is P4's job; P5 operates only on already-flagged clauses.
*   **Clause extraction / span computation** — owned by P1; P5 consumes spans, never recomputes them.
*   **Locating the governing clause / override reasoning** — owned by P1/P3; P5 receives the governing target clause.
*   **Setting `Citation.verified` / `Finding.grounding_verified`** — owned exclusively by `citation_agent.py` (the grounding gate).
*   **Human negotiation / final acceptance authority** — P5 records accept/reject actions; it does not decide them.
*   **Fine-tuning or training any model** — inference-only; Claude via API, NLI via downloaded checkpoint.
*   **Estimating missing-document content** — if a referenced doc is absent, dependent redlines are marked `UNEVALUABLE` (scoped refusal), not inferred.

## 5. User Stories & Workflows

**Primary story.** *As a contract negotiator, when P4 flags §9.2 as `VIOLATES` the net-30 payment fallback, I want a concrete, minimal set of track-changes edits — validated to actually satisfy the fallback with no new contradiction — that I can accept or reject, with a full audit trail and a source citation on each suggestion.*

**Happy path.**
1. P4 emits a `VIOLATES` finding for clause `C-9.2` with `BASED_ON_FALLBACK → Playbook_Standard PS-PAY-01`.
2. P5 Stage 1 resolves `PS-PAY-01` text ("Payment shall be net 30 days from invoice date").
3. Stage 2 word-level-diffs the P3 governing clause ("net 90 days") against target intent → skeleton: replace `["90"] → ["30"]`.
4. Stage 3 `redline_agent` calls `llm/gemini.py`; Claude returns a structured `replace` operation with revised wording and the quoted source span.
5. Stage 4 NLI checks the revised clause: entails `PS-PAY-01` (label `entailment`, score ≥ threshold) and no new contradiction vs. neighbors → **pass**.
6. The grounding gate (`citation_agent.py`) string-matches the quoted span against `C-9.2`'s `char_start/char_end`; on match sets `Citation.verified = true`.
7. Stage 5 renders track changes, persists `Proposed_Redline` + `MODIFIES`/`BASED_ON_FALLBACK` edges, and the negotiator accepts → a hash-chained `Review_Action -[:ACCEPTS]-> Proposed_Redline` is written.

**Edge cases.**
*   **Redline fails NLI validation.** The proposed clause does not entail `PS-PAY-01` (or introduces a contradiction). The edit is **rejected**, not surfaced. P5 regenerates up to N bounded retries with the NLI failure fed back into the Claude prompt; if still failing, the finding is surfaced as `UNRESOLVED` with an explanation — never as an accepted edit.
*   **Quoted span fails the grounding gate.** Claude quotes text that does not string-match the cited offsets. `citation_agent.py` refuses to set `verified`; P5 marks the redline `grounding_verified = false` (set only by the gate) and withholds it from export until re-grounded. P5 does not "fix" the flag.
*   **Multi-document governing-clause selection.** An MSA clause overrides a SOW clause. P5 edits the **P3-designated governing clause**, and NLI additionally checks that the edit introduces no new contradiction across the governing/overridden pair.
*   **Missing referenced document.** A fallback references an absent exhibit. Dependent redlines are marked `UNEVALUABLE`; P5 emits no speculative edit (scoped refusal, per platform invariant).
*   **Accept / reject audit.** Every accept and reject writes an immutable, hash-chained `Review_Action`. Re-accepting an already-rejected suggestion appends a new ledger entry (state transition), never mutates history.
*   **Batch redlining.** A document with many findings is redlined asynchronously (Celery). Each finding is an independent unit of work; partial failures (one NLI reject) do not block others. Progress streams to the client.

## 6. Technical Architecture

*   **Components** (respecting the strict layer diagram `api/ → workflows/ → agents/ → domain modules → db/` and the single-LLM-entry-point invariant):
    *   **`app/agents/redline_agent.py`** — orchestrates the five stages for one finding; the only P5 caller of `llm/gemini.py`. Writes `Proposed_Redline` results into `ReviewState`.
    *   **Fallback retriever** — resolves the `Playbook_Standard` fallback text for a finding (from the P4 finding payload / graph `BASED_ON_FALLBACK` target).
    *   **Word-level differ** (`app/compare/` helper, e.g. `word_diff.py`) — deterministic LCS token alignment producing the insert/delete/replace skeleton. No LLM.
    *   **`app/llm/gemini.py`** — the **single** LLM entry point. `generate_structured()` calls Claude Opus 4.8 with adaptive thinking and a JSON schema for the redline operation set. No other P5 file touches the LLM API.
    *   **NLI validator (shared service)** — the platform-wide off-the-shelf NLI interface `nli(premise, hypothesis) -> {label, score}`; used for entailment-of-policy and no-new-contradiction checks. Downloaded checkpoint, inference only.
    *   **`app/agents/citation_agent.py` (grounding gate)** — string-matches every LLM-quoted span against source `char_start/char_end`; sets `Citation.verified` / `Finding.grounding_verified`. **No P5 agent sets these directly.**
    *   **Track-changes renderer** (`app/agents/redline_agent.py` / a `report`-layer helper) — turns the validated operation set into renderable track changes / programmatic edits.
    *   **Audit ledger** — ORM `review_actions` / `audit_events`, linked by `chain_hash()` (SHA-256) from `app/utils/helpers.py`.
    *   **Supervisor wiring** — P5 is the terminal `redline` (and `report`) node in `app/agents/supervisor.py`'s LangGraph topology (`… → contradiction → citation → redline → report`), running after P4.
*   **Dependencies:**
    *   **P4** — `VIOLATES` / `DEVIATES_FROM` findings + fallback standards (input).
    *   **P1** — original clause spans + source citations (`page`, `char_start`, `char_end`) (input).
    *   **P3** — the governing/overriding target clause (edit the right clause) (input).
    *   **Claude (Opus 4.8)** — via `llm/gemini.py` only (synthesis).
    *   **Shared NLI service** — validation gate.
    *   **Neo4j** — persistence of `Proposed_Redline` nodes + owned edges (lazy/optional; SQLite-boot compatible).
    *   **ORM `review_actions` / `audit_events`** — hash-chained audit trail.
    *   **Celery** — async batch execution; WebSocket progress.

## 7. Data Model

**`Proposed_Redline` record** — one per proposed edit operation.

| Field | Type | Set by | Notes |
|---|---|---|---|
| `redline_id` | string (stable) | P5 | Primary key; referenced by review actions. |
| `operation` | enum `insert` \| `delete` \| `replace` | P5 (diff planner + LLM) | Carried on the `MODIFIES` edge. |
| `target_clause_id` | string | P3 (governing clause) | The clause actually edited. |
| `based_on_fallback` | string (`playbook_standard_id`) | P4 → P5 | The standard the edit must satisfy. |
| `original_text` | string | P1 span | Source words being replaced/deleted. |
| `revised_text` | string | Claude via `gemini.py` | Proposed wording. |
| `quoted_span` | `{page, char_start, char_end}` | P1 span, echoed by P5 | For grounding-gate string match. |
| `nli_validated` | bool | NLI validator | `true` only if entailment passes AND no new contradiction. |
| `nli_score` | float | NLI validator | Entailment confidence; **separate** from severity. |
| `grounding_verified` | bool | **`citation_agent.py` only** | P5 must never set this. |
| `status` | enum `PENDING` \| `VALIDATED` \| `REJECTED` \| `UNRESOLVED` \| `UNEVALUABLE` \| `ACCEPTED` | P5 / review | Lifecycle. `ACCEPTED` requires a `Review_Action`. |

**`Review_Action` record** — hash-chained accept/reject ledger.

| Field | Type | Notes |
|---|---|---|
| `action_id` | string | Primary key. |
| `redline_id` | string (FK) | The suggestion acted on. |
| `action` | enum `ACCEPTS` \| `REJECTS` | Drives the `ACCEPTS`/`REJECTS` edge. |
| `actor` | string (user id) | The approver; authz-checked. |
| `timestamp` | datetime (UTC) | Server-assigned. |
| `prev_hash` | string (SHA-256) | Hash of the previous ledger entry. |
| `chain_hash` | string (SHA-256) | `chain_hash(prev_hash, action_payload)` — tamper-evident link. |

**Source-citation record.**

| Field | Type | Notes |
|---|---|---|
| `clause_id` | string | The cited clause. |
| `page` | int | Visual citation page. |
| `section` | string | Section label. |

**Hash-chain link.** Each `Review_Action` binds to its predecessor:

```
entry[n].chain_hash = SHA256( entry[n-1].chain_hash  ‖  canonical(action_id, redline_id, action, actor, timestamp) )
```

Tampering with any historical accept/reject breaks every subsequent `chain_hash`, making the ledger verifiable end-to-end.

**Owned graph edges (Neo4j).**

```
(Proposed_Redline)-[:MODIFIES {operation: "insert"|"delete"|"replace"}]->(Original_Clause)
(Proposed_Redline)-[:BASED_ON_FALLBACK]->(Playbook_Standard)
(Review_Action)-[:ACCEPTS | :REJECTS]->(Proposed_Redline)
(Original_Clause)-[:HAS_SOURCE_CITATION {page: int, section: string}]->(Document)
```

## 8. API Interfaces

All endpoints are mounted under `/api/v1`. Unimplemented handlers return **HTTP 501** — never fake data.

**`POST /api/v1/findings/{finding_id}/redlines`** — generate redline suggestions for a finding.
*   **Body:** `{ "max_retries": 2, "async": true }` (optional).
*   **200/202:** `{ "finding_id", "redlines": [ {Proposed_Redline...} ], "job_id" (if async) }`. Only `VALIDATED` redlines are returned as actionable; `REJECTED`/`UNRESOLVED`/`UNEVALUABLE` are included with status + reason.
*   **404:** finding not found. **409:** finding is not `VIOLATES`/`DEVIATES_FROM` (nothing to redline). **422:** governing clause (P3) or spans (P1) missing. **501:** stage not yet implemented.

**`GET /api/v1/findings/{finding_id}/redlines`** — list redlines for a finding.
*   **200:** `{ "redlines": [...] }` with `operation`, `target_clause_id`, `nli_validated`, `nli_score`, `grounding_verified`, `status`.

**`POST /api/v1/redlines/{redline_id}/accept`** — accept a suggestion.
*   **Body:** `{ "actor": "<user_id>" }` (actor derived from auth context; body is advisory).
*   **200:** `{ "redline_id", "status": "ACCEPTED", "review_action": { "action_id", "chain_hash" } }`.
*   **403:** actor lacks approver authz. **409:** redline is not `VALIDATED` (cannot accept an NLI-rejected or ungrounded edit — **fail-closed**). **422:** `grounding_verified = false`.

**`POST /api/v1/redlines/{redline_id}/reject`** — reject a suggestion.
*   **Body:** `{ "actor", "reason" }`.
*   **200:** `{ "redline_id", "status": "REJECTED", "review_action": { "action_id", "chain_hash" } }`.
*   **403:** actor lacks authz.

**`GET /api/v1/findings/{finding_id}/redlines/export`** — export the track-changes document.
*   **Query:** `format=track_changes|json`.
*   **200:** track-changes document (or programmatic-edit JSON). **Only `VALIDATED` and `grounding_verified` redlines are exportable.** **409:** if requested redlines are unvalidated or ungrounded.

**Error-code notes.**
*   **NLI-validation rejection** surfaces as a redline with `status: "REJECTED"` and `nli_validated: false` in the generate/list responses (a data condition), and as **409** on accept/export (a state guard). It is never a silent success.
*   **Unimplemented handlers return 501**, never stubbed/fake redlines.

## 9. Security & Performance

*   **Claude API data-egress caveat.** Clause text (potentially sensitive contract language) is sent to the hosted Claude Opus 4.8 API for synthesis. This crosses a trust boundary — flag it in the DPA/data-handling review; route **only** through `llm/gemini.py` so egress is centralized, auditable, and swappable. Never log full clause text at debug level in P5 call sites.
*   **`stop_reason: "refusal"` handling.** `gemini.py` must branch on `stop_reason` before reading content; a refused synthesis yields no redline (finding surfaced as `UNRESOLVED`), not a crash or a fabricated edit.
*   **Grounding-gate enforcement.** No P5 code path may set `Citation.verified` / `Finding.grounding_verified`. Enforced by code review + a test asserting `redline_agent` never writes those columns. Exports gate on `grounding_verified` set by the gate.
*   **NLI fail-closed.** An edit missing an `nli_validated = true` flag is treated as invalid at every boundary (accept, export). No unvalidated edit is ever presented as accepted.
*   **Audit-trail immutability / hash-chain integrity.** `review_actions` / `audit_events` are append-only; `chain_hash()` links every entry. A verification job can re-walk the chain to detect tampering. Accept/reject never mutates a prior record.
*   **Approver authz.** Accept/reject require an authenticated approver; the `actor` is taken from the auth context (not client-asserted) and checked before any ledger write. Unauthorized attempts 403 and are themselves audited.
*   **Latency of LLM synthesis + async.** Claude synthesis is the slow leg (seconds/finding). Redline generation runs on **Celery** workers, not in the request path; the API returns `202` + `job_id` and streams progress over WebSocket. NLI validation (local checkpoint) is fast and runs inline per candidate. Batch documents fan out one Celery task per finding.
*   **Severity vs. confidence separation.** `nli_score` (edit-entailment confidence) is stored separately from finding severity (playbook-derived); the two are never blended into a single number.

## 10. Rollout & Rollback Strategy

*   **Feature flags.** `P5_REDLINE_ENABLED` (master switch) and `P5_LLM_SYNTHESIS_ENABLED` gate the pipeline via `config.py` `get_settings()`. With flags off, the generate endpoint returns **501** (never fake data). NLI-gate strictness (`P5_NLI_THRESHOLD`) is configurable to tune reject sensitivity without redeploy.
*   **Staged rollout.** (1) Deterministic diff planner + NLI validator with a stubbed LLM (skeleton-only edits) to validate the gate. (2) Enable Claude synthesis behind `P5_LLM_SYNTHESIS_ENABLED` for a subset of finding types. (3) Enable export/track-changes. Each stage is independently flaggable.
*   **Safe rollback.** Because P5 only **writes** `Proposed_Redline` nodes and `review_actions` (it mutates no source clauses or P1–P4 data), disabling the flag halts new suggestions without touching upstream state. Rendered documents are derived artifacts and regenerable. The append-only ledger is never rolled back (it is the audit record); rollback disables generation, not history.
*   **Regeneration idempotency.** Re-running generation for a finding is idempotent on `(finding_id, target_clause_id, based_on_fallback, operation, revised_text)`: identical proposals de-duplicate to the same `redline_id` rather than piling up. Accepted suggestions are frozen — regeneration will not overwrite an `ACCEPTED` redline.
*   **Fail-safe on a failed NLI gate.** If NLI validation fails (or the NLI service is unavailable), the edit is **never** surfaced as accepted or exportable — it is marked `REJECTED`/`UNRESOLVED` and the finding is reported as unresolved. The system fails closed: the absence of a positive `nli_validated = true` is treated as "do not use," so no unvalidated edit can ever reach a document editor. Likewise, a Claude refusal or a grounding-gate mismatch withholds the redline rather than emitting an unverified one.
