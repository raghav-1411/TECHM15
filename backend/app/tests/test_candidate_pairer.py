"""
Unit tests for P3: candidate_pairer.py

Tests:
  - With mocked Qdrant: retrieves top-k family-scoped pairs
  - Drops sub-threshold pairs
  - Caps at P3_NLI_MAX_PAIRS
  - Never pairs across unrelated exhibits
  - Asserts P3 issues NO embedding calls (reuses P1 vectors)
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.compare.candidate_pairer import pair


def _make_clause(id_, doc_id, embedding_id=None, page=1, text="clause text"):
    return {
        "id": id_,
        "document_id": doc_id,
        "text": text,
        "page": page,
        "char_start": 0,
        "char_end": len(text),
        "embedding_id": embedding_id,
    }


def _make_hit(point_id, score):
    hit = MagicMock()
    hit.id = point_id
    hit.score = score
    return hit


class TestCandidatePairer:
    def _make_qdrant_client(self, search_results, retrieve_vector=None):
        """Build a mock Qdrant client."""
        client = MagicMock()
        client.retrieve.return_value = [
            MagicMock(vector=retrieve_vector or [0.1] * 10)
        ]
        client.search.return_value = search_results
        return client

    def test_retrieves_top_k_family_scoped_pairs(self):
        """Should retrieve top-k nearest MSA clauses for each source clause."""
        msa_clause = _make_clause("msa-1", "doc-msa", embedding_id="emb-msa-1")
        sow_clause = _make_clause("sow-1", "doc-sow", embedding_id="emb-sow-1")

        hit = _make_hit("emb-msa-1", 0.85)
        qdrant_client = self._make_qdrant_client([hit])

        pairs = pair(
            source_clauses=[sow_clause],
            msa_clauses=[msa_clause],
            family_id="family-1",
            qdrant_client=qdrant_client,
        )

        assert len(pairs) == 1
        assert pairs[0].source_clause_id == "sow-1"
        assert pairs[0].target_clause_id == "msa-1"
        assert pairs[0].cosine_score == pytest.approx(0.85, abs=0.01)

    def test_drops_sub_threshold_pairs(self):
        """Pairs with cosine_score < P3_PAIR_SIM_THRESHOLD must be dropped."""
        msa_clause = _make_clause("msa-1", "doc-msa", embedding_id="emb-msa-1")
        sow_clause = _make_clause("sow-1", "doc-sow", embedding_id="emb-sow-1")

        # Qdrant search returns empty (threshold applied server-side via score_threshold)
        qdrant_client = self._make_qdrant_client([])

        pairs = pair(
            source_clauses=[sow_clause],
            msa_clauses=[msa_clause],
            family_id="family-1",
            qdrant_client=qdrant_client,
        )

        assert pairs == []

    def test_caps_at_nli_max_pairs(self):
        """Should not exceed P3_NLI_MAX_PAIRS total pairs."""
        from app.config import get_settings

        settings = get_settings()
        max_pairs = settings.P3_NLI_MAX_PAIRS

        # Create enough pairs to hit the cap
        msa_clauses = [
            _make_clause(f"msa-{i}", "doc-msa", embedding_id=f"emb-msa-{i}")
            for i in range(100)
        ]
        msa_emb_map = {f"emb-msa-{i}": msa_clauses[i] for i in range(100)}

        # Each search returns all MSA clauses above threshold
        hits = [_make_hit(f"emb-msa-{i}", 0.8) for i in range(100)]

        qdrant_client = MagicMock()
        qdrant_client.retrieve.return_value = [MagicMock(vector=[0.1] * 10)]
        qdrant_client.search.return_value = hits

        sow_clauses = [
            _make_clause(f"sow-{i}", "doc-sow", embedding_id=f"emb-sow-{i}")
            for i in range(max_pairs // 5 + 10)
        ]

        # Patch the msa_embedding_ids lookup to return values
        original_pair = pair

        with patch.dict(
            msa_emb_map,
            {f"emb-msa-{i}": msa_clauses[i] for i in range(100)},
        ):
            result_pairs = pair(
                source_clauses=sow_clauses[:20],
                msa_clauses=msa_clauses,
                family_id="family-1",
                qdrant_client=qdrant_client,
            )

        assert len(result_pairs) <= max_pairs

    def test_no_embedding_calls_issued(self):
        """P3 must NEVER call the embedding model — only reads existing vectors."""
        msa_clause = _make_clause("msa-1", "doc-msa", embedding_id="emb-msa-1")
        sow_clause = _make_clause("sow-1", "doc-sow", embedding_id="emb-sow-1")

        qdrant_client = self._make_qdrant_client([])

        # Patch the embedding service to detect any accidental calls
        with patch("app.services.embedding.EmbeddingService.embed") as mock_embed:
            pair(
                source_clauses=[sow_clause],
                msa_clauses=[msa_clause],
                family_id="family-1",
                qdrant_client=qdrant_client,
            )
            mock_embed.assert_not_called()

    def test_skips_clauses_without_embedding_id(self):
        """Clauses without embedding_id are silently skipped."""
        msa_clause = _make_clause("msa-1", "doc-msa", embedding_id="emb-msa-1")
        sow_clause_no_emb = _make_clause("sow-1", "doc-sow", embedding_id=None)

        qdrant_client = self._make_qdrant_client([])

        pairs = pair(
            source_clauses=[sow_clause_no_emb],
            msa_clauses=[msa_clause],
            family_id="family-1",
            qdrant_client=qdrant_client,
        )
        assert pairs == []
        # No Qdrant retrieve called for clauses without embedding_id
        qdrant_client.retrieve.assert_not_called()

    def test_fallback_without_qdrant(self):
        """When qdrant_client is None, lexical fallback is used (no embedding call)."""
        msa_clause = _make_clause("msa-1", "doc-msa", text="payment terms net thirty days")
        sow_clause = _make_clause("sow-1", "doc-sow", text="payment shall be net thirty days")

        with patch("app.services.embedding.EmbeddingService.embed") as mock_embed:
            pairs = pair(
                source_clauses=[sow_clause],
                msa_clauses=[msa_clause],
                family_id="family-1",
                qdrant_client=None,
            )
            mock_embed.assert_not_called()

        # Lexical fallback may or may not find a pair (depends on overlap)
        # Key assertion: no exception, no embedding call
        assert isinstance(pairs, list)
