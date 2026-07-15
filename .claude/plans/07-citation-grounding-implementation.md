# Implementation Plan: Citation & Evidence Grounding

**Associated Spec:** `.claude/specs/07-citation-grounding.md`
**Status:** Not Started

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** None — pure Python/SQLAlchemy using packages already in `requirements.txt`. No new packages.
* [ ] **Environment Variables:** None new. `P5_EXPORT_REQUIRE_GROUNDING` already exists in `app/config.py:122` and needs no change — it simply starts having an effect once `grounding_verified` is set by this feature.
* [ ] **Containerization & Dev Ops:** None. No schema-migration tool exists in this repo (`Base.metadata.create_all(engine)` is called directly by tests and, in the real app, on first DB access — confirm the same pattern is followed for the new `citations` table by adding it to `app/db/models.py` so it's created automatically alongside every other table).
* [ ] **Automation Scripts:** None needed.

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations (ORM model):** In `app/db/models.py`, add `Citation` class after `ProposedRedline` (end of file):
  ```python
  class Citation(Base):
      __tablename__ = "citations"
      __table_args__ = (
          CheckConstraint(
              "finding_id IS NOT NULL OR redline_id IS NOT NULL",
              name="ck_citations_anchor_present",
          ),
          Index("ix_citations_finding_id", "finding_id"),
          Index("ix_citations_redline_id", "redline_id"),
      )
      id: Mapped[str] = mapped_column(String(64), primary_key=True)
      finding_id: Mapped[Optional[str]] = mapped_column(String(64), ForeignKey("findings.id", ondelete="CASCADE"), nullable=True)
      redline_id: Mapped[Optional[str]] = mapped_column(String(64), ForeignKey("proposed_redlines.redline_id", ondelete="CASCADE"), nullable=True)
      clause_id: Mapped[str] = mapped_column(String(64), ForeignKey("clauses.id", ondelete="CASCADE"), nullable=False)
      verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
      mismatch_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
      verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
  ```
* [ ] **Data Structures & Models:** `app/schemas/citation.py` — `CitationResponse` Pydantic model mirroring the JSON shape in spec §3 (`clause_id`, `document_id`, `page`, `char_start`, `char_end`, `text`, `section_breadcrumb: list[str]`, `grounding_verified`, `mismatch_reason`).
* [ ] **Algorithmic Breakdown — `app/agents/citation_agent.py`:**
  1. `_normalize(s: str) -> str` — collapse whitespace, matching the normalization already used by `parser/table_extractor._clean_cell` style helpers (don't lowercase — text match must be case-exact per the project's "citations must be machine-verifiable by string comparison" invariant).
  2. `verify_finding(finding_id: str, db: Session) -> Citation`:
     - Load `Finding` → `ClauseRecord` (`finding.clause`).
     - Confirm `0 <= clause.char_start < clause.char_end <= len(clause.text)` (defensive re-check of the P1 invariant, already guaranteed by DB constraints, but citation_agent treats the DB as untrusted input per "scoped refusal" philosophy).
     - On success: `verified=True`, `mismatch_reason=None`; set `finding.grounding_verified = True`.
     - On failure: `verified=False`, `mismatch_reason="clause span invalid or clause missing"`; `finding.grounding_verified` stays `False`.
     - `db.merge(Citation(id=f"{finding_id}:cite", finding_id=finding_id, clause_id=clause.id, ...))`; return the row. Caller commits (agent does not commit — matches `compliance_agent.py`/`redline_agent.py` convention of the caller owning the transaction).
  3. `verify_redline(redline_id: str, db: Session) -> Citation`:
     - Load `ProposedRedline` → `ClauseRecord` (`target_clause_id`).
     - `_normalize(redline.original_text) in _normalize(clause.text)` → substring check.
     - If `quoted_span` is present, additionally confirm `clause.text[quoted_span["char_start"]:quoted_span["char_end"]]` (normalized) equals `_normalize(redline.original_text)`.
     - Same success/failure branching as above, targeting `redline.grounding_verified`.
     - `mismatch_reason` on failure: `"original_text no longer found in clause"`.
  4. `resolve_citation(kind: str, id: str, db: Session) -> CitationResponse | None`:
     - `kind == "clause"`: load `ClauseRecord` directly.
     - `kind == "finding"` / `"redline"`: load the row, follow to its `Citation` (if any) or its `clause_id`/`target_clause_id` directly when no `Citation` row exists yet (defensive fallback so the read endpoint works even pre-verification).
     - Build `section_breadcrumb` by walking `SectionRecord.parent_section_id` up from `clause.section_id`, collecting `heading` values, reversing to root→leaf order.
* [ ] **Isolated Unit Tests — `app/tests/test_citation_agent.py`:**
  - `test_verify_finding_marks_grounded_when_clause_span_valid`
  - `test_verify_finding_refuses_when_clause_missing` (finding with dangling clause_id → `verified=False`, no exception)
  - `test_verify_redline_marks_grounded_when_original_text_matches_clause`
  - `test_verify_redline_flags_mismatch_when_clause_text_changed` (mutate `clause.text` after redline creation, re-run verify, expect `verified=False` + reason)
  - `test_resolve_citation_builds_section_breadcrumb` (3-level nested `SectionRecord` chain, assert order root→leaf)
  - `test_citation_agent_never_raises_on_bad_input` (matches project's "scoped refusal, not hallucination" invariant)

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:**
  - New `app/api/citations.py`, module docstring documenting the same invariant pattern as `redlines.py`/`compliance.py` ("this router only reads Citation rows produced by citation_agent").
  - `GET /api/v1/citations/{kind}/{id}` → validate `kind` via `Literal["finding", "redline", "clause"]` path param (FastAPI 422 on bad enum automatically); call `citation_agent.resolve_citation`; 404 if `None`.
  - Register in `app/main.py`: `from app.api.citations import router as citations_router` / `app.include_router(citations_router, prefix="/api/v1")`, alongside the existing five routers (`app/main.py:124-136`).
* [ ] **Middleware Integration:** None beyond what every other router already inherits from `create_app()` (CORS). No new auth model introduced — matches existing routers' lack of per-route auth.
* [ ] **Wiring into existing agents (additive call sites only):**
  - `app/agents/compliance_agent.py`: after a `Finding` row is persisted (end of `ComplianceEvaluator.evaluate`/its persistence helper), call `citation_agent.verify_finding(finding.id, db)` — add the import and one call; do not touch the existing grounding-isolation comments/logic.
  - `app/agents/redline_agent.py`: after `ProposedRedline` rows are persisted at the end of `RedlineGenerator.generate(...)`, loop and call `citation_agent.verify_redline(row.redline_id, db)` for each persisted row.
  - Re-run `app/tests/test_grounding_isolation.py` and `app/tests/test_p4_compliance.py::test_finding_never_sets_grounding_verified_from_p4` after wiring — **these must still pass**, since they assert the *agent modules themselves* never set the flag; the new call site sets it via `citation_agent`, which is a distinct module, so the source-inspection assertion in `test_p4_compliance.py` (`"row.grounding_verified =" not in source`) must remain true for `compliance_agent.py`'s own source.
* [ ] **Integration Tests — `app/tests/test_citations_api.py`:**
  - `GET /api/v1/citations/clause/{id}` → 200 with span + breadcrumb.
  - `GET /api/v1/citations/finding/{id}` → 200, `grounding_verified` reflects real verification (seed a finding, run the full compliance flow or directly call `verify_finding`, then hit the route).
  - `GET /api/v1/citations/redline/{id}` → 200.
  - `GET /api/v1/citations/bogus-kind/{id}` → 422.
  - `GET /api/v1/citations/clause/does-not-exist` → 404.
  - Update `app/tests/test_redlines_api.py`'s existing "citation_agent doesn't exist" comment/flow (line ~159-169) to exercise the real `verify_redline` call instead of manually poking `row.grounding_verified = True`, proving the `/accept` 422→200 transition now works end-to-end through real grounding.

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:**
  1. Ingest a document → run P4 compliance evaluation → confirm resulting `Finding.grounding_verified == True` and `GET /citations/finding/{id}` returns a valid page/span/breadcrumb.
  2. Generate a redline for a violating finding → confirm `ProposedRedline.grounding_verified == True` → `POST /redlines/{id}/accept` now succeeds (previously always 422) → confirm an `AuditEvent` is appended per existing P5 ledger behavior (unchanged, just now reachable).
  3. Tamper test: mutate a clause's `text` after redline generation, re-run `verify_redline`, confirm `grounding_verified` flips to `False` and `/accept` returns 422 again with the mismatch reason surfaced.
  4. `pytest app/tests` full run — zero regressions, especially `test_grounding_isolation.py`, `test_p4_compliance.py`, `test_severity_separation.py`, `test_redlines_api.py`, `test_ledger_hashchain.py`.
* [ ] **Feature Flag Guardrails:** None required — this is purely additive and turns an already-defined-but-dead gate (`P5_EXPORT_REQUIRE_GROUNDING`) into a live one. If unexpected regressions appear, `P5_EXPORT_REQUIRE_GROUNDING=false` (existing env var) restores current (pre-feature) export behavior without touching code.
* [ ] **Rollback Checklist:**
  1. Remove the two call sites in `compliance_agent.py` / `redline_agent.py` (findings/redlines simply stay `grounding_verified=False`, i.e. today's behavior).
  2. Remove `app/api/citations.py` router registration from `main.py`.
  3. Leave the `Citation` table and model in place (dead but harmless) or drop it — no other code reads from it, so either is safe.
