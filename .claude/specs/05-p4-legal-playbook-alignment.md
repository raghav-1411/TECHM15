# P4 · Legal Playbook Alignment Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):**

## 1. Overview

This spec defines **P4 · Legal Playbook Alignment** (schedule Step 10) of the LexGuard AI system: the pipeline that compares extracted contract clauses against an organization's **legal playbook** and produces a clause-level **compliance assessment** — status (compliant / deviating / violating), deviation analysis, risk tagging, unfair-term screening, and human-in-the-loop approval routing. P4 runs in parallel with P2 and P3 on the critical path `P1 → {P2, P3, P4} → P5`. It consumes P1's extracted clauses and Legal Embeddings, P3's resolved *effective governing clause*, and P2's dependency context, and it writes its owned compliance edges into the shared Contract Knowledge Graph. Consistent with the zero-training mandate, every model P4 touches is a **downloaded pre-trained checkpoint used at inference** (the shared embedding model) or a **hosted / off-the-shelf API call** (the shared NLI service); confidence is reported **raw** with no calibration training, and any accuracy gap is accepted as the zero-shot baseline. All deviation scoring and risk tagging is done by **deterministic rules**, not a learned model.

## 2. Problem Statement

Organizations negotiate every contract against internal standards — mandatory constraints (e.g., liability caps, governing law, data-processing terms) and preferred fallback language. Checking every clause of every MSA/SOW against the playbook by hand is slow, inconsistent, and does not scale across a deal pipeline; reviewers miss the one clause that silently overrides a mandatory constraint. The system must, for each clause: **retrieve** the governing playbook rule, **judge** alignment against it, **quantify** the deviation risk, **screen** for unfair/non-standard terms, and **route** mandatory-constraint violations to the correct human approver. Two correctness traps must be designed out from the start. First, P4 must evaluate the **effective governing clause from P3**, not a superseded MSA clause that an SOW has already overridden — otherwise verdicts are wrong at the document-family level. Second, **playbook severity and extraction confidence must never be blended** into a single number: severity is a policy fact owned by the playbook rule, while extraction/classification confidence is a separate measurement of how sure we are the clause says what we think it says. Collapsing them hides high-severity violations behind low model confidence (and vice versa).

## 3. Proposed Solution

P4 is a five-stage pipeline behind the LangGraph supervisor topology, chaining shared inference services and deterministic rules; it authors verdicts and routing tasks but never authors edits (that is P5).

*   **Core Mechanics:**
    *   **Stage 1 — Playbook-rule retrieval (embedding match).** For each clause, embed via the **shared pre-trained embedding service** (Foundations, spec 01) and ANN-search the Qdrant `playbook_rules` collection to retrieve the top-k candidate rules; select the governing rule (highest similarity, constrained by taxonomy category where available). If no rule clears the retrieval threshold, the clause is `NO_RULE` (screened only, never violated).
    *   **Stage 2 — Compliance classification (NLI).** Call the **shared off-the-shelf NLI service** with `premise = clause text (the P3 effective governing clause)` and `hypothesis = playbook rule / preferred language`, yielding `entail | contradict | neutral` with a **raw** score. Map: `entail → COMPLIANT`, `contradict → VIOLATING`, `neutral → DEVIATING`.
    *   **Stage 3 — Deviation scoring & risk tagging (deterministic).** A rule engine (`risk_engine/`) combines the NLI label, the playbook rule's declared **severity/mandatory flag**, and P2 dependency context to assign a `risk_level` from `constants.py` (`Severity`) and a `RiskCategory`. This is table-driven and reproducible — **no learned scoring**.
    *   **Stage 4 — Unfair-term screening (zero-shot).** Independently screen each clause with **zero-shot labels** over the Unfair ToS category set (`ledgar/unfair_tos/`) to flag unfair/non-standard terms even where the playbook has no explicit rule.
    *   **Stage 5 — Approval routing (human-in-the-loop).** For every **mandatory-constraint violation**, resolve the playbook rule's `REQUIRES_APPROVAL_FROM` target and emit an approval-routing task; persist to ORM `findings` / `review_actions` and append a hash-chained `audit_events` entry.
    *   **Storage.** Write the compliance report (structured JSON) and the owned KG edges (`COMPLIES_WITH`, `VIOLATES`, `DEVIATES_FROM`, `REQUIRES_APPROVAL_FROM`).

*   **Key Decisions:**
    *   **Shared embedding retrieval** — P4 reuses the single Legal Embeddings artifact and Qdrant, embedding playbook rules with the *same* checkpoint so clause↔rule similarity is meaningful; no P4-specific embedding model.
    *   **Off-the-shelf NLI, no calibration training** — the shared NLI service returns raw confidence; P4 reports it verbatim. Accuracy gaps are accepted zero-shot baselines, per the hard constraint.
    *   **Severity (playbook) kept strictly separate from extraction confidence** — the data model carries `severity` and `extraction_confidence` as **distinct columns**; they are never averaged, multiplied, or combined into one score. Risk tagging reads severity from the rule; confidence flows through untouched from P1.
    *   **Evaluate the P3 effective governing clause** — P4 always classifies the resolved obligation (post-`OVERRIDES`/`GOVERNED_BY`), never a superseded clause.
    *   **Human-in-the-loop routing** — mandatory-constraint violations are not auto-resolved; they are routed via `REQUIRES_APPROVAL_FROM` to the correct approver and block only on human decision.
    *   **Deterministic deviation scoring** — reproducibility and auditability outrank marginal accuracy; the risk table is versioned with the playbook.

## 4. Scope

### In Scope
*   Playbook-rule retrieval via shared embedding + Qdrant (Stage 1).
*   Compliance classification via shared NLI: entail / contradict / neutral (Stage 2).
*   Deterministic deviation scoring and risk tagging using `constants.py` `Severity` / `RiskCategory` (Stage 3).
*   Zero-shot unfair-term screening over the Unfair ToS category set (Stage 4).
*   Approval routing for mandatory-constraint violations to the correct approver (Stage 5).
*   Playbook ingestion/storage (rules + preferred language + severity + approver mapping) and versioning.
*   Writing owned KG edges and persisting `findings` / `review_actions` / `audit_events`.
*   Compliance report (structured JSON) and risk-tagged deviation list generation.

### Out of Scope
*   Clause extraction, spans, taxonomy labels, and embeddings — **P1**.
*   Intra-document dependency inference — **P2** (P4 *consumes* it).
*   Cross-document override/governing resolution — **P3** (P4 *consumes* the effective clause).
*   Generating redlines / word-level edits — **P5** (P4 hands off `VIOLATES` / `DEVIATES_FROM` findings + fallback standards).
*   Setting `Finding.grounding_verified` — owned **exclusively by the grounding gate** (`citation_agent`); P4 never sets it.
*   Any model training, fine-tuning, or confidence calibration.
*   Authoring or editing playbook *content* policy (P4 stores and applies it; legal owns the content).

## 5. User Stories & Workflows

*   **As a** contract reviewer, **I want** each clause tagged compliant / deviating / violating against our playbook with the governing rule shown, **so that** I can triage a contract in minutes instead of reading every clause.
*   **As an** approver (e.g., Head of Legal), **I want** mandatory-constraint violations routed to me automatically, **so that** nothing high-risk is signed without my sign-off.
*   **As a** deal lead, **I want** to see raw model confidence separate from policy severity, **so that** I know whether a flag is "high-risk policy breach" vs. "model unsure about the text."

*   **Happy path:** Reviewer triggers `POST /api/v1/documents/{id}/compliance`. P4 retrieves the governing rule per clause (Stage 1), NLI-classifies against the P3 effective clause (Stage 2), applies deterministic risk tagging (Stage 3), screens for unfair terms (Stage 4), routes violations (Stage 5), writes edges + report. Reviewer reads `GET .../compliance`; approver clears queue via `GET .../approvals` and `POST .../approvals/{id}/route`.

*   **Edge cases:**
    *   *No matching playbook rule.* Stage 1 finds no rule above threshold → status `NO_RULE`; clause still runs Stage 4 unfair-term screening but emits no `VIOLATES`/`COMPLIES_WITH`/`DEVIATES_FROM` edge. Surfaced as an informational finding, not a violation.
    *   *Conditional compliance (P2 dependency).* A clause complies only if a prerequisite clause is present/active. P4 reads the P2 dependency context; if the activating condition is unmet, the verdict is tagged `CONDITIONAL` with the depended-on clause id recorded, rather than a flat COMPLIANT/VIOLATING.
    *   *Superseded vs. governing clause (P3).* An MSA clause violates the playbook but an SOW `OVERRIDES` it with compliant language. P4 evaluates the **effective** SOW clause → COMPLIANT, and records that the superseded MSA clause was not the evaluated obligation.
    *   *Missing referenced document (scoped refusal).* If P3 reports an unresolved exhibit/reference the clause depends on, P4 marks the dependent clause `UNEVALUABLE` and contributes to the Evidence Gap Report — it does **not** guess the missing content.
    *   *Unfair-ToS flag with no playbook rule.* Stage 4 zero-shot flags an unfair term (e.g., unilateral termination) even though no explicit playbook rule exists → emit an unfair-term finding routed for review; severity from the screening rule table, confidence reported raw.
    *   *Mandatory-constraint violation.* NLI `contradict` against a rule marked `mandatory=true` → `VIOLATING` at mandatory severity → Stage 5 resolves `REQUIRES_APPROVAL_FROM` and creates a blocking approval task; `review_actions` opened and `audit_events` hash-chained.

## 6. Technical Architecture

*   **Components:**
    *   **Playbook-rule retriever** — embeds clause text via the shared embedding service and queries the Qdrant `playbook_rules` collection (top-k ANN, taxonomy-scoped pre-filter, threshold gate).
    *   **Compliance classifier** — thin adapter over the **shared NLI service** (`nli(premise, hypothesis) -> {label, score}`); maps entail/contradict/neutral → COMPLIANT/VIOLATING/DEVIATING and carries the raw score.
    *   **Deterministic risk scorer** — `risk_engine/` (e.g., `payment.py` and sibling rule modules); table-driven mapping of `(nli_label, rule.severity, rule.mandatory, P2 condition state) → (Severity, RiskCategory, risk_level)`. No learned parameters.
    *   **Unfair-ToS screener** — zero-shot classifier over the Unfair ToS label set; emits independent unfair-term findings.
    *   **Approval router** — resolves `REQUIRES_APPROVAL_FROM` and creates approval-routing tasks for mandatory-constraint violations.
    *   **Edge writer** — writes `COMPLIES_WITH {confidence}`, `VIOLATES {risk_level}`, `DEVIATES_FROM`, `REQUIRES_APPROVAL_FROM` into Neo4j; idempotent by `(clause_id, rule_id)`.
    *   **Persistence** — findings persisted to ORM **`findings`**, **`review_actions`**, and hash-chained **`audit_events`** (via `utils/helpers.chain_hash`). P4 does **not** set `Finding.grounding_verified` (grounding gate only).
    *   Orchestrated under the LangGraph supervisor as the compliance/risk stage; long-running runs execute on **Celery** workers, API stays responsive.

*   **Dependencies:**
    *   **P1** — extracted clauses (`page`, `char_start`, `char_end`, `extraction_confidence`) and Legal Embeddings.
    *   **P3** — the resolved *effective governing clause* per obligation.
    *   **P2** — dependency context for conditional compliance.
    *   **Shared NLI service** (spec 01) — entail/contradict/neutral with raw score.
    *   **Shared embedding service + Qdrant** (spec 01) — rule retrieval; connections lazy/optional via `config.py` `get_settings()`.
    *   **Neo4j** — compliance edges over the shared node space.
    *   **Playbook store** — rules, preferred language, severity/mandatory flags, approver mapping.
    *   **`app/constants.py`** — `Severity`, `RiskCategory` enums (single source of truth).
    *   **`llm/gemini.py`** — the only LLM entry point, used solely for optional verdict explanations via the shared interface.

## 7. Data Model

**`Playbook_Rule` (playbook store + Neo4j node):**

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | String | Primary Key, stable | Rule identifier (`{playbook_id}:{rule_key}`) |
| playbook_id | String | FK → Playbook, Not Null | Owning playbook (versioned) |
| category | String | Not Null | Taxonomy category the rule governs (constrains retrieval) |
| statement | Text | Not Null | The normative rule (NLI hypothesis) |
| preferred_language | Text | Nullable | Fallback standard language (handed to P5) |
| severity | Enum(`Severity`) | Not Null | **Policy severity — from playbook, never blended with confidence** |
| mandatory | Boolean | Not Null, default false | If true, a violation is a mandatory-constraint violation → routing |
| approver_role | String | Nullable | Target for `REQUIRES_APPROVAL_FROM` |
| embedding_id | String | FK → Qdrant `playbook_rules` | Rule vector reference |
| version | Integer | Not Null | Playbook version for reproducibility |

**Compliance `Finding` / record (ORM `findings`, JSON report):**

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | String | Primary Key | Finding id |
| clause_id | String | FK → Clause (P1), Not Null | Evaluated clause (the P3 effective clause) |
| rule_id | String | FK → Playbook_Rule, Nullable | Governing rule (`null` when `NO_RULE`) |
| status | Enum | Not Null | `COMPLIANT` / `DEVIATING` / `VIOLATING` / `CONDITIONAL` / `NO_RULE` / `UNEVALUABLE` |
| **severity** | Enum(`Severity`) | Nullable | **Policy severity — copied from `Playbook_Rule.severity`; SEPARATE column** |
| **extraction_confidence** | Float | 0.0–1.0, Nullable | **From P1 clause; SEPARATE column — never merged with severity** |
| risk_level | String | Nullable | Deterministic `risk_engine` output |
| risk_category | Enum(`RiskCategory`) | Nullable | Deterministic tag |
| confidence | Float | 0.0–1.0 | **Raw** NLI score (no calibration) |
| nli_label | Enum | Not Null | `entail` / `contradict` / `neutral` |
| unfair_labels | JSON array | Nullable | Zero-shot Unfair-ToS tags |
| condition_clause_id | String | Nullable | For `CONDITIONAL` — the P2 depended-on clause |
| effective_source | String | Not Null | P3 provenance of the evaluated obligation |
| grounding_verified | Boolean | Read-only to P4 | **Set only by `citation_agent`** |

> Severity and confidence are deliberately **separate columns**. `severity`/`risk_level` answer "how bad is this policy-wise"; `extraction_confidence`/`confidence` answer "how sure are we of the text/verdict." No stage combines them.

**Approval-routing task (ORM `review_actions`):**

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | String | Primary Key | Task id |
| finding_id | String | FK → findings, Not Null | Violation that triggered routing |
| rule_id | String | FK → Playbook_Rule | Rule with `mandatory=true` |
| approver_role | String | Not Null | Resolved from `REQUIRES_APPROVAL_FROM` |
| state | Enum | Not Null | `PENDING` / `APPROVED` / `REJECTED` / `REASSIGNED` |
| decided_by | String | Nullable | Approver user id |
| audit_event_id | String | FK → audit_events | Hash-chained ledger link |

**Compliance edge records (Neo4j, owned by P4):**

| Edge | Properties | Meaning |
|---|---|---|
| `(Extracted_Clause)-[:COMPLIES_WITH]->(Playbook_Rule)` | `confidence: float` (raw NLI) | Clause aligns with the rule |
| `(Extracted_Clause)-[:VIOLATES]->(Playbook_Rule)` | `risk_level: string` | Direct contradiction of a constraint |
| `(Extracted_Clause)-[:DEVIATES_FROM]->(Playbook_Rule)` | — | Non-standard but potentially acceptable |
| `(Playbook_Rule)-[:REQUIRES_APPROVAL_FROM]->(Role/Entity)` | — | Human-in-the-loop routing trigger |

## 8. API Interfaces

All endpoints under `/api/v1`. Unimplemented routes return **HTTP 501** — never fake data.

*   **`POST /api/v1/playbooks`** — register/version a playbook.
    *   **Payload:** `{name, version, rules: [{category, statement, preferred_language, severity, mandatory, approver_role}]}`.
    *   **Success:** `201` `{playbook_id, version, rule_count}`.
    *   **Errors:** `400` invalid severity (must be a `constants.py` `Severity`); `409` version conflict; `501` if ingestion not yet implemented.

*   **`POST /api/v1/documents/{id}/compliance`** — trigger a compliance run (async).
    *   **Payload:** `{playbook_id, version?}` (defaults to active playbook version).
    *   **Success:** `202` `{run_id, status: "queued"}` (Celery job; progress over WebSocket).
    *   **Errors:** `404` unknown document; `409` P1/P3 outputs not ready (clauses/effective clause missing); `501` if unimplemented.

*   **`GET /api/v1/documents/{id}/compliance`** — fetch the structured compliance report.
    *   **Success:** `200` `{document_id, playbook_version, findings: [<Finding>], summary: {compliant, deviating, violating, conditional, no_rule, unevaluable}}` — each finding carries `severity` and `extraction_confidence`/`confidence` as **separate fields**.
    *   **Errors:** `404` no run for document; `409` run still in progress; `501` if unimplemented.

*   **`GET /api/v1/documents/{id}/approvals`** — list approval-routing tasks.
    *   **Success:** `200` `{approvals: [{id, finding_id, rule_id, approver_role, state}]}`.
    *   **Errors:** `404` unknown document; `501` if unimplemented.

*   **`POST /api/v1/approvals/{id}/route`** — record an approver decision / reassignment.
    *   **Payload:** `{decision: "approve"|"reject"|"reassign", approver_role?, note?}`.
    *   **Success:** `200` `{approval_id, state}` — writes `review_actions` and appends a hash-chained `audit_events` entry.
    *   **Errors:** `403` caller is not the resolved approver; `409` already decided; `404` unknown approval; `501` if unimplemented.

## 9. Security & Performance

*   **Playbook confidentiality.** Playbook rules encode an org's negotiation strategy and are highly sensitive; they are access-controlled, versioned, and never returned to unauthenticated callers. Playbook store credentials live only in `.env` / `get_settings()`.
*   **NLI data-egress caveat.** When the shared NLI backend is a hosted API, clause text (the effective governing clause) and playbook rule text are sent externally. This must be documented and gated for confidential contracts; prefer the local zero-shot checkpoint backend for sensitive deals (per Foundations spec 01).
*   **Approver authorization.** `POST /approvals/{id}/route` enforces that the caller matches the resolved `approver_role`; a non-approver receives `403`. Mandatory-constraint violations cannot be silently self-cleared.
*   **Audit trail.** Every routing decision and status change is written to `review_actions` and appended to the hash-chained `audit_events` ledger via `chain_hash()`, producing a tamper-evident record of who saw / approved / rejected what.
*   **Batch retrieval & throughput.** Stage 1 embeds and ANN-searches clauses in batches; Stage 2 NLI calls are batched per clause↔rule pair. Rule retrieval is Qdrant-scoped by taxonomy category and (where available) the clause's P2 dependency neighborhood to cut candidate volume.
*   **Async execution.** Full-document compliance runs execute on **Celery** workers so the FastAPI API stays responsive and streams progress over WebSocket; only short reads are synchronous.

## 10. Rollout & Rollback Strategy

*   **Feature flags.** P4 is gated by env flags in `config.py` (e.g., `ENABLE_P4_COMPLIANCE`, `UNFAIR_TOS_SCREENING`, `NLI_BACKEND=local|hosted`). With P4 disabled, its endpoints return **501**; the rest of the system is unaffected. Backend still boots on SQLite with Neo4j/Qdrant lazy/optional.
*   **Versioned playbooks.** Every finding records the exact `playbook_id` + `version` it was evaluated under, so verdicts are reproducible and a playbook change never silently rewrites history. New playbook versions are additive; old versions remain queryable.
*   **Safe rollback.** Disabling the flag stops new runs without deleting prior findings/edges. Rolling a playbook back to a prior version is a pointer change (activate an earlier version); no destructive migration. Bringing Neo4j/Qdrant down degrades P4 to unavailable (health check reports it) rather than corrupting state.
*   **Idempotent re-evaluation.** A re-run is keyed by `(document_id, playbook_version)` and edges by `(clause_id, rule_id)`, so re-running is safe and convergent — it upserts findings and edges rather than duplicating them. Approval tasks already `APPROVED`/`REJECTED` are preserved across re-evaluation and not reopened unless the effective clause text changed.
