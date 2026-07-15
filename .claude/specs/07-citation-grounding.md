# Citation & Evidence Grounding Technical Specification

**Date:** 2026-07-15
**Status:** Draft
**DRI (Directly Responsible Individual):** _[Leave Blank for User]_

## 1. Overview

`Finding.grounding_verified` and `ProposedRedline.grounding_verified` have existed since P4/P5 as flags that every other agent is explicitly forbidden from setting — the codebase comments say "set ONLY by citation_agent.py" in six different files, but `citation_agent.py` was never written. This spec adds that missing agent (deterministic string-match verification against stored clause spans) plus a `GET /api/v1/citations/*` route so the frontend can resolve any finding/redline/clause into an exact page + character span + section breadcrumb instead of relying on LLM recall.

## 2. Problem Statement

- `grounding_verified` defaults to `False` on every `Finding` and `ProposedRedline` row and is never flipped to `True` anywhere in the codebase (confirmed by grep — the only writers are test fixtures). `app/api/redlines.py` already gates `/accept` and CSV export behind `grounding_verified` (`P5_EXPORT_REQUIRE_GROUNDING`), so in practice **no redline can ever be accepted or exported today** unless a test manually pokes the DB — this is a functional dead end, not just a missing nicety.
- `ClauseRecord`/`SectionRecord`/`StructuredTableRecord` all carry `page`/`char_start`/`char_end`, but nothing assembles them into a single "here is the exact evidence for this finding" payload with section-hierarchy context (e.g. "MSA § 4.2 Payment Terms, p. 7"). The frontend has to reconstruct this itself from raw IDs.
- There is no way to re-verify, after the fact, that a redline's `original_text` still matches the live clause text it claims to replace (e.g. clause was re-ingested/edited between redline generation and review).

## 3. Proposed Solution

### Core Mechanics

Add `app/agents/citation_agent.py`, a small deterministic (non-LLM) module with two entry points:

- `verify_finding(finding_id, db) -> bool` — loads the `Finding`'s linked `ClauseRecord`, confirms the clause row's `text[char_start:char_end]` slice is internally consistent (non-empty, in-bounds, matches stored `text` length invariants already enforced by P1), sets `Finding.grounding_verified = True` and persists a `Citation` breadcrumb; returns the verified bool.
- `verify_redline(redline_id, db) -> bool` — loads the `ProposedRedline`, confirms `original_text` is an exact (whitespace-normalized) substring of the target `ClauseRecord.text`, and that `quoted_span` (if present) matches the located offset; sets `ProposedRedline.grounding_verified` accordingly.

Verification is **string-match only** — no LLM call, no semantic judgment. A mismatch does not raise; it returns `False` and leaves `grounding_verified = False` (scoped refusal, per project invariants), recording the reason on a new `Citation.mismatch_reason` column so the UI can explain *why* something isn't grounded yet instead of just hiding it.

Both functions are triggered synchronously right after the point where each row is first created (end of `ComplianceEvaluator` for findings, end of `RedlineGenerator.generate()` for redlines) via a thin call from the existing workflow — **not** by modifying `compliance_agent.py` / `redline_agent.py` internals, since both explicitly assert they never touch this field (enforced by `test_grounding_isolation.py` and `test_p4_compliance.py::test_finding_never_sets_grounding_verified_from_p4`, which stay green because `citation_agent` is a separate call site, not a change to those modules).

A new `GET /api/v1/citations/{kind}/{id}` route (`kind` ∈ `finding|redline|clause`) resolves any of those IDs to:
```json
{
  "clause_id": "doc-1:c12",
  "document_id": "doc-1",
  "page": 7,
  "char_start": 1180,
  "char_end": 1340,
  "text": "...",
  "section_breadcrumb": ["4. Payment Terms", "4.2 Invoicing"],
  "grounding_verified": true,
  "mismatch_reason": null
}
```

### Key Decisions

- **String match, not embeddings/NLI.** Grounding is a factual claim ("this text is really on this page at this offset"), not a semantic one — reusing NLI here would blur the P3/P5 "confidence vs. severity" separation the project already enforces. Deterministic substring match is the correct tool and keeps `citation_agent` LLM-free, consistent with `llm/gemini.py` being the *only* LLM call site.
- **Separate agent, not inlined into P4/P5.** The existing invariant tests already assert P4/P5 never set this flag; building `citation_agent` as its own module is the only option that doesn't require rewriting those tests' contracts.
- **Section breadcrumb assembled from `SectionRecord.parent_section_id` walk**, reusing the existing tree — no new hierarchy storage needed.

## 4. Scope

### In Scope
- `app/agents/citation_agent.py`: `verify_finding`, `verify_redline`, `resolve_citation`.
- New `Citation` DB model (`clause_id`/`finding_id`/`redline_id` nullable FKs, `verified`, `mismatch_reason`, `verified_at`) — append-only evidence record, separate from the boolean flags on `Finding`/`ProposedRedline` which stay as fast-path gates.
- Wiring: call `verify_finding` at the end of `ComplianceEvaluator.evaluate(...)` persistence; call `verify_redline` at the end of `RedlineGenerator.generate(...)` persistence.
- `app/api/citations.py` router: `GET /api/v1/citations/{kind}/{id}`.
- `app/schemas/citation.py`: response schema.
- Tests: `test_citation_agent.py` (match/mismatch cases), `test_citations_api.py`, and confirming `test_redlines_api.py`'s existing 422-on-unverified-accept path now succeeds end-to-end via real verification instead of manual `row.grounding_verified = True` pokes.

### Out of Scope
- OCR-based grounding for scanned/no-text-layer PDFs (those already short-circuit to `UNPROCESSABLE_NO_TEXT_LAYER` upstream).
- Re-verifying grounding on every read (verification runs once at creation time; a manual `POST /citations/{kind}/{id}/reverify` endpoint is a future extension, not built here).
- Frontend rendering changes — the frontend's `src/services/index.ts` already has the try-real/fallback-to-mock shape; wiring the new endpoint into it is a follow-up, not part of this backend spec.

## 5. User Stories & Workflows

- **As a reviewer**, I need every finding I approve/reject to show the exact page and highlighted text it's based on, so that I can trust the recommendation without re-reading the whole contract.
- **As a legal ops lead**, I need redline export to be blocked until grounding is verified, so that no ungrounded (possibly hallucinated) edit ever reaches an executed contract — this already exists as a gate in `redlines.py`; this spec is what makes the gate reachable at all.
- **Edge case:** clause text was re-ingested (document re-uploaded) after a redline was generated against the old text. `verify_redline` re-checks against current `ClauseRecord.text`; if it no longer matches, `grounding_verified` stays `False` with `mismatch_reason="original_text no longer found in clause"` rather than silently passing.

## 6. Technical Architecture

- **Components:** `app/agents/citation_agent.py` (new), `app/api/citations.py` (new router, mounted in `main.py` alongside the other five), `app/schemas/citation.py` (new).
- **Dependencies:** `app/db/models.py` (`ClauseRecord`, `SectionRecord`, `Finding`, `ProposedRedline` — all existing), no external services, no LLM.
- **Call sites touched:** end of `ComplianceEvaluator` finding persistence in `app/agents/compliance_agent.py`; end of `RedlineGenerator.generate()` in `app/agents/redline_agent.py` — both as an additive call (`citation_agent.verify_finding(...)`), not a modification of those modules' own field-setting logic.

## 7. Data Model

New table `citations`:

| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | String(64) | Primary Key | `f"{finding_id or redline_id}:cite"` |
| finding_id | String(64) | FK → findings.id, nullable | Set when citing a Finding |
| redline_id | String(64) | FK → proposed_redlines.redline_id, nullable | Set when citing a ProposedRedline |
| clause_id | String(64) | FK → clauses.id, not null | The clause the citation resolves to |
| verified | Boolean | not null, default False | Result of string-match check |
| mismatch_reason | Text | nullable | Human-readable reason when `verified=False` |
| verified_at | DateTime(timezone=True) | server_default now() | |

`CheckConstraint("finding_id IS NOT NULL OR redline_id IS NOT NULL")` — a citation always anchors to exactly one of the two.

## 8. API Interfaces

- **Endpoint:** `GET /api/v1/citations/{kind}/{id}` where `kind` ∈ `finding`, `redline`, `clause`.
  - **Response 200:** citation payload shown in §3 above.
  - **Response 404:** `id` not found for the given `kind`.
  - **Response 501:** not raised here — this endpoint is always implemented once this spec lands (no stub state).

## 9. Security & Performance

- **Security:** Read-only endpoint; no write surface beyond the internal `verify_*` calls triggered by existing authenticated workflows. No new auth requirements beyond whatever the existing routers use.
- **Performance:** Verification is O(clause text length) substring search, run once per finding/redline at creation time — negligible relative to the LLM/NLI calls already in those pipelines. The read route is a single indexed lookup (`ix` on `citations.finding_id` / `citations.redline_id`).

## 10. Rollout & Rollback Strategy

- **Feature Flags:** None needed — `P5_EXPORT_REQUIRE_GROUNDING` already exists and simply starts working correctly once `citation_agent` sets the flag instead of it being permanently `False`.
- **Rollback:** Purely additive (new table, new module, new router, two new call sites). Reverting is deleting the migration and the two call-site lines; no existing behavior depends on `citation_agent` existing yet, so rollback is zero-risk.
