# Pipeline Ideas

This document is the **canonical high-level specification** for the contract-intelligence system.
Each pipeline below is a **self-contained, semantically complete module**: it can be retrieved,
understood, and expanded in isolation, while remaining connected to the rest of the system through
explicitly documented dependencies and shared artifacts.

> Design principles: **high cohesion, low coupling, minimal redundancy, explicit ownership.**
> Every pipeline owns exactly one primary responsibility and exposes clear interfaces to the others.

---

## System Overview

The system ingests raw legal documents and progressively enriches them into a queryable
**contract knowledge graph** plus supporting **vector indices**, enabling clause understanding,
dependency reasoning, cross-document alignment, playbook compliance, and automated redlining.

### Execution Flow (Dependency Graph)

```
                     ┌───────────────────────────────────────────────┐
                     │  P1 · Clause Detection & Classification        │  (foundational)
                     │  raw docs → classified clauses + spans + graph │
                     └───────────────┬───────────────────────────────┘
                                     │ classified clauses (nodes)
                 ┌───────────────────┼─────────────────────────────┐
                 ▼                   ▼                             ▼
   ┌─────────────────────┐ ┌───────────────────────┐ ┌───────────────────────────┐
   │ P2 · Clause         │ │ P3 · Cross-Document   │ │ P4 · Legal Playbook       │
   │ Dependency Detection│ │ Alignment (MSA ↔ SOW) │ │ Alignment                 │
   └──────────┬──────────┘ └───────────┬───────────┘ └─────────────┬─────────────┘
              │ dependency DAG         │ alignment graph           │ deviations + risk
              └────────────────────────┴───────────────┬──────────┘
                                                        ▼
                                    ┌───────────────────────────────────┐
                                    │ P5 · Redline Suggestions          │
                                    │ (word-level insert/delete/replace)│
                                    └───────────────────────────────────┘
```

**Logical execution order:** `P1 → {P2, P3, P4} → P5`.
P1 is the foundation every other pipeline builds on. P2, P3, and P4 consume P1's clause nodes and
may run in parallel. P5 depends primarily on P4 (deviations) and secondarily on P1 (source spans).

---

## Shared Datasets & Foundations (Single Source of Truth)

Datasets and cross-cutting artifacts are defined **once** here. Individual pipelines reference these
entries by name rather than re-describing them, to avoid duplicated datasets and terminology.

### Datasets

| Dataset | Location | Role in System |
|---|---|---|
| **CUAD v1** | `cuad/CUAD_v1/` | 510 commercial contracts, 41 clause categories, SQuAD-2.0-style spans. Primary source for **clause span detection** and defined-term / obligation extraction. |
| **LEDGAR** | `ledgar/ledgar/` | SEC-filing provision texts labeled by provision type. Primary source for **clause-type classification** into a standardized taxonomy. |
| **ContractNLI** | `contract_nli/contract-nli/` | 607 NDAs, 17 hypotheses, entailment/contradiction/neutral labels **with evidence spans**. Primary source for **semantic reasoning**: entailment, contradiction, conditional/implicit dependencies. |
| **Unfair ToS** | `ledgar/unfair_tos/` | ToS clauses tagged by unfairness category. Source for **unfair / non-standard term screening**. |
| **LexGLUE auxiliary** | `ledgar/{case_hold,ecthr_a,ecthr_b,eurlex,scotus}/` | Additional legal-domain classification corpora used for **domain adaptation / pre-training** of shared embeddings and classifiers. |
| **Atticus Open Contracts** *(external)* | external resource | Real-world MSA–SOW document families used to construct **cross-document alignment pairs**. Optional but recommended for P3. |

### Shared Artifacts (produced once, reused everywhere)

- **Clause Store** — canonical normalized clauses with spans, metadata, and stable IDs. *Owned by P1.*
- **Legal Embeddings** — legal-domain sentence embeddings for every clause and playbook rule. *Owned by P1; reused by P2, P3, P4, P5.*
- **Vector Index** — ANN index over Legal Embeddings for semantic retrieval. *Owned by P1; queried by P3, P4, P5.*
- **Contract Knowledge Graph** — Neo4j graph accumulating every pipeline's relationship sets over a shared node space (`Document`, `Section`, `Clause`, `Taxonomy_Category`, `Playbook_Rule`, …). *Shared substrate; each pipeline writes its own edge types.*

### Shared Key Technologies

Legal-domain transformer embeddings (e.g., Legal-BERT / bge); ANN vector store (FAISS / Qdrant / pgvector);
Neo4j graph database; fine-tuned NLI model (e.g., DeBERTa on ContractNLI); LEDGAR-tuned clause classifier;
PDF/HTML layout parsing (pdfplumber / GROBID / LayoutLM); Claude (Opus 4.8) for generative reasoning and redline synthesis.

---

## P1 · Clause Detection and Classification

**Retrieval Tags:** `clause-extraction` `clause-classification` `LEDGAR` `CUAD` `span-detection` `taxonomy` `document-parsing` `foundational-pipeline`

### Purpose
Own the transformation of unstructured legal documents into a structured, classified **Clause Store**
and the seed layer of the Contract Knowledge Graph. This is the foundational pipeline; all others
depend on its outputs.

### Problem Statement
Raw contracts arrive as heterogeneous PDF/TXT/HTM files with no reliable clause boundaries or labels.
Downstream reasoning (dependencies, alignment, compliance, redlining) is impossible until clauses are
segmented, normalized, and mapped to a standardized legal taxonomy.

### Scope
- **Responsibilities:** document ingestion, layout parsing, clause boundary detection, normalization,
  multi-label clause classification, span + metadata capture, embedding generation, persistence.
- **Boundaries:** operates within a single document at a time.
- **Non-responsibilities:** inter-clause dependencies (→ P2), cross-document relationships (→ P3),
  compliance judgments (→ P4), edit generation (→ P5).

### Inputs
- Raw legal documents (PDF/TXT/HTM) from **CUAD**, **ContractNLI/raw**, and user uploads.
- Standardized taxonomy definitions (LEDGAR provision types + CUAD categories).

### Outputs
- Classified clauses with labels, spans, confidence scores, and metadata.
- **Legal Embeddings** and the **Vector Index** (foundational artifacts reused by all pipelines).
- Seed graph layer.

#### Graph Schema (owned edges)
- `(Document)-[:HAS_SECTION]->(Section)` — structural hierarchy of the raw document.
- `(Section)-[:CONTAINS_CLAUSE]->(Clause)` — links a parsed text block to its structural container.
- `(Clause)-[:CLASSIFIED_AS {confidence: float}]->(Taxonomy_Category)` — standardized legal labels (e.g., Indemnification, Termination).
- `(Clause)-[:CONTAINS_TABLE_DATA]->(Structured_Table)` — preserves tables (fees, SLAs) without losing context.

### Required Datasets
- **Primary:** LEDGAR (classification), CUAD (span detection).
- **Optional:** LexGLUE auxiliary corpora for classifier domain adaptation.

### Upstream Dependencies
- None — this is the entry point of the system.

### Downstream Dependencies
- **P2 (Clause Dependency Detection)** — consumes classified clause nodes and defined terms.
- **P3 (Cross-Document Alignment)** — consumes clause sets, embeddings, and the vector index.
- **P4 (Legal Playbook Alignment)** — consumes extracted clauses and embeddings.
- **P5 (Redline Suggestions)** — consumes original clause spans and source citations.

### Generated Artifacts
Clause Store (JSON), Legal Embeddings, Vector Index, seed Contract Knowledge Graph nodes/edges,
per-document `context.json` metadata.

### Key Technologies
PDF/HTML layout parsing (pdfplumber / GROBID / LayoutLM for tables); LEDGAR-tuned clause classifier;
legal-domain embeddings; Neo4j; ANN vector store.

### Success Criteria
- High clause-boundary precision/recall on held-out CUAD contracts.
- Multi-label classification F1 competitive with LEDGAR benchmarks.
- Every persisted clause carries a stable ID, span, ≥1 taxonomy label with confidence, and an embedding.

### Future Improvements
- Table-aware extraction via layout-language models.
- Active-learning loop for low-confidence clauses.
- Incremental re-indexing for document updates.

### Pipeline Architecture
```
raw documents (PDF/TXT/HTM)
  ↓  Stage 1 · Ingestion & format normalization
  ↓  Stage 2 · Layout parse & section segmentation
  ↓  Stage 3 · Clause boundary detection
  ↓  Stage 4 · Multi-label classification (LEDGAR/CUAD taxonomy) + span/metadata capture
  ↓  Stage 5 · Embedding generation
  ↓
Storage → Clause Store + Vector Index + Knowledge Graph (seed layer)
```

---

## P2 · Clause Dependency Detection

**Retrieval Tags:** `clause-dependencies` `dependency-graph` `DAG` `cross-references` `defined-terms` `ContractNLI` `conflict-detection` `circular-reference`

### Purpose
Own the discovery of logical, semantic, and legal **dependencies among clauses** within a contract
and across related documents, producing a dependency graph that governs interpretation and execution order.

### Problem Statement
Clauses are not independent: obligations are conditioned on other clauses, definitions propagate meaning,
cross-references bind sections together, and drafting loops or contradictions hide inside the text.
Without an explicit dependency structure, correct contract interpretation and downstream automation fail.

### Scope
- **Responsibilities:** explicit reference resolution, defined-term linking, implicit/conditional
  dependency inference, conflict and circular-reference detection, dependency-DAG assembly.
- **Boundaries:** reasons over already-classified clause nodes; intra- and inter-clause relationships.
- **Non-responsibilities:** producing clauses (→ P1); document-role/override semantics across whole
  documents (→ P3); compliance verdicts (→ P4).

### Inputs
- Classified clauses, defined terms, and cross-references from **P1**.
- ContractNLI-tuned reasoning model for entailment/contradiction judgments.

### Outputs
- A structured **dependency DAG**: prerequisite obligations, activating conditions, references,
  definitions, conflicts, and inheritance links.

#### Graph Schema (owned edges)
- `(Clause_A)-[:DEPENDS_ON]->(Clause_B)` — core DAG of prerequisite obligations.
- `(Clause)-[:EXPLICITLY_REFERENCES]->(Target_Section)` — internal cross-references (e.g., "subject to Section 4.2").
- `(Clause)-[:DEFINES_TERM]->(Legal_Entity/Term)` — localized definitions influencing meaning elsewhere.
- `(Clause_A)-[:CONFLICTS_WITH {circular_ref: boolean}]->(Clause_B)` — isolates drafting loops and hidden contradictions.

### Required Datasets
- **Primary:** ContractNLI (logical/conditional dependency reasoning), CUAD (defined terms, cross-references, obligations as nodes).

### Upstream Dependencies
- **P1** — provides the classified clause nodes and defined terms this pipeline links.

### Downstream Dependencies
- **P3 (Cross-Document Alignment)** — consumes intra-document dependencies to resolve inherited/overridden obligations across documents.
- **P4 (Legal Playbook Alignment)** — uses dependency context to assess conditional compliance.
- **P5 (Redline Suggestions)** — uses conflict/circular-reference flags to prioritize edits.

### Generated Artifacts
Dependency DAG (graph edges), conflict/circular-reference report, defined-term index.

### Key Technologies
ContractNLI-fine-tuned NLI model; rule-based reference resolver; graph cycle detection; Neo4j.

### Success Criteria
- Explicit cross-references resolved with high precision.
- Conditional/implicit dependencies inferred with strong agreement against annotated ContractNLI relationships.
- All circular references and direct contradictions surfaced for real-time flagging.

### Future Improvements
- Temporal dependency modeling (effective dates, sequencing).
- Confidence-weighted edges with explanation traces.
- Cross-document dependency extension co-designed with P3.

### Pipeline Architecture
```
classified clauses (from P1)
  ↓  Stage 1 · Load clauses + defined terms
  ↓  Stage 2 · Explicit reference resolution
  ↓  Stage 3 · Defined-term linking
  ↓  Stage 4 · NLI-based implicit/conditional dependency inference
  ↓  Stage 5 · Conflict & circular-reference detection → DAG assembly
  ↓
Storage → Dependency DAG in Knowledge Graph
```

---

## P3 · Cross-Document Alignment (MSA ↔ SOW)

**Retrieval Tags:** `cross-document-alignment` `MSA-SOW` `governing-clauses` `overrides` `amendments` `inter-document-graph` `semantic-matching` `Atticus-Open-Contracts`

### Purpose
Own the identification and alignment of semantically related clauses **across multiple documents**
(e.g., a Master Services Agreement and its Statements of Work), producing an inter-document alignment
graph that enables unified analysis across document boundaries.

### Problem Statement
Contract obligations rarely live in one document. SOWs inherit, override, or conflict with MSA terms;
exhibits and amendments modify base agreements. Analyzing a single document in isolation misses the
governing hierarchy and produces incorrect conclusions.

### Scope
- **Responsibilities:** document-role classification, cross-document candidate pairing, governing/override/
  amend/exhibit relationship classification, conflict resolution and priority assignment, alignment-graph assembly.
- **Boundaries:** relationships **between** documents in a related family.
- **Non-responsibilities:** clause extraction (→ P1); intra-document dependencies (→ P2); compliance (→ P4).

### Inputs
- Clause sets, **Legal Embeddings**, and the **Vector Index** from **P1**.
- Intra-document dependency context from **P2**.
- Related document families (Atticus Open Contracts; user-supplied MSA/SOW bundles).

### Outputs
- Structured **alignment graph / JSON** of inter-document relationships with authority hierarchy and priorities.

#### Graph Schema (owned edges)
- `(SOW_Clause)-[:GOVERNED_BY]->(MSA_Clause)` — authoritative hierarchy between documents.
- `(SOW_Clause)-[:OVERRIDES {priority: high}]->(MSA_Clause)` — "Notwithstanding Section X" override events.
- `(Document)-[:CONTAINS_EXHIBIT]->(Document)` — external document dependencies; ensures completeness before evaluation.
- `(Clause)-[:AMENDS]->(Clause)` — historical/sequential modifications across document versions.

### Required Datasets
- **Primary:** ContractNLI (entailment/contradiction for cross-clause relationships), CUAD (clause extraction and semantic understanding).
- **Optional:** Atticus Open Contracts (real MSA–SOW alignment pairs), LEDGAR (clause categorization to constrain candidate pairing).

### Upstream Dependencies
- **P1** — clause nodes, embeddings, vector index for candidate retrieval.
- **P2** — intra-document dependencies used to propagate inherited/overridden obligations.

### Downstream Dependencies
- **P4 (Legal Playbook Alignment)** — evaluates compliance using the resolved cross-document authority (the effective governing clause).
- **P5 (Redline Suggestions)** — targets edits at the correct governing/overriding clause.

### Generated Artifacts
Inter-document alignment graph, document-role labels, override/priority resolution report.

### Key Technologies
Embedding-based cross-document retrieval; ContractNLI-tuned relationship classifier; priority/conflict
resolution logic; Neo4j.

### Success Criteria
- Correct MSA/SOW/exhibit role classification.
- High-precision detection of governing, override, and amendment relationships.
- Completeness check: all referenced exhibits linked before evaluation proceeds.

### Future Improvements
- Version-lineage tracking across amendment chains.
- Multi-party, multi-tier document family support (framework → MSA → SOW → change order).

### Pipeline Architecture
```
clause sets (P1) + dependencies (P2)
  ↓  Stage 1 · Document-role classification (MSA / SOW / exhibit)
  ↓  Stage 2 · Cross-document candidate pairing (vector retrieval)
  ↓  Stage 3 · Relationship classification (GOVERNED_BY / OVERRIDES / AMENDS)
  ↓  Stage 4 · Conflict resolution & priority assignment
  ↓  Stage 5 · Alignment-graph assembly
  ↓
Storage → Inter-document Alignment Graph
```

---

## P4 · Legal Playbook Alignment

**Retrieval Tags:** `playbook-compliance` `deviation-analysis` `risk-assessment` `ContractNLI` `Unfair-ToS` `human-in-the-loop` `approval-routing` `compliance-report`

### Purpose
Own the comparison of contract clauses against an organization's **legal playbook**, producing a
clause-level compliance assessment with deviation analysis, risk tagging, and approval routing.

### Problem Statement
Organizations negotiate against internal standards, but manually checking every clause against the
playbook is slow and inconsistent. The system must retrieve the relevant rule, judge alignment,
quantify deviation risk, and route failures for review.

### Scope
- **Responsibilities:** playbook-rule retrieval, compliance classification (entail/contradict/neutral),
  deviation scoring and risk tagging, unfair-term screening, approval routing.
- **Boundaries:** evaluates clauses against playbook rules; does not author edits.
- **Non-responsibilities:** clause extraction (→ P1); generating redlines (→ P5).

### Inputs
- Extracted clauses and **Legal Embeddings** from **P1**.
- Resolved governing clauses from **P3** (evaluate the *effective* obligation, not a superseded one).
- Dependency context from **P2** (conditional compliance).
- The organization's **legal playbook** (rules + preferred language).

### Outputs
- Structured **compliance assessment**: clause-level status, deviation analysis, risk levels, supporting metadata.

#### Graph Schema (owned edges)
- `(Extracted_Clause)-[:COMPLIES_WITH {confidence: float}]->(Playbook_Rule)` — alignment with acceptable language.
- `(Extracted_Clause)-[:VIOLATES {risk_level: string}]->(Playbook_Rule)` — direct contradiction of a mandatory constraint.
- `(Extracted_Clause)-[:DEVIATES_FROM]->(Playbook_Rule)` — non-standard but potentially acceptable variation.
- `(Playbook_Rule)-[:REQUIRES_APPROVAL_FROM]->(Role/Entity)` — triggers human-in-the-loop workflows.

### Required Datasets
- **Primary:** ContractNLI (entail/contradict/neutral vs. playbook rule), CUAD (extract clauses/obligations to evaluate).
- **Optional:** Unfair ToS (flag unfavorable / non-standard / unfair terms that violate playbook constraints).

### Upstream Dependencies
- **P1** — extracted clauses + embeddings.
- **P3** — the effective governing clause across documents.
- **P2** — dependency context for conditional obligations.

### Downstream Dependencies
- **P5 (Redline Suggestions)** — consumes `VIOLATES` / `DEVIATES_FROM` findings and their fallback standards to generate edits.

### Generated Artifacts
Compliance report (structured JSON), risk-tagged deviation list, approval-routing tasks, compliance graph edges.

### Key Technologies
Playbook-rule embedding retrieval; ContractNLI-tuned compliance classifier; Unfair-ToS screener;
risk-scoring rules; workflow/approval routing; Neo4j.

### Success Criteria
- Correct retrieval of the governing playbook rule for each clause.
- Reliable compliance classification (compliant / deviating / violating) with calibrated confidence.
- All mandatory-constraint violations routed to the correct approver.

### Future Improvements
- Configurable, versioned playbooks per business unit.
- Learned risk scoring from historical negotiation outcomes.
- Explanation generation for each verdict.

### Pipeline Architecture
```
extracted clauses (P1) + governing clauses (P3) + dependencies (P2) + legal playbook
  ↓  Stage 1 · Playbook-rule retrieval (embedding match)
  ↓  Stage 2 · Compliance classification (NLI: entail / contradict / neutral)
  ↓  Stage 3 · Deviation scoring & risk tagging
  ↓  Stage 4 · Unfair-term screening (Unfair ToS)
  ↓  Stage 5 · Approval routing
  ↓
Storage → Compliance Report + Knowledge Graph edges
```

---

## P5 · Redline Suggestions (Word-Level Insertions & Deletions)

**Retrieval Tags:** `redlining` `track-changes` `word-level-edits` `insert-delete-replace` `playbook-fallback` `NLI-validation` `audit-trail` `CUAD` `ContractNLI`

### Purpose
Own the generation of precise, **word-level redline suggestions** (insert/delete/replace) that bring
non-compliant or deviating clauses into line with legal best practices and playbook standards, while
preserving clause structure and legal consistency.

### Problem Statement
Flagging a problem is not enough; negotiators need concrete, minimal, structurally faithful edits they
can accept or reject as track changes. Edits must actually satisfy the target policy without introducing
new contradictions.

### Scope
- **Responsibilities:** fallback-standard retrieval, word-level diff planning, redline generation,
  NLI validation of proposed edits, track-changes rendering, audit-trail persistence.
- **Boundaries:** operates on clauses already flagged by P4 (and located by P1/P3).
- **Non-responsibilities:** deciding *whether* a clause is non-compliant (→ P4); extraction (→ P1).

### Inputs
- `VIOLATES` / `DEVIATES_FROM` findings and fallback standards from **P4**.
- Original clause spans and source citations from **P1**.
- Governing/overriding target clause from **P3** (edit the right clause).

### Outputs
- Structured **redline operations** (insert/delete/replace) renderable as track changes or programmatic edits, with an auditable review trail.

#### Graph Schema (owned edges)
- `(Proposed_Redline)-[:MODIFIES {operation: "insert"|"delete"|"replace"}]->(Original_Clause)` — exact word-level operation on the source node.
- `(Proposed_Redline)-[:BASED_ON_FALLBACK]->(Playbook_Standard)` — connects the suggestion to the organizational standard that triggered it.
- `(Review_Action)-[:ACCEPTS | :REJECTS]->(Proposed_Redline)` — auditable human-review trail.
- `(Original_Clause)-[:HAS_SOURCE_CITATION {page: int, section: string}]->(Document)` — exact visual citation for the flagged text.

### Required Datasets
- **Primary:** CUAD (real-world baseline clauses and annotated spans requiring remediation), ContractNLI (validate that a redline entails the target policy without introducing contradictions).

### Upstream Dependencies
- **P4** — supplies the deviations/violations and their fallback standards (primary trigger).
- **P1** — supplies original clause text, spans, and source citations.
- **P3** — supplies the correct governing clause to edit in multi-document families.

### Downstream Dependencies
- None — terminal pipeline; outputs are consumed by end users / document editors and the audit log.

### Generated Artifacts
Redline operation set (structured JSON), track-changes document, human-review audit trail, source-citation links.

### Key Technologies
Claude (Opus 4.8) for redline synthesis; word-level diff/alignment; ContractNLI-tuned validation model;
track-changes rendering; Neo4j audit trail.

### Success Criteria
- Suggested edits are minimal, structurally faithful, and legally consistent.
- Every proposed redline validated by NLI to entail the target standard with no new contradiction.
- Full accept/reject audit trail and source citation captured for each suggestion.

### Future Improvements
- Style/tone matching to the host document.
- Batch redlining with cross-clause consistency guarantees.
- Learning from accept/reject history to improve suggestions.

### Pipeline Architecture
```
deviations + fallbacks (P4) + original spans (P1) + governing clause (P3)
  ↓  Stage 1 · Fallback-standard retrieval
  ↓  Stage 2 · Word-level diff planning
  ↓  Stage 3 · Redline generation (insert / delete / replace)
  ↓  Stage 4 · NLI validation (entails target policy, no new contradiction)
  ↓  Stage 5 · Track-changes rendering + review-trail persistence
  ↓
Storage → Redline operations + Audit Trail in Knowledge Graph
```

---

## Cross-Pipeline Relationship Summary

| Relationship | From → To | Nature |
|---|---|---|
| produces clauses for | P1 → P2, P3, P4, P5 | P1 is foundational; all consume its Clause Store. |
| shares embeddings / vector index with | P1 → P3, P4, P5 | Single Legal Embeddings + Vector Index reused. |
| provides dependency context to | P2 → P3, P4, P5 | Intra-document DAG informs alignment, compliance, edit priority. |
| resolves governing clause for | P3 → P4, P5 | Compliance and redlines target the *effective* obligation. |
| feeds deviations to | P4 → P5 | Violations/deviations + fallbacks trigger redlines. |
| writes to shared graph | P1, P2, P3, P4, P5 → Contract Knowledge Graph | Each owns distinct edge types over a shared node space. |

Shared-dataset relationships (single source of truth): **CUAD** underpins P1, P3, P5; **LEDGAR** underpins P1;
**ContractNLI** underpins P2, P3, P4, P5; **Unfair ToS** underpins P4; **Atticus Open Contracts** underpins P3.