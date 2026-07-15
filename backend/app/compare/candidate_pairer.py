"""
Candidate pairer for P3: Cross-Document Alignment.

``pair(source_clauses, msa_clauses, family_id, qdrant_client) -> list[CandidatePair]``

Retrieves cross-document clause pairs using P1 embedding vectors stored in Qdrant.
NEVER re-embeds — reuses the vectors written during P1 ingestion.

Pre-filter:
  - Only retrieves vectors scoped to the family (MSA document set)
  - Drops pairs with cosine similarity < P3_PAIR_SIM_THRESHOLD
  - Caps total pairs at P3_NLI_MAX_PAIRS

INVARIANT: This module NEVER calls the LLM API or embedding model.
           It only reads existing vectors from Qdrant.
"""
from __future__ import annotations

import logging
from typing import Any, List, Optional

from app.config import get_settings
from app.schemas.family import CandidatePair

logger = logging.getLogger(__name__)


def pair(
    source_clauses: List[dict],
    msa_clauses: List[dict],
    family_id: str,
    qdrant_client: Optional[Any] = None,
) -> List[CandidatePair]:
    """
    Build cross-document candidate pairs for NLI classification.

    For each source clause (SOW/exhibit/amendment), retrieve the top-k
    nearest MSA clauses using their P1 embedding vectors.

    Parameters
    ----------
    source_clauses:
        Clauses from SOW, exhibit, or amendment documents.
        Each dict must have: id, document_id, text, page, char_start, char_end,
        embedding_id (the Qdrant point ID).
    msa_clauses:
        Clauses from the governing MSA document(s).
        Same field requirements as source_clauses.
    family_id:
        Family identifier (used for logging/scoping).
    qdrant_client:
        Active Qdrant client, or None if Qdrant is disabled.

    Returns
    -------
    list[CandidatePair]
        Pairs pre-filtered to >= P3_PAIR_SIM_THRESHOLD, capped at P3_NLI_MAX_PAIRS.
    """
    settings = get_settings()
    pairs: List[CandidatePair] = []

    if not qdrant_client:
        logger.warning(
            "Qdrant client unavailable; falling back to lexical candidate pairing for family %s",
            family_id,
        )
        # Fallback: pair without cosine pre-filter (will be limited by NLI_MAX_PAIRS)
        return _lexical_fallback(source_clauses, msa_clauses, settings)

    # Build an index of MSA clause embedding_ids for retrieval
    msa_embedding_ids = {
        c["embedding_id"]: c
        for c in msa_clauses
        if c.get("embedding_id")
    }
    msa_doc_ids = {c["document_id"] for c in msa_clauses}

    for src_clause in source_clauses:
        if len(pairs) >= settings.P3_NLI_MAX_PAIRS:
            logger.debug(
                "P3_NLI_MAX_PAIRS=%d reached for family %s; stopping candidate pairing",
                settings.P3_NLI_MAX_PAIRS,
                family_id,
            )
            break

        src_embedding_id = src_clause.get("embedding_id")
        if not src_embedding_id:
            logger.debug("Clause %s has no embedding_id; skipping", src_clause["id"])
            continue

        # Retrieve the vector for this source clause, then search for nearest MSA clauses
        try:
            # Get the stored vector for the source clause
            point_data = qdrant_client.retrieve(
                collection_name=settings.QDRANT_COLLECTION,
                ids=[src_embedding_id],
                with_vectors=True,
            )
            if not point_data:
                continue

            src_vector = point_data[0].vector
            if src_vector is None:
                continue

            # Search Qdrant for nearest MSA clauses within the family scope
            search_results = qdrant_client.search(
                collection_name=settings.QDRANT_COLLECTION,
                query_vector=src_vector,
                limit=settings.P3_CANDIDATE_TOP_K,
                score_threshold=settings.P3_PAIR_SIM_THRESHOLD,
                query_filter={
                    "must": [
                        {
                            "key": "document_id",
                            "match": {"any": list(msa_doc_ids)},
                        }
                    ]
                },
            )

            for hit in search_results:
                tgt_embedding_id = str(hit.id)
                tgt_clause = msa_embedding_ids.get(tgt_embedding_id)
                if tgt_clause is None:
                    continue

                pairs.append(
                    CandidatePair(
                        source_clause_id=src_clause["id"],
                        source_document_id=src_clause["document_id"],
                        source_text=src_clause["text"],
                        source_page=src_clause["page"],
                        source_char_start=src_clause["char_start"],
                        source_char_end=src_clause["char_end"],
                        target_clause_id=tgt_clause["id"],
                        target_document_id=tgt_clause["document_id"],
                        target_text=tgt_clause["text"],
                        target_page=tgt_clause["page"],
                        target_char_start=tgt_clause["char_start"],
                        target_char_end=tgt_clause["char_end"],
                        cosine_score=float(hit.score),
                    )
                )

                if len(pairs) >= settings.P3_NLI_MAX_PAIRS:
                    break

        except Exception as exc:
            logger.warning(
                "Qdrant search failed for clause %s: %s; skipping",
                src_clause["id"],
                exc,
            )
            continue

    logger.info(
        "Candidate pairing complete for family %s: %d pairs from %d source clauses",
        family_id,
        len(pairs),
        len(source_clauses),
    )
    return pairs


def _lexical_fallback(
    source_clauses: List[dict],
    msa_clauses: List[dict],
    settings: Any,
) -> List[CandidatePair]:
    """
    Fallback candidate pairing when Qdrant is unavailable.

    Uses shared-word overlap as a crude similarity proxy.
    Pairs are assigned a nominal cosine_score of 0.0 to indicate
    they are unverified by vector similarity.

    This is intentionally conservative — we would rather have fewer
    (but citable) pairs than hallucinate similarity scores.
    """
    pairs: List[CandidatePair] = []

    for src in source_clauses:
        if len(pairs) >= settings.P3_NLI_MAX_PAIRS:
            break
        src_words = set(src["text"].lower().split())
        for tgt in msa_clauses:
            if len(pairs) >= settings.P3_NLI_MAX_PAIRS:
                break
            tgt_words = set(tgt["text"].lower().split())
            overlap = len(src_words & tgt_words)
            denom = max(len(src_words | tgt_words), 1)
            jaccard = overlap / denom
            if jaccard >= 0.1:  # minimal threshold for lexical fallback
                pairs.append(
                    CandidatePair(
                        source_clause_id=src["id"],
                        source_document_id=src["document_id"],
                        source_text=src["text"],
                        source_page=src["page"],
                        source_char_start=src["char_start"],
                        source_char_end=src["char_end"],
                        target_clause_id=tgt["id"],
                        target_document_id=tgt["document_id"],
                        target_text=tgt["text"],
                        target_page=tgt["page"],
                        target_char_start=tgt["char_start"],
                        target_char_end=tgt["char_end"],
                        cosine_score=0.0,  # no vector similarity available
                    )
                )

    logger.info("Lexical fallback pairing: %d pairs", len(pairs))
    return pairs
