"""
Unit tests for P2: app/graph/nli_adapter.py

Coverage:
  - Entailment pair → DEPENDS_ON edge with nli_label=entail, nli_score set
  - Contradiction pair → CONFLICTS_WITH edge with circular_ref=False
  - nli_score never written to severity field
  - No direct Gemini/Claude/anthropic import in nli_adapter
  - Neutral pair → no edge
  - Pairs below cosine threshold → filtered out
"""
from __future__ import annotations

import importlib
import types
from typing import List
from unittest.mock import MagicMock, patch

import pytest

from app.constants import NLILabel, P2EdgeType, Resolution
from app.graph.nli_adapter import ClausePair, NLIAdapter, _cosine_similarity


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_pair(
    src_id: str,
    tgt_id: str,
    src_text: str = "Source clause text.",
    tgt_text: str = "Target clause text.",
    src_emb: List[float] | None = None,
    tgt_emb: List[float] | None = None,
    in_neighborhood: bool = True,
) -> ClausePair:
    return ClausePair(
        source_clause_id=src_id,
        target_clause_id=tgt_id,
        source_text=src_text,
        target_text=tgt_text,
        source_embedding=src_emb,
        target_embedding=tgt_emb,
        in_graph_neighborhood=in_neighborhood,
    )


def _mock_nli_result(label: str, score: float):
    return {"label": label, "score": score}


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestNLIAdapter:
    def _run_adapter_with_mock(self, pairs: List[ClausePair], nli_label: str, nli_score: float):
        mock_svc = MagicMock()
        mock_svc.nli.return_value = _mock_nli_result(nli_label, nli_score)

        with patch("app.graph.nli_adapter.get_nli_service", return_value=mock_svc):
            adapter = NLIAdapter()
            return adapter.infer(pairs)

    def test_entailment_produces_depends_on(self):
        pairs = [_make_pair("c7", "c5", in_neighborhood=True)]
        results = self._run_adapter_with_mock(pairs, "entail", 0.91)

        assert len(results) == 1
        r = results[0]
        assert r.edge_type == P2EdgeType.DEPENDS_ON
        assert r.nli_label == NLILabel.ENTAIL
        assert r.nli_score == pytest.approx(0.91)
        assert r.resolution == Resolution.NLI
        assert r.circular_ref is None  # DEPENDS_ON has no circular_ref

    def test_contradiction_produces_conflicts_with(self):
        """Retain-vs-delete contradiction → CONFLICTS_WITH {circular_ref: False}."""
        pairs = [
            _make_pair(
                "c9",
                "c9b",
                src_text="All data shall be retained for seven years.",
                tgt_text="Upon termination, Vendor shall immediately delete all data.",
                in_neighborhood=True,
            )
        ]
        results = self._run_adapter_with_mock(pairs, "contradict", 0.87)

        assert len(results) == 1
        r = results[0]
        assert r.edge_type == P2EdgeType.CONFLICTS_WITH
        assert r.nli_label == NLILabel.CONTRADICT
        assert r.nli_score == pytest.approx(0.87)
        assert r.circular_ref is False  # direct contradiction, not circular

    def test_neutral_produces_no_edge(self):
        pairs = [_make_pair("c1", "c2", in_neighborhood=True)]
        results = self._run_adapter_with_mock(pairs, "neutral", 0.55)
        assert results == []

    def test_nli_score_not_in_severity_field(self):
        """nli_score must remain on the EdgeCandidate, never on severity."""
        pairs = [_make_pair("c7", "c5", in_neighborhood=True)]
        results = self._run_adapter_with_mock(pairs, "entail", 0.91)

        r = results[0]
        # The EdgeCandidate dataclass has no 'severity' field
        assert not hasattr(r, "severity"), "EdgeCandidate must not have a severity field"
        # nli_score is preserved as a distinct attribute
        assert r.nli_score is not None

    def test_cosine_below_threshold_filtered(self):
        """Pairs with cosine similarity below threshold and no neighborhood hint → skipped."""
        # Low-similarity embeddings
        src_emb = [1.0, 0.0]
        tgt_emb = [0.0, 1.0]  # orthogonal → cosine = 0.0
        pairs = [
            _make_pair(
                "c1", "c2",
                src_emb=src_emb,
                tgt_emb=tgt_emb,
                in_neighborhood=False,
            )
        ]
        # Even if NLI would return entail, the pair should be filtered before NLI call
        mock_svc = MagicMock()
        mock_svc.nli.return_value = _mock_nli_result("entail", 0.99)

        with patch("app.graph.nli_adapter.get_nli_service", return_value=mock_svc):
            adapter = NLIAdapter()
            results = adapter.infer(pairs)

        # Filtered — NLI not called
        assert results == []
        mock_svc.nli.assert_not_called()

    def test_high_cosine_pair_not_filtered(self):
        """Pairs with cosine above threshold are passed to NLI."""
        # Parallel embeddings → cosine = 1.0
        emb = [1.0, 0.0]
        pairs = [
            _make_pair("c1", "c2", src_emb=emb, tgt_emb=emb, in_neighborhood=False)
        ]
        mock_svc = MagicMock()
        mock_svc.nli.return_value = _mock_nli_result("entail", 0.80)

        with patch("app.graph.nli_adapter.get_nli_service", return_value=mock_svc):
            adapter = NLIAdapter()
            results = adapter.infer(pairs)

        assert len(results) == 1

    def test_max_pairs_cap(self):
        """Hard cap on pairs processed."""
        # Create 600 pairs (> default max of 500)
        pairs = [
            _make_pair(f"c{i}", f"c{i+1}", in_neighborhood=True)
            for i in range(600)
        ]
        mock_svc = MagicMock()
        mock_svc.nli.return_value = _mock_nli_result("neutral", 0.5)

        with patch("app.graph.nli_adapter.get_nli_service", return_value=mock_svc):
            with patch("app.config.get_settings") as mock_settings:
                cfg = MagicMock()
                cfg.P2_NLI_SIM_THRESHOLD = 0.0
                cfg.P2_NLI_MAX_PAIRS = 500
                cfg.P2_NLI_BATCH_SIZE = 16
                mock_settings.return_value = cfg

                adapter = NLIAdapter()
                adapter.infer(pairs)

        # NLI called at most 500 times
        assert mock_svc.nli.call_count <= 500

    def test_no_anthropic_import_in_adapter(self):
        """nli_adapter.py must never directly import anthropic."""
        import ast
        import pathlib

        source = pathlib.Path("app/graph/nli_adapter.py").read_text()
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert "anthropic" not in alias.name, (
                            "nli_adapter.py must not import anthropic directly"
                        )
                elif isinstance(node, ast.ImportFrom):
                    assert node.module is None or "anthropic" not in node.module, (
                        "nli_adapter.py must not import from anthropic directly"
                    )

    def test_no_gemini_import_in_adapter(self):
        """nli_adapter.py must not call gemini directly."""
        import pathlib

        source = pathlib.Path("app/graph/nli_adapter.py").read_text()
        assert "from app.llm.gemini" not in source
        assert "import gemini" not in source


# ── Cosine similarity utility ─────────────────────────────────────────────────

class TestCosineSimilarity:
    def test_identical_vectors(self):
        v = [1.0, 2.0, 3.0]
        assert _cosine_similarity(v, v) == pytest.approx(1.0)

    def test_orthogonal_vectors(self):
        assert _cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)

    def test_zero_vector(self):
        assert _cosine_similarity([0.0, 0.0], [1.0, 2.0]) == 0.0
