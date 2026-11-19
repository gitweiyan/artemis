"""The Flash step summarizer can be turned off per process (one LLM call per step)."""

from __future__ import annotations

import pytest

from artemis.agents.flash.runner import _step_summarizer_enabled


@pytest.mark.parametrize("value", ["0", "off", "false", "no", "disabled", " OFF "])
def test_the_switch_turns_the_summarizer_off(monkeypatch, value):
    monkeypatch.setenv("ARTEMIS_FLASH_STEP_SUMMARIZER", value)
    assert _step_summarizer_enabled() is False


@pytest.mark.parametrize("value", [None, "", "1", "on", "true", "yes"])
def test_anything_else_keeps_the_configured_behaviour(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("ARTEMIS_FLASH_STEP_SUMMARIZER", raising=False)
    else:
        monkeypatch.setenv("ARTEMIS_FLASH_STEP_SUMMARIZER", value)
    assert _step_summarizer_enabled() is True
