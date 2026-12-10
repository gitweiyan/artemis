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

"""One line of readback in the step history (ADR-022 D5)."""

from __future__ import annotations

from artemis.utils.task_tree import render_step_replay


def _step(readback: dict | None) -> dict:
    step = {
        "step_number": 4,
        "relative_time": "T+00:42",
        "summary": "",
        "action_taken": {"action": "focus_and_input_text", "text": "AirPods Pro 2"},
        "last_execution_result": {"status": "dispatched"},
        "interleaved_events": [],
    }
    if readback is not None:
        step["readback"] = readback
    return step


def test_a_refused_input_says_so_on_its_own_line():
    text = render_step_replay(
        _step(
            {
                "state": "not_verified",
                "reason": "field differs from the payload",
                "control_decision": "stop_and_review",
            }
        )
    )

    assert "[Readback]: not_verified — field differs from the payload" in text
    assert "stopped before dependent actions" in text


def test_an_unknown_read_needs_no_alarm():
    text = render_step_replay(
        _step(
            {
                "state": "unknown",
                "reason": "input still being composed",
                "control_decision": "continue",
            }
        )
    )

    assert "[Readback]: unknown — input still being composed" in text
    assert "stopped" not in text


def test_a_step_without_readback_renders_as_before():
    text = render_step_replay(_step(None))

    assert "[Readback]" not in text
