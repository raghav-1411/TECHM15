"""Unit test: app.llm.gemini branches on stop_reason='refusal' before reading content."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.llm.gemini import LLMRefusal, generate_structured


def _settings_stub():
    settings = MagicMock()
    settings.ANTHROPIC_API_KEY = "test-key"
    settings.ANTHROPIC_MODEL = "claude-opus-4-5"
    return settings


def test_refusal_stop_reason_raises_llm_refusal_no_exception_on_content_read():
    fake_message = MagicMock()
    fake_message.stop_reason = "refusal"
    # Content deliberately left unset/invalid — must never be read.
    fake_message.content = None

    fake_client = MagicMock()
    fake_client.messages.create.return_value = fake_message

    with patch("app.llm.gemini.get_settings", return_value=_settings_stub()):
        with patch("anthropic.Anthropic", return_value=fake_client):
            with pytest.raises(LLMRefusal):
                generate_structured(prompt="do something", schema={"type": "object"})


def test_normal_stop_reason_parses_content():
    fake_message = MagicMock()
    fake_message.stop_reason = "end_turn"
    fake_content_block = MagicMock()
    fake_content_block.text = '{"label": "entail", "score": 0.9}'
    fake_message.content = [fake_content_block]

    fake_client = MagicMock()
    fake_client.messages.create.return_value = fake_message

    with patch("app.llm.gemini.get_settings", return_value=_settings_stub()):
        with patch("anthropic.Anthropic", return_value=fake_client):
            result = generate_structured(prompt="do something", schema={"type": "object"})
    assert result == {"label": "entail", "score": 0.9}
