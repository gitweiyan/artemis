# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""PR-5: `unknown` can be observed through the existing video analyzer, and nothing more."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from artemis.agents.validator import escalation as esc


class _Tool:
    def __init__(
        self, answer="the field shows latin letters, the IME is composing", raises=None, delay=0.0
    ):
        self.answer = answer
        self.raises = raises
        self.delay = delay
        self.calls: list[dict] = []

    async def ainvoke(self, args):
        self.calls.append(args)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.raises:
            raise self.raises
        return SimpleNamespace(content=self.answer)


def _readback(state="unknown", payload="lanyaerji", reason="input still being composed"):
    return {"state": state, "payload": payload, "reason": reason}


def _with_tool(monkeypatch, tool):
    monkeypatch.setattr(esc, "_video_tool", lambda _ctx: tool)
    monkeypatch.setenv(esc.ENV_ESCALATION, "1")


def test_it_is_off_by_default(monkeypatch):
    monkeypatch.delenv(esc.ENV_ESCALATION, raising=False)
    tool = _Tool()
    monkeypatch.setattr(esc, "_video_tool", lambda _ctx: tool)

    assert asyncio.run(esc.review_unknown(object(), _readback())) is None
    assert tool.calls == []


@pytest.mark.parametrize("state", ["verified", "not_verified"])
def test_only_unknown_is_escalated(monkeypatch, state):
    tool = _Tool()
    _with_tool(monkeypatch, tool)

    assert asyncio.run(esc.review_unknown(object(), _readback(state=state))) is None
    assert tool.calls == [], "a verdict is not a question"


def test_an_observation_is_recorded_with_its_source_and_latency(monkeypatch):
    tool = _Tool()
    _with_tool(monkeypatch, tool)

    result = asyncio.run(esc.review_unknown(object(), _readback()))

    assert result is not None
    assert result["source"] == "video_analyzer"
    assert result["observes"].startswith("the field shows latin letters")
    assert result["latency_ms"] >= 0
    assert "lanyaerji" in tool.calls[0]["purpose"], "the expected text travels with the question"
    assert "do not propose actions" in tool.calls[0]["purpose"]


def test_a_long_observation_is_cut_to_evidence_length(monkeypatch):
    tool = _Tool(answer="x" * 500)
    _with_tool(monkeypatch, tool)

    result = asyncio.run(esc.review_unknown(object(), _readback()))

    assert len(result["observes"]) == esc.MAX_OBSERVES_CHARS


def test_a_timeout_means_no_escalation(monkeypatch):
    tool = _Tool(delay=5.0)
    _with_tool(monkeypatch, tool)
    monkeypatch.setattr(esc, "ESCALATION_TIMEOUT_S", 0.01)

    assert asyncio.run(esc.review_unknown(object(), _readback())) is None


def test_a_failing_subagent_means_no_escalation(monkeypatch):
    tool = _Tool(raises=RuntimeError("no recording"))
    _with_tool(monkeypatch, tool)

    assert asyncio.run(esc.review_unknown(object(), _readback())) is None


def test_an_empty_answer_is_not_evidence(monkeypatch):
    tool = _Tool(answer="   ")
    _with_tool(monkeypatch, tool)

    assert asyncio.run(esc.review_unknown(object(), _readback())) is None


def test_the_operator_is_told_what_a_readback_line_means():
    """Form A of D6: the default path is the Operator reading the line and deciding itself."""

    import json
    from pathlib import Path

    prompts = json.loads(
        (Path("artemis/agents/operator/operator.json")).read_text(encoding="utf-8")
    )
    template = (prompts.get("blocks") or prompts)["main_template"]

    assert "[Readback]" in template
    assert "not_verified" in template and "unknown" in template
    assert "re-observe" in template
    assert "video_analyzer" in template
    assert "Never type the same text" in template
