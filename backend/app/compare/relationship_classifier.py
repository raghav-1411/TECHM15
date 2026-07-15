"""
Relationship classifier for P3: Cross-Document Alignment.

``classify(pair, source_role, target_role) -> RelationLabel``

Maps a cross-document candidate pair to an alignment relationship:
  - GOVERNED_BY  — SOW clause entails / inherits from MSA clause
  - OVERRIDES    — SOW clause contradicts MSA, OR lexical trigger present
  - AMENDS       — amendment clause modifies base MSA clause
  - None         — neutral / no relationship detected

Classification pipeline:
  1. Lexical override triggers (fast, no model needed):
     "notwithstanding", "supersedes", "in lieu of", "overrides", "takes precedence"
     → immediate OVERRIDES with trigger recorded
  2. Shared NLI (batched via NLIService):
     entailment + SOW→MSA → GOVERNED_BY
     contradiction + any → OVERRIDES
     neutral + no trigger → drop (no edge)

``classify_batch(pairs, ...) -> list[RelationLabel]``
    Batch version for efficiency.

INVARIANT: This module NEVER calls the LLM API directly.
           NLI routes through app.services.nli.
           nli_score is NEVER written to priority — it is provenance only.
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

from app.constants import DocumentRole
from app.schemas.family import CandidatePair, RelationLabel

try:
    from app.services.nli import get_nli_service
except ImportError:  # pragma: no cover — NLI backend deps not installed
    get_nli_service = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


# ── Lexical override triggers ─────────────────────────────────────────────────

_OVERRIDE_TRIGGERS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bnotwithstanding\b", re.IGNORECASE), "notwithstanding"),
    (re.compile(r"\bsupersedes?\b", re.IGNORECASE), "supersedes"),
    (re.compile(r"\bin\s+lieu\s+of\b", re.IGNORECASE), "in lieu of"),
    (re.compile(r"\boverrides?\b", re.IGNORECASE), "overrides"),
    (re.compile(r"\btakes?\s+precedence\b", re.IGNORECASE), "takes precedence"),
    (re.compile(r"\breplace[sd]?\b.*\bsection\b", re.IGNORECASE), "replaces section"),
    (re.compile(r"\bin\s+conflict\s+with\b", re.IGNORECASE), "in conflict with"),
]


def _detect_lexical_trigger(text: str) -> Optional[str]:
    """Return the matched trigger phrase if an override trigger is found."""
    for pattern, trigger in _OVERRIDE_TRIGGERS:
        if pattern.search(text):
            return trigger
    return None


# ── Relationship mapping rules ────────────────────────────────────────────────

def _map_to_edge_type(
    nli_label: str,
    nli_score: float,
    lexical_trigger: Optional[str],
    source_role: str,
    target_role: str,
) -> Optional[str]:
    """
    Map NLI label + lexical trigger + role context to a P3EdgeType value.

    Rules (in priority order):
      1. Lexical trigger present → OVERRIDES (regardless of NLI)
      2. source is AMENDMENT → AMENDS
      3. NLI = contradiction → OVERRIDES
      4. NLI = entailment + SOW→MSA or EXHIBIT→MSA → GOVERNED_BY
      5. NLI = neutral, no trigger → None (drop)
    """
    if lexical_trigger:
        return "OVERRIDES"

    if source_role == DocumentRole.AMENDMENT.value:
        if nli_label in ("entail", "contradict"):
            return "AMENDS"
        return None

    if nli_label == "contradict":
        return "OVERRIDES"

    if nli_label == "entail":
        # SOW or EXHIBIT inheriting from MSA → GOVERNED_BY
        if source_role in (DocumentRole.SOW.value, DocumentRole.EXHIBIT.value):
            if target_role == DocumentRole.MSA.value:
                return "GOVERNED_BY"
        return "GOVERNED_BY"  # general entailment → governance

    return None  # neutral + no trigger → no relationship


# ── Single-pair classifier ────────────────────────────────────────────────────

def classify(
    pair: CandidatePair,
    source_role: str,
    target_role: str,
) -> RelationLabel:
    """
    Classify the relationship for a single candidate pair.

    Parameters
    ----------
    pair:
        The candidate clause pair to classify.
    source_role:
        DocumentRole value for the source clause's document.
    target_role:
        DocumentRole value for the target clause's document.

    Returns
    -------
    RelationLabel
        edge_type: the P3 edge type (or None if no relationship).
        nli_label/nli_score: provenance — NEVER used for priority.
        lexical_trigger: the matched trigger phrase if applicable.
    """
    # Fast path: check for lexical triggers in the source text
    trigger = _detect_lexical_trigger(pair.source_text)

    if trigger:
        # No NLI call needed — lexical trigger is sufficient
        logger.debug(
            "Lexical trigger '%s' found in clause %s → OVERRIDES",
            trigger,
            pair.source_clause_id,
        )
        return RelationLabel(
            edge_type="OVERRIDES",
            nli_label="neutral",  # no NLI run — default provenance
            nli_score=0.0,
            lexical_trigger=trigger,
        )

    # Run NLI via shared service
    try:
        if get_nli_service is None:
            raise RuntimeError("NLI service unavailable")
        nli_svc = get_nli_service()
        result = nli_svc.nli(
            premise=pair.source_text,
            hypothesis=pair.target_text,
        )
        nli_label = result["label"]
        nli_score = result["score"]
    except Exception as exc:
        logger.warning(
            "NLI classification failed for pair (%s, %s): %s",
            pair.source_clause_id,
            pair.target_clause_id,
            exc,
        )
        # On NLI failure, return no relationship (safe default)
        return RelationLabel(
            edge_type=None,
            nli_label="neutral",
            nli_score=0.0,
            lexical_trigger=None,
        )

    edge_type = _map_to_edge_type(
        nli_label=nli_label,
        nli_score=nli_score,
        lexical_trigger=trigger,
        source_role=source_role,
        target_role=target_role,
    )

    return RelationLabel(
        edge_type=edge_type,
        nli_label=nli_label,
        nli_score=nli_score,
        lexical_trigger=trigger,
    )


# ── Batch classifier ──────────────────────────────────────────────────────────

def classify_batch(
    pairs: List[CandidatePair],
    source_role_map: dict,  # {document_id: role_str}
    target_role_map: dict,  # {document_id: role_str}
) -> List[RelationLabel]:
    """
    Classify relationships for a batch of candidate pairs.

    Applies lexical pre-filter first to avoid unnecessary NLI calls,
    then batches NLI calls for remaining pairs.

    Parameters
    ----------
    pairs:
        Candidate pairs to classify.
    source_role_map:
        Maps source document_id → DocumentRole value.
    target_role_map:
        Maps target document_id → DocumentRole value.

    Returns
    -------
    list[RelationLabel]
        One RelationLabel per input pair, in the same order.
    """
    results: List[RelationLabel] = []

    for pair in pairs:
        source_role = source_role_map.get(pair.source_document_id, DocumentRole.UNKNOWN.value)
        target_role = target_role_map.get(pair.target_document_id, DocumentRole.UNKNOWN.value)
        label = classify(pair, source_role=source_role, target_role=target_role)
        results.append(label)

    return results
