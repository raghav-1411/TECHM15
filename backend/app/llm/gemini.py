"""
LLM gateway for LexGuard AI.

INVARIANT: This is the ONLY file in the entire codebase that calls the
Anthropic API.  All other modules that need LLM output must call
``generate_structured()`` from this module — never import ``anthropic``
elsewhere.

The module is named ``gemini.py`` for historical reasons (the original spec
named it that); the actual backend is currently configured via Gemini-style
environment variables.

Secrets: ``GEMINI_API_KEY`` is read exclusively via ``get_settings()``.
It is NEVER logged.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict

from app.config import get_settings

logger = logging.getLogger(__name__)


class LLMRefusal(RuntimeError):
    """Raised when the model declines to complete a request (``stop_reason='refusal'``)."""


def generate_structured(
    prompt: str,
    schema: Dict[str, Any],
    *,
    system: str = "You are a precise legal document analysis assistant.",
    max_tokens: int = 1024,
) -> Dict[str, Any]:
    """
    Call the external Claude/Gemini API and return a JSON-parsed response that
    conforms to ``schema``.

    Parameters
    ----------
    prompt:
        User-facing prompt string.
    schema:
        JSON Schema dict describing the expected response shape.
        Claude is instructed to respond with a JSON object matching this schema.
    system:
        System message.  Defaults to a legal-analysis persona.
    max_tokens:
        Maximum tokens in the completion.

    Returns
    -------
    dict
        Parsed JSON response from the model.

    Raises
    ------
    RuntimeError
        If ``GEMINI_API_KEY`` is not configured.
    ValueError
        If the model response cannot be parsed as valid JSON matching the schema.
    """
    settings = get_settings()

    if not settings.GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is not set.  "
            "Set it in .env or environment before calling generate_structured()."
        )

    try:
        import anthropic  # type: ignore[import]
    except ImportError as exc:
        raise RuntimeError(
            "anthropic package is not installed.  "
            "Run: uv pip install anthropic"
        ) from exc

    client = anthropic.Anthropic(api_key=settings.GEMINI_API_KEY)

    schema_instruction = (
        "\n\nRespond with ONLY a valid JSON object that conforms to the following "
        f"JSON Schema.  Do not include any explanation or markdown fences.\n\n"
        f"Schema:\n{json.dumps(schema, indent=2)}"
    )

    message = client.messages.create(
        model=settings.GEMINI_MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[
            {"role": "user", "content": prompt + schema_instruction},
        ],
    )

    # Branch on stop_reason BEFORE reading content — a refusal has no usable
    # completion; callers must treat it as a scoped refusal, not a parse error.
    if getattr(message, "stop_reason", None) == "refusal":
        raise LLMRefusal("Model declined to complete the request (stop_reason='refusal').")

    raw_text: str = message.content[0].text.strip()

    # Strip optional markdown code fences
    if raw_text.startswith("```"):
        lines = raw_text.splitlines()
        raw_text = "\n".join(
            line for line in lines
            if not line.startswith("```")
        ).strip()

    try:
        result: Dict[str, Any] = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"LLM response is not valid JSON: {exc}\n\nRaw response:\n{raw_text}"
        ) from exc

    return result
