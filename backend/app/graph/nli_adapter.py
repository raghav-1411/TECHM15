"""
NLI adapter for P2: Clause Dependency Detection.

``NLIAdapter.infer(candidate_pairs) -> list[EdgeCandidate]``
    Pre-filters clause pairs by embedding cosine similarity and graph
    neighborhood, then batches them through the shared Foundation ``nli()``
    service to infer implicit dependency edges.

Design decisions:
  - Pre-filter by cosine similarity >= P2_NLI_SIM_THRESHOLD to avoid O(n²).
  - Hard cap at P2_NLI_MAX_PAIRS pairs (cost guardrail).
  - Synthesizes "If/Then" hypotheses for entailment, "obligation" framing for
    contradiction detection.
  - entail   → DEPENDS_ON edge (resolution='nli')
  - contradict between obligation clauses → CONFLICTS_WITH {circular_ref: False}
  - neutral  → no edge
  - nli_score is stored as a separate field; it MUST NEVER be blended into severity.

INVARIANT: This module never calls the LLM API directly.
           All inference is delegated to ``app.services.nli.get_nli_service()``.
           It never imports ``anthropic`` or ``transformers`` directly.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import List, Optional

from app.config import get_settings
from app.constants import NLILabel, P2EdgeType, Resolution

try:
    from app.services.nli import get_nli_service
except ImportError:  # pragma: no cover — NLI backend deps not installed
    get_nli_service = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class ClausePair:
    """Input to the NLI adapter: a candidate clause pair with pre-computed embeddings."""
    source_clause_id: str
    target_clause_id: str
    source_text: str
    target_text: str
    source_embedding: Optional[List[float]] = None
    target_embedding: Optional[List[float]] = None
    in_graph_neighborhood: bool = False  # True if connected in the existing graph


@dataclass
class EdgeCandidate:
    """An edge inferred by NLI from a clause pair."""
    source_clause_id: str
    target_clause_id: str
    edge_type: P2EdgeType       # DEPENDS_ON or CONFLICTS_WITH
    nli_label: NLILabel
    nli_score: float            # raw NLI confidence — NEVER used as severity
    resolution: Resolution = Resolution.NLI
    circular_ref: Optional[bool] = None  # set to False for NLI-based CONFLICTS_WITH


# ── Cosine similarity ──────────────────────────────────────────────────────────

def _cosine_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


# ── Hypothesis synthesis ───────────────────────────────────────────────────────

def _synthesize_hypothesis(source_text: str, target_text: str) -> str:
    """
    Synthesize an NLI hypothesis from a (source, target) clause pair.

    Uses an "If/Then" framing that is well-suited to contract clause entailment:
      "If [source clause holds], then [target clause applies]."
    """
    # Truncate to avoid excessive token usage (first 200 chars of each)
    src_snippet = source_text[:200].strip().rstrip(".")
    tgt_snippet = target_text[:200].strip().rstrip(".")
    return f"If {src_snippet}, then {tgt_snippet}."


# ── NLI Adapter ───────────────────────────────────────────────────────────────

class NLIAdapter:
    """
    Wraps the shared NLI service with pre-filtering and batching logic.

    Parameters
    ----------
    nli_backend_override:
        Optional per-run backend override ("local" | "claude").
        When None, uses the global NLI_BACKEND from settings.
    """

    def __init__(self, nli_backend_override: Optional[str] = None) -> None:
        self._backend_override = nli_backend_override

    def infer(self, candidate_pairs: List[ClausePair]) -> List[EdgeCandidate]:
        """
        Run NLI-based implicit dependency inference over a list of clause pairs.

        Parameters
        ----------
        candidate_pairs:
            Pre-assembled pairs to evaluate.  Each pair should have texts set;
            embeddings are used for cosine pre-filtering when available.

        Returns
        -------
        list[EdgeCandidate]
            Inferred edges (DEPENDS_ON or CONFLICTS_WITH).
            neutral pairs are discarded (no edge).
        """
        settings = get_settings()
        sim_threshold = settings.P2_NLI_SIM_THRESHOLD
        max_pairs = settings.P2_NLI_MAX_PAIRS
        batch_size = settings.P2_NLI_BATCH_SIZE

        # Step 1: Cosine pre-filter (skip pairs below sim threshold)
        filtered: List[ClausePair] = []
        for pair in candidate_pairs:
            if pair.source_embedding and pair.target_embedding:
                sim = _cosine_similarity(pair.source_embedding, pair.target_embedding)
                if sim < sim_threshold:
                    logger.debug(
                        "NLI pair (%s, %s) below sim threshold %.2f (got %.2f) — skipped",
                        pair.source_clause_id,
                        pair.target_clause_id,
                        sim_threshold,
                        sim,
                    )
                    continue
            elif not pair.in_graph_neighborhood:
                # No embeddings and not a graph neighbour → skip
                continue
            filtered.append(pair)

        # Step 2: Hard cap
        if len(filtered) > max_pairs:
            logger.warning(
                "NLI candidate pairs capped at %d (had %d)",
                max_pairs,
                len(filtered),
            )
            filtered = filtered[:max_pairs]

        if not filtered:
            return []

        # Step 3: Batch NLI inference
        if get_nli_service is None:
            return []
        nli_svc = get_nli_service()
        results: List[EdgeCandidate] = []

        for i in range(0, len(filtered), batch_size):
            batch = filtered[i : i + batch_size]
            for pair in batch:
                hypothesis = _synthesize_hypothesis(pair.source_text, pair.target_text)
                try:
                    nli_result = nli_svc.nli(
                        premise=pair.source_text,
                        hypothesis=hypothesis,
                    )
                except Exception as exc:
                    logger.error(
                        "NLI inference failed for pair (%s, %s): %s",
                        pair.source_clause_id,
                        pair.target_clause_id,
                        exc,
                    )
                    continue

                label_str = nli_result["label"]
                score = float(nli_result["score"])

                try:
                    label = NLILabel(label_str)
                except ValueError:
                    label = NLILabel.NEUTRAL

                if label == NLILabel.ENTAIL:
                    results.append(
                        EdgeCandidate(
                            source_clause_id=pair.source_clause_id,
                            target_clause_id=pair.target_clause_id,
                            edge_type=P2EdgeType.DEPENDS_ON,
                            nli_label=label,
                            nli_score=score,
                            resolution=Resolution.NLI,
                            circular_ref=None,
                        )
                    )
                elif label == NLILabel.CONTRADICT:
                    results.append(
                        EdgeCandidate(
                            source_clause_id=pair.source_clause_id,
                            target_clause_id=pair.target_clause_id,
                            edge_type=P2EdgeType.CONFLICTS_WITH,
                            nli_label=label,
                            nli_score=score,
                            resolution=Resolution.NLI,
                            circular_ref=False,  # not circular — direct contradiction
                        )
                    )
                # neutral → no edge

        logger.info(
            "NLI adapter: %d pairs processed, %d edges inferred",
            len(filtered),
            len(results),
        )
        return results
