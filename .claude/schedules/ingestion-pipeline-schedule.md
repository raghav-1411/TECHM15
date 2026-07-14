# Ingestion Pipeline — Implementation Schedule

> Generated from `ingestion_pipeline.md` on 2026-07-15.
> Execution model: **P1 → {P2, P3, P4} → P5**. P1 is foundational; P2/P3/P4 parallelize off it; P5 is terminal.
> Living checklist — tick boxes as work lands. `[Can be executed in parallel]` marks concurrent tasks.

---

## Dependency Chain (at a glance)

```
Infra (Neo4j + Vector store + Embeddings) + Datasets
        └──> P1 (Clause Detection & Classification)  [foundational]
                 ├──> P2 (Dependency Detection)   [Can be executed in parallel]
                 ├──> P3 (Cross-Document Alignment) [Can be executed in parallel]
                 └──> P4 (Playbook Alignment)      [Can be executed in parallel]
                          └──> P5 (Redline Suggestions)  [terminal]
```

Critical path: `Infra + Datasets → P1 → P4 → P5`.

---

## Phase 1 · Foundations (Infrastructure & Blockers)

Everything here blocks all pipeline logic. Do first.

- [ ] **Step 1 — Provision graph substrate.** Stand up **Neo4j** (shared Contract Knowledge Graph). `docker compose -f infra/docker-compose.yml up -d neo4j`.
- [ ] **Step 2 — Provision vector store.** Stand up the ANN index (Qdrant per infra, or FAISS/pgvector). `docker compose ... up -d qdrant`. *[Can be executed in parallel with Step 1]*
- [ ] **Step 3 — Acquire datasets on disk.** CUAD (`cuad/CUAD_v1/`), LEDGAR (`ledgar/ledgar/`), ContractNLI (`contract_nli/contract-nli/`), Unfair ToS (`ledgar/unfair_tos/`). *[Can be executed in parallel with Steps 1–2]*
- [ ] **Step 4 — Select & wire the legal embedding model** (Legal-BERT / bge). This is the shared artifact P1 owns and all reuse.
- [ ] **Step 5 — Fine-tune / load the NLI model** (DeBERTa on ContractNLI). Blocker for P2/P3/P4/P5 reasoning; can train in background while P1 is built.
- [ ] **Step 6 — Define shared graph schema & node space** (`Document`, `Section`, `Clause`, `Taxonomy_Category`, `Playbook_Rule`) and the Clause Store JSON contract with stable IDs.

---

## Phase 2 · Core Implementation (Primary Pipeline Logic)

### Step 7 — Build P1 · Clause Detection & Classification `[foundational — unblocks everything]`
- [ ] Stage 1 · Ingestion & format normalization (PDF/TXT/HTM).
- [ ] Stage 2 · Layout parse & section segmentation (pdfplumber / GROBID / LayoutLM).
- [ ] Stage 3 · Clause boundary detection.
- [ ] Stage 4 · Multi-label classification (LEDGAR/CUAD taxonomy) + **span/metadata capture** (`page`, `char_start`, `char_end`).
- [ ] Stage 5 · Embedding generation → **Legal Embeddings** + **Vector Index**.
- [ ] Persist Clause Store + seed Knowledge Graph edges (`HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS`, `CONTAINS_TABLE_DATA`).
- [ ] **Gate:** every persisted clause carries stable ID, span, ≥1 taxonomy label w/ confidence, and an embedding.

### The following three consume P1 and run concurrently:

### Step 8 — Build P2 · Clause Dependency Detection `[Can be executed in parallel with P3, P4]`
- [ ] Load clauses + defined terms → explicit reference resolution → defined-term linking.
- [ ] NLI-based implicit/conditional dependency inference.
- [ ] Conflict & circular-reference detection → DAG assembly.
- [ ] Write edges: `DEPENDS_ON`, `EXPLICITLY_REFERENCES`, `DEFINES_TERM`, `CONFLICTS_WITH {circular_ref}`.

### Step 9 — Build P3 · Cross-Document Alignment (MSA ↔ SOW) `[Can be executed in parallel with P2, P4]`
- [ ] Document-role classification (MSA / SOW / exhibit).
- [ ] Cross-document candidate pairing via vector retrieval; relationship classification.
- [ ] Conflict resolution & priority assignment → alignment-graph assembly.
- [ ] Write edges: `GOVERNED_BY`, `OVERRIDES {priority}`, `CONTAINS_EXHIBIT`, `AMENDS`.
- [ ] Consumes P2 dependency context for inherited/overridden obligations.

### Step 10 — Build P4 · Legal Playbook Alignment `[Can be executed in parallel with P2, P3]`
- [ ] Playbook-rule retrieval (embedding match) → compliance classification (entail/contradict/neutral).
- [ ] Deviation scoring & risk tagging; Unfair-ToS screening; approval routing.
- [ ] Write edges: `COMPLIES_WITH {confidence}`, `VIOLATES {risk_level}`, `DEVIATES_FROM`, `REQUIRES_APPROVAL_FROM`.
- [ ] Evaluate the **effective** governing clause from P3, not a superseded one.

---

## Phase 3 · Integration & Testing (Connecting pieces)

- [ ] **Step 11 — Build P5 · Redline Suggestions** (terminal). Fallback-standard retrieval → word-level diff planning → redline generation (insert/delete/replace) → **NLI validation** (entails target, no new contradiction) → track-changes render + audit trail. Edges: `MODIFIES {operation}`, `BASED_ON_FALLBACK`, `ACCEPTS`/`REJECTS`, `HAS_SOURCE_CITATION {page, section}`.
- [ ] **Step 12 — Wire the shared Knowledge Graph end-to-end** — confirm each pipeline writes only its owned edge types over the shared node space; no ownership collisions.
- [ ] **Step 13 — Cross-pipeline contract tests** — P1→P2/P3/P4 handoffs, P3→P4 governing-clause resolution, P4→P5 deviation/fallback handoff.
- [ ] **Step 14 — Scoped-refusal / completeness checks** — P3 exhibit-completeness gate before evaluation; missing-document handling.

---

## Phase 4 · Deployment & Validation

- [ ] **Step 15 — Success-criteria evaluation** against spec:
  - P1: clause-boundary P/R on held-out CUAD; multi-label F1 vs LEDGAR.
  - P2: cross-reference precision; conditional-dependency agreement vs ContractNLI.
  - P3: MSA/SOW/exhibit role accuracy; governing/override/amend precision.
  - P4: governing-rule retrieval accuracy; calibrated compliance confidence.
  - P5: minimal/faithful edits; NLI-validated; full accept/reject audit trail.
- [ ] **Step 16 — Human-in-the-loop review wiring** (P4 approval routing, P5 accept/reject audit).
- [ ] **Step 17 — Deploy full stack** (`docker compose ... up --build`) and validate end-to-end on a real MSA–SOW family.

---

### Parallelization summary
- Phase 1 Steps 1–3 run concurrently; Step 5 (NLI training) can run in background through Phase 2.
- Phase 2 Steps 8, 9, 10 (P2/P3/P4) are mutually parallel once P1 (Step 7) is done.
- P5 (Step 11) must wait on P4; graph wiring/tests follow.
