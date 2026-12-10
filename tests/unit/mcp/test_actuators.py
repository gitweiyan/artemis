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

"""Actuator layer tests: coordinate conversion, message parity, driver dispatch."""

import pytest

from artemis.mcp.action_manifest import DEVICE_ACTIONS
from artemis.mcp.action_types import ActionCode
from artemis.mcp.actuators import Actuator, AdbActuator, MockActuator


@pytest.fixture
def actuator() -> MockActuator:
    return MockActuator(width=1000, height=2000)


def test_mock_actuator_satisfies_protocol(actuator):
    assert isinstance(actuator, Actuator)
    assert isinstance(actuator, AdbActuator)
    assert actuator.capabilities() == DEVICE_ACTIONS
    assert actuator.extensions() == []


@pytest.mark.asyncio
async def test_click_converts_normalized_to_pixels(actuator):
    res = await actuator.click(500, 500)
    assert res.ok and res.code is ActionCode.OK
    # Historical wording is part of the contract: transcripts and traces assert on it.
    assert res.message == "Tapped at [500, 500] (normalized)."
    assert res.normalized_coordinates == [500, 500]
    assert actuator.action_history[-1] == {
        "action": "tap",
        "x": 500,
        "y": 1000,
        "times": 1,
        "duration_ms": 100,
    }


@pytest.mark.asyncio
async def test_click_sequence_taps_each_point(actuator):
    res = await actuator.click_sequence([(100, 100), (900, 900)], delay_ms=1)
    assert res.ok
    assert res.message == ("Tapped in sequence at [100, 100]; [900, 900] (normalized).")
    taps = [h for h in actuator.action_history if h["action"] == "tap"]
    assert [(t["x"], t["y"]) for t in taps] == [(100, 200), (900, 1800)]


@pytest.mark.asyncio
async def test_long_press_message_and_duration(actuator):
    res = await actuator.long_press(250, 750, duration_ms=1500)
    assert res.ok
    assert res.message == "Long-pressed at [250, 750] (normalized) for 1500ms."
    assert res.duration_ms == 1500


@pytest.mark.asyncio
async def test_swipe_reports_normalized_endpoints(actuator):
    res = await actuator.swipe((500, 800), (500, 200), 400)
    assert res.ok
    assert res.message == "Swiped from [500, 800] to [500, 200] (normalized)."
    assert res.normalized_coordinates == [500, 800, 500, 200]


@pytest.mark.asyncio
async def test_press_key_forwards_unknown_keycode_to_driver(actuator):
    # Arbitrary keycodes (KEYCODE_* names, numeric codes) pass through to the driver,
    # matching the historical adb_server behavior of accepting any Android key event.
    res = await actuator.press_key("KEYCODE_DPAD_DOWN")
    assert res.ok
    assert res.message == "Pressed key 'KEYCODE_DPAD_DOWN'."
    assert actuator.action_history[-1]["action"] == "press_key"


@pytest.mark.asyncio
async def test_press_key_rejects_empty_key(actuator):
    res = await actuator.press_key("")
    assert not res.ok
    assert res.code is ActionCode.INVALID_ARGS


@pytest.mark.asyncio
async def test_input_text_append_moves_cursor_and_preserves_text(actuator, monkeypatch):
    monkeypatch.setattr("asyncio.sleep", _instant_sleep)
    res = await actuator.input_text("hello", (500, 300), clear_exist=False)
    assert res.ok
    assert res.message == "Typed 'hello' at [500, 300] (normalized)."
    actions = [h["action"] for h in actuator.action_history]
    # Append semantics: focus tap, cursor-to-end (KEYCODE_MOVE_END), then type without
    # clearing — matching the historical adb_server focus_and_input_text contract.
    assert actions == ["tap", "press_key", "input_text"]
    typed = actuator.action_history[-1]
    assert typed["clear_existing"] is False
    cursor = actuator.action_history[-2]
    assert cursor["key"] == "123"


@pytest.mark.asyncio
async def test_input_text_clear_erases_then_types_without_reclearing(actuator, monkeypatch):
    monkeypatch.setattr("asyncio.sleep", _instant_sleep)
    res = await actuator.input_text("hello", (500, 300), clear_exist=True)
    assert res.ok
    actions = [h["action"] for h in actuator.action_history]
    # The controller's full clear runs as a shell keyevent batch on this driver.
    assert actions == ["tap", "execute_shell", "input_text"]
    assert actuator.action_history[-1]["clear_existing"] is False


async def _instant_sleep(_delay, *args, **kwargs):
    return None


@pytest.mark.asyncio
async def test_wait_for_delay(actuator):
    res = await actuator.wait_for_delay(1)
    assert res.ok
    assert res.message == "Waited 1ms."


def test_partial_capabilities_are_reported():
    partial = MockActuator(capabilities=frozenset({"click_sequence"}))
    assert partial.capabilities() == frozenset({"click_sequence"})


@pytest.mark.asyncio
async def test_observation_primitives(actuator):
    shot = await actuator.take_screenshot()
    assert isinstance(shot, str) and len(shot) > 0
    data = await actuator.get_screen_data()
    assert data.width == 1000 and data.height == 2000


class _StructuredTapDriver:
    """A driver that reports why a tap failed (the iOS UVC + HID contract)."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    async def tap(self, x, y, duration_ms=100, times=1, delay_ms=100):
        self.calls.append((x, y, "tap"))
        return self.result.ok

    async def tap_with_result(self, x, y):
        self.calls.append((x, y, "tap_with_result"))
        return self.result

    async def long_press(self, x, y, duration_ms=1000):
        self.calls.append((x, y, "long_press"))
        return self.result.ok


@pytest.mark.asyncio
async def test_tap_at_uses_the_structured_driver_result():
    from types import SimpleNamespace

    from artemis.control.base import ActionResult as DriverActionResult
    from third_party.mobile_use.controllers.unified_controller import UnifiedMobileControllerBase

    driver = _StructuredTapDriver(
        DriverActionResult(
            False, "tap_abs", "pointer_missing", "no pointer in frame", {"attempts": 3.0}
        )
    )
    controller = UnifiedMobileControllerBase(SimpleNamespace(), driver)

    out = await controller.tap_at(10, 20)

    # The model gets the reason in the message it reads, not only in a field.
    assert out.error == "Tap failed at (10, 20) · incident=pointer_missing"
    assert out.incident == "pointer_missing"
    assert out.metrics == {"attempts": 3.0}
    assert driver.calls == [(10, 20, "tap_with_result")]


@pytest.mark.asyncio
async def test_tap_at_still_uses_plain_tap_when_no_structured_result_exists():
    from types import SimpleNamespace

    from third_party.mobile_use.controllers.unified_controller import UnifiedMobileControllerBase

    class _PlainDriver:
        def __init__(self):
            self.calls = []

        async def tap(self, x, y, duration_ms=100, times=1, delay_ms=100):
            self.calls.append((x, y))
            return True

    driver = _PlainDriver()
    controller = UnifiedMobileControllerBase(SimpleNamespace(), driver)

    out = await controller.tap_at(10, 20)

    assert out.error is None
    assert out.incident is None
    assert driver.calls == [(10, 20)]


class _ControllerWithIncident:
    def __init__(self, incident, metrics=None):
        from third_party.mobile_use.controllers.types import TapOutput

        message = "Tap failed at (540, 1200)"
        if incident:
            message = f"{message} · incident={incident}"
        self.tap_output = TapOutput(error=message, incident=incident, metrics=metrics)
        self.driver = None

    async def tap_at(self, x, y, **kwargs):
        return self.tap_output


@pytest.mark.asyncio
async def test_click_carries_the_driver_incident():
    from types import SimpleNamespace

    from artemis.mcp.actuators.adb import AdbActuator

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    actuator = AdbActuator(
        ctx, controller=_ControllerWithIncident("pointer_missing", {"error_px": 31.0})
    )

    res = await actuator.click(500, 500)

    assert res.ok is False
    assert res.incident == "pointer_missing"
    assert res.metrics == {"error_px": 31.0}, "a failed step must keep its evidence"
    assert res.message == (
        "Error executing click: Tap failed at (540, 1200) · incident=pointer_missing"
    )


@pytest.mark.asyncio
async def test_click_without_a_driver_incident_stays_unchanged():
    from types import SimpleNamespace

    from artemis.mcp.actuators.adb import AdbActuator

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    actuator = AdbActuator(ctx, controller=_ControllerWithIncident(None))

    res = await actuator.click(500, 500)

    assert res.ok is False
    assert res.incident is None


@pytest.mark.asyncio
async def test_failed_long_press_and_sequence_keep_the_driver_evidence():
    from types import SimpleNamespace

    from artemis.mcp.actuators.adb import AdbActuator

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    actuator = AdbActuator(
        ctx, controller=_ControllerWithIncident("no_effect", {"crop_change": 0.01})
    )

    long_press = await actuator.long_press(500, 500)
    sequence = await actuator.click_sequence([(100, 100), (900, 900)], delay_ms=1)

    for res in (long_press, sequence):
        assert res.ok is False
        assert res.incident == "no_effect"
        assert res.metrics == {"crop_change": 0.01}
        assert "incident=no_effect" in res.message


@pytest.mark.asyncio
async def test_manage_app_is_refused_on_a_device_without_app_launch():
    """iOS has no package list: naming an app can never work, so say so immediately."""
    from types import SimpleNamespace

    from artemis.devices.capabilities import CapabilitySet
    from artemis.mcp.actuators.adb import AdbActuator

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    controller = SimpleNamespace(
        driver=SimpleNamespace(capabilities=CapabilitySet(supports_app_launch=False))
    )

    res = await AdbActuator(ctx, controller=controller).manage_app("launch", "设置")

    assert res.ok is False
    assert res.code is ActionCode.UNSUPPORTED
    assert "Tap the app icon" in res.message


@pytest.mark.asyncio
async def test_manage_app_uses_the_ios_spotlight_launcher():
    """iOS has no package list; the driver's Spotlight launcher is the default."""
    from types import SimpleNamespace

    from artemis.devices.capabilities import CapabilitySet
    from artemis.mcp.actuators.adb import AdbActuator

    calls = []

    class IOSDriver:
        capabilities = CapabilitySet(supports_app_launch=True)

        async def open_app(self, app_name):
            calls.append(app_name)
            return SimpleNamespace(ok=True, error=None)

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    controller = SimpleNamespace(driver=IOSDriver())

    res = await AdbActuator(ctx, controller=controller).manage_app("launch", "alipay")

    assert res.ok is True
    assert calls == ["alipay"]
    assert "iOS keyboard launcher" in res.message


@pytest.mark.asyncio
async def test_clear_text_clears_the_focused_field(actuator):
    res = await actuator.clear_text()
    assert res.ok
    assert res.message == "Cleared the focused text field."


@pytest.mark.asyncio
async def test_clear_text_reports_a_failed_clear(actuator, monkeypatch):
    async def failing():
        return False

    monkeypatch.setattr(actuator.controller, "erase_text", failing)
    res = await actuator.clear_text()
    assert not res.ok
    assert res.message == "Failed to clear the focused text field."


class _NamedKeyHidControl:
    """The ESP32 HID keyboard: named keys only, and some names are refused."""

    def __init__(self, refused=(), *, fail_swipe=False):
        self.refused = set(refused)
        self.fail_swipe = fail_swipe
        self.keys = []
        self.swipes = []

    def press_named_key(self, name):
        self.keys.append(name)
        key = str(name).strip().lower()
        if key not in self.refused:
            return 0.0
        if key == "back":
            raise ValueError(
                "iOS has no Back key: use 'escape' to dismiss, the on-screen back arrow to"
                " go back, or 'home' (Cmd+H) for the Home screen"
            )
        raise ValueError(f"unsupported key {key!r} for the HID keyboard")

    def swipe_mouse(self, dx, dy, *, duration_ms=400):
        if self.fail_swipe:
            raise RuntimeError("serial write failed")
        self.swipes.append((dx, dy, duration_ms))


class _PointerSession:
    """The frame geometry the sink needs to place an edge-swipe start."""

    frame_size = (449, 974)
    gain_x = gain_y = 1.48
    connected = True

    def __init__(self, control):
        self.control = control

    def home(self):
        return None

    def move(self, dx, dy):
        return (0, 0)


def _press_key_actuator(platform, refused=(), *, fail_swipe=False):
    """Real HID sink + real controller; only the firmware is a double."""
    from types import SimpleNamespace

    from artemis.control.ios_hid import IOSControlSink as HidControlSink
    from artemis.mcp.actuators.adb import AdbActuator
    from third_party.mobile_use.controllers.unified_controller import UnifiedMobileControllerBase

    control = _NamedKeyHidControl(refused, fail_swipe=fail_swipe)
    sink = HidControlSink(_PointerSession(control), None)

    class Driver:
        def __init__(self, ios):
            self.ios = ios

        async def press_key(self, key):
            # IOSUvcHidDriver maps BACK to the sink's edge-swipe gesture; every other
            # key (and every Android key) still goes to the HID keyboard. The real
            # driver's dispatch is covered in test_ios_uvc_hid_driver.py.
            if self.ios and str(key).strip().lower() == "back":
                return (await sink.go_back()).ok
            return (await sink.press_key(key)).ok

    ctx = SimpleNamespace(
        device=SimpleNamespace(device_width=1080, device_height=2400, mobile_platform=platform),
        device_session=None,
    )
    controller = UnifiedMobileControllerBase(SimpleNamespace(), Driver(platform == "ios"))
    if platform == "ios":
        from artemis.drivers.ios.extension import build_ios_extension

        ctx.device_session = SimpleNamespace(
            adapter_state={"platform_extension": build_ios_extension(control, sink=sink)}
        )
    return AdbActuator(ctx, controller=controller), control


@pytest.mark.asyncio
async def test_press_key_back_on_ios_runs_the_edge_swipe_even_if_the_keyboard_refuses_it():
    """The four silent BACK no-ops are gone: BACK is a gesture, not a refused key."""
    actuator, control = _press_key_actuator("ios", refused=("back",))

    res = await actuator.press_key("BACK")

    assert res.ok is True
    assert res.code is ActionCode.OK
    assert res.incident is None
    assert "edge" in res.message.lower()
    assert "Pressed key" not in res.message
    assert len(control.swipes) == 1, "the gesture must really be dispatched"
    assert control.keys == [], "the keyboard must not be asked for BACK"


@pytest.mark.asyncio
async def test_press_key_back_gesture_failure_is_a_device_error_on_ios():
    """The capability exists now; a failed swipe is an execution error, not unsupported."""
    actuator, _control = _press_key_actuator("ios", fail_swipe=True)

    res = await actuator.press_key("BACK")

    assert res.ok is False
    assert res.code is ActionCode.DEVICE_ERROR
    assert res.incident is None
    assert "escape" in res.message
    assert "on-screen back arrow" in res.message
    assert "Pressed key" not in res.message


@pytest.mark.asyncio
async def test_press_key_home_failure_is_not_silently_reported_as_success():
    actuator, _control = _press_key_actuator("ios", refused=("home",))
    res = await actuator.press_key("HOME")

    assert res.ok is False
    assert res.incident is None, "home is supported; a failure is a device error"
    assert "Pressed key" not in res.message


@pytest.mark.asyncio
async def test_press_key_back_failure_on_android_is_a_device_error():
    actuator, _control = _press_key_actuator("android", refused=("back",))
    res = await actuator.press_key("BACK")

    assert res.ok is False
    assert res.code is ActionCode.DEVICE_ERROR
    assert res.incident is None


def test_adb_actuator_uses_the_agent_to_device_transform():
    from unittest.mock import Mock

    from artemis.mcp.actuators.adb import AdbActuator

    ctx = Mock()
    ctx.device.device_width = 1080
    ctx.device.device_height = 2400
    actuator = AdbActuator(ctx, controller=Mock())

    assert actuator._to_px(0, 0) == (0, 0)
    assert actuator._to_px(500, 500) == (540, 1200)
    assert actuator._to_px(1000, 1000) == (1079, 2399)


@pytest.mark.asyncio
async def test_input_text_uses_the_profile_text_policy():
    from types import SimpleNamespace

    from artemis.core.capabilities import CapabilityManifest
    from artemis.core.platform_extension import PlatformExtension, TextInputPlan
    from artemis.mcp.actuators.adb import AdbActuator

    class Policy:
        def prepare(self, text):
            return TextInputPlan("shezhi", "ascii", True)

    typed = []

    class Controller:
        async def type_text(self, text, clear_existing=False):
            typed.append((text, clear_existing))
            return True

    extension = PlatformExtension(
        extension_id="test.text",
        platform_family="test",
        capabilities=CapabilityManifest("test", "1"),
        text_input=Policy(),
    )
    ctx = SimpleNamespace(
        device=SimpleNamespace(device_width=1080, device_height=2400),
        device_session=SimpleNamespace(adapter_state={"platform_extension": extension}),
    )

    res = await AdbActuator(ctx, controller=Controller()).input_text("设置", clear_exist=False)

    assert res.ok is True
    assert res.message.startswith("Typed 'shezhi'.")
    assert "transliterated from '设置'" in res.message
    assert typed == [("shezhi", False)]


# --- TOP1: a dispatched focus tap that showed no effect must not abort an append ---------


class _FocusController:
    """A controller whose focus tap returns a chosen ``TapOutput``.

    ``focused`` short-circuits ``ensure_focus_at_coords`` through the UI-tree check (the
    "already focused, no tap needed" path); ``incident`` drives the tap result otherwise.
    """

    def __init__(self, incident=None, metrics=None, focused=False):
        from third_party.mobile_use.controllers.types import TapOutput

        message = "Tap failed at (540, 1200)"
        if incident:
            message = f"{message} · incident={incident}"
        self.tap_output = TapOutput(
            error=message if incident else None, incident=incident, metrics=metrics
        )
        self.focused = focused
        self.calls: list[tuple] = []

    async def get_ui_elements(self):
        self.calls.append(("get_ui_elements",))
        if not self.focused:
            return []
        return [
            {
                "text": "搜索",
                "bounds": "[440,1100][640,1300]",
                "focusable": "true",
                "focused": "true",
            }
        ]

    async def tap_at(self, x, y, **_kwargs):
        self.calls.append(("tap_at", x, y))
        return self.tap_output

    async def type_text(self, text, clear_existing=True):
        self.calls.append(("type_text", text, clear_existing))
        return True

    async def erase_text(self, nb_chars=None):
        self.calls.append(("erase_text",))
        return True

    async def press_key(self, key):
        self.calls.append(("press_key", key))
        return True


def _actuator_with(controller, monkeypatch):
    from types import SimpleNamespace

    from artemis.mcp.actuators.adb import AdbActuator
    import artemis.mcp.actuators.adb as adb_module

    monkeypatch.setattr(adb_module, "_FOCUS_SETTLE_S", 0.0)
    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    return AdbActuator(ctx, controller=controller)


@pytest.mark.asyncio
async def test_append_survives_a_focus_tap_that_shows_no_effect(monkeypatch):
    """The click was dispatched; only its visual verification failed. Keep typing, keep evidence."""

    controller = _FocusController("no_effect", {"crop_change": 0.0004})
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=False)

    assert res.ok is True
    assert [c[0] for c in controller.calls].count("type_text") == 1
    assert "erase_text" not in [c[0] for c in controller.calls]
    assert res.metrics["focus_crop_change"] == 0.0004
    assert res.metrics["focus_tap_incident"] == "no_effect"
    assert res.incident is None, "a recovered focus tap is not a failed action"


@pytest.mark.asyncio
async def test_replace_also_continues_past_a_no_effect_focus_tap(monkeypatch):
    """Decision 2026-12-02: replacement recovers too — the tap was dispatched either way.

    Oddly this is the case that actually happens: five of the six focus-tap failures on record
    ran with `clear_before_input=True`. The blast radius is larger (the clear runs on whatever
    is focused), which is why every other incident still blocks and the evidence is kept.
    """

    controller = _FocusController("no_effect", {"crop_change": 0.0})
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=True)

    assert res.ok is True
    kinds = [c[0] for c in controller.calls]
    assert "erase_text" in kinds, "replacement clears before typing"
    assert kinds.count("type_text") == 1
    assert res.metrics["focus_tap_incident"] == "no_effect"
    assert res.incident is None


@pytest.mark.asyncio
@pytest.mark.parametrize("incident", ["pointer_missing", "pointer_not_centered", "screen_changed"])
async def test_hard_focus_incidents_block_even_an_append(monkeypatch, incident):
    controller = _FocusController(incident, {"error_px": 12.0})
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=False)

    assert res.ok is False
    assert res.incident == incident
    assert res.metrics == {"error_px": 12.0}
    assert "type_text" not in [c[0] for c in controller.calls]


@pytest.mark.asyncio
async def test_a_focus_error_without_an_incident_blocks_the_append(monkeypatch):
    """Only a structured ``no_effect`` is recoverable; a bare error string is not."""

    from third_party.mobile_use.controllers.types import TapOutput

    controller = _FocusController()
    controller.tap_output = TapOutput(error="Tap failed at (540, 1200)")
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=False)

    assert res.ok is False
    assert "type_text" not in [c[0] for c in controller.calls]


@pytest.mark.asyncio
async def test_an_already_focused_field_is_not_tapped(monkeypatch):
    controller = _FocusController(focused=True)
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=False)

    assert res.ok is True
    assert "tap_at" not in [c[0] for c in controller.calls], "the UI tree said it is focused"
    assert [c[0] for c in controller.calls].count("type_text") == 1


@pytest.mark.asyncio
async def test_focus_and_clear_text_never_soft_allows_a_no_effect(monkeypatch):
    controller = _FocusController("no_effect")
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.focus_and_clear_text(500, 500)

    assert res.ok is False
    assert res.incident == "no_effect"
    assert "erase_text" not in [c[0] for c in controller.calls]


@pytest.mark.asyncio
async def test_a_recovered_replace_still_records_what_the_focus_tap_did(monkeypatch):
    """The clear ran on a guess; the trace must be able to say so afterwards."""

    controller = _FocusController("no_effect", {"crop_change": 0.0, "frame_age_s": 0.4})
    actuator = _actuator_with(controller, monkeypatch)

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=True)

    assert res.ok is True
    assert res.metrics == {
        "focus_crop_change": 0.0,
        "focus_frame_age_s": 0.4,
        "focus_tap_incident": "no_effect",
    }


@pytest.mark.asyncio
async def test_a_recovered_replace_does_not_swallow_the_foreground_guard(monkeypatch):
    """A no_effect tap that moved the keyboard elsewhere is still refused."""

    from types import SimpleNamespace

    import artemis.mcp.actuators.adb as adb_module

    controller = _FocusController("no_effect")
    actuator = _actuator_with(controller, monkeypatch)
    apps = iter(
        [
            SimpleNamespace(
                describe=lambda: "Safari", same_app=lambda _o: False, contains=lambda *_: None
            ),
            SimpleNamespace(
                describe=lambda: "Terminal", same_app=lambda _o: False, contains=lambda *_: None
            ),
        ]
    )
    monkeypatch.setattr(adb_module, "foreground_app", lambda _ctx: next(apps, None))

    res = await actuator.input_text("AirPods", (500, 500), clear_exist=True)

    assert res.ok is False
    assert res.incident == "unexpected_focus_change"
    assert "type_text" not in [c[0] for c in controller.calls]
