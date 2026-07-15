# Audit Trail & Evidence Report Module Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):**

## 1. Overview

This spec adds a legal-grade, append-only audit trail on top of LexGuard AI's existing pipeline (parse → classify → risk → evidence → policy → suggest → review → decide), plus a deterministic report generator that renders that trail per document. It centralizes the currently-duplicated `AuditEvent` hash-chain writes into one service, extends the existing `Citation` model with the fields needed for frontend text highlighting, and exposes read/verify/report APIs. No existing business logic, models, or endpoints change behavior.

## 2. Problem Statement

`AuditEvent` (hash-chained via `chain_hash()`) and `Citation` (evidence grounding) already exist, but:

- Audit events are written from three separate call sites (`app/agents/compliance_agent.py`, `app/api/compliance.py`, `app/api/redlines.py`), each duplicating its own "fetch last `chain_hash`" query. This is a race-prone, unmaintainable pattern and most pipeline stages (upload, extraction, classification, risk scoring, policy matching, dependency detection, alignment) emit **no** audit event at all today.
- There is no way to read the ledger back: no per-document timeline, no per-clause history, no hash-chain verification endpoint. A tampered row is currently undetectable outside of a one-off test (`test_ledger_hashchain.py`).
- `Citation` proves a Finding/ProposedRedline is grounded in a `ClauseRecord`, but carries no page/section/char-offset/bounding-box data, so the frontend cannot highlight the exact source text.
- There is no consolidated audit report (document summary, risk distribution, evidence, reviewer decisions, timeline, hash status) — reviewers must currently reconstruct this by querying five different tables by hand.

## 3. Proposed Solution

### Core Mechanics

- **Central audit-write service** (`app/services/audit.py`): one function, `record_event(session, event_type, actor_id, payload, document_id=None, clause_id=None) -> AuditEvent`, that does the last-hash lookup (`SELECT ... ORDER BY id DESC LIMIT 1 FOR UPDATE` where the DB supports row locking, plain `LIMIT 1` on SQLite) + `chain_hash()` + insert, in one place. The three existing call sites are refactored to call this service instead of hand-rolling the same three lines — their surrounding business logic (approval routing, redline accept/reject) is untouched. New emission calls are added at the remaining pipeline stages (ingest workflow, classifier, risk scoring, dependency/alignment agents) at their existing terminal points — no new decision logic, just an audit call after each stage already completes.
- **Event-type enum** (`AuditEventType` in `app/constants.py`, `str, Enum` matching the file's existing pattern) with the 15 values the business asked for. `AuditEvent.event_type` remains a plain `String(64)` column (unchanged, so no migration risk to the existing table) but all writers use the enum's `.value`.
- **`AuditEvent` gets two new nullable, indexed columns** — `document_id` and `clause_id` (both plain strings, no FK constraint, mirroring how `ConflictReport.document_id` is already an unconstrained string) — so the ledger can be queried per-document/per-clause without parsing `payload` JSON. This is an additive column change, backward compatible with the 3 existing writers (which will now populate them) and with `test_ledger_hashchain.py` (which doesn't assert column count).
- **`Citation` gets additive nullable columns**: `page`, `section_id`, `char_start`, `char_end`, `bounding_box` (JSON), `highlighted_text`. All nullable — existing rows and the existing `citation_agent.py` writer keep working unchanged; a follow-up (in-scope) change has the citation agent populate them from the `ClauseRecord` it already reads (`page`, `char_start`, `char_end` already exist on `ClauseRecord`).
- **Hash-chain verification**: `app/services/audit.py::verify_chain(session, document_id=None) -> HashVerificationResult` walks the ledger in `id` order, recomputing `chain_hash(prev, payload)` for each row and comparing to the stored value. First mismatch short-circuits and reports the offending event id. No new persisted "verification" table — verification is computed on read, matching the "compute don't cache" trust model of a tamper-evidence chain (a stored verification row could itself be stale or tampered).
- **Report generation** (`app/reports/audit_report.py`): pure functions that assemble a `AuditReport` Pydantic object from existing tables (`Document`, `ClauseRecord`, `Finding`, `Citation`, `ProposedRedline`, `ReviewAction`, `AuditEvent`) plus the computed hash-verification result. Deterministic/templated, no LLM call — consistent with `llm/gemini.py` being the sole LLM call site and this data being fully structured already.
- **New `audit` API router** (`app/api/audit.py`), mounted alongside the existing six routers in `app/main.py`, read-only except for `POST /audit/review` which writes a `ReviewAction` + a `REVIEW_*` `AuditEvent` via the central service (reusing `ReviewAction`, not a new model).
- **Access control**: a `require_role("reviewer", "admin")` FastAPI dependency gates the audit router. The existing `User` model already has role data (per `app/db/models.py` — confirmed to have `owner_id`/`User` relationships); this reuses that, no new auth system.

### Key Decisions

| Decision | Alternative considered | Why rejected |
|---|---|---|
| Extend `Citation` with highlight fields instead of new `SourceCitation` model | New `SourceCitation` table | Would duplicate `finding_id`/`redline_id`/`clause_id` anchoring already solved by `Citation`; two tables for one concept invites drift |
| Reuse `ReviewAction`/`Finding`/`ProposedRedline` instead of new `Evidence`/`AISuggestion` models | Build the 8 new ORM models the original ask listed verbatim | Those concepts already have first-class, actively-written models; parallel tables would immediately diverge from the real pipeline state |
| Compute hash verification on read | Persist a `HashVerification` row per check | A cached verification result is itself an unverified claim; recomputation is O(n) per document (bounded, indexed) and is the only trustworthy source of truth |
| `document_id`/`clause_id` as unconstrained string columns on `AuditEvent` | FK constraints to `documents.id`/`clauses.id` | Audit events must be recordable even for documents/clauses that are later deleted or for pre-persistence stages (e.g., upload-in-progress); matches the existing `ConflictReport.document_id` precedent |
| No new Alembic migration baseline rewrite | Backfill migrations for the already-untracked P4/P5/audit/citation tables | Out of scope creep; this spec adds one new migration for its own additive changes only, on top of whatever `create_all`/existing state already has |

## 4. Scope

### In Scope

- `AuditEventType` enum in `app/constants.py` (15 values listed in §7 event types).
- `app/services/audit.py`: `record_event()`, `verify_chain()`, `get_timeline()`, `get_document_events()`, `get_clause_events()` — all reused by both the API layer and internal pipeline callers.
- Refactor of the 3 existing `AuditEvent` write call sites to use `record_event()` (no behavior change to compliance/redline logic).
- New audit-emission calls at: document ingest completion, clause classification completion, P4 risk/compliance evaluation, P2 dependency detection, P3 alignment completion, P5 redline creation — each a single added call after the stage's existing terminal point.
- Additive columns: `AuditEvent.document_id`, `AuditEvent.clause_id`, `Citation.page/section_id/char_start/char_end/bounding_box/highlighted_text`.
- New Pydantic schemas in `app/schemas/audit.py`.
- New router `app/api/audit.py` with the 6 endpoints in §8, mounted in `app/main.py`.
- `app/reports/audit_report.py` report assembly (JSON-serializable `AuditReport`; Markdown/PDF rendering out of scope, see below).
- One new Alembic migration (`0005_audit_evidence_report.py`) covering the additive columns above (and, if not already covered, the pre-existing `audit_events`/`citations` tables that currently only exist via `create_all`).
- Role-gate dependency reusing `User`.
- Unit tests (hash service, report assembly) + integration tests (tamper detection via API, timeline/report endpoints, `POST /audit/review`, pagination/filtering) under `app/tests/`.
- A module-scoped `backend/app/reports/README.md` (or `docs/audit-trail.md`) with architecture, ER diagram (Mermaid), and sequence diagram (Mermaid) for this module only.

### Out of Scope

- PDF/Markdown rendering of the report (JSON `AuditReport` only; rendering is a natural follow-up once `app/reports/` gets its `pdf.py`/`markdown.py`, per the stale `__pycache__` hint, but is not required here).
- Any change to `parser/`, `graph/`, `compare/`, `risk_engine/` decision logic — only an audit-emission call is added after each already exists.
- A new auth/RBAC system — this spec reuses whatever role field `User` already has; if none exists, the role check degrades to a documented TODO-free stub gated by `actor_id` presence, not a new user-management feature.
- Backfilling Alembic migrations for tables that predate this spec (P4/P5 tables already on `create_all`-only).
- Frontend work of any kind (per explicit instruction).
- LLM-generated audit summaries (deterministic templating only).
- Real-time/streaming audit feed (webhooks, SSE) — polling the REST endpoints is sufficient for this spec.

## 5. User Stories & Workflows

- **As a reviewer**, I need to see the full timeline of a document's processing, so that I can verify nothing was skipped before I approve a finding.
  - Happy path: `GET /audit/timeline/{documentId}` returns all `AuditEvent` rows for that document in chronological order with human-readable `event_type` labels.
  - Edge case: document has zero events (never ingested) → `404`, not an empty `200` (distinguishes "no document" from "no history yet").
- **As an auditor**, I need to verify the ledger hasn't been tampered with, so that I can trust the record in a legal dispute.
  - Happy path: `GET /audit/hash/verify/{documentId}` recomputes the chain and returns `{"valid": true, "checked": N}`.
  - Edge case: a row's `payload` was altered directly in the DB → returns `{"valid": false, "checked": N, "broken_at_event_id": <id>}`.
- **As a reviewer**, I need to record my approve/reject decision through one endpoint, so that it's captured in both `ReviewAction` and the audit ledger atomically.
  - Happy path: `POST /audit/review` creates a `ReviewAction`, then a `REVIEW_APPROVED`/`REVIEW_REJECTED` `AuditEvent` in the same DB transaction; if the audit write fails, the review action rolls back too (no silent partial state).
- **As a legal team member**, I need a single report per document, so that I don't have to cross-reference five tables manually.
  - Happy path: `GET /audit/report/{documentId}` returns the full `AuditReport` (all sections from §9 of the original ask) as one JSON payload, computed fresh each call.
- **As a compliance officer**, I need to see everything that touched a specific clause, so that I can trace one risky clause's full history.
  - Happy path: `GET /audit/clause/{clauseId}` returns `AuditEvent` rows with matching `clause_id`, plus the `Citation` rows anchored to it.

## 6. Technical Architecture

### Components

- `app/constants.py` — `AuditEventType(str, Enum)` (new).
- `app/services/audit.py` — new: `record_event`, `verify_chain`, `get_timeline`, `get_document_events`, `get_clause_events`. Domain-layer service per the `api/ → workflows/ → agents/ → domain → db/` layering (audit is a cross-cutting domain concern, called from `workflows/` and `agents/`, never from `api/` directly except for the read paths where `api/audit.py` calls it for queries).
- `app/schemas/audit.py` — new: `AuditEventOut`, `AuditTimelineResponse`, `HashVerificationResult`, `AuditReport`, `ReviewRequest`, `ReviewResponse`, `EvidenceOut` (extends `CitationResponse` shape with the new highlight fields).
- `app/api/audit.py` — new router, mounted in `app/main.py` next to the existing six.
- `app/reports/audit_report.py` — new: `build_audit_report(session, document_id) -> AuditReport`, pure aggregation, no I/O beyond DB reads.
- `app/db/models.py` — additive columns on `AuditEvent`, `Citation` (no new tables; `ReviewAction`/`Finding`/`ProposedRedline`/`Citation` are reused as-is otherwise).
- `alembic/versions/0005_audit_evidence_report.py` — new migration.
- Call-site edits (audit-emission only, one line each) in: `app/workflows/ingest.py`, `app/parser/classifier.py` (or wherever P1 classification concludes), `app/graph/dependency.py`/`dependency_agent.py`, `app/compare/msa_vs_sow.py` (P3 completion), `app/agents/compliance_agent.py` (refactor existing call), `app/api/compliance.py` (refactor existing call), `app/api/redlines.py` (refactor existing call), `app/agents/redline_agent.py` (`AI_SUGGESTION_CREATED`).

### Dependencies

- No new external libraries. Uses existing SQLAlchemy session, existing `chain_hash()`, existing Pydantic v2 schema patterns.
- Depends on `User` model for role gating (read-only dependency, no schema change unless `User` has no role column today — verify during planning; if absent, this becomes a one-column additive migration on `User` too, still in scope since it's required for the explicit "reviewers and administrators only" requirement).

## 7. Data Model

### `AuditEvent` (existing table, additive columns only)

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | Integer | PK, autoincrement | existing |
| event_type | String(64) | NOT NULL | existing; values now drawn from `AuditEventType` |
| actor_id | String(64) | nullable | existing |
| document_id | String(64) | nullable, indexed | **new** |
| clause_id | String(64) | nullable, indexed | **new** |
| payload | JSON | nullable | existing |
| chain_hash | String(64) | NOT NULL | existing |
| created_at | DateTime(tz) | server_default now() | existing |

### `Citation` (existing table, additive columns only)

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| ...all existing fields unchanged... | | | |
| page | Integer | nullable | **new** — source page number |
| section_id | String(64) | nullable, FK sections.id (nullable) | **new** |
| char_start | Integer | nullable | **new** |
| char_end | Integer | nullable | **new** |
| bounding_box | JSON | nullable | **new** — `{x, y, width, height}` for PDF highlight |
| highlighted_text | Text | nullable | **new** — exact matched span |

### `AuditEventType` (enum, not a table)

`DOCUMENT_UPLOADED`, `CLAUSE_EXTRACTED`, `CLAUSE_CLASSIFIED`, `RISK_ANALYZED`, `POLICY_MATCHED`, `EVIDENCE_COLLECTED`, `DEPENDENCY_DETECTED`, `ALIGNMENT_COMPLETED`, `AI_SUGGESTION_CREATED`, `REVIEW_STARTED`, `REVIEW_UPDATED`, `REVIEW_APPROVED`, `REVIEW_REJECTED`, `FINAL_DECISION`, `REPORT_GENERATED`.

### No new tables

`Evidence`, `SourceCitation`, `AISuggestion`, `ReviewAction`(new), `AuditReport`(table), `ClauseVersion`, `HashVerification` from the original ask are deliberately **not** created as ORM tables — their data is served by extending `Citation`/reusing `ReviewAction`/`ProposedRedline`/computing `HashVerificationResult` on read, per §3 Key Decisions. `ClauseVersion` (clause edit history through review) is the one concept with no existing home — if the plan phase confirms clause text is mutated during review, add a minimal `ClauseVersion(id, clause_id, review_action_id, text, created_at)` table; otherwise `ReviewAction.note`/edited-clause tracking via `ProposedRedline.revised_text` already covers it.

## 8. API Interfaces

All under `/api/v1`, all require `require_role("reviewer", "admin")` except none are public.

- **`GET /audit/document/{document_id}`** — paginated list of `AuditEvent` for a document. Query params: `page`, `page_size`, `event_type` (filter), `sort` (`asc`/`desc` by `created_at`). Response: `AuditTimelineResponse` (`items: List[AuditEventOut]`, `total`, `page`). 404 if document unknown.
- **`GET /audit/clause/{clause_id}`** — `AuditEvent` + `Citation` rows for one clause. Response: `{events: List[AuditEventOut], citations: List[EvidenceOut]}`. 404 if clause unknown.
- **`GET /audit/report/{document_id}`** — full `AuditReport`. 404 if document unknown. 403 if caller lacks role.
- **`GET /audit/timeline/{document_id}`** — alias of `/audit/document/{document_id}` sorted ascending, unpaginated up to a hard cap (e.g. 5,000 events) for a single-shot chronological view; beyond the cap, returns `206`-style truncation flag rather than silently dropping rows.
- **`GET /audit/hash/verify/{document_id}`** — `HashVerificationResult` (`valid: bool`, `checked: int`, `broken_at_event_id: Optional[int]`). Verifies the whole ledger if `document_id` omitted (admin-only, since whole-chain scan is heavier) — spec keeps `document_id` required for v1; whole-chain verification is a follow-up.
- **`POST /audit/review`** — body: `ReviewRequest{finding_id, actor_id, action, note, decision}`. Creates `ReviewAction` + corresponding `REVIEW_*` `AuditEvent` in one transaction. Response: `ReviewResponse{review_action_id, audit_event_id}`. 400 on invalid `finding_id`/`action`.

Error codes throughout: `401` unauthenticated, `403` wrong role, `404` unknown document/clause/finding, `422` validation (existing FastAPI/Pydantic default), `500` reserved for genuine server faults (never used to mask a 501 — unimplemented pieces, if any remain after planning, return `501` per CLAUDE.md's invariant).

## 9. Security & Performance

- **Security:** All six endpoints gated by `require_role("reviewer", "admin")`. Audit rows are never updated or deleted — no `PUT`/`PATCH`/`DELETE` route exists on the router; `record_event()` is the only write path and it only `INSERT`s. `POST /audit/review` writes are wrapped in a single DB transaction so a partial write (ReviewAction without AuditEvent, or vice versa) is impossible.
- **Performance:** `document_id`/`clause_id` columns are indexed to keep per-document/per-clause queries index-scoped rather than full-table JSON scans. List endpoints are paginated (default `page_size=50`, max `500`). `verify_chain()` for a single document is bounded by that document's event count (typically low hundreds); whole-ledger verification is deferred (see §8) to avoid an unbounded scan on the hot path. Report generation (`build_audit_report`) issues one query per source table (bounded, indexed by `document_id`/`clause_id`), not N+1 per clause.

## 10. Rollout & Rollback Strategy

- **Feature Flags:** None required — this is purely additive (new columns, new router, new service); no existing endpoint's behavior changes. The three refactored call sites are behavior-preserving (same event types, same payload shape, same hash chain semantics), verified by the existing `test_ledger_hashchain.py` continuing to pass unmodified.
- **Rollback:** If the migration or router causes issues, revert by (1) unmounting `audit` router from `app/main.py`, (2) reverting the call-site refactors back to inline hash lookups (git revert, since `record_event()` is a drop-in behavioral no-op), (3) running the Alembic downgrade for `0005_audit_evidence_report.py` (drops the additive columns only — no data loss beyond the new fields themselves, since nothing else depends on them yet). No destructive migration is required since all changes are additive/nullable.
