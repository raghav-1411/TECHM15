"""
Deterministic word-level diff planning for P5: Redline Suggestions (Stage 2).

``plan_word_diff(original, revised) -> list[DiffOp]``

INVARIANT: This module is purely deterministic (``difflib.SequenceMatcher``
LCS token alignment) — no LLM calls, no learned parameters. It produces the
*skeleton* that Stage 3 (LLM synthesis) is anchored to; it is not itself the
final proposed edit.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import List

from app.constants import RedlineOperation


@dataclass(frozen=True)
class DiffOp:
    operation: str  # RedlineOperation value
    original_text: str
    revised_text: str
    orig_start: int  # token index into the original tokenization
    orig_end: int
    revised_start: int
    revised_end: int


def _tokenize(text: str) -> List[str]:
    return text.split()


def plan_word_diff(original: str, revised: str) -> List[DiffOp]:
    """
    Compute the minimal insert/delete/replace skeleton between two texts,
    anchored to whitespace-token spans. Equal (unchanged) spans are omitted.
    Identical input yields an empty skeleton.
    """
    orig_tokens = _tokenize(original)
    rev_tokens = _tokenize(revised)

    matcher = difflib.SequenceMatcher(None, orig_tokens, rev_tokens, autojunk=False)
    ops: List[DiffOp] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            operation = RedlineOperation.REPLACE.value
        elif tag == "delete":
            operation = RedlineOperation.DELETE.value
        elif tag == "insert":
            operation = RedlineOperation.INSERT.value
        else:  # pragma: no cover - difflib never emits other tags
            continue

        ops.append(
            DiffOp(
                operation=operation,
                original_text=" ".join(orig_tokens[i1:i2]),
                revised_text=" ".join(rev_tokens[j1:j2]),
                orig_start=i1,
                orig_end=i2,
                revised_start=j1,
                revised_end=j2,
            )
        )

    return ops
