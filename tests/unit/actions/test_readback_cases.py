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

"""The readback against frames it has actually met on the rig (2026-12-02).

Every case is a real crop with a real box, frozen with the verdict it produced, so a rule change
that repairs one case at another's expense shows up here instead of on the device. The set covers
each branch once: the filter row under the bar, the clear button, a box that cuts the text, the
magnifier read as a letter, an input method's half-typed prefix, a field holding other text, and
the two wrong regions the audit named (the search button, a result title).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from artemis.actions.readback import default_reader, readback

FIXTURES = Path(__file__).parents[2] / "fixtures" / "readback"
CASES = json.loads((FIXTURES / "cases.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(scope="module")
def reader():
    found = default_reader()
    if found is None:
        pytest.skip("no OCR engine on this machine")
    return found


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_the_verdict_on_a_recorded_device_frame(case, reader):
    item = {
        "action": "focus_and_input_text",
        "text": case["payload"],
        "target_box": case["box"],
        "clear_before_input": case["mode"] == "replace",
    }
    if case.get("model_point"):
        item["model_normalized_coordinates"] = case["model_point"]
    verdict = readback(
        item,
        (FIXTURES / case["frame"]).read_bytes(),
        ocr=reader,
    )

    assert verdict.state == case["expected_state"], case["note"]
    assert verdict.after_text == case["expected_after_text"]
    assert verdict.expand_steps == case["expected_expand_steps"]
    if case.get("reason_contains"):
        assert case["reason_contains"] in verdict.reason, case["note"]


def test_every_case_says_where_it_came_from():
    for case in CASES:
        assert case["source"].startswith("traces/images/"), case["id"]
        assert (FIXTURES / case["frame"]).exists(), case["id"]
