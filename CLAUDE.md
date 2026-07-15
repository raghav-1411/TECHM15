# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

**LexGuard AI** — Enterprise Contract & SOW Risk Analyzer built for the Tech Mahindra CODE Hackathon (Challenge 4). A hybrid neuro-symbolic platform: deterministic graph algorithms for contract dependency reasoning + an LLM only where language understanding is genuinely required + human-in-the-loop review.

**Note on naming:** `app/llm/gemini.py` is named for the original spec but the actual backend is **Anthropic Claude**, called via the `anthropic` SDK — but the settings/env vars that configure it kept their original names: `GEMINI_API_KEY`, `GEMINI_MODEL` in `app/config.py` / `backend/.env.example`. Don't be misled by the filename, the setting names, or by README/badge references to Gemini — set `GEMINI_API_KEY` (not `ANTHROPIC_API_KEY`) to configure the Claude backend.

## Commands

### Backend

```bash
cd backend

# Setup (first time)
uv venv && .venv\Scripts\activate        # Windows
uv pip install -r requirements.txt

# Run API server
uvicorn app.main:app --reload --port 8000

# Run async workers
celery -A app.workers worker --loglevel=info

# Run tests
pytest app/tests

# Run a single test file
pytest app/tests/test_health.py
```

### Frontend

```bash
cd frontend
npm install
npm run dev
npm run build
npm run typecheck   # tsc --noEmit — no lint script defined
```

### Infrastructure (Postgres · Redis · Qdrant · Neo4j · MinIO)

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis qdrant neo4j minio

# Full stack
docker compose -f infra/docker-compose.yml up --build
```

The backend boots with **zero running infrastructure** — SQLite is the default database, and Neo4j/Qdrant connections are lazy/optional (`USE_QDRANT` flag). Use `.env` (copy from `backend/.env.example`) to enable production services.

## Architecture

### Layer diagram (strict — never skip two layers)

```
api/ → workflows/ → agents/ → domain modules (parser/ graph/ compare/ risk_engine/ services/) → db/
```

### Spec-driven, phase-based build

This project is built in tracked phases, not ad hoc. Each phase has a spec, a plan, and (usually) its own test file set:

| Phase | Spec | Plan | Covers |
|---|---|---|---|
| Foundations | `.claude/specs/01-foundations.md` | `.claude/plans/01-foundations-implementation.md` | DB models, config, health |
| P1 | `.claude/specs/02-p1-clause-detection-classification.md` | `.claude/plans/02-...-implementation.md` | PDF/section parsing, clause extraction, classification |
| P2 | `.claude/specs/03-p2-clause-dependency-detection.md` | `.claude/plans/03-...-implementation.md` | Reference parsing, dependency graph, cycle detection |
| P3 | `.claude/specs/04-p3-cross-document-alignment.md` | `.claude/plans/04-...-implementation.md` | MSA↔SOW candidate pairing, role/relationship classification, NLI |
| P4 | `.claude/specs/05-p4-legal-playbook-alignment.md` | `.claude/plans/05-...-implementation.md` | Playbook rules, compliance evaluation, priority resolution |
| P5 | `.claude/specs/06-p5-redline-suggestions.md` | `.claude/plans/06-...-implementation.md` | Redline generation, word diff, NLI-gated retries |

Use `/create-spec` to draft a new numbered spec, `/plan <NN>` to turn a spec into `.claude/plans/<spec-name>-implementation.md`, and `/execute-sequence` / `/execute-schedule` to implement against an existing plan. When adding a feature of meaningful size, follow this spec → plan → implement flow rather than editing code directly.

### Module map (as implemented — not aspirational)

| Module | Role |
|---|---|
| `app/main.py` | `create_app()` factory; CORS; routers currently mounted: `health`, `documents`, `dependencies`, `families`, `compliance`, `redlines`, `citations` (all under `/api/v1`) |
| `app/config.py` | `Settings` via pydantic-settings; `get_settings()` is the only source — never read `os.environ` directly |
| `app/constants.py` | Domain enums, one class per phase's edge/status types (`P1EdgeType`, `P2EdgeType`, `P3EdgeType`, `P4EdgeType`, `P5EdgeType`, `Severity`, `RiskCategory`, `NLILabel`, …) |
| `app/llm/gemini.py` | **The only file that calls the Anthropic API** — `generate_structured()` takes a JSON schema; raises `LLMRefusal` on `stop_reason='refusal'` |
| `app/parser/` | `pdf_parser.py` → `section_parser.py` → `clause_extractor.py` → `classifier.py` (P1 pipeline, in that order) |
| `app/graph/` | `reference_parser.py`, `graph_builder.py`, `edge_writer.py`, `cycle_detector.py`, `dependency.py`, `defined_terms.py`, `nli_adapter.py`, `queries.py` (canonical Cypher) |
| `app/compare/` | `candidate_pairer.py`, `role_classifier.py`, `relationship_classifier.py`, `priority_resolver.py`, `completeness_gate.py`, `word_diff.py`, `msa_vs_sow.py` |
| `app/risk_engine/` | `retrieval.py`, `scoring.py`, `unfair_tos.py` |
| `app/agents/` | `dependency_agent.py` (function-style, `Dict[str, Any]` state in/out), `compliance_agent.py` (`ComplianceEvaluator` class), `redline_agent.py` (`RedlineGenerator` class), `citation_agent.py` (source-citation grounding, sets `Finding.grounding_verified`) — no supervisor/LangGraph topology exists yet |
| `app/services/` | `embedding.py` (`get_embedding_service()`, local BGE model), `nli.py` (`get_nli_service()`, local DeBERTa or `NLI_BACKEND=claude`) |
| `app/workflows/ingest.py` | `run_ingest()` — the end-to-end ingestion orchestration (parse → persist sections/clauses → embed/upsert → context file) |
| `app/db/models.py` | ORM: `User`, `Document`, `ClauseRecord`, `SectionRecord`, `StructuredTableRecord`, `Finding`, `ReviewAction`, `Playbook`/`PlaybookRule`, `DependencyEdge`, `DefinedTermRecord`, `ConflictReport`, `DocumentFamily`/`FamilyMember`/`DocumentRoleLabel`, `AlignmentEdge`, `EvidenceGap`, `PriorityResolution`, `ProposedRedline`, `AuditEvent` (hash-chained) |
| `app/schemas/` | Pydantic I/O contracts per domain (`clause.py`, `dependency.py`, `family.py`, `compliance.py`, `redline.py`, `document.py`) |
| `app/utils/helpers.py` | `chain_hash()` — SHA-256 audit ledger link |
| `app/rag/`, `app/reports/` | Empty packages — not started |

### Implementation status

Foundations, P1, P2, and (partially) P3–P5 have working code and dedicated tests under `app/tests/` (e.g. `test_cycle_detector.py`, `test_cross_doc_aligner.py`, `test_p4_compliance.py`, `test_redline_nli_gate.py`). `app/rag/` and `app/reports/` are unstarted. Unimplemented endpoints return **HTTP 501**, never fake data — see `test_stub_501.py`.

### Frontend

Next.js 15 / React 19 app under `frontend/src`, already substantially built (dashboard, upload, graph, compare, compliance, redlines, copilot chat, reports pages under `src/app/(app)/`). Key pattern: **`src/services/index.ts` is the only place the app talks to the backend** — every read tries the real endpoint first via `src/lib/api-client.ts`, then falls back to `src/services/mocks.ts` on a 501/network failure, returning `{data, demo}` so the UI can honestly label demo-served content. When wiring a new page to the backend, follow this same try-real/fall-back-to-mock/return-`demo`-flag shape rather than calling `fetch` directly from components.

## Invariants — never break these

- **`llm/gemini.py` is the only file that calls the LLM API** (Anthropic Claude, despite the filename). All other modules call through `generate_structured()`.
- **Every extracted clause span must carry `page`, `char_start`, `char_end`.** Citations must be machine-verifiable by string comparison, not by LLM recall.
- **Severity comes from playbook rules; extraction confidence is a separate score.** They must never be blended into a single number.
- **Scoped refusal, not hallucination.** When a referenced document is missing, mark dependent clauses `UNEVALUABLE` and emit an Evidence Gap Report (`EvidenceGap` model). Do not estimate or infer what the missing document says.
- **Unimplemented = HTTP 501 or `NotImplementedError`.** Never return fake data from a stub (backend); on the frontend, fall back to labeled demo data via the services layer, never silent fake data.

## Key design decisions

- **Neo4j for the clause graph, not Postgres recursion** — override chains and blast-radius queries are multi-hop traversals; Cypher (`app/graph/queries.py`) is one line where SQL would be a recursive CTE.
- **FastAPI ↔ Celery split** — parsing and agent runs are long-lived; the API stays responsive while workers process in the background.
- **SQLite default, Postgres in production** — `config.py` switches with a single env var (`DATABASE_URL`); no call-site changes required.
- **NLI backend is swappable** — `NLI_BACKEND` env var picks `local` (DeBERTa via `app/services/nli.py`) or `claude` (routed through `llm/gemini.py`) for contradiction/entailment checks used in P3 alignment and P5 redline gating.
