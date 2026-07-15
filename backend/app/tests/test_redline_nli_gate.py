"""
Unit tests for P5 Stage 4: the NLI hard gate.

Covers: entailment above threshold + no contradiction -> VALIDATED;
below threshold (single-shot, no retries) -> REJECTED; contradiction vs.
a neighboring clause -> REJECTED; NLI service unavailable -> fail-closed
UNRESOLVED (never accepted).
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from app.agents.redline_agent import RedlineGenerator, _Candidate
from app.constants import RedlineStatus


def _settings(threshold=0.85):
    return SimpleNamespace(P5_NLI_THRESHOLD=threshold)


def _no_retry(_reason):
    return None


def test_entailment_above_threshold_no_contradiction_validates():
    gen = RedlineGenerator()
    candidate = _Candidate(operation="replace", original_text="90", revised_text="30")

    fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.95})
    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        status, validated, score = gen._gate(
            settings=_settings(),
            clause_text="Payment shall be net 90 days.",
            candidate=candidate,
            rule_statement="Payment terms must not exceed Net-30.",
            neighbor_texts=[],
            max_retries=0,
            synthesize_retry=_no_retry,
        )
    assert status == RedlineStatus.VALIDATED.value
    assert validated is True
    assert score == 0.95


def test_below_threshold_single_shot_rejects():
    gen = RedlineGenerator()
    candidate = _Candidate(operation="replace", original_text="90", revised_text="60")

    fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "entail", "score": 0.5})
    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        status, validated, score = gen._gate(
            settings=_settings(),
            clause_text="Payment shall be net 90 days.",
            candidate=candidate,
            rule_statement="Payment terms must not exceed Net-30.",
            neighbor_texts=[],
            max_retries=0,
            synthesize_retry=_no_retry,
        )
    assert status == RedlineStatus.REJECTED.value
    assert validated is False


def test_contradiction_with_neighbor_rejects():
    gen = RedlineGenerator()
    candidate = _Candidate(operation="replace", original_text="90", revised_text="30")

    def fake_nli_call(premise, hypothesis):
        if hypothesis == "Payment terms must not exceed Net-30.":
            return {"label": "entail", "score": 0.95}
        return {"label": "contradict", "score": 0.9}

    fake_nli = SimpleNamespace(nli=fake_nli_call)
    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        status, validated, score = gen._gate(
            settings=_settings(),
            clause_text="Payment shall be net 90 days.",
            candidate=candidate,
            rule_statement="Payment terms must not exceed Net-30.",
            neighbor_texts=["Invoices are due within 90 days of receipt."],
            max_retries=0,
            synthesize_retry=_no_retry,
        )
    assert status == RedlineStatus.REJECTED.value
    assert validated is False


def test_nli_service_unavailable_fails_closed_unresolved():
    gen = RedlineGenerator()
    candidate = _Candidate(operation="replace", original_text="90", revised_text="30")

    def raise_unavailable():
        raise RuntimeError("NLI backend down")

    with patch("app.agents.redline_agent.get_nli_service", side_effect=raise_unavailable):
        status, validated, score = gen._gate(
            settings=_settings(),
            clause_text="Payment shall be net 90 days.",
            candidate=candidate,
            rule_statement="Payment terms must not exceed Net-30.",
            neighbor_texts=[],
            max_retries=2,
            synthesize_retry=_no_retry,
        )
    assert status == RedlineStatus.UNRESOLVED.value
    assert validated is False
    assert score is None
