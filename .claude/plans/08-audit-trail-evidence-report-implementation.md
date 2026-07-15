# Implementation Plan: Audit Trail & Evidence Report Module

**Associated Spec:** `.claude/specs/08-audit-trail-evidence-report.md`
**Status:** Not Started

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** None — pure Python/SQLAlchemy/Pydantic using packages already in `requirements.txt`. No new packages.
* [ ] **Environment Variables:** None new required. (The role-gate dependency reads a plain `X-User-Id` request header at call time — no config needed. If a default "dev bypass" is wanted for local testing without seeding users, that is explicitly NOT added; tests seed `User` rows directly instead, keeping the auth path real in every environment.)
* [ ] **Containerization & Dev Ops:** None. This repo has no schema-migration-driven boot path (`Base.metadata.create_all(engine)` is what tests and first-run use) — the new/changed columns just need to exist in `app/db/models.py` so `create_all` picks them up, **plus** a real Alembic migration for environments that do run `alembic upgrade head` (production/staging), per Phase 2.
* [ ] **Automation Scripts:** None needed.

## Phase 2: Core Algorithmic Logic & Data Layer

* [ ] **`app/db/models.py` — additive column changes only, no new tables:**
  - On `User` (line ~43): add `role: Mapped[str] = mapped_column(String(32), nullable=False, default="member", server_default="member")`. Existing rows get `"member"` on migrate; `"reviewer"`/`"admin"` are set explicitly per user thereafter.
  - On `AuditEvent` (line ~684): add `document_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)` and `clause_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)`. Add to `__table_args__` (new tuple, since `AuditEvent` currently has none): `Index("ix_audit_events_document_id", "document_id")`, `Index("ix_audit_events_clause_id", "clause_id")`.
  - On `Citation` (line ~703): add `page: Mapped[Optional[int]]`, `section_id: Mapped[Optional[str]] = mapped_column(String(64), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True)`, `char_start: Mapped[Optional[int]]`, `char_end: Mapped[Optional[int]]`, `bounding_box: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)`, `highlighted_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)`.
  - No changes to `Finding`, `ReviewAction`, `ProposedRedline` — reused as-is.

* [ ] **`app/constants.py` — new enum**, appended after `Severity`/`RiskCategory` (line ~226+), matching the file's existing `str, Enum` pattern:
  ```python
  class AuditEventType(str, Enum):
      DOCUMENT_UPLOADED = "DOCUMENT_UPLOADED"
      CLAUSE_EXTRACTED = "CLAUSE_EXTRACTED"
      CLAUSE_CLASSIFIED = "CLAUSE_CLASSIFIED"
      RISK_ANALYZED = "RISK_ANALYZED"
      POLICY_MATCHED = "POLICY_MATCHED"
      EVIDENCE_COLLECTED = "EVIDENCE_COLLECTED"
      DEPENDENCY_DETECTED = "DEPENDENCY_DETECTED"
      ALIGNMENT_COMPLETED = "ALIGNMENT_COMPLETED"
      AI_SUGGESTION_CREATED = "AI_SUGGESTION_CREATED"
      REVIEW_STARTED = "REVIEW_STARTED"
      REVIEW_UPDATED = "REVIEW_UPDATED"
      REVIEW_APPROVED = "REVIEW_APPROVED"
      REVIEW_REJECTED = "REVIEW_REJECTED"
      FINAL_DECISION = "FINAL_DECISION"
      REPORT_GENERATED = "REPORT_GENERATED"
  ```

* [ ] **`app/services/audit.py` (new file) — central write/read/verify service:**
  1. `record_event(db: Session, event_type: AuditEventType, actor_id: Optional[str], payload: Optional[dict], document_id: Optional[str] = None, clause_id: Optional[str] = None) -> AuditEvent`:
     - `prev_hash = _last_hash(db)`; `new_hash = chain_hash(prev_hash, payload)` (reuse `app.utils.helpers.chain_hash`, `GENESIS_HASH`).
     - Construct and `db.add()` an `AuditEvent(event_type=event_type.value, actor_id=actor_id, document_id=document_id, clause_id=clause_id, payload=payload, chain_hash=new_hash)`. Caller commits (matches existing convention where agents/routes own the transaction, per `compliance_agent.py`/`redline_agent.py`).
  2. `_last_hash(db: Session) -> str`: identical query to the three existing duplicates (`select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)`), single source of truth now.
  3. `verify_chain(db: Session, document_id: Optional[str] = None) -> HashVerificationResult`: query `AuditEvent` ordered by `id` (filtered by `document_id` if given — **note:** filtering by `document_id` still verifies each row's hash against the *global* previous-hash chain, i.e. it checks "is this row's stored hash internally consistent with its immediate predecessor in the full ledger," not a document-scoped sub-chain, since the chain is one global sequence; recompute `chain_hash(prev.chain_hash, row.payload)` for consecutive full-ledger rows and flag mismatches whose row also matches the `document_id` filter). Returns `{valid, checked, broken_at_event_id}`.
  4. `get_document_events(db, document_id, page, page_size, event_type=None, sort="asc") -> tuple[list[AuditEvent], int]`, `get_clause_events(db, clause_id) -> list[AuditEvent]` — plain filtered/paginated queries on the new indexed columns.

* [ ] **Refactor the 3 existing call sites to use `record_event()` (behavior-preserving, no logic change):**
  - `app/agents/compliance_agent.py` (~409-448): replace the `_last_audit_hash` + manual `AuditEvent(...)` construction (~411-424) with `record_event(db, AuditEventType.POLICY_MATCHED... )` — **keep the exact same `event_type` string value it writes today (`"P4_APPROVAL_ROUTED"`)** by passing it as a raw string is not allowed if we standardize on the enum; resolve by adding `"P4_APPROVAL_ROUTED"` and `"P4_APPROVAL_DECIDED"` and `"P5_REDLINE_ACCEPTED"` / `"P5_REDLINE_REJECTED"` as **additional** enum members alongside the 15 new ones (do not rename existing values — `test_ledger_hashchain.py` and any consumer relying on those exact strings must keep working).
  - `app/api/compliance.py` (~460-481): same replacement for `"P4_APPROVAL_DECIDED"`.
  - `app/api/redlines.py` (~204-235, plus the two other `_last_audit_hash(db)` call sites at ~293, ~326 used for `AuditEvent` on accept/reject): replace with `record_event()`. Delete the now-dead local `_last_audit_hash` helper at line 204-206 once all call sites route through the shared service. Also pass `document_id`/`clause_id` here for the first time (derivable from `redline.target_clause_id` → `ClauseRecord.document_id`), populating the new columns retroactively for these events going forward.
  - **Verification gate:** `pytest app/tests/test_ledger_hashchain.py` must pass unmodified after this refactor — it is the regression guard proving the hash chain semantics didn't change.

* [ ] **New audit-emission call sites (additive only — one call each, at the stage's existing terminal point, no new decision logic):**
  - `app/workflows/ingest.py::run_ingest` — after `_finalize_document(document_id, ctx)` (~line 542 call site) and before `return ctx` (~272): `record_event(db, AuditEventType.DOCUMENT_UPLOADED, actor_id=None, payload={"filename": ..., "page_count": ...}, document_id=document_id)`. Also add `CLAUSE_EXTRACTED` after `_persist_clauses(...)` returns (~line 434-539 region) with `payload={"clause_count": len(persisted)}`.
  - `app/parser/classifier.py::classify` — this is a per-clause pure function with no DB session today; **do not** thread a DB session into it (would violate the parser layer's independence from `db/`). Instead emit `CLAUSE_CLASSIFIED` from the caller in `app/workflows/ingest.py` where classification results are persisted onto `ClauseRecord.taxonomy_labels`, one event per clause batch (not per clause, to avoid event-count blowup): `payload={"classified_count": N}`.
  - `app/agents/dependency_agent.py::dependency_agent` — at the function's existing `return` (state dict), add `record_event(db, AuditEventType.DEPENDENCY_DETECTED, ..., document_id=state["document_id"], payload={"edge_count": ...})` using whatever `db`/session the function already has in `state` (function-style agent, per CLAUDE.md's module map — confirm session access pattern from existing code, do not open a new session).
  - `app/compare/msa_vs_sow.py::CrossDocAligner` — after alignment completes (existing terminal method, e.g. `.align(...)` return), add `ALIGNMENT_COMPLETED`.
  - `app/agents/redline_agent.py::RedlineGenerator.generate` — after `ProposedRedline` rows are persisted (same location Phase-07's plan already wires `citation_agent.verify_redline` into, per `.claude/plans/07-citation-grounding-implementation.md` line 70), add `AI_SUGGESTION_CREATED` per persisted redline batch.
  - `Finding`/risk-scoring persistence in `app/agents/compliance_agent.py` (P4 evaluation, separate from the approval-routing call refactored above) — add `RISK_ANALYZED` and `POLICY_MATCHED` at the point findings are persisted with their `rule_id`/`risk_level` set.
  - `EVIDENCE_COLLECTED` — emit from `app/agents/citation_agent.py::verify_finding`/`verify_redline` (introduced by spec 07; if not yet implemented at plan time, add the call there so evidence collection and its audit event ship together) after a `Citation` row is written.
  - `REVIEW_STARTED`/`REVIEW_UPDATED`/`REVIEW_APPROVED`/`REVIEW_REJECTED`/`FINAL_DECISION` — emitted from the new `POST /audit/review` endpoint (Phase 3), not from existing code, since this is the first endpoint that models the full review lifecycle explicitly.
  - `REPORT_GENERATED` — emitted from `GET /audit/report/{document_id}` after `build_audit_report()` succeeds.

* [ ] **`app/reports/audit_report.py` (new file):**
  - `build_audit_report(db: Session, document_id: str) -> AuditReport`: single function, one query per source table (`Document`, `ClauseRecord`, `Finding` joined to `Citation`, `ProposedRedline`, `ReviewAction`, `AuditEvent`), assembling: document summary, clause summary (counts by taxonomy label), risk summary (counts by `risk_level`/`risk_category`), flagged clauses list, risk distribution, evidence/citations, source citations, AI suggestions, reviewer decisions, audit timeline, final decision (last `ReviewAction` with a terminal state), and `hash_verification: HashVerificationResult` via `audit.verify_chain(db, document_id)`. Raises a `DocumentNotFoundError` (caught by the API layer as 404) if `document_id` doesn't resolve to a `Document` row.

* [ ] **Isolated Unit Tests — `app/tests/test_audit_service.py`:**
  - `test_record_event_chains_correctly` (three sequential events, each `chain_hash` matches recompute)
  - `test_record_event_first_event_uses_genesis_hash`
  - `test_verify_chain_detects_no_tamper_on_clean_ledger`
  - `test_verify_chain_detects_tampered_payload` (mutate one row's `payload` directly via session, expect `valid=False` and correct `broken_at_event_id`)
  - `test_get_document_events_pagination_and_filtering`
  - `test_get_clause_events_returns_only_matching_clause`
  - `test_audit_event_type_enum_preserves_legacy_string_values` (`AuditEventType` members for the 4 pre-existing string values equal exactly `"P4_APPROVAL_ROUTED"` etc.)
  - `app/tests/test_audit_report.py`: `test_build_audit_report_assembles_all_sections`, `test_build_audit_report_raises_404_for_unknown_document`, `test_build_audit_report_reflects_hash_verification_status`

## Phase 3: API Endpoints & Transport Layer

* [ ] **`app/schemas/audit.py` (new file):** `AuditEventOut`, `AuditTimelineResponse{items, total, page, page_size}`, `HashVerificationResult{valid, checked, broken_at_event_id}`, `EvidenceOut` (extends existing `CitationResponse` shape from `app/schemas/citation.py` with the new `page/section_id/char_start/char_end/bounding_box/highlighted_text` fields), `AuditReport` (all sections per spec §9), `ReviewRequest{finding_id, actor_id, action, note, decision}`, `ReviewResponse{review_action_id, audit_event_id}`.

* [ ] **`app/api/deps.py` (new, or append to an existing shared-deps module if one exists — check first) — role gate:**
  ```python
  def require_role(*allowed: str):
      def _dep(x_user_id: str = Header(...), db: Session = Depends(_get_db)) -> User:
          user = db.get(User, x_user_id)
          if user is None or user.role not in allowed:
              raise HTTPException(status_code=403, detail="insufficient role")
          return user
      return _dep
  ```
  Matches the pattern already approved by the user. `_get_db` reuses whichever session-dependency pattern `app/api/families.py`/others already use (`Depends(_get_db)` appears at `families.py:98`) — do not invent a second DB-session dependency.

* [ ] **`app/api/audit.py` (new router):**
  - `GET /audit/document/{document_id}` — `Depends(require_role("reviewer", "admin"))`; query params `page`, `page_size` (default 50, max 500), `event_type: Optional[AuditEventType]`, `sort: Literal["asc","desc"] = "desc"`; 404 if `Document` unknown; calls `audit.get_document_events`.
  - `GET /audit/clause/{clause_id}` — same role gate; 404 if `ClauseRecord` unknown; returns events + `Citation` rows for the clause.
  - `GET /audit/report/{document_id}` — same role gate; calls `build_audit_report`, then `record_event(..., AuditEventType.REPORT_GENERATED, document_id=document_id)`, commits, returns `AuditReport`. 404 on unknown document.
  - `GET /audit/timeline/{document_id}` — same role gate; `get_document_events` with `sort="asc"`, `page_size` capped at 5000, no pagination envelope (flat list) with a `truncated: bool` field if the cap was hit.
  - `GET /audit/hash/verify/{document_id}` — same role gate; calls `audit.verify_chain(db, document_id)`, returns `HashVerificationResult`.
  - `POST /audit/review` — same role gate; validates `finding_id` exists (404 if not) and `action` is a known `ReviewActionType`/`ComplianceStatus`-style value (400 if not); in one transaction: insert `ReviewAction`, call `record_event()` with the matching `REVIEW_*` type based on `decision`, commit both together (single `db.commit()` call, so a failure before commit rolls back both inserts).
  - Register in `app/main.py` alongside the existing six routers: `from app.api.audit import router as audit_router` / `app.include_router(audit_router, prefix="/api/v1")`.

* [ ] **Middleware Integration:** Only the new `require_role` dependency, applied per-route via `Depends(...)` — no global middleware change, no change to `create_app()`'s CORS setup.

* [ ] **Integration Tests — `app/tests/test_audit_api.py`:**
  - `test_document_timeline_requires_reviewer_role` (no `X-User-Id` header → 401/422; header for a `"member"`-role user → 403)
  - `test_document_timeline_returns_paginated_events`
  - `test_document_timeline_404_for_unknown_document`
  - `test_clause_events_returns_events_and_citations`
  - `test_hash_verify_valid_chain_returns_true`
  - `test_hash_verify_tampered_chain_returns_false_with_broken_event_id` (seed events, directly mutate one row's `payload` in DB, call endpoint, assert `valid=False`)
  - `test_audit_report_contains_all_required_sections`
  - `test_post_review_creates_review_action_and_audit_event_atomically`
  - `test_post_review_unknown_finding_returns_404`
  - `test_post_review_rollback_on_failure` (simulate a DB error mid-transaction, assert neither `ReviewAction` nor `AuditEvent` persisted)

## Phase 4: Verification, Rollout & Fallbacks

* [ ] **End-to-End Critical Paths:**
  1. Ingest a document end-to-end (parse → classify → P2 dependencies → P3 alignment → P4 compliance → P5 redline) with a seeded `reviewer`-role `User`; confirm `GET /audit/timeline/{document_id}` shows events for every stage in chronological order.
  2. `GET /audit/hash/verify/{document_id}` → `valid: true` on the untouched ledger from step 1.
  3. Directly tamper one `AuditEvent.payload` via a raw DB write, re-call verify → `valid: false` with correct `broken_at_event_id`.
  4. `POST /audit/review` with a valid `finding_id` → confirm both `ReviewAction` and a `REVIEW_*` `AuditEvent` exist, and `GET /audit/report/{document_id}` reflects the decision in its "final decision" section.
  5. `pytest app/tests` full run — zero regressions, especially `test_ledger_hashchain.py`, `test_p4_compliance.py`, `test_redlines_api.py`, and (if spec 07 has landed) `test_citation_agent.py`/`test_citations_api.py`.
  6. `npm run typecheck` in `frontend/` — confirm untouched (this plan makes no frontend changes) still passes, since CLAUDE.md's services-layer fallback pattern means an unimplemented-until-now audit page would 501/demo-fallback correctly with zero frontend edits.

* [ ] **Feature Flag Guardrails:** None required for the read/report endpoints (purely additive, opt-in by calling them). The refactored write call sites are guarded implicitly by the same conditions that already gate them today (`P4_APPROVAL_ENABLED`-style flags if present, `P5_REDLINE_ENABLED` per `test_ledger_hashchain.py`'s fixture) — no new flag needed since `record_event()` is a behavior-preserving drop-in.

* [ ] **Rollback Checklist:**
  1. Unmount `audit` router from `app/main.py` (one line).
  2. Revert the call-site refactors in `compliance_agent.py`/`api/compliance.py`/`api/redlines.py` back to their inline hash-lookup code (git revert of that commit — `record_event()` was designed as a behavioral no-op replacement, so this is safe either direction).
  3. Remove the new audit-emission calls added to `ingest.py`, `dependency_agent.py`, `msa_vs_sow.py`, `redline_agent.py`, `compliance_agent.py` (P4 findings) — each is a single additive call, safe to delete individually without touching surrounding logic.
  4. Alembic downgrade for the new migration (drops `User.role`, `AuditEvent.document_id/clause_id`, and the six new `Citation` columns) — no data loss beyond those new fields, since nothing pre-existing depends on them.
  5. Leave `app/services/audit.py`, `app/reports/audit_report.py`, `app/schemas/audit.py`, `app/api/audit.py` in place but unregistered — dead but harmless, matching the citation-grounding plan's rollback precedent.

* [ ] **Migration file:** `alembic/versions/0005_audit_evidence_report.py`, following the structure of `0004_p3_cross_document_alignment.py` — `upgrade()` adds the columns/indexes listed in Phase 2 with `op.add_column`/`op.create_index`; `downgrade()` drops them in reverse order. Confirm whether `audit_events`/`citations` tables themselves need `create_table` in this migration (per spec §"Alembic migrations... currently only cover 0001-0004... P4/P5/audit tables have no migration yet") — if they're absent from all prior migrations, this migration must also `create_table` for `audit_events` and `citations` (with their pre-existing-as-of-spec-07 columns plus this plan's new ones), guarded by `op.execute("... IF NOT EXISTS ...")` or an `inspect(engine).has_table(...)` check to stay idempotent against environments where `create_all` already created them.

* [ ] **Documentation:** `backend/app/reports/README.md` (or `docs/audit-trail.md`) covering: architecture diagram (Mermaid, `api/audit.py → services/audit.py → db/models.py` plus `reports/audit_report.py` fan-in from five tables), ER diagram (Mermaid `erDiagram` for `AuditEvent`, `Citation`, `Finding`, `ReviewAction`, `ProposedRedline`, `User` relationships), sequence diagram (Mermaid `sequenceDiagram` for `POST /audit/review`'s atomic write, and for `GET /audit/hash/verify` showing the recompute-and-compare walk).
