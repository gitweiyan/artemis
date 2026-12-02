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

"""The box on the action item must be the box the executor actually used.

The Validator locates before the pre-check (ADR-021 A1) and writes ``target_box`` = A. The
executor may then find that frame stale, locate again, and dispatch on box B. If the record
keeps A, the shadow assertion crops A while the click went to B — the crop and the action
disagree, which is the class of defect the A1 work exists to remove.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from artemis.actions.results import ToolExecutionResult
from artemis.agents.validator.action_execution import exec_action

BOX_A = [100, 200, 300, 250]
BOX_B = [110, 210, 320, 260]


def _service(record: dict | None):
    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            metadata = {"target_coordinates": [200, 220]}
            if record is not None:
                metadata["target_semantics"] = {"locate_anything": record}
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=name,
                status="success",
                text_summary="Tapped",
                metadata=metadata,
            )

    return _Service()


def _item() -> dict:
    return {
        "action": "tap",
        "normalized_coordinates": [200, 220],
        "coordinates": [216, 528],
        "target_box": list(BOX_A),
        "target_description": "首页顶部搜索框",
    }


@pytest.mark.asyncio
async def test_the_box_the_executor_used_replaces_the_pre_located_one():
    item = _item()

    await exec_action(
        SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400)),
        _service({"state": "resolved", "point": [200, 220], "box": BOX_B}),
        item,
    )

    assert item["target_box"] == BOX_B, "the assertion must crop the box that was clicked"


@pytest.mark.asyncio
async def test_a_relocation_without_a_box_clears_the_stale_one():
    """The executor re-located and got no rectangle: the old one describes a different answer."""

    item = _item()

    await exec_action(
        SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400)),
        _service({"state": "resolved", "point": [200, 220]}),
        item,
    )

    assert "target_box" not in item
