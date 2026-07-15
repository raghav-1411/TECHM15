"""
Unfair-ToS screener for P4 Stage 4.

``screen(clause_text) -> list[str]``

Independent zero-shot screen over the Unfair ToS label set (LEDGAR
``unfair_tos``).  Runs regardless of Stage 1 retrieval outcome — flags unfair
terms even where the playbook has no explicit rule (``NO_RULE``).

INVARIANT: uses the shared NLI service only (no P4-specific model, no direct
LLM import).
"""
from __future__ import annotations

import logging
from typing import List

from app.constants import NLILabel
from app.services.nli import get_nli_service

logger = logging.getLogger(__name__)

# LEDGAR unfair_tos category set
UNFAIR_TOS_LABELS: List[str] = [
    "Limitation of liability",
    "Unilateral termination",
    "Unilateral change",
    "Content removal",
    "Contract by using",
    "Choice of law",
    "Jurisdiction",
    "Arbitration",
]

_ENTAIL_SCORE_FLOOR = 0.60


def screen(clause_text: str) -> List[str]:
    """
    Zero-shot screen ``clause_text`` against each unfair-ToS label.

    Returns
    -------
    list[str]
        Labels the shared NLI service judges as entailed (score >= floor).
        Empty list when nothing is flagged.
    """
    nli = get_nli_service()
    flagged: List[str] = []
    for label in UNFAIR_TOS_LABELS:
        hypothesis = f"This clause contains an unfair term: {label.lower()}."
        result = nli.nli(premise=clause_text, hypothesis=hypothesis)
        if result["label"] == NLILabel.ENTAIL.value and result["score"] >= _ENTAIL_SCORE_FLOOR:
            flagged.append(label)
    return flagged
