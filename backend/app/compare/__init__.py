"""
P3: Cross-Document Alignment (MSA ↔ SOW) domain modules.

Module map:
  role_classifier.py      — classify_role() document role via filename/header/zeroshot
  candidate_pairer.py     — pair() cross-doc candidates via Qdrant P1 vectors
  completeness_gate.py    — check() exhibit-completeness gate (fail-closed)
  relationship_classifier.py — classify() NLI + lexical trigger → edge type
  priority_resolver.py    — resolve() deterministic priority rules
  msa_vs_sow.py           — CrossDocAligner.run() 5-stage orchestrator
"""
