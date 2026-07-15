# Implementation Plan: P5 · Redline Suggestions

**Associated Spec:** `.claude/specs/06-p5-redline-suggestions.md`  
**Status:** Not Started  

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:**
    * No new heavy dependencies required — P5 reuses the platform's existing stack. Verify these are already pinned in `backend/requirements.txt`; add only if absent:
        * `langgraph` (supervisor topology — already present for P1–P4).
        * `anthropic>=0.40.0` (Claude Opus 4.8 client, consumed **only** by `app/llm/gemini.py`).
        * `neo4j>=5.x` (async driver for `Proposed_Redline` persistence — already present from P3).
        * `celery>=5.3` + `redis>=5.0` (async batch redlining — already present).
        * `pydantic>=2.x` / `pydantic-settings` (schemas + `Settings` — already present).
    * Word-level diff uses the Python stdlib `difflib.SequenceMatcher` (LCS token alignment) — **no external diff library** to add.
    * NLI is the **shared off-the-shelf service** already provisioned by P4; P5 imports the existing `nli(premise, hypothesis)` interface — do **not** add a second checkpoint or model download.
* [ ] **Environment Variables:** Append to `backend/.env.example` (all read via `get_settings()`; never `os.environ`):
    * `P5_REDLINE_ENABLED=false` — master feature switch.
    * `P5_LLM_SYNTHESIS_ENABLED=false` — gates the Claude synthesis leg (Stage 3).
    * `P5_NLI_THRESHOLD=0.85` — entailment score floor for the NLI hard gate.
    * `P5_MAX_REDLINE_RETRIES=2` — bounded regeneration attempts on NLI failure.
    * `P5_EXPORT_REQUIRE_GROUNDING=true` — export gate on `grounding_verified`.
    * (Reuse existing `ANTHROPIC_API_KEY`, `NEO4J_URI/USER/PASSWORD`, `CELERY_BROKER_URL`, `DATABASE_URL` — do not re-declare.)
* [ ] **Containerization & Dev Ops:**
    * No new services in `infra/docker-compose.yml` — P5 reuses `neo4j`, `redis`, `postgres`/SQLite, and the NLI service container from P4.
    * Confirm the Celery worker service already mounts `app/agents/redline_agent.py` (it lives under the existing `app` volume — no change).
    * Add the five `P5_*` keys to any `environment:` block that injects settings into the `api` and `worker` services.
    * No new port mappings.
* [ ] **Automation Scripts:**
    * Add a seed helper (e.g. `backend/scripts/seed_p5_fixture.py`) that materializes a known `VIOLATES` finding (`C-9.2` net-90 → `PS-PAY-01` net-30) with P1 spans and a P3 governing clause, so Stage 1–5 can be exercised end-to-end without re-running P1–P4.
    * Optional: a `verify_ledger.py` script that re-walks `review_actions.chain_hash` to assert tamper-evidence (also reused as a test helper).

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations:**
    * ORM (`app/db/models.py`):
        * New `proposed_redlines` table: `redline_id` (PK), `finding_id` (FK→findings), `target_clause_id` (FK→clauses), `operation` (enum `insert|delete|replace`), `based_on_fallback` (playbook_standard_id), `original_text`, `revised_text`, `quoted_span` (JSON `{page,char_start,char_end}`), `nli_validated` (bool), `nli_score` (float), `grounding_verified` (bool, **default false, written only by citation_agent**), `status` (enum `PENDING|VALIDATED|REJECTED|UNRESOLVED|UNEVALUABLE|ACCEPTED`), `created_at`.
        * Extend/confirm `review_actions`: `action_id` (PK), `redline_id` (FK), `action` (enum `ACCEPTS|REJECTS`), `actor`, `reason` (nullable), `timestamp`, `prev_hash`, `chain_hash`.
        * Confirm `audit_events` (hash-chained) already exists; add P5 event types.
    * Indexes: `ix_proposed_redlines_finding_id`, `ix_proposed_redlines_status`, unique dedup index on `(finding_id, target_clause_id, based_on_fallback, operation, revised_text)` for regeneration idempotency, `ix_review_actions_redline_id`.
    * Neo4j (no migration; edges created at write time via `app/graph/queries.py`): `(:Proposed_Redline)-[:MODIFIES {operation}]->(:Original_Clause)`, `-[:BASED_ON_FALLBACK]->(:Playbook_Standard)`, `(:Review_Action)-[:ACCEPTS|:REJECTS]->(:Proposed_Redline)`.
* [ ] **Data Structures & Models:**
    * `app/schemas/redline.py` (Pydantic I/O): `RedlineOperation` (`operation`, `original_text`, `revised_text`, `quoted_span`), `ProposedRedline` (full record per §7 table), `RedlineGenerateRequest` (`max_retries`, `async_`), `RedlineGenerateResponse` (`finding_id`, `redlines[]`, `job_id?`), `ReviewActionResponse` (`action_id`, `chain_hash`).
    * `app/agents/state.py`: extend `ReviewState` with `proposed_redlines: list[ProposedRedline]` and `redline_unresolved: list[...]`.
    * `app/constants.py`: add `RedlineOperation`, `RedlineStatus`, `ReviewActionType` enums (single source of truth — do not inline literals).
    * The JSON schema handed to `generate_structured()` for the redline operation set (list of `{operation, original_text, revised_text, quoted_span}`).
* [ ] **Algorithmic Breakdown:** Implement the fixed five-stage flow in `app/agents/redline_agent.py`, delegating pure logic to domain helpers:
    1. **Stage 1 — Fallback retrieval** (fallback retriever helper): for each `VIOLATES`/`DEVIATES_FROM` finding, resolve `Playbook_Standard` fallback text via the finding payload / graph `BASED_ON_FALLBACK` target. If the referenced doc is absent → mark `UNEVALUABLE`, emit no edit (scoped refusal).
    2. **Stage 2 — Word-level diff planning** (`app/compare/word_diff.py`, deterministic, no LLM): tokenize the P3 governing clause and the fallback/target intent; run `difflib.SequenceMatcher` opcodes → minimal insert/delete/replace skeleton anchored to token spans.
    3. **Stage 3 — Redline synthesis:** `redline_agent` calls `app/llm/gemini.py::generate_structured()` (Claude Opus 4.8) with governing clause + diff skeleton + fallback standard + JSON schema. Branch on `stop_reason` **before** reading content; `refusal` → finding `UNRESOLVED` (no crash, no fabricated edit). Never log full clause text at debug.
    4. **Stage 4 — NLI hard gate** (shared `nli()` service): premise = revised clause, hypothesis = fallback standard → require `entailment` with `score ≥ P5_NLI_THRESHOLD`, **and** no new contradiction vs. neighboring/overridden clauses. Fail → bounded retry (feed NLI failure back into prompt, up to `P5_MAX_REDLINE_RETRIES`), then `REJECTED`/`UNRESOLVED`. Fail-closed: absence of `nli_validated=true` = do not use.
    5. **Stage 5 — Render + persist:** render passing ops as track changes; write `Proposed_Redline` nodes + `MODIFIES`/`BASED_ON_FALLBACK` edges (Neo4j) and the ORM row; emit quoted spans for `citation_agent.py` to string-match (P5 **never** sets `grounding_verified`). Accept/reject writes an append-only `review_actions` entry via `chain_hash()`.
    * **Invariant guards:** severity (playbook) and `nli_score` (confidence) stored separately, never blended; edit the **P3 governing** clause, not an overridden copy; regeneration idempotent on the dedup key; `ACCEPTED` redlines frozen against overwrite.
* [ ] **Isolated Unit Tests:** (`app/tests/`)
    * `test_word_diff.py`: `"net 90 days"` vs `"net 30 days"` → single `replace ["90"]→["30"]`; insert-only and delete-only cases; identical input → empty skeleton.
    * `test_redline_nli_gate.py`: entailment `score ≥ threshold` + no contradiction → `nli_validated=true`; below threshold → `REJECTED`; contradiction vs. neighbor → `REJECTED`; NLI service unavailable → fail-closed (`UNRESOLVED`, not accepted).
    * `test_redline_retries.py`: first attempt fails NLI, second passes → `VALIDATED` within `max_retries`; exhausted retries → `UNRESOLVED`.
    * `test_grounding_isolation.py`: assert `redline_agent` **never writes** `grounding_verified` / `Citation.verified` columns (spec §9 enforcement test).
    * `test_scoped_refusal.py`: missing referenced document → `UNEVALUABLE`, no speculative `revised_text`.
    * `test_ledger_hashchain.py`: accept then reject then re-accept appends 3 entries; tampering one payload breaks every subsequent `chain_hash`.
    * `test_idempotency.py`: re-running generation de-dupes to the same `redline_id`; `ACCEPTED` redline not overwritten.
    * `test_stop_reason_refusal.py`: `gemini.py` returns `stop_reason="refusal"` → `UNRESOLVED`, no exception.

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:** `app/api/v1/redlines.py` (new router, mounted under `/api/v1` in `create_app()`); flows `api → workflows → agents/redline_agent → domain → db` (never skip two layers):
    * `POST /findings/{finding_id}/redlines` — generate (Stage 1–5). `async:true` → dispatch Celery task, return `202` + `job_id`; sync → `200`. Returns `VALIDATED` as actionable; `REJECTED`/`UNRESOLVED`/`UNEVALUABLE` included with status + reason.
    * `GET /findings/{finding_id}/redlines` — list with `operation`, `target_clause_id`, `nli_validated`, `nli_score`, `grounding_verified`, `status`.
    * `POST /redlines/{redline_id}/accept` — writes hash-chained `Review_Action -[:ACCEPTS]->`; returns `status:ACCEPTED` + `{action_id, chain_hash}`.
    * `POST /redlines/{redline_id}/reject` — body `{actor, reason}`; writes `REJECTS` ledger entry.
    * `GET /findings/{finding_id}/redlines/export?format=track_changes|json` — export gated on `VALIDATED` **and** `grounding_verified`.
    * Supervisor wiring: confirm `redline` is the terminal node in `app/agents/supervisor.py` (`… → contradiction → citation → redline → report`), running after P4.
    * Unimplemented stages / flags-off → **HTTP 501**, never fake redlines.
* [ ] **Middleware Integration:**
    * **Authz:** accept/reject derive `actor` from auth context (not client-asserted); require approver role before any ledger write; unauthorized → `403` and is itself audited.
    * **Feature-flag guard:** dependency reads `P5_REDLINE_ENABLED` / `P5_LLM_SYNTHESIS_ENABLED` via `get_settings()`; off → `501`.
    * **Validation:** Pydantic request models; reject `finding` not `VIOLATES`/`DEVIATES_FROM` → `409`; missing P3 governing clause or P1 spans → `422`.
    * **Error handling:** standard exception wrappers map `NotImplementedError`→`501`, missing entity→`404`, state guards→`409`; NLI/Claude data egress never logged at debug.
    * **WebSocket:** async jobs stream progress over the existing channel; one Celery task per finding for batch fan-out (partial NLI failures don't block siblings).
* [ ] **Integration Tests:** (`app/tests/test_redlines_api.py`)
    * `POST generate` on a net-90 `VIOLATES` finding → `200` with one `VALIDATED replace` redline; `async:true` → `202` + `job_id`.
    * `POST generate` on a non-`VIOLATES` finding → `409`; missing P3/P1 → `422`; flag off → `501`; unknown finding → `404`.
    * `POST accept` on a `VALIDATED` + grounded redline → `200` + `chain_hash`; on an NLI-`REJECTED`/ungrounded redline → `409`; `grounding_verified=false` → `422`; non-approver → `403`.
    * `POST reject` → `200`, appends ledger entry; re-accept after reject appends new entry (no mutation).
    * `GET export?format=track_changes` with unvalidated/ungrounded redlines → `409`; all-valid → `200` track-changes document.

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:**
    * [ ] Primary story: P4 `VIOLATES` on `C-9.2` → generate → single minimal `replace 90→30` → NLI pass → grounding gate verifies span → accept → hash-chained `ACCEPTS` written.
    * [ ] NLI-fail path: proposal doesn't entail `PS-PAY-01` → bounded retries → `UNRESOLVED`, never surfaced as accepted.
    * [ ] Grounding-mismatch path: Claude quotes non-matching text → gate refuses `verified` → redline withheld from export until re-grounded; P5 does not "fix" the flag.
    * [ ] Multi-document override: MSA overrides SOW → edit the P3 governing clause; NLI confirms no new contradiction across the governing/overridden pair.
    * [ ] Missing-document: fallback references absent exhibit → `UNEVALUABLE`, no speculative edit.
    * [ ] Batch: multi-finding document redlined async (Celery); one NLI reject doesn't block others; progress streams over WebSocket.
    * [ ] Idempotency: re-run generation → same `redline_id`; `ACCEPTED` redline not overwritten.
* [ ] **Feature Flag Guardrails:**
    * Master gate at endpoint entry: `if not get_settings().P5_REDLINE_ENABLED: return 501`.
    * Synthesis gate around Stage 3: `if not get_settings().P5_LLM_SYNTHESIS_ENABLED: <skeleton-only edit, no Claude call>`.
    * Export gate: `if settings.P5_EXPORT_REQUIRE_GROUNDING and not redline.grounding_verified: 409`.
    * NLI strictness tunable live via `P5_NLI_THRESHOLD` (no redeploy).
    * Staged rollout: (1) deterministic differ + NLI gate with stubbed LLM (skeleton-only) to validate the gate; (2) enable Claude synthesis for a subset of finding types; (3) enable export/track-changes — each independently flaggable.
* [ ] **Rollback Checklist:**
    1. Set `P5_REDLINE_ENABLED=false` (and/or `P5_LLM_SYNTHESIS_ENABLED=false`) — generate endpoint returns `501`, halting new suggestions.
    2. Confirm no source clauses or P1–P4 data mutated (P5 only **writes** `Proposed_Redline` nodes + `review_actions`) — upstream state untouched.
    3. Discard/regenerate rendered track-changes artifacts (derived, regenerable) — do **not** touch the append-only ledger.
    4. Leave `review_actions` / `audit_events` intact (audit record is never rolled back; rollback disables generation, not history).
    5. If NLI service degraded: rely on fail-closed behavior — absence of `nli_validated=true` already withholds every edit from accept/export; no manual data cleanup needed.
    6. Re-walk `review_actions.chain_hash` (via `verify_ledger.py`) to confirm no tamper before re-enabling.
