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

"""The pre-check judges the point that will be clicked (ADR-021 A1)."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from artemis.agents.validator.execution_loop import (
    ENV_RESOLVE_BEFORE_GATE,
    _resolve_dispatch_target,
    resolve_before_gate_enabled,
)

BOX = [129, 92, 313, 112]


def _session(resolved):
    calls: list[dict] = []

    class _Session:
        async def resolve_target(self, action_item, state):
            calls.append(dict(action_item))
            return resolved

    return _Session(), calls


def test_the_gate_and_the_click_share_one_point():
    item = {
        "action": "tap",
        "coordinates": [270, 240],
        "normalized_coordinates": [250, 100],
        "target_description": "京东搜索框",
    }
    session, _ = _session({"state": "resolved", "target": [221, 102], "box": BOX, "frame": "s.jpg"})
    state = SimpleNamespace(latest_screenshot="s.jpg")

    asyncio.run(_resolve_dispatch_target(SimpleNamespace(), session, item, state))

    assert item["normalized_coordinates"] == [221, 102], "the gate now reads the dispatch point"
    assert item["coordinates"] == [239, 245], "pixels, not the grid point (1080x2400)"
    assert item["target_box"] == BOX, "and the assertion crops the same rectangle"
    assert item["model_normalized_coordinates"] == [250, 100], "the guess is kept as evidence"
    assert item["target_resolved"]["frame"] == "s.jpg"


def test_an_unresolvable_target_leaves_the_action_untouched():
    item = {"action": "tap", "coordinates": [250, 100], "target_description": "京东搜索框"}
    session, _ = _session(None)
    state = SimpleNamespace(latest_screenshot="s.jpg")

    asyncio.run(_resolve_dispatch_target(SimpleNamespace(), session, item, state))

    assert item["coordinates"] == [250, 100]
    assert "target_resolved" not in item
    assert "model_normalized_coordinates" not in item


def test_an_already_matching_point_is_not_relabelled_as_a_model_guess():
    item = {
        "action": "tap",
        "coordinates": [239, 245],
        "normalized_coordinates": [221, 102],
        "target_description": "搜索框",
    }
    session, _ = _session({"state": "resolved", "target": [221, 102], "box": BOX, "frame": "s.jpg"})
    state = SimpleNamespace(latest_screenshot="s.jpg")

    asyncio.run(_resolve_dispatch_target(SimpleNamespace(), session, item, state))

    assert "model_normalized_coordinates" not in item


def test_a_failing_resolver_never_breaks_the_action():
    item = {"action": "tap", "coordinates": [250, 100], "target_description": "搜索框"}

    class _Broken:
        async def resolve_target(self, *_args, **_kwargs):
            raise RuntimeError("service down")

    asyncio.run(
        _resolve_dispatch_target(
            SimpleNamespace(), _Broken(), item, SimpleNamespace(latest_screenshot="s.jpg")
        )
    )

    assert item["coordinates"] == [250, 100]


def test_a_session_without_a_resolver_is_left_alone():
    item = {"action": "tap", "coordinates": [250, 100], "target_description": "搜索框"}

    asyncio.run(
        _resolve_dispatch_target(
            SimpleNamespace(), SimpleNamespace(), item, SimpleNamespace(latest_screenshot="s.jpg")
        )
    )

    assert item["coordinates"] == [250, 100]


def test_the_resolution_can_be_switched_off():
    item = {"action": "tap", "coordinates": [250, 100], "target_description": "搜索框"}
    session, calls = _session({"target": [221, 102], "frame": "s.jpg"})

    import os

    previous = os.environ.get(ENV_RESOLVE_BEFORE_GATE)
    os.environ[ENV_RESOLVE_BEFORE_GATE] = "0"
    try:
        asyncio.run(
            _resolve_dispatch_target(
                SimpleNamespace(), session, item, SimpleNamespace(latest_screenshot="s.jpg")
            )
        )
    finally:
        if previous is None:
            os.environ.pop(ENV_RESOLVE_BEFORE_GATE, None)
        else:
            os.environ[ENV_RESOLVE_BEFORE_GATE] = previous

    assert calls == [], "off means the historical gate-on-model-point behaviour"
    assert item["coordinates"] == [250, 100]
    assert resolve_before_gate_enabled({ENV_RESOLVE_BEFORE_GATE: "0"}) is False


def test_the_executor_does_not_locate_twice_on_the_same_frame(monkeypatch):
    """A resolved target on an unchanged frame is used as-is: no second grounding call."""

    from artemis.actions.device_actions import DeviceActionService

    located: list[str] = []

    class _Locator:
        last_elapsed_ms = 5.0

        def locate(self, _image, description):
            located.append(description)
            return (0.5, 0.5)

    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )
    from artemis.core.platform_extension import PlatformExtension

    extension = PlatformExtension(
        extension_id="test.ground",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.ground",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.GROUNDING_LOCATE),),
        ),
        grounding=_Locator(),
    )
    service = DeviceActionService(
        SimpleNamespace(
            device_session=SimpleNamespace(adapter_state={"platform_extension": extension})
        ),
        port=object(),
    )
    state = SimpleNamespace(latest_screenshot="frame.jpg")
    monkeypatch.setattr("pathlib.Path.read_bytes", lambda self: b"frame")

    resolved = {
        "target": [221, 102],
        "box": BOX,
        "frame": "frame.jpg",
        "locate_anything": {"source": "grounding", "point": [221, 102]},
    }
    args = {
        "target": [221, 102],
        "target_description": "京东搜索框",
        "target_resolved": resolved,
    }

    _args, record = asyncio.run(service._locate_coordinate_target("click", args, state))

    assert located == [], "the pre-check already located this target"
    assert record["state"] == "resolved"
    assert record["reused"] is True
    assert record["point"] == [221, 102]


def test_a_stale_frame_forces_a_fresh_locate(monkeypatch):
    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(SimpleNamespace(device_session=None), port=object())
    state = SimpleNamespace(latest_screenshot="new.jpg")
    resolved = {"target": [221, 102], "frame": "old.jpg", "locate_anything": {"point": [1, 2]}}
    args = {"target": [221, 102], "target_description": "搜索框", "target_resolved": resolved}

    _args, record = asyncio.run(service._locate_coordinate_target("click", args, state))

    assert record["state"] == "unavailable"
    assert record["reason"] == "capability_missing", "no extension is composed here"


def test_process_action_feeds_the_gate_the_resolved_point(monkeypatch):
    """Wiring proof: remove the resolve call and the gate goes back to the model's guess."""

    from unittest.mock import patch

    from artemis.agents.validator.execution_loop import _process_action

    seen: list[dict] = []

    async def _gate(node, session, action_item, state, pre_b64, original_coords):
        from artemis.agents.validator.categories import ValidationErrorCategory

        seen.append(
            {
                "coordinates": list(action_item.get("coordinates") or []),
                "original_coords": list(original_coords or []),
                "box": action_item.get("target_box"),
            }
        )
        return False, ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED, "no red dot"

    class _Node:
        safety_gate = None

        def __init__(self):
            self.ctx = SimpleNamespace(
                data_engine=None,
                device=SimpleNamespace(device_width=1080, device_height=2400),
            )

        async def _exec_action(self, _session, _item, _state):
            raise AssertionError("a refused action must not be dispatched")

    class _Session:
        async def resolve_target(self, action_item, state):
            return {"state": "resolved", "target": [221, 102], "box": BOX, "frame": "s.jpg"}

    monkeypatch.setenv(ENV_RESOLVE_BEFORE_GATE, "1")
    item = {"action": "tap", "coordinates": [250, 100], "target_description": "京东搜索框"}
    state = SimpleNamespace(latest_screenshot="s.jpg", current_step_id=None)

    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(_Node(), state, _Session(), item, "tap", "pre", burst=False)
        )

    assert seen and seen[0]["coordinates"] == [239, 245]
    assert seen[0]["original_coords"] == [239, 245], "one point, not two"
    assert seen[0]["box"] == BOX
    assert outcome.intercepted is True


def test_the_second_refusal_of_a_target_escalates_end_to_end(monkeypatch):
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    async def _gate(*_args, **_kwargs):
        return False, ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED, "no red dot"

    class _Node:
        safety_gate = None

        def __init__(self):
            self.ctx = SimpleNamespace(
                data_engine=None,
                device=SimpleNamespace(device_width=1080, device_height=2400),
            )

        async def _exec_action(self, _session, _item, _state):  # pragma: no cover
            raise AssertionError("refused actions are never dispatched")

    class _Session:
        async def resolve_target(self, *_args):
            return None

    monkeypatch.setenv(ENV_RESOLVE_BEFORE_GATE, "1")
    monkeypatch.setenv("ARTEMIS_ESCALATE_ON_REFUSAL", "1")
    node = _Node()
    state = SimpleNamespace(latest_screenshot=None, current_step_id=None)

    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        first = asyncio.run(
            _process_action(
                node,
                state,
                _Session(),
                {"action": "tap", "coordinates": [250, 100], "target_description": "搜索框"},
                "tap",
                "pre",
                burst=False,
            )
        )
        second = asyncio.run(
            _process_action(
                node,
                state,
                _Session(),
                {"action": "tap", "coordinates": [250, 100], "target_description": "搜索框"},
                "tap",
                "pre",
                burst=False,
            )
        )

    assert "escalate" not in first.action_item, "one refusal is not enough"
    assert second.action_item["escalate"] is True, "the record the loop keeps carries the flag"
    assert second.action_item["escalate_reason"] == "precondition_refused_twice"


def test_the_record_keeps_both_the_model_point_and_the_resolved_one(monkeypatch):
    """A refusal is only diagnosable if the trace shows which point the gate judged."""

    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    async def _gate(*_args, **_kwargs):
        return False, ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED, "no red dot"

    class _Node:
        safety_gate = None

        def __init__(self):
            self.ctx = SimpleNamespace(
                data_engine=None,
                device=SimpleNamespace(device_width=1080, device_height=2400),
            )

        async def _exec_action(self, *_args):  # pragma: no cover
            raise AssertionError("refused actions are never dispatched")

    class _Session:
        async def resolve_target(self, *_args):
            return {"state": "resolved", "target": [221, 102], "box": BOX, "frame": "s.jpg"}

    monkeypatch.setenv(ENV_RESOLVE_BEFORE_GATE, "1")
    state = SimpleNamespace(latest_screenshot="s.jpg", current_step_id=None)

    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(
                _Node(),
                state,
                _Session(),
                {
                    "action": "tap",
                    "coordinates": [270, 240],
                    "normalized_coordinates": [250, 100],
                    "target_description": "搜索框",
                },
                "tap",
                "pre",
                burst=False,
            )
        )

    assert outcome.action_item["normalized_coordinates"] == [221, 102]
    assert outcome.action_item["coordinates"] == [239, 245]
    assert outcome.action_item["model_normalized_coordinates"] == [250, 100]
    assert outcome.action_item["target_box"] == BOX


def test_the_operator_verb_is_translated_before_locating(monkeypatch):
    """`tap` is not `click`: the resolver must speak the locator's vocabulary.

    Found on the 2026-11-27 device run — the resolver returned nothing for every action and
    the gate silently went on judging the model's point.
    """

    from artemis.actions.device_actions import DeviceActionService
    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )
    from artemis.core.platform_extension import PlatformExtension

    asked: list[str] = []

    class _Locator:
        last_elapsed_ms = 3.0
        last_box = (0.1, 0.1, 0.4, 0.15)

        def locate(self, _image, description):
            asked.append(description)
            return (0.25, 0.12)

    extension = PlatformExtension(
        extension_id="test.ground",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.ground",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.GROUNDING_LOCATE),),
        ),
        grounding=_Locator(),
    )
    service = DeviceActionService(
        SimpleNamespace(
            device_session=SimpleNamespace(adapter_state={"platform_extension": extension})
        ),
        port=object(),
    )
    state = SimpleNamespace(latest_screenshot="frame.jpg")
    monkeypatch.setattr("pathlib.Path.read_bytes", lambda self: b"frame")

    resolved = asyncio.run(
        service.resolve_target(
            {"action": "tap", "normalized_coordinates": [200, 135], "target_description": "搜索框"},
            state,
        )
    )

    assert asked == ["搜索框"], "an operator verb must still reach the locator"
    assert resolved is not None
    assert resolved["target"] == [250, 125], "the box centre becomes the click point"
    assert resolved["box"] == [100, 100, 400, 150]


def test_an_action_without_a_description_is_not_located():
    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(SimpleNamespace(device_session=None), port=object())

    resolve = asyncio.run(
        service.resolve_target({"action": "tap", "coordinates": [1, 2]}, SimpleNamespace())
    )

    assert resolve["state"] == "unavailable"
    assert resolve["reason"] == "no_description", "a coordinate target owes a description"
    assert resolve["dispatch_point"] == [1, 2], "the model's own point is still dispatched"


# --- F2-2 / F2-3: an unresolved target leaves a reason, and counts as a degradation ------


def test_every_early_exit_of_the_locator_says_why():
    """Seven `return args, None` became seven different reasons."""
    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(SimpleNamespace(device_session=None), port=object())
    state = SimpleNamespace(latest_screenshot=None)

    cases = [
        ("swipe", {"target": [1, 2], "target_description": "x"}, "not_applicable"),
        ("click", {"coordinates": "nonsense"}, "no_target"),
        ("click", {"target": [1, 2]}, "no_description"),
        ("click", {"target": [1, 2], "target_description": "搜索框"}, "capability_missing"),
    ]
    for raw_name, args, expected in cases:
        _args, record = asyncio.run(service._locate_coordinate_target(raw_name, args, state))
        assert record["reason"] == expected, (raw_name, args, record)

    # No frame is a separate reason, and it only applies once a capability exists.
    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )
    from artemis.core.platform_extension import PlatformExtension

    class _Locator:
        def locate(self, *_args):
            return None

    extension = PlatformExtension(
        extension_id="t",
        platform_family="t",
        capabilities=CapabilityManifest(
            adapter_id="t",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.GROUNDING_LOCATE),),
        ),
        grounding=_Locator(),
    )
    with_ext = DeviceActionService(
        SimpleNamespace(
            device_session=SimpleNamespace(adapter_state={"platform_extension": extension})
        ),
        port=object(),
    )
    _args, record = asyncio.run(
        with_ext._locate_coordinate_target(
            "click", {"target": [1, 2], "target_description": "搜索框"}, state
        )
    )
    assert record["reason"] == "no_screenshot"


def test_an_unresolved_target_is_recorded_and_counted(monkeypatch):
    """F2-3: the record says the point is a guess, and the run counts it once."""

    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    seen_degradations: list[tuple[str, object]] = []

    class _Node:
        safety_gate = None

        def __init__(self):
            self.ctx = SimpleNamespace(
                data_engine=None,
                device=SimpleNamespace(device_width=1080, device_height=2400),
            )

        async def _exec_action(self, *_args):
            return False, "dispatch stopped by the test"

    class _Session:
        async def resolve_target(self, *_args):
            return {
                "state": "unavailable",
                "reason": "no_screenshot",
                "frame": None,
                "model_point": [250, 100],
                "dispatch_point": [250, 100],
            }

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    monkeypatch.setenv(ENV_RESOLVE_BEFORE_GATE, "1")
    with (
        patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate),
        patch(
            "artemis.agents.validator.execution_loop.degradations.record",
            lambda _ctx, kind, detail=None: seen_degradations.append((kind, detail)),
        ),
    ):
        outcome = asyncio.run(
            _process_action(
                _Node(),
                SimpleNamespace(latest_screenshot=None, current_step_id=None),
                _Session(),
                {"action": "tap", "coordinates": [270, 240], "target_description": "搜索框"},
                "tap",
                "pre",
                burst=False,
            )
        )

    resolve = outcome.action_item["resolve"]
    assert resolve["state"] == "unavailable"
    assert resolve["reason"] == "no_screenshot"
    assert resolve["dispatch_point"] == [250, 100]
    kinds = [kind for kind, _detail in seen_degradations]
    assert ("resolution_unavailable", "no_screenshot") in seen_degradations
    assert kinds.count("resolution_unavailable") == 1, "counted once per action, not per call"
    assert "target_resolved" not in outcome.action_item, "no point was resolved"


def test_a_platform_without_a_locator_is_not_a_failure():
    """Android taps have no locator: recording that as "unverified" would bury the iOS
    failures under a hundred innocent Android lines."""

    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(SimpleNamespace(device_session=None), port=object())

    resolve = asyncio.run(
        service.resolve_target(
            {"action": "tap", "coordinates": [540, 1200], "target_description": "play button"},
            SimpleNamespace(latest_screenshot=None),
        )
    )

    assert resolve["state"] == "unavailable"
    assert resolve["reason"] == "capability_missing"
    assert resolve["expected"] is False, "nothing was expected from this platform"


def test_a_missing_description_is_the_model_s_fault_and_is_expected():
    from artemis.actions.device_actions import DeviceActionService

    service = DeviceActionService(SimpleNamespace(device_session=None), port=object())

    resolve = asyncio.run(
        service.resolve_target({"action": "tap", "coordinates": [540, 1200]}, SimpleNamespace())
    )

    assert resolve["reason"] == "no_description"
    assert resolve["expected"] is True, "a coordinate target owes a description"


# --- Input Readback v1 (R1): recorded as evidence, never as a verdict on success -------------


def _readback_node():
    class _Node:
        safety_gate = None

        def __init__(self):
            self.ctx = SimpleNamespace(
                data_engine=None,
                device=SimpleNamespace(device_width=1080, device_height=2400),
            )

        async def _exec_action(self, *_args):
            return True, ""

    return _Node()


def test_an_input_action_records_its_readback(tmp_path, monkeypatch):
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    shot = tmp_path / "after.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")  # not decodable: the verdict must be unknown, not crash
    # a frame written just now is this action's own, so it is used as-is
    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "0")
    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "clear_before_input": True,
        "text": "AirPods Pro",
    }
    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=str(shot), current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert outcome.success is True, "the readback must not change the action outcome"
    assert outcome.readback is not None
    assert outcome.readback["state"] == "unknown", "an undecodable frame cannot be a verdict"
    assert outcome.readback["mode"] == "replace"
    assert outcome.readback["frame_source"] == "slot"


def test_a_non_input_action_records_no_readback(monkeypatch):
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=None, current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                {"action": "tap", "normalized_coordinates": [500, 500]},
                "tap",
                "pre",
                burst=False,
            )
        )

    assert outcome.readback is None


def test_the_readback_can_be_switched_off(monkeypatch):
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "0")

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=None, current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                {
                    "action": "focus_and_input_text",
                    "normalized_coordinates": [500, 120],
                    "target_box": [100, 200, 600, 260],
                    "text": "x",
                },
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert outcome.readback is None


def test_a_fresh_post_frame_is_used_without_capturing_again(tmp_path, monkeypatch):
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    shot = tmp_path / "after.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "0")
    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    async def _boom(*_args, **_kwargs):
        raise AssertionError("a fresh frame must not trigger another capture")

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "text": "AirPods Pro",
    }
    with (
        patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate),
        patch("artemis.agents.validator.execution_loop._capture_live_screenshot", _boom),
    ):
        outcome = asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=str(shot), current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert outcome.readback is not None
    assert outcome.readback["frame_source"] == "slot"


def test_a_stale_post_frame_is_replaced_by_a_live_capture(tmp_path, monkeypatch):
    """The slot is written by the *next* observation; on the rig that is 11.7 s and a new screen."""

    import os
    import time as _time
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    shot = tmp_path / "after.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    old = _time.time() - 12.0
    os.utime(shot, (old, old))
    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "0")
    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    captures: list[str] = []

    sleeps: list[float] = []

    async def _capture(_port, what):
        captures.append(what)
        return None

    async def _sleep(seconds):
        sleeps.append(seconds)

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "text": "AirPods Pro",
    }
    with (
        patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate),
        patch("artemis.agents.validator.execution_loop._capture_live_screenshot", _capture),
        patch("artemis.agents.validator.execution_loop.asyncio.sleep", _sleep),
    ):
        outcome = asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=str(shot), current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert captures == ["readback frame"], "a 12 s old frame is the next step's screen"
    assert sleeps == [1.0], "the phone must draw the keystrokes before the capture"
    assert outcome.readback is not None
    assert outcome.readback["frame_source"] == "capture"


def test_an_input_action_archives_the_frame_it_read(tmp_path, monkeypatch):
    """The verdict's evidence must stay replayable: the exact bytes it read are stored."""

    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    shot = tmp_path / "after.png"
    shot.write_bytes(b"frame-the-readback-read")
    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "0")
    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    archived: list[bytes] = []

    class _Engine:
        def get_or_create_image(self, image_bytes, ui_tree=None, ocr_result=None):
            archived.append(image_bytes)
            return "0123456789abcdef"

    node = _readback_node()
    node.ctx.data_engine = _Engine()

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "text": "AirPods Pro",
    }
    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(
                node,
                SimpleNamespace(latest_screenshot=str(shot), current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert outcome.readback is not None
    assert outcome.readback["frame"] == "0123456789abcdef"
    assert archived == [b"frame-the-readback-read"], "the archived bytes are the ones it judged"


def test_no_frame_means_nothing_to_archive(monkeypatch):
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    class _Engine:
        def __init__(self):
            self.calls = 0

        def get_or_create_image(self, *_args, **_kwargs):
            self.calls += 1
            return "unused"

    node = _readback_node()
    engine = _Engine()
    node.ctx.data_engine = engine

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    async def _no_capture(*_args, **_kwargs):
        return None

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "text": "AirPods Pro",
    }
    with (
        patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate),
        patch("artemis.agents.validator.execution_loop._capture_live_screenshot", _no_capture),
        patch("artemis.agents.validator.execution_loop.asyncio.sleep", _no_capture),
    ):
        outcome = asyncio.run(
            _process_action(
                node,
                SimpleNamespace(latest_screenshot=None, current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert outcome.readback is not None and outcome.readback["state"] == "unknown"
    assert engine.calls == 0, "no frame, nothing to archive"


def test_the_record_carries_control_decision_without_acting_on_it(tmp_path, monkeypatch):
    """PR-1: the verdict, its authority and the control decision are recorded only."""

    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    shot = tmp_path / "after.png"
    shot.write_bytes(b"not-an-image")
    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "0")
    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "text": "AirPods Pro",
    }
    with patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate):
        outcome = asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=str(shot), current_step_id=None),
                SimpleNamespace(resolve_target=lambda *_a: None),
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert outcome.readback is not None
    assert outcome.readback["authority"] == "grounding_box"
    assert outcome.readback["control_decision"] == "stop_and_review"
    assert outcome.success is True, "PR-1 records the decision; PR-3 applies it"


def test_the_pointer_is_parked_before_the_readback_frame_is_taken(tmp_path, monkeypatch):
    """S1 on the rig: the click left the pointer on the field and OCR read "AirPors P 02"."""

    import os
    from unittest.mock import patch

    from artemis.agents.validator.categories import ValidationErrorCategory
    from artemis.agents.validator.execution_loop import _process_action

    shot = tmp_path / "after.png"
    shot.write_bytes(b"not-an-image")
    old = time.time() - 12.0
    os.utime(shot, (old, old))
    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "0")
    monkeypatch.setenv("ARTEMIS_INPUT_READBACK", "1")
    monkeypatch.setattr("artemis.agents.validator.execution_loop.POINTER_PARK_SETTLE_S", 0.0)

    order: list[str] = []

    class _Control:
        def mouse_move_abs(self, x, y):
            order.append(f"park {x},{y}")

    session = SimpleNamespace(control=_Control())

    async def _capture(_port, _what):
        order.append("capture")
        return None

    async def _gate(*_args, **_kwargs):
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    item = {
        "action": "focus_and_input_text",
        "normalized_coordinates": [500, 120],
        "target_box": [100, 200, 600, 260],
        "text": "AirPods Pro",
    }
    with (
        patch("artemis.agents.validator.execution_loop._run_precondition_gate", _gate),
        patch("artemis.agents.validator.execution_loop._capture_live_screenshot", _capture),
    ):
        asyncio.run(
            _process_action(
                _readback_node(),
                SimpleNamespace(latest_screenshot=str(shot), current_step_id=None),
                session,
                item,
                "focus_and_input_text",
                "pre",
                burst=False,
            )
        )

    assert order == ["park 995,995", "capture"], "the dot must move before the frame is read"


def test_parking_goes_through_the_sink_the_session_exposes():
    from artemis.agents.validator import execution_loop as loop

    """The session holds a *list* of sinks; the old attribute lookup silently did nothing."""

    class _Result:
        ok = True

    class _Sink:
        def __init__(self):
            self.moves: list[tuple[int, int]] = []

        async def move_abs(self, x, y):
            self.moves.append((x, y))
            return _Result()

    class _Session:
        def __init__(self):
            self.sink = _Sink()
            self.control = []  # a bare list, as DeviceSession holds it

        def control_for(self, *, absolute):
            assert absolute is True
            return self.sink

    session = _Session()

    asyncio.run(loop._park_pointer(session))

    assert session.sink.moves == [(995, 995)], "the pointer must actually move"
