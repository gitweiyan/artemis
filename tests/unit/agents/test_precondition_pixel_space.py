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

"""The pixel gate must draw its dot in the captured frame's space (2026-11-30).

The action item speaks two spaces: ``normalized_coordinates`` (the agent's 0..1000 grid)
and ``coordinates`` (device pixels, 1080x2400 on the iOS rig). The captured frame is a
third space — 450x974 — and ``visualization.crop_and_annotate_target`` treats whatever it
is given as frame pixels. Passing device pixels drew the dot ``2400/974 = 2.46x`` too low,
so the gate reported "the red dot sits on a search-history row" about a point nobody had
aimed at, and refused valid taps on the search bar.
"""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from artemis.agents.validator import precondition_pixel
from artemis.utils import visualization

FRAME = (450, 974)
DEVICE = (1080, 2400)
GRID = [137, 103]  # the search bar on the JD search page
DEVICE_PX = [148, 247]  # what the item carries in ``coordinates``
FRAME_PX = [62, 100]  # where that point actually is on the frame


def _frame_b64(size: tuple[int, int] = FRAME) -> str:
    image = Image.new("RGB", size, (250, 250, 250))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return base64.b64encode(buffer.getvalue()).decode()


def test_the_target_is_converted_to_frame_pixels():
    """Grid -> frame pixels; the device pixels in ``coordinates`` are not used."""

    action = {"normalized_coordinates": GRID, "coordinates": DEVICE_PX, "coordinate_space": "pixel"}

    assert precondition_pixel.frame_point(action, FRAME) == FRAME_PX


def test_an_action_without_a_grid_point_has_no_frame_point():
    """A legacy item only knows device pixels: say so instead of guessing."""

    assert precondition_pixel.frame_point({"coordinates": DEVICE_PX}, FRAME) is None


def test_a_point_near_the_bottom_scales_the_same_way():
    """Linear in both axes: 92.5% of a 2400-tall device is 92.5% of a 974-tall frame."""

    action = {"normalized_coordinates": [500, 925]}

    assert precondition_pixel.frame_point(action, FRAME) == [225, 901]


@pytest.mark.asyncio
async def test_the_gate_annotates_the_original_frame_at_the_real_target(monkeypatch):
    """The dot the VLM sees must sit on the search bar, not on the history row."""

    drawn: list[list[int]] = []

    def _record(image_bytes, coords, **kwargs):
        drawn.append(list(coords))
        return image_bytes

    monkeypatch.setattr(visualization, "crop_and_annotate_target", _record)
    monkeypatch.setattr(
        precondition_pixel, "_init_llm_and_prompt", lambda *_a, **_k: (object(), "p")
    )

    async def _live(_port):
        return _frame_b64()

    monkeypatch.setattr(precondition_pixel, "_live_screenshot", _live)

    async def _structured(_llm, _messages):
        return {"reasoning": "the dot is on the search bar", "is_present": True, "confidence": 0.9}

    monkeypatch.setattr(precondition_pixel, "acomplete_structured", _structured)

    action = {
        "action": "tap",
        "normalized_coordinates": GRID,
        "coordinates": DEVICE_PX,
        "coordinate_space": "pixel",
        "target_description": "搜索栏里显示占位文字「茶几」的输入框",
    }
    ok, category, _reason = await precondition_pixel.validate_action_precondition_pixel(
        SimpleNamespace(observation_port=SimpleNamespace()),
        SimpleNamespace(),
        action,
        _frame_b64(),
        DEVICE_PX,
        state=SimpleNamespace(),
        get_llm_fn=lambda *_a, **_k: None,
    )

    assert ok is True
    assert drawn, "the gate must annotate the frame it is judging"
    assert drawn[0] == FRAME_PX, f"original frame dot was {drawn[0]}, expected {FRAME_PX}"
    assert drawn[-1] == FRAME_PX, f"live frame dot was {drawn[-1]}, expected {FRAME_PX}"


# --- An item without a grid point (legacy record, or healed by the XML gate) -------------


def test_a_legacy_item_is_converted_from_device_pixels():
    """``normalized_coordinates`` can be absent: the XML self-heal pops it deliberately.

    Such an item still carries device pixels, and drawing those on the frame is the same
    2.46x error. With the device size known, the conversion is still exact.
    """

    action = {"coordinates": [540, 336], "coordinate_space": "pixel"}

    assert precondition_pixel.frame_point(action, FRAME, device_size=DEVICE) == [225, 136]


def test_a_legacy_item_without_a_device_size_has_no_frame_point():
    """No grid, no device size: nothing to convert with, so say so (no guessing)."""

    assert precondition_pixel.frame_point({"coordinates": [540, 336]}, FRAME) is None
