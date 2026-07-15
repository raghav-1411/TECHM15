# Ingestion Pipeline — Implementation Schedule (Time-Constrained)

> Generated from `ingestion_pipeline.md` on 2026-07-15. **Re-scoped for time constraints.**
> **Hard constraint: NO fine-tuning, NO model training, NO long-running strategies.**
> Use only **pre-trained / zero-shot / off-the-shelf checkpoints and API-based** approaches.
> Execution model: **P1 → {P2, P3, P4} → P5**. P1 is foundational; P2/P3/P4 parallelize off it; P5 is terminal.
> Living checklist — tick boxes as work lands. `[Can be executed in parallel]` marks concurrent tasks.

---

## What changed vs. the original schedule

| Original (removed) | Replacement (no training) |
|---|---|
| Fine-tune DeBERTa NLI on ContractNLI | **Off-the-shelf zero-shot NLI checkpoint** (`MoritzLaurer/DeBERTa-v3-*-mnli-fever-anli` or `cross-encoder/nli-deberta-v3-base`) **or Claude API** for entail/contradict/neutral |
| Domain-adapt / pre-train legal embeddings | **Load pre-trained embeddings as-is** (`BAAI/bge-*` or `nlpaueb/legal-bert-base-uncased`) via `sentence-transformers` |
| Train LEDGAR-tuned clause classifier | **Zero-shot multi-label classification** against the taxonomy (zero-shot NLI head **or** Claude structured output) |
| LexGLUE auxiliary pre-training / domain adaptation | **Dropped** (was training-only) |

**Consequence:** no model artifact sits on the critical path anymore. P1 waits only on infra + datasets + a one-time checkpoint download.

---

## Dependency Chain (at a glance)

```
Infra (Neo4j + Vector store) + Datasets + Pre-trained checkpoints (download only)
        └──> P1 (Clause Detection & Classification — zero-shot)  [foundational]
                 ├──> P2 (Dependency Detection)   [Can be executed in parallel]
                 ├──> P3 (Cross-Document Alignment) [Can be executed in parallel]
                 └──> P4 (Playbook Alignment)      [Can be executed in parallel]
                          └──> P5 (Redline Suggestions)  [terminal]
```

Critical path: `Infra + Datasets + Checkpoint download → P1 → P4 → P5`.

---

## Phase 1 · Foundations (Infrastructure & Blockers)

Everything here blocks all pipeline logic. Do first. **No training — provisioning and downloads only.**

- [ ] **Step 1 — Provision graph substrate.** Stand up **Neo4j** (shared Contract Knowledge Graph). `docker compose -f infra/docker-compose.yml up -d neo4j`.
- [ ] **Step 2 — Provision vector store.** Stand up the ANN index (Qdrant per infra, or FAISS/pgvector). `docker compose ... up -d qdrant`. *[Can be executed in parallel with Step 1]*
- [ ] **Step 3 — Acquire datasets on disk.** CUAD (`cuad/CUAD_v1/`), LEDGAR (`ledgar/ledgar/`), ContractNLI (`contract_nli/contract-nli/`), Unfair ToS (`ledgar/unfair_tos/`). *[Can be executed in parallel with Steps 1–2]*
- [ ] **Step 4 — Load the pre-trained embedding model (no training).** `sentence-transformers` with `BAAI/bge-large-en-v1.5` **or** `nlpaueb/legal-bert-base-uncased`. Download once, wrap in an `embed(texts) -> vectors` service. This is the shared artifact P1 owns and all reuse. *[Can be executed in parallel with Steps 1–3]*
- [ ] **Step 5 — Wire the off-the-shelf NLI provider (no training).** Pick ONE and expose a single `nli(premise, hypothesis) -> {entail|contradict|neutral, score}` interface: (a) pre-trained zero-shot checkpoint (`MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli`), or (b) **Claude API** call with a structured schema. Shared by P2/P3/P4/P5 reasoning. *[Can be executed in parallel — just a download/API-key, not a blocker]*
- [ ] **Step 6 — Define shared graph schema & node space** (`Document`, `Section`, `Clause`, `Taxonomy_Category`, `Playbook_Rule`) and the Clause Store JSON contract with stable IDs, spans (`page`, `char_start`, `char_end`), and confidence fields.

---

## Phase 2 · Core Implementation (Primary Pipeline Logic)

### Step 7 — Build P1 · Clause Detection & Classification `[foundational — unblocks everything]`
- [ ] Stage 1 · Ingestion & format normalization (PDF/TXT/HTM).
- [ ] Stage 2 · Layout parse & section segmentation (**pdfplumber / PyMuPDF only — no LayoutLM training**).
- [ ] Stage 3 · Clause boundary detection (rule/heuristic-driven on the recovered section tree).
- [ ] Stage 4 · **Zero-shot** multi-label classification (LEDGAR/CUAD taxonomy via zero-shot NLI head **or** Claude structured output) + **span/metadata capture** (`page`, `char_start`, `char_end`).
- [ ] Stage 5 · Embedding generation with the pre-trained model from Step 4 → **Legal Embeddings** + **Vector Index**.
- [ ] Persist Clause Store + seed Knowledge Graph edges (`HAS_SECTION`, `CONTAINS_CLAUSE`, `CLASSIFIED_AS`, `CONTAINS_TABLE_DATA`).
- [ ] **Gate:** every persisted clause carries stable ID, span, ≥1 taxonomy label w/ confidence, and an embedding.

### The following three consume P1 and run concurrently:

### Step 8 — Build P2 · Clause Dependency Detection `[Can be executed in parallel with P3, P4]`
- [ ] Load clauses + defined terms → **rule-based** explicit reference resolution → defined-term linking.
- [ ] **Off-the-shelf NLI** (Step 5) for implicit/conditional dependency inference — no training.
- [ ] Conflict & circular-reference detection → DAG assembly (deterministic graph cycle detection).
- [ ] Write edges: `DEPENDS_ON`, `EXPLICITLY_REFERENCES`, `DEFINES_TERM`, `CONFLICTS_WITH {circular_ref}`.

### Step 9 — Build P3 · Cross-Document Alignment (MSA ↔ SOW) `[Can be executed in parallel with P2, P4]`
- [ ] Document-role classification (MSA / SOW / exhibit) via **zero-shot / heuristic** (filename + header cues + zero-shot label).
- [ ] Cross-document candidate pairing via **pre-trained embedding** vector retrieval; relationship classification via **off-the-shelf NLI**.
- [ ] Conflict resolution & priority assignment → alignment-graph assembly.
- [ ] Write edges: `GOVERNED_BY`, `OVERRIDES {priority}`, `CONTAINS_EXHIBIT`, `AMENDS`.
- [ ] Consumes P2 dependency context for inherited/overridden obligations.

### Step 10 — Build P4 · Legal Playbook Alignment `[Can be executed in parallel with P2, P3]`
- [ ] Playbook-rule retrieval (**pre-trained embedding** match) → compliance classification (**off-the-shelf NLI**: entail/contradict/neutral).
- [ ] Deviation scoring & risk tagging (**deterministic rules**, not learned); Unfair-ToS screening via **zero-shot** labels; approval routing.
- [ ] Write edges: `COMPLIES_WITH {confidence}`, `VIOLATES {risk_level}`, `DEVIATES_FROM`, `REQUIRES_APPROVAL_FROM`.
- [ ] Evaluate the **effective** governing clause from P3, not a superseded one.

---

## Phase 3 · Integration & Testing (Connecting pieces)

- [ ] **Step 11 — Build P5 · Redline Suggestions** (terminal). Fallback-standard retrieval → word-level diff planning → **Claude (Opus 4.8) API** redline generation (insert/delete/replace) → **off-the-shelf NLI validation** (entails target, no new contradiction) → track-changes render + audit trail. Edges: `MODIFIES {operation}`, `BASED_ON_FALLBACK`, `ACCEPTS`/`REJECTS`, `HAS_SOURCE_CITATION {page, section}`.
- [ ] **Step 12 — Wire the shared Knowledge Graph end-to-end** — confirm each pipeline writes only its owned edge types over the shared node space; no ownership collisions.
- [ ] **Step 13 — Cross-pipeline contract tests** — P1→P2/P3/P4 handoffs, P3→P4 governing-clause resolution, P4→P5 deviation/fallback handoff.
- [ ] **Step 14 — Scoped-refusal / completeness checks** — P3 exhibit-completeness gate before evaluation; missing-document handling.

---

## Phase 4 · Deployment & Validation

- [ ] **Step 15 — Success-criteria evaluation** against spec (**inference-only, no retraining**):
  - P1: clause-boundary P/R on held-out CUAD; zero-shot multi-label F1 vs LEDGAR labels (report as-is baseline).
  - P2: cross-reference precision; conditional-dependency agreement vs ContractNLI using the off-the-shelf NLI.
  - P3: MSA/SOW/exhibit role accuracy; governing/override/amend precision.
  - P4: governing-rule retrieval accuracy; compliance-classification agreement (report raw confidence — no calibration training).
  - P5: minimal/faithful edits; NLI-validated; full accept/reject audit trail.
- [ ] **Step 16 — Human-in-the-loop review wiring** (P4 approval routing, P5 accept/reject audit).
- [ ] **Step 17 — Deploy full stack** (`docker compose ... up --build`) and validate end-to-end on a real MSA–SOW family.

---

### Parallelization summary
- Phase 1 Steps 1–5 run concurrently (provisioning + one-time checkpoint downloads / API-key wiring). **No background training job exists anymore.**
- Phase 2 Steps 8, 9, 10 (P2/P3/P4) are mutually parallel once P1 (Step 7) is done.
- P5 (Step 11) must wait on P4; graph wiring/tests follow.

### Zero-training guardrails (apply to every step)
- No `.fit()` / `Trainer.train()` / LoRA / PEFT / distillation runs.
- Every model is either a **downloaded pre-trained checkpoint used at inference** or a **hosted API call**.
- Any accuracy gap is accepted as the zero-shot baseline and noted in Step 15 — not closed by training.