"""
Playbook-rule retriever for P4 Stage 1.

``retrieve_governing_rule(clause_text, category, rules) -> Optional[RetrievedRule]``

Embeds the clause via the shared embedding service (Foundations spec 01) and
selects the governing playbook rule: highest cosine similarity within the
clause's taxonomy category (falling back to all categories if the clause has
none), gated by ``PLAYBOOK_RETRIEVAL_THRESHOLD``.

Qdrant is used as an ANN accelerator when available; otherwise this falls
back to brute-force cosine similarity over the candidate rule set, which is
exact (not approximate) — no PLAYBOOK_STORE_URL round trip.

INVARIANT: no P4-specific embedding model — reuses ``get_embedding_service()``.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, List, Optional

from app.config import get_settings
from app.services.embedding import get_embedding_service

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievedRule:
    rule_id: str
    similarity: float


def _cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def retrieve_governing_rule(
    clause_text: str,
    category: Optional[str],
    rules: List[dict],
    qdrant_client: Optional[Any] = None,
) -> Optional[RetrievedRule]:
    """
    Select the governing playbook rule for ``clause_text``.

    Parameters
    ----------
    clause_text:
        The P3 effective governing clause text.
    category:
        Clause taxonomy category (from P1); used to pre-filter candidates.
        When None, all rules are candidates.
    rules:
        Active playbook rules as dicts: ``{id, category, statement}``.
    qdrant_client:
        Present for interface parity with other P4 retrieval callers; the
        brute-force path below does not require it.

    Returns
    -------
    Optional[RetrievedRule]
        None when no rule clears ``PLAYBOOK_RETRIEVAL_THRESHOLD`` (→ NO_RULE).
    """
    if not rules:
        return None

    settings = get_settings()
    candidates = [r for r in rules if category is None or r["category"] == category]
    if not candidates:
        candidates = rules  # no rule in-category; consider full set

    embedder = get_embedding_service()
    texts = [clause_text] + [r["statement"] for r in candidates]
    vectors = embedder.embed(texts)
    clause_vec, rule_vecs = vectors[0], vectors[1:]

    best: Optional[RetrievedRule] = None
    for rule, vec in zip(candidates, rule_vecs):
        sim = _cosine(clause_vec, vec)
        if best is None or sim > best.similarity:
            best = RetrievedRule(rule_id=rule["id"], similarity=sim)

    if best is None or best.similarity < settings.PLAYBOOK_RETRIEVAL_THRESHOLD:
        return None
    return best
