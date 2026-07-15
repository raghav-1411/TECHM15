"""
Stage 4: Multi-label clause classifier.

``classify(clause_text) -> list[{category, confidence}]``

Two backends, selected by ``P1_CLASSIFIER_BACKEND`` in Settings:

``NLIClassifierBackend``
    Zero-shot entailment via the NLI service (spec-01 ``nli()``).
    Hypothesis template: "This clause is a <label> clause."
    Local, zero-egress. Default.

``ClaudeClassifierBackend``
    Structured JSON via ``app.llm.gemini.generate_structured()``.
    ONLY backend that routes clause text to an external API.
    Requires ``ANTHROPIC_API_KEY``.

Output contract (both backends share identical shape):
    list[{"category": str, "confidence": float}]

Thresholds (from Settings):
  - ``P1_LABEL_THRESHOLD``       — min per-label confidence to include a label.
  - ``P1_LOW_CONFIDENCE_THRESHOLD`` — top-label confidence below → ``low_confidence`` flag.

Labels below ``P1_LABEL_THRESHOLD`` are dropped from the result list.
If ALL labels are below threshold → result is ``[{"category": "UNCLASSIFIED", "confidence": 0.0}]``
(never empty — caller always has a result to persist).

INVARIANT: ``ClaudeClassifierBackend`` is the ONLY path where clause text
leaves the local environment, and it routes exclusively through
``app.llm.gemini.generate_structured()``.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List

from app.config import get_settings

logger = logging.getLogger(__name__)

# Sentinel category for below-threshold classifications
UNCLASSIFIED = "UNCLASSIFIED"

# Type alias
LabelResult = Dict[str, Any]  # {category: str, confidence: float}


# ── Taxonomy loader ───────────────────────────────────────────────────────────

_taxonomy_cache: List[str] | None = None


def load_taxonomy() -> List[str]:
    """
    Load the LEDGAR ∪ CUAD label list from ``P1_TAXONOMY_PATH``.

    Falls back to a hard-coded minimal set if the file is absent (dev mode).
    Result is cached in-process.
    """
    global _taxonomy_cache
    if _taxonomy_cache is not None:
        return _taxonomy_cache

    settings = get_settings()
    path = settings.P1_TAXONOMY_PATH

    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list):
                _taxonomy_cache = [str(lbl) for lbl in data]
                logger.info("Loaded %d taxonomy labels from %s", len(_taxonomy_cache), path)
                return _taxonomy_cache
        except Exception as exc:
            logger.warning("Failed to load taxonomy from %s: %s; using fallback", path, exc)

    # Hard-coded minimal fallback (covers most CUAD categories)
    _taxonomy_cache = [
        "Indemnification",
        "Limitation of Liability",
        "Termination",
        "Governing Law",
        "Dispute Resolution",
        "Confidentiality",
        "Intellectual Property",
        "Payment Terms",
        "Warranties",
        "Force Majeure",
        "Non-Compete",
        "Non-Solicitation",
        "Assignment",
        "Amendment",
        "Notices",
        "Entire Agreement",
        "Severability",
        "Waiver",
        "Insurance",
        "Audit Rights",
        "Change of Control",
        "Most Favored Nation",
        "Anti-Assignment",
        "Liquidated Damages",
        "Renewal Terms",
        "Price Restrictions",
        "Exclusivity",
        "No-Solicit of Customers",
        "Uncapped Liability",
        "Cap on Liability",
        UNCLASSIFIED,
    ]
    logger.info("Using built-in fallback taxonomy (%d labels)", len(_taxonomy_cache))
    return _taxonomy_cache


# ── NLI backend ───────────────────────────────────────────────────────────────

class NLIClassifierBackend:
    """
    Multi-label zero-shot classification via the local NLI service.

    For each taxonomy label, runs:
        entailment("This clause is a <label> clause.", clause_text)
    and collects the entailment score as the per-label confidence.
    """

    def classify(self, clause_text: str) -> List[LabelResult]:
        from app.services.nli import get_nli_service  # local import to avoid circular

        nli = get_nli_service()
        settings = get_settings()
        labels = load_taxonomy()

        results: List[LabelResult] = []
        for label in labels:
            if label == UNCLASSIFIED:
                continue
            hypothesis = f"This clause is a {label} clause."
            try:
                nli_result = nli.nli(premise=clause_text, hypothesis=hypothesis)
                # Only the "entail" label confidence is used as per-label confidence
                if nli_result["label"] == "entail":
                    confidence = float(nli_result["score"])
                else:
                    # Treat non-entailment as low confidence (not zero, to preserve signal)
                    confidence = max(0.0, 1.0 - float(nli_result["score"]))
            except Exception as exc:
                logger.warning("NLI call failed for label '%s': %s", label, exc)
                confidence = 0.0

            if confidence >= settings.P1_LABEL_THRESHOLD:
                results.append({"category": label, "confidence": round(confidence, 4)})

        # Sort descending by confidence
        results.sort(key=lambda r: r["confidence"], reverse=True)

        if not results:
            return [{"category": UNCLASSIFIED, "confidence": 0.0}]

        return results


# ── Claude backend ────────────────────────────────────────────────────────────

class ClaudeClassifierBackend:
    """
    Multi-label classification via the Anthropic Claude API.

    Routes clause text EXCLUSIVELY through ``app.llm.gemini.generate_structured()``.
    This is the ONLY path where clause text leaves the local environment.
    Requires ``ANTHROPIC_API_KEY`` in Settings.
    """

    _SCHEMA = {
        "type": "object",
        "properties": {
            "labels": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string"},
                        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    },
                    "required": ["category", "confidence"],
                },
                "description": "List of taxonomy labels with confidence scores, descending by confidence",
            }
        },
        "required": ["labels"],
    }

    def classify(self, clause_text: str) -> List[LabelResult]:
        # Import here — invariant: only llm/gemini.py touches the Anthropic API
        from app.llm.gemini import generate_structured

        settings = get_settings()
        labels = load_taxonomy()
        label_list = ", ".join(f'"{lbl}"' for lbl in labels if lbl != UNCLASSIFIED)

        prompt = (
            f"You are a legal contract clause classifier.\n\n"
            f"Classify the following clause text against the taxonomy labels listed below.\n"
            f"Return only labels that apply, with confidence in [0.0, 1.0]. "
            f"Omit labels below {settings.P1_LABEL_THRESHOLD}.\n\n"
            f"Taxonomy labels:\n{label_list}\n\n"
            f"Clause text:\n{clause_text}"
        )

        logger.info(
            "ClaudeClassifierBackend: sending clause text to Anthropic API "
            "(P1_CLASSIFIER_BACKEND=claude; data egress logged)"
        )

        try:
            response = generate_structured(
                prompt=prompt,
                schema=self._SCHEMA,
                system="You are a precise legal clause taxonomy classifier.",
                max_tokens=512,
            )
            raw_labels: List[dict] = response.get("labels", [])
        except Exception as exc:
            logger.error("Claude classifier failed: %s; falling back to UNCLASSIFIED", exc)
            return [{"category": UNCLASSIFIED, "confidence": 0.0}]

        results: List[LabelResult] = []
        for item in raw_labels:
            cat = str(item.get("category", "")).strip()
            conf = float(item.get("confidence", 0.0))
            if cat and conf >= settings.P1_LABEL_THRESHOLD:
                results.append({"category": cat, "confidence": round(conf, 4)})

        results.sort(key=lambda r: r["confidence"], reverse=True)

        if not results:
            return [{"category": UNCLASSIFIED, "confidence": 0.0}]

        return results


# ── Public facade ─────────────────────────────────────────────────────────────

_nli_backend: NLIClassifierBackend | None = None
_claude_backend: ClaudeClassifierBackend | None = None


def classify(clause_text: str) -> List[LabelResult]:
    """
    Classify ``clause_text`` using the backend selected by ``P1_CLASSIFIER_BACKEND``.

    Returns
    -------
    list[{category: str, confidence: float}]
        At least one entry; ``UNCLASSIFIED`` when no label clears the threshold.

    The caller should inspect the top entry's confidence against
    ``P1_LOW_CONFIDENCE_THRESHOLD`` to decide whether to set the
    ``low_confidence`` flag.
    """
    global _nli_backend, _claude_backend

    settings = get_settings()
    backend_name = settings.P1_CLASSIFIER_BACKEND

    if backend_name == "claude":
        if _claude_backend is None:
            _claude_backend = ClaudeClassifierBackend()
        return _claude_backend.classify(clause_text)
    else:
        if _nli_backend is None:
            _nli_backend = NLIClassifierBackend()
        return _nli_backend.classify(clause_text)
