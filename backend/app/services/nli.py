"""
NLI (Natural Language Inference) service for LexGuard AI.

``NLIService.nli(premise, hypothesis)`` returns ``{label, score}`` with a
uniform output surface regardless of which backend is selected.

Backends:
  - ``local``  — zero-shot transformers pipeline (MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli)
  - ``claude`` — structured JSON output via a single call to ``app.llm.gemini``

Selected by the ``NLI_BACKEND`` env var.  Default is ``"local"`` so
confidential clause text never leaves the on-premise environment.

INVARIANT: ``app.llm.gemini`` is the ONLY module that calls the Anthropic API.
This module delegates to it — it never imports ``anthropic`` directly.
"""
from __future__ import annotations

import logging
from typing import Literal, TypedDict

from app.config import get_settings
from app.constants import NLILabel
from app.services.embedding import ModelUnavailable

logger = logging.getLogger(__name__)


class NLIResult(TypedDict):
    label: str   # NLILabel value: "entail" | "contradict" | "neutral"
    score: float  # confidence in [0.0, 1.0]


# ── Local backend ─────────────────────────────────────────────────────────────

class LocalNLIBackend:
    """
    Zero-shot NLI using a local HuggingFace transformers pipeline.

    The hypothesis-labels mapping follows the standard MNLI convention:
      "entailment" → NLILabel.ENTAIL
      "contradiction" → NLILabel.CONTRADICT
      "neutral" → NLILabel.NEUTRAL
    """

    _LABEL_MAP = {
        "entailment": NLILabel.ENTAIL.value,
        "contradiction": NLILabel.CONTRADICT.value,
        "neutral": NLILabel.NEUTRAL.value,
    }

    def __init__(self) -> None:
        self._pipeline = None

    def load(self) -> None:
        if self._pipeline is not None:
            return
        try:
            from transformers import pipeline as hf_pipeline  # type: ignore[import]
        except ImportError as exc:
            raise ModelUnavailable(
                "transformers is not installed. Run: uv pip install transformers"
            ) from exc

        settings = get_settings()
        try:
            self._pipeline = hf_pipeline(
                "zero-shot-classification",
                model=settings.NLI_MODEL,
                device=-1,  # CPU
                cache_dir=settings.HF_HOME,
            )
            logger.info("Local NLI pipeline loaded: %s", settings.NLI_MODEL)
        except Exception as exc:
            raise ModelUnavailable(
                f"Failed to load NLI model '{settings.NLI_MODEL}': {exc}"
            ) from exc

    def nli(self, premise: str, hypothesis: str) -> NLIResult:
        self.load()
        # The zero-shot pipeline treats the hypothesis as the candidate label
        result = self._pipeline(  # type: ignore[misc]
            premise,
            candidate_labels=[hypothesis],
            hypothesis_template="{}",
        )
        # For binary entail/contradict we run two passes and pick the winner
        entail_result = self._pipeline(  # type: ignore[misc]
            f"premise: {premise}",
            candidate_labels=["entailment", "contradiction", "neutral"],
            hypothesis_template="This example is {}.",
        )
        best_label = entail_result["labels"][0].lower()  # type: ignore[index]
        best_score = float(entail_result["scores"][0])  # type: ignore[index]

        mapped_label = self._LABEL_MAP.get(best_label, NLILabel.NEUTRAL.value)
        return NLIResult(label=mapped_label, score=best_score)

    def is_ready(self) -> bool:
        return self._pipeline is not None


# ── Claude backend ────────────────────────────────────────────────────────────

class ClaudeNLIBackend:
    """
    NLI via the Anthropic Claude API.

    INVARIANT: All API calls are delegated to ``app.llm.gemini.generate_structured()``
    — this class never imports ``anthropic`` directly.
    """

    _NLI_SCHEMA = {
        "type": "object",
        "properties": {
            "label": {
                "type": "string",
                "enum": [l.value for l in NLILabel],
                "description": "NLI relation between premise and hypothesis",
            },
            "score": {
                "type": "number",
                "minimum": 0.0,
                "maximum": 1.0,
                "description": "Confidence score in [0.0, 1.0]",
            },
        },
        "required": ["label", "score"],
    }

    def nli(self, premise: str, hypothesis: str) -> NLIResult:
        # Import here to avoid circular imports; also satisfies the invariant
        # that only llm/gemini.py touches the LLM API
        from app.llm.gemini import generate_structured  # type: ignore[import]

        prompt = (
            f"You are an NLI system.  Given the premise and hypothesis below, "
            f"determine whether the premise ENTAILS, CONTRADICTS, or is NEUTRAL "
            f"with respect to the hypothesis.  Respond with the JSON schema provided.\n\n"
            f"Premise: {premise}\n\nHypothesis: {hypothesis}"
        )
        result = generate_structured(prompt=prompt, schema=self._NLI_SCHEMA)
        return NLIResult(label=result["label"], score=float(result["score"]))

    def is_ready(self) -> bool:
        settings = get_settings()
        return bool(settings.ANTHROPIC_API_KEY)


# ── Service facade ────────────────────────────────────────────────────────────

class NLIService:
    """
    Facade that selects and delegates to the appropriate NLI backend.

    Usage::

        svc = NLIService()
        result = svc.nli("The payment is due in 30 days.", "Payment terms exceed 60 days.")
        # {"label": "contradict", "score": 0.97}
    """

    def __init__(self) -> None:
        settings = get_settings()
        self._backend_name = settings.NLI_BACKEND

        if self._backend_name == "claude":
            if not settings.ANTHROPIC_API_KEY:
                logger.warning(
                    "NLI_BACKEND=claude but ANTHROPIC_API_KEY is not set; "
                    "NLI calls will fail at runtime."
                )
            self._backend: LocalNLIBackend | ClaudeNLIBackend = ClaudeNLIBackend()
        else:
            self._backend = LocalNLIBackend()

    def nli(self, premise: str, hypothesis: str) -> NLIResult:
        """
        Classify the relation between ``premise`` and ``hypothesis``.

        Returns
        -------
        NLIResult
            ``{label: str, score: float}`` — identical shape for both backends.
        """
        return self._backend.nli(premise=premise, hypothesis=hypothesis)

    def is_ready(self) -> bool:
        """Return ``True`` if the backend is loaded / configured."""
        return self._backend.is_ready()

    def load(self) -> None:
        """Pre-load the local backend model (no-op for Claude backend)."""
        if isinstance(self._backend, LocalNLIBackend):
            self._backend.load()


# ── Module-level singleton ────────────────────────────────────────────────────

_nli_service: NLIService | None = None


def get_nli_service() -> NLIService:
    """Return the module-level singleton NLIService."""
    global _nli_service
    if _nli_service is None:
        _nli_service = NLIService()
    return _nli_service
