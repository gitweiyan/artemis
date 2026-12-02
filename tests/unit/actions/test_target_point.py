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

"""One rectangle, one point (ADR-021 A1): the grounding box decides where a click goes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from artemis.actions.target_point import (
    ENV_CENTRE,
    box_in_grid,
    centre_enabled,
    centre_in_grid,
    validated_box,
)

#: The JD search bar the GroundingPI service boxed on 2026-11-24 (450x973 frame).
JD_BOX = (0.129, 0.092, 0.313, 0.112)


def test_a_measured_box_becomes_the_click_centre():
    box = validated_box(JD_BOX)

    assert box is not None
    assert centre_in_grid(box) == [221, 102]
    assert box_in_grid(box) == [129, 92, 313, 112]


def test_a_box_covering_the_whole_screen_is_not_a_control():
    assert validated_box((0.0, 0.0, 1.0, 1.0)) is None


def test_a_sliver_is_not_a_text_field():
    assert validated_box((0.10, 0.10, 0.12, 0.90)) is None, "aspect 0.025"
    assert validated_box((0.10, 0.10, 0.40, 0.104)) is None, "4 grid units tall"


def test_a_phone_search_bar_survives_the_grid_stretch():
    """On a portrait screen the grid stretches y 2.2x: 16.8 is a search bar, not a sliver.

    The 2026-11-27 run boxed the JD search bar at aspect 16.8; a pixel-space limit of 12
    would have thrown that box away and silently gone back to the model's point.
    """

    box = validated_box((0.129, 0.129, 0.465, 0.149))

    assert box is not None
    assert centre_in_grid(box) == [297, 139]


def test_an_inverted_or_out_of_frame_box_is_rejected():
    assert validated_box((0.40, 0.10, 0.20, 0.20)) is None
    assert validated_box((0.10, 0.10, 1.20, 0.20)) is None
    assert validated_box(None) is None


def test_the_centre_can_be_switched_off_for_rollback():
    assert centre_enabled({}) is True
    assert centre_enabled({ENV_CENTRE: "0"}) is False


def test_the_action_record_carries_the_box_and_its_centre(monkeypatch):
    """The executor keeps one point and one rectangle, not three numbers."""

    from artemis.actions.device_actions import DeviceActionService

    class _Locator:
        last_elapsed_ms = 12.0
        last_box = JD_BOX

        def locate(self, _image, _description):
            return (0.25, 0.10)  # the service's own point, deliberately off-centre

    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )
    from artemis.core.platform_extension import PlatformExtension

    extension = PlatformExtension(
        extension_id="test.grounding",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.grounding",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.GROUNDING_LOCATE),),
        ),
        grounding=_Locator(),
    )
    ctx = SimpleNamespace(
        device_session=SimpleNamespace(adapter_state={"platform_extension": extension})
    )
    service = DeviceActionService(ctx, port=object())
    state = SimpleNamespace(latest_screenshot="x.jpg")

    monkeypatch.setattr("pathlib.Path.read_bytes", lambda self: b"frame")
    monkeypatch.delenv(ENV_CENTRE, raising=False)

    args, record = asyncio.run(
        service._locate_coordinate_target(
            "click",
            {"target": [500, 500], "target_description": "京东顶部搜索输入框"},
            state,
        )
    )

    assert record is not None
    assert record["point"] == [221, 102], "the click goes to the box centre"
    assert record["point_source"] == "box_centre"
    assert record["box"] == [129, 92, 313, 112]
    assert args["target"] == [221, 102]
    assert args["target_box"] == [129, 92, 313, 112], "assertions crop the same rectangle"


# --- The box survives even when the point does not move (2026-11-30) -----------------


def _service_with_box(monkeypatch, *, box=JD_BOX, point=(0.25, 0.10)):
    from artemis.actions.device_actions import DeviceActionService
    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )
    from artemis.core.platform_extension import PlatformExtension

    class _Locator:
        last_elapsed_ms = 5.0
        last_box = box

        def locate(self, _image, _description):
            return point

    extension = PlatformExtension(
        extension_id="test.grounding",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.grounding",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.GROUNDING_LOCATE),),
        ),
        grounding=_Locator(),
    )
    ctx = SimpleNamespace(
        device_session=SimpleNamespace(adapter_state={"platform_extension": extension})
    )
    monkeypatch.setattr("pathlib.Path.read_bytes", lambda self: b"frame")
    return DeviceActionService(ctx, port=object()), SimpleNamespace(latest_screenshot="x.jpg")


def test_locate_preserves_box_when_resolved_point_matches_original(monkeypatch):
    """`located == original` must not throw away the rectangle the locator returned.

    With centre dispatch off, the resolved point is by definition the model's own point, so
    the old ``if located != original:`` guard dropped **every** box — and the assertion then
    fell back to the full-width band. The box is evidence; it does not depend on the point
    moving.
    """

    monkeypatch.setenv(ENV_CENTRE, "0")
    # The locator agrees with the model point exactly: that is the `located == original`
    # branch — reached whenever the centre is off and both see the same place, or whenever
    # the box centre happens to land on the model's point.
    service, state = _service_with_box(monkeypatch, point=(0.5, 0.3))

    args, record = asyncio.run(
        service._locate_coordinate_target(
            "click", {"target": [500, 300], "target_description": "京东搜索框"}, state
        )
    )

    assert args["target"] == [500, 300], "the point did not move: nothing to rewrite"
    assert record["box"] == [129, 92, 313, 112]
    assert args["target_box"] == [129, 92, 313, 112], "the box must travel with the call"


def test_a_box_centred_on_the_model_point_keeps_the_box(monkeypatch):
    """Centring on: the centre equals the model's point, so the point stays and the box must not vanish."""

    monkeypatch.delenv(ENV_CENTRE, raising=False)
    service, state = _service_with_box(monkeypatch, box=(0.4, 0.28, 0.6, 0.32), point=(0.5, 0.3))

    args, record = asyncio.run(
        service._locate_coordinate_target(
            "click", {"target": [500, 300], "target_description": "搜索框"}, state
        )
    )

    assert args["target"] == [500, 300]
    assert args.get("target_box") == [400, 280, 600, 320]


def test_centring_still_moves_the_point_and_keeps_the_box(monkeypatch):
    """The branch that already worked must keep working."""

    monkeypatch.delenv(ENV_CENTRE, raising=False)
    service, state = _service_with_box(monkeypatch)

    args, record = asyncio.run(
        service._locate_coordinate_target(
            "click", {"target": [500, 500], "target_description": "京东搜索框"}, state
        )
    )

    assert args["target"] == [221, 102]
    assert args["target_box"] == [129, 92, 313, 112]
    assert record["point_source"] == "box_centre"


def test_no_box_means_no_target_box_key(monkeypatch):
    monkeypatch.delenv(ENV_CENTRE, raising=False)
    service, state = _service_with_box(monkeypatch, box=None)

    args, record = asyncio.run(
        service._locate_coordinate_target(
            "click", {"target": [500, 500], "target_description": "搜索框"}, state
        )
    )

    assert "target_box" not in args
    assert "box" not in record


def test_a_stale_resolution_does_not_retain_the_old_box(monkeypatch):
    """The pre-resolved box belonged to a frame that no longer exists.

    Re-locating on the new frame and then keeping ``target_box`` from the old frame would hand
    ``resolve_target`` a rectangle the executor never used (its point came from the new frame).
    """

    monkeypatch.delenv(ENV_CENTRE, raising=False)
    service, state = _service_with_box(monkeypatch, box=None, point=(0.5, 0.5))
    args = {
        "target": [500, 500],
        "target_description": "京东搜索框",
        "target_box": [10, 10, 90, 40],
        "target_resolved": {"frame": "old.jpg", "target": [500, 500], "locate_anything": {}},
    }

    updated, record = asyncio.run(
        service._locate_coordinate_target("click", args, state)
    )

    assert record["state"] == "resolved", "it did locate again"
    assert "target_box" not in updated, "the old frame's box must not survive"
    assert "target_box" in args, "the caller's dict is left untouched"


def test_a_stale_resolution_that_fails_locates_leaves_no_box(monkeypatch):
    monkeypatch.delenv(ENV_CENTRE, raising=False)
    service, state = _service_with_box(monkeypatch, point=None)
    args = {
        "target": [500, 500],
        "target_description": "京东搜索框",
        "target_box": [10, 10, 90, 40],
        "target_resolved": {"frame": "old.jpg", "target": [500, 500]},
    }

    updated, record = asyncio.run(service._locate_coordinate_target("click", args, state))

    assert record["state"] == "unavailable"
    assert "target_box" not in updated
