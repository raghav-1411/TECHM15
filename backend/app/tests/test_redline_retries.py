"""
Unit tests for P5 Stage 4 bounded retry behavior: first attempt fails NLI,
second (regenerated) attempt passes -> VALIDATED within max_retries;
exhausted retries with no convergence -> UNRESOLVED.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from app.agents.redline_agent import RedlineGenerator, _Candidate
from app.constants import RedlineStatus


def _settings(threshold=0.85):
    return SimpleNamespace(P5_NLI_THRESHOLD=threshold)


def test_second_attempt_passes_within_max_retries():
    gen = RedlineGenerator()
    first_candidate = _Candidate(operation="replace", original_text="90", revised_text="60")
    second_candidate = _Candidate(operation="replace", original_text="90", revised_text="30")

    calls = {"n": 0}

    def fake_nli_call(premise, hypothesis):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"label": "neutral", "score": 0.4}
        return {"label": "entail", "score": 0.9}

    fake_nli = SimpleNamespace(nli=fake_nli_call)
    retried = {"called": False}

    def synthesize_retry(reason):
        retried["called"] = True
        return [second_candidate]

    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        status, validated, score = gen._gate(
            settings=_settings(),
            clause_text="Payment shall be net 90 days.",
            candidate=first_candidate,
            rule_statement="Payment terms must not exceed Net-30.",
            neighbor_texts=[],
            max_retries=2,
            synthesize_retry=synthesize_retry,
        )
    assert status == RedlineStatus.VALIDATED.value
    assert validated is True
    assert retried["called"] is True


def test_exhausted_retries_never_converge_yields_unresolved():
    gen = RedlineGenerator()
    candidate = _Candidate(operation="replace", original_text="90", revised_text="60")

    fake_nli = SimpleNamespace(nli=lambda premise, hypothesis: {"label": "neutral", "score": 0.3})

    def synthesize_retry(reason):
        return [candidate]  # keeps failing every time

    with patch("app.agents.redline_agent.get_nli_service", return_value=fake_nli):
        status, validated, score = gen._gate(
            settings=_settings(),
            clause_text="Payment shall be net 90 days.",
            candidate=candidate,
            rule_statement="Payment terms must not exceed Net-30.",
            neighbor_texts=[],
            max_retries=2,
            synthesize_retry=synthesize_retry,
        )
    assert status == RedlineStatus.UNRESOLVED.value
    assert validated is False
