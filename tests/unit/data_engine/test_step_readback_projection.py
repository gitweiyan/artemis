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

"""The readback verdict must reach the agents that could act on it (ADR-022 D5).

`build_interleaved_events()` drops `type="action"` traces, so the verdict written there was
invisible to Planner and Checker. The projection is what closes that gap: the step record carries
a compact `readback` block and the history renderer prints one line for it.
"""

from __future__ import annotations

import uuid

from artemis.data_engine.engine import friendly_step
from artemis.data_engine.models import StepRecord, TraceRecord


def _step(step_id: str = "s1") -> StepRecord:
    return StepRecord(
        step_id=step_id,
        session_id="session",
        step_number=1,
        timestamp=1000.0,
        action_taken={"action": "focus_and_input_text", "text": "AirPods Pro 2"},
        last_execution_result={"status": "dispatched"},
        extra_metadata={"width": 1080, "height": 2400},
    )


def _action_trace(step_id: str, readback: dict | None) -> TraceRecord:
    payload: dict = {"action": {"action": "focus_and_input_text"}}
    if readback is not None:
        payload["readback"] = readback
    return TraceRecord(
        trace_id=str(uuid.uuid4()),
        session_id="session",
        step_id=step_id,
        type="action",
        name="focus_and_input_text",
        status="success",
        timestamp=1001.0,
        payload=payload,
    )


def test_a_step_projects_the_readback_of_its_input_action():
    trace = _action_trace(
        "s1",
        {
            "state": "not_verified",
            "authority": "grounding_box",
            "reason": "field differs from the payload",
            "payload": "AirPods Pro 2",
            "frame": "9a3cf5cd",
            "expand_steps": 1,
            "control_decision": "stop_and_review",
        },
    )

    step = friendly_step(_step(), [trace])

    assert step["readback"]["state"] == "not_verified"
    assert step["readback"]["frame"] == "9a3cf5cd"
    assert step["readback"]["control_decision"] == "stop_and_review"
    assert "attempts" not in step["readback"], "the projection is a summary, not the raw payload"


def test_a_step_without_a_readback_gains_no_field():
    step = friendly_step(_step(), [_action_trace("s1", None)])

    assert "readback" not in step


def test_the_last_input_action_of_a_step_wins():
    first = _action_trace("s1", {"state": "unknown", "payload": "a"})
    first.timestamp = 1001.0
    second = _action_trace("s1", {"state": "verified", "payload": "b"})
    second.timestamp = 1002.0

    step = friendly_step(_step(), [first, second])

    assert step["readback"]["state"] == "verified"
    assert step["readback"]["payload"] == "b"
