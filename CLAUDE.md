# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

**LexGuard AI** — Enterprise Contract & SOW Risk Analyzer built for the Tech Mahindra CODE Hackathon (Challenge 4). A hybrid neuro-symbolic platform: deterministic graph algorithms for contract dependency reasoning + Gemini 2.5 Pro only where language understanding is genuinely required + human-in-the-loop review.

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

### Frontend (scaffolded, not yet implemented)

```bash
cd frontend
pnpm install
pnpm dev
pnpm lint && pnpm typecheck
```

### Infrastructure (Postgres · Redis · Qdrant · Neo4j · MinIO)

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis qdrant neo4j minio

# Full stack
docker compose -f infra/docker-compose.yml up --build
```

The backend boots with **zero running infrastructure** — SQLite is the default database, and Neo4j/Qdrant connections are lazy/optional. Use `.env` (copy from `backend/.env.example`) to enable production services.

## Architecture

### Layer diagram (strict — never skip two layers)

```
api/ → workflows/ → agents/ → domain modules (parser/ graph/ rag/ risk_engine/ compare/) → db/
```

### Module map

| Module | Role |
|---|---|
| `app/main.py` | `create_app()` factory, CORS, all 9 routers mounted under `/api/v1` |
| `app/config.py` | `Settings` via pydantic-settings; all env vars; `get_settings()` is the only source — never read `os.environ` directly |
| `app/constants.py` | Domain enums (`DocumentType`, `EdgeType`, `Severity`, `RiskCategory`, …) — single source of truth |
| `app/agents/supervisor.py` | Builds the LangGraph `StateGraph` topology: parse → graph_builder → retrieval → risk → compliance → contradiction → citation → redline → report |
| `app/agents/state.py` | `ReviewState` TypedDict shared by every agent |
| `app/agents/citation_agent.py` | **The grounding gate** — string-matches every LLM-quoted span against source char offsets; sets `verified=True`; rejects what doesn't match |
| `app/llm/gemini.py` | **The only file that calls the LLM API** — `generate_structured()` with a JSON schema |
| `app/graph/queries.py` | Canonical Cypher: `BLAST_RADIUS` (missing-exhibit refusal), `EXPORT_FAMILY_GRAPH` |
| `app/db/models.py` | ORM: `users`, `documents`, `clauses`, `findings`, `review_actions`, `audit_events` (hash-chained) |
| `app/schemas/` | Pydantic I/O contracts per domain (`clause.py`, `risk.py`, `report.py`, …) |
| `app/utils/helpers.py` | `chain_hash()` — SHA-256 audit ledger link |

### Implementation status

Most domain modules are scaffolded: signatures + docstrings exist, logic is `TODO`. Core infra (DB clients, ORM models, supervisor topology, all schemas, utils) is working. Unimplemented endpoints return **HTTP 501**, never fake data.

**Recommended implementation order** (each unlocks the next):
1. `parser/pdf_parser.py` → `section_parser.py` → `clause_extractor.py`
2. `graph/graph_builder.py` + `dependency.py` (cycles + blast radius)
3. `agents/citation_agent.py` (the grounding gate — no LLM needed)
4. `llm/gemini.py` + `agents/risk_agent.py` + `risk_engine/payment.py`
5. `compare/msa_vs_sow.py` + `contradiction_agent.py`
6. `redline_agent.py` + reports

## Invariants — never break these

- **`llm/gemini.py` is the only file that calls the Gemini API.** All other modules call through it.
- **Every extracted clause span must carry `page`, `char_start`, `char_end`.** Citations must be machine-verifiable by string comparison, not by LLM recall.
- **`Citation.verified` and `Finding.grounding_verified` are set exclusively by the grounding gate** (`citation_agent.py`). No agent may set these flags directly.
- **Severity comes from playbook rules; extraction confidence is a separate score.** They must never be blended into a single number.
- **Scoped refusal, not hallucination.** When a referenced document is missing, mark dependent clauses `UNEVALUABLE` and emit an Evidence Gap Report. Do not estimate or infer what the missing document says.
- **Unimplemented = HTTP 501 or `NotImplementedError`.** Never return fake data from a stub.

## Key design decisions

- **Neo4j for the clause graph, not Postgres recursion** — override chains and blast-radius queries are multi-hop traversals; Cypher is one line where SQL would be a recursive CTE.
- **FastAPI ↔ Celery split** — parsing and agent runs are long-lived; the API stays responsive and streams progress over WebSocket.
- **Clause-boundary chunking** — RAG chunks never split mid-clause, so every retrieved chunk maps 1:1 to a citable clause ID.
- **Qdrant retrieval scoped by graph neighborhood** — when analysing §9.2, search is pre-filtered to §9.2's dependency subgraph plus comparable clauses in sibling documents.
- **SQLite default, Postgres in production** — `config.py` switches with a single env var; no call-site changes required.
