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

"""PR-3: an unverified input stops the actions that depend on it (ADR-022 D2).

The dispatch still succeeded — that fact is not rewritten — but nothing may build on a field
nobody confirmed. In a burst the remaining actions skip the precondition gate, so this is the only
place that can stop them.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from artemis.agents.validator import execution_loop as loop


def _outcome(action: str, *, success=True, readback=None, text="AirPods Pro"):
    item = {"action": action, "text": text}
    if readback is not None:
        item["readback"] = readback
    return loop._ActionOutcome(action_item=item, success=success, readback=readback)


def test_a_verified_input_does_not_stop_anything():
    outcome = _outcome(
        "focus_and_input_text", readback={"state": "verified", "control_decision": "continue"}
    )

    assert loop._readback_stop_reason(outcome) is None


@pytest.mark.parametrize("state", ["not_verified", "unknown"])
def test_an_unconfirmed_input_stops_with_its_reason(state):
    outcome = _outcome(
        "focus_and_input_text",
        readback={"state": state, "reason": "field differs", "control_decision": "stop_and_review"},
    )

    reason = loop._readback_stop_reason(outcome)

    assert reason is not None and state in reason


def test_a_failed_dispatch_is_not_a_readback_stop():
    outcome = _outcome(
        "focus_and_input_text",
        success=False,
        readback={"state": "unknown", "control_decision": "stop_and_review"},
    )

    assert loop._readback_stop_reason(outcome) is None, "the failure path already stops"


def test_the_switch_is_off_by_default():
    assert loop.readback_control_enabled({}) is False
    assert loop.readback_control_enabled({loop.ENV_READBACK_CONTROL: "1"}) is True


class _Node:
    """The seams ``run_validation_loop`` uses, nothing else."""

    def __init__(self, ctx, actions):
        self.ctx = ctx
        self._actions = actions
        self.executed: list[str] = []

    def _parse_decisions(self, _decisions):
        return list(self._actions), None

    async def _get_action_service(self):
        return object()

    async def _get_initial_screenshot(self, _session, _state):
        return "pre", None


def _run_loop(monkeypatch, actions, outcomes, *, control: bool):
    monkeypatch.setenv(loop.ENV_READBACK_CONTROL, "1" if control else "0")
    ctx = SimpleNamespace(data_engine=None, device=None, execution_setup=None)
    node = _Node(ctx, actions)
    queue = list(outcomes)

    async def _fake_process(*_args, **_kwargs):
        outcome = queue.pop(0)
        node.executed.append(str(outcome.action_item.get("action")))
        return outcome

    monkeypatch.setattr(loop, "_process_action", _fake_process)
    monkeypatch.setattr(loop, "_record_action_start", lambda *_a, **_k: None)
    monkeypatch.setattr(loop, "_record_action_end", lambda *_a, **_k: None)
    monkeypatch.setattr(loop, "_absorb_post_screenshot", lambda *_a, **_k: None)
    state = SimpleNamespace(
        current_step_id=None,
        open_incident=None,
        operator_feedback=None,
        structured_decisions="[]",
        latest_screenshot=None,
    )
    report = asyncio.run(loop.run_validation_loop(node, state))
    return report, node.executed


def test_the_dependent_actions_are_skipped_when_control_is_on(monkeypatch):
    actions = [
        {"action": "focus_and_input_text", "text": "AirPods Pro"},
        {"action": "tap", "coordinates": [500, 800]},
        {"action": "tap", "coordinates": [500, 900]},
    ]
    outcomes = [
        _outcome(
            "focus_and_input_text",
            readback={
                "state": "unknown",
                "reason": "no readable text",
                "control_decision": "stop_and_review",
            },
        )
    ]

    result, executed = _run_loop(monkeypatch, actions, outcomes, control=True)
    report = result["last_execution_result"]

    assert executed == ["focus_and_input_text"], "nothing may run on an unconfirmed field"
    assert report["status"] == "dispatched", "the dispatch itself succeeded"
    assert report["control_decision"] == "stop_and_review"
    assert report["burst_aborted"].startswith("readback unknown")
    assert len(report["execution"]) == 3, "the skipped actions stay in the log, marked"
    assert report["execution"][1]["attempts"][0].startswith("Skipped (burst aborted)")
    assert result["open_incident"] is None, "unknown is not a failure"


def test_not_verified_books_a_verification_incident_without_calling_it_a_dispatch_failure(
    monkeypatch,
):
    actions = [
        {"action": "focus_and_input_text", "text": "AirPods Pro"},
        {"action": "tap", "coordinates": [500, 800]},
    ]
    outcomes = [
        _outcome(
            "focus_and_input_text",
            readback={
                "state": "not_verified",
                "reason": "field differs from the payload",
                "after_text": "蓝牙耳机",
                "payload": "AirPods Pro",
                "control_decision": "stop_and_review",
            },
        )
    ]

    result, executed = _run_loop(monkeypatch, actions, outcomes, control=True)
    report = result["last_execution_result"]
    incident = result["open_incident"]

    assert executed == ["focus_and_input_text"]
    assert report["status"] == "dispatched", "the device accepted the input; that fact stays"
    assert incident is not None
    assert incident["kind"] == "verification", "not the exec_error channel"
    assert incident["category"] == "verification_failed"
    assert "蓝牙耳机" in incident["reason"]


def test_without_the_switch_everything_runs_as_before(monkeypatch):
    actions = [
        {"action": "focus_and_input_text", "text": "AirPods Pro"},
        {"action": "tap", "coordinates": [500, 800]},
    ]
    outcomes = [
        _outcome(
            "focus_and_input_text",
            readback={
                "state": "unknown",
                "reason": "no readable text",
                "control_decision": "stop_and_review",
            },
        ),
        _outcome("tap"),
    ]

    result, executed = _run_loop(monkeypatch, actions, outcomes, control=False)
    report = result["last_execution_result"]

    assert executed == ["focus_and_input_text", "tap"]
    assert report["control_decision"] == "continue"


# --- PR-4: an input action never rides in a burst (ADR-022 D8) -------------------------------


def test_a_single_action_chunk_is_not_a_burst():
    sequence = loop._action_sequence([{"action": "tap"}], barrier=True)

    assert sequence == [({"action": "tap"}, False)]


def test_an_input_action_is_split_out_and_runs_alone():
    actions = [
        {"action": "tap", "label": "a"},
        {"action": "tap", "label": "b"},
        {"action": "focus_and_input_text"},
        {"action": "tap", "label": "c"},
    ]

    sequence = loop._action_sequence(actions, barrier=True)

    assert [(a.get("label") or a["action"], burst) for a, burst in sequence] == [
        ("a", True),
        ("b", True),
        ("focus_and_input_text", False),
        ("c", False),
    ]


def test_the_barrier_switch_keeps_the_old_shape_when_off():
    actions = [{"action": "tap"}, {"action": "focus_and_input_text"}]

    sequence = loop._action_sequence(actions, barrier=False)

    assert [burst for _, burst in sequence] == [True, True]


def test_the_barrier_is_off_by_default():
    assert loop.input_barrier_enabled({}) is False
    assert loop.input_barrier_enabled({loop.ENV_INPUT_BARRIER: "1"}) is True


def test_with_the_barrier_on_the_input_action_is_gated(monkeypatch):
    monkeypatch.setenv(loop.ENV_INPUT_BARRIER, "1")
    monkeypatch.setenv(loop.ENV_READBACK_CONTROL, "0")
    actions = [
        {"action": "tap", "label": "a"},
        {"action": "focus_and_input_text"},
        {"action": "tap", "label": "c"},
    ]
    seen: list[bool] = []
    ctx = SimpleNamespace(data_engine=None, device=None, execution_setup=None)
    node = _Node(ctx, actions)

    async def _process(*_args, **kwargs):
        seen.append(kwargs["burst"])
        return _outcome(str(_args[3].get("action")))

    monkeypatch.setattr(loop, "_process_action", _process)
    monkeypatch.setattr(loop, "_record_action_start", lambda *_a, **_k: None)
    monkeypatch.setattr(loop, "_record_action_end", lambda *_a, **_k: None)
    monkeypatch.setattr(loop, "_absorb_post_screenshot", lambda *_a, **_k: None)
    state = SimpleNamespace(
        current_step_id=None,
        open_incident=None,
        operator_feedback=None,
        structured_decisions="[]",
        latest_screenshot=None,
    )

    asyncio.run(loop.run_validation_loop(node, state))

    assert seen == [False, False, False], "every segment here is a single action"
