"""The generic UVC+HID driver: one shape, platform behaviour only via the extension."""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from artemis.adapters.esp32_control import Esp32BridgeControl  # noqa: F401 - patched in tests
from artemis.control.base import ActionResult
from artemis.devices.capabilities import CapabilitySet
from artemis.devices.geometry import ScreenGeometry
from artemis.devices.uvc_hid import (
    DESKTOP_POLICY,
    NEUTRAL_POLICY,
    InteractionPolicy,
    UvcHidRig,
    build_uvc_hid_session,
)
from artemis.core.capabilities import CapabilityManifest
from artemis.core.platform_extension import PlatformExtension
from artemis.perception.incidents import UnhealthyFrame, incident_for_error
from artemis.drivers.uvc_hid import UvcHidDriver


class Capture:
    """A screen that repaints once the board clicks — a click with no effect is a failure."""

    def __init__(self, control=None):
        self.control = control

    def grab(self):
        clicked = bool(self.control and any(e == "aclick" for e in self.control.events))
        buffer = BytesIO()
        Image.new("RGB", (10, 10), (10, 10, 10) if clicked else (200, 200, 200)).save(buffer, "PNG")
        return SimpleNamespace(image=buffer.getvalue(), width=10, height=10, captured_at=1.0)


class AbsoluteControl:
    def __init__(self):
        self.events = []

    def preflight(self):
        return {}

    def mouse_home(self):
        self.events.append("home")

    def mouse_move(self, dx, dy):
        self.events.append(("move", dx, dy))

    def mouse_click(self):
        self.events.append("click")

    def mouse_move_abs(self, x, y):
        self.events.append(("amove", x, y))

    def mouse_click_abs(self):
        self.events.append("aclick")

    def type_text(self, text):
        self.events.append(("type", text))

    def press_named_key(self, key):
        self.events.append(("key", key))

    def clear_text(self):
        self.events.append("clear")


def _session(policy=NEUTRAL_POLICY, control=None, extension=None):
    control = control or AbsoluteControl()
    if extension is not None:
        policy = InteractionPolicy(
            policy_id="test",
            extension_factory=extension,
            pointer_check="always",
        )
    return build_uvc_hid_session(
        Capture(control),
        control,
        rig=UvcHidRig(frame_size=(10, 10), screen_size=(100, 200), pointer_gain=(1.0, 1.0)),
        policy=policy,
        env={},
    )


def test_the_driver_reports_the_sessions_screen_and_platform():
    session = _session()
    driver = UvcHidDriver(session, device_id="macos-uvc", platform="macos")

    data = asyncio.run(driver.get_screen_data())

    assert driver.device_id == "macos-uvc"
    assert driver.screen_size == (100, 200)
    assert (data.width, data.height) == (100, 200)
    assert data.platform == "macos"
    assert data.screenshot_bytes


def test_a_tap_goes_through_the_control_sink():
    control = AbsoluteControl()
    driver = UvcHidDriver(_session(control=control), platform="macos")

    assert asyncio.run(driver.tap(50, 100)) is True
    assert ("amove", 500, 500) in control.events or "aclick" in control.events


def test_input_text_carries_punctuation_to_the_board():
    control = AbsoluteControl()
    driver = UvcHidDriver(_session(control=control), platform="macos")

    assert asyncio.run(driver.input_text("https://a.b")) is True
    assert ("type", "https://a.b") in control.events


def test_press_key_reaches_the_named_key_channel():
    control = AbsoluteControl()
    driver = UvcHidDriver(_session(control=control), platform="macos")

    assert asyncio.run(driver.press_key("enter")) is True
    assert ("key", "enter") in control.events


def test_launch_app_is_unsupported_without_a_platform_extension():
    driver = UvcHidDriver(_session(), platform="macos")

    assert asyncio.run(driver.launch_app("Safari")) is False


def test_launch_app_uses_the_extension_when_one_is_installed():
    launched = []

    class Lifecycle:
        def launch(self, identifier):
            launched.append(identifier)
            return SimpleNamespace(accepted=True)

        def stop(self, identifier=None):
            return SimpleNamespace(accepted=True)

    def factory(control, *, sink=None, capture=None, locator=None):
        return PlatformExtension(
            extension_id="test",
            platform_family="macos",
            capabilities=CapabilityManifest(adapter_id="test", adapter_version="1"),
            app_lifecycle=Lifecycle(),
        )

    driver = UvcHidDriver(_session(extension=factory), platform="macos")

    assert asyncio.run(driver.launch_app("Safari")) is True
    assert launched == ["Safari"]


def test_the_driver_declares_no_shell_and_no_app_launch_by_default():
    driver = UvcHidDriver(_session(), platform="macos")

    assert asyncio.run(driver.execute_shell("ls")) == ""
    assert driver.capabilities.supports_app_launch is False
    assert driver.capabilities.supports_ui_tree is False


def test_the_driver_carries_the_rigs_precheck_decision():
    # Absolute collection present -> no pre-click pointer check is owed (ADR-016 §4.4).
    driver = UvcHidDriver(_session(control=AbsoluteControl()), platform="macos")
    assert driver.capabilities.requires_pointer_precheck is False

    class RelativeOnly:
        """A board with the boot mouse only: no absolute collection at all."""

        def preflight(self):
            return {}

        def mouse_home(self):
            pass

        def mouse_move(self, dx, dy):
            pass

        def mouse_click(self):
            pass

        def type_text(self, text):
            pass

        def press_named_key(self, key):
            pass

    relative = UvcHidDriver(_session(control=RelativeOnly()), platform="macos")
    assert relative.capabilities.requires_pointer_precheck is True


def test_disconnect_closes_the_session():
    session = _session()
    driver = UvcHidDriver(session, platform="macos")

    asyncio.run(driver.disconnect())

    assert session.state.value == "closed"


def test_the_desktop_policy_is_what_a_macos_profile_would_pass():
    assert DESKTOP_POLICY.policy_id == "desktop"


# --- generic rig utilities: pointer validation, reflex control, connect ritual ---------


def _ring_png():
    import cv2
    import numpy as np

    image = np.full((200, 200, 3), 180, dtype=np.uint8)
    cv2.circle(image, (100, 100), 20, (0, 0, 255), 4)
    return cv2.imencode(".png", image)[1].tobytes()


class RingSource:
    capabilities = CapabilitySet()

    def __init__(self, image=None):
        self.image = image if image is not None else _ring_png()

    async def snapshot(self):
        return SimpleNamespace(
            image=self.image, width=200, height=200, health="ok", captured_at=1.0
        )


class GestureSink:
    """A relative sink that records gestures instead of typing them."""

    capabilities = CapabilitySet(supports_relative_pointer=True, requires_pointer_precheck=True)

    def __init__(self):
        self.calls = []
        self._control = SimpleNamespace(name="hid")

    async def tap_abs(self, x, y):
        self.calls.append(("tap_abs", x, y))
        return ActionResult(True, "tap_abs")

    async def swipe(self, *a, **k):
        return ActionResult(True, "swipe")

    async def input_text(self, text):
        return ActionResult(True, "input_text")

    async def press_key(self, key):
        self.calls.append(("press_key", key))
        return ActionResult(True, "press_key")

    async def go_back(self):
        self.calls.append("go_back")
        return ActionResult(True, "go_back")


def _bare_session(*, pointer=None, sink=None, source=None, geometry=None):
    """A session-shaped object: the driver only needs perception/control/geometry."""

    return SimpleNamespace(
        perception=[source or RingSource()],
        control=[sink or GestureSink()],
        geometry=geometry or ScreenGeometry((200, 200), (400, 400)),
        pointer=pointer,
    )


def test_validate_pointer_reads_the_frame_through_the_safety_rule():
    from artemis.perception.base import Target

    driver = UvcHidDriver(_bare_session())

    inside = asyncio.run(
        driver.validate_pointer(Target("t", (0.4, 0.4, 0.6, 0.6), 0.9, "ocr"))
    )
    outside = asyncio.run(
        driver.validate_pointer(Target("t", (0.0, 0.0, 0.2, 0.2), 0.9, "ocr"))
    )

    assert inside.ok is True and inside.incident is None
    assert outside.ok is False and outside.incident == "pointer_off_target"


def test_validate_pointer_by_diff_reports_missing_without_a_tracker():
    from artemis.perception.base import Target

    driver = UvcHidDriver(_bare_session())

    result = asyncio.run(
        driver.validate_pointer_by_diff(Target("t", (0.4, 0.4, 0.6, 0.6), 0.9, "ocr"))
    )

    assert result.ok is False
    assert result.incident == "pointer_missing"
    assert result.pointer is None


def test_pointer_control_is_bound_to_the_same_controller_and_geometry():
    """Reflex skills enter through the same verified tap path the agent uses."""
    from artemis.control.hid import HidControlSink
    from artemis.devices.geometry import ScreenGeometry as Geometry
    from artemis.reflex.mouse import PointerSession, SessionTapController
    from artemis.reflex.pointer_control import PointerControl

    geometry = Geometry((449, 974), (1080, 2400))
    pointer = PointerSession(
        SimpleNamespace(mouse_move=lambda dx, dy: None, mouse_click=lambda: None),
        frame_size=(449, 974),
    )
    pointer.connected = True
    controller = SessionTapController(pointer, capture=None)
    sink = HidControlSink(pointer, controller, geometry=geometry)

    driver = UvcHidDriver(_bare_session(sink=sink, geometry=geometry), platform="ios")

    control = driver.pointer_control()

    assert isinstance(control, PointerControl)
    assert control.controller is controller
    assert control.session is pointer
    assert control.geometry is geometry


class RitualPointer:
    """A pointer session that records its connect ritual (preflight -> Cmd+H -> home)."""

    def __init__(self, events, *, home_screen=True, anchor_on_connect=True):
        self.connected = False
        self.connects = 0
        self.events = events
        self.home_screen = home_screen
        self.anchor_on_connect = anchor_on_connect

    def connect(self):
        self.connects += 1
        self.connected = True
        self.events.append("pointer_connect")

    def home(self):
        self.events.append("pointer_home")


def test_connect_runs_the_pointer_ritual_when_the_policy_asks():
    events = []
    pointer = RitualPointer(events)
    driver = UvcHidDriver(_bare_session(pointer=pointer), platform="ios")

    asyncio.run(driver.connect())

    assert pointer.connects == 1
    assert pointer.connected is True
    assert events == ["pointer_connect"], "the driver must not home a second time"


def test_connect_skips_the_pointer_ritual_for_a_target_that_asks_for_none():
    """A desktop is already on the screen it wants: no Cmd+H, no anchor report."""
    events = []
    pointer = RitualPointer(events, home_screen=False, anchor_on_connect=False)
    driver = UvcHidDriver(_bare_session(pointer=pointer), platform="macos")

    asyncio.run(driver.connect())

    assert pointer.connects == 0
    assert events == []


def test_the_first_observation_prepares_the_pointer_before_it_reads_the_frame():
    events = []

    class OrderedSource(RingSource):
        async def snapshot(self):
            events.append("snapshot")
            return await super().snapshot()

    pointer = RitualPointer(events)
    driver = UvcHidDriver(_bare_session(pointer=pointer, source=OrderedSource()))

    asyncio.run(driver.get_screen_data())
    asyncio.run(driver.get_screen_data())

    assert events.count("pointer_connect") == 1, "one ritual, not one per frame"
    assert events[:2] == ["pointer_connect", "snapshot"]


def test_a_failed_pointer_prep_still_yields_the_frame():
    events = []

    class BrokenPointer(RitualPointer):
        def connect(self):
            self.connects += 1
            raise RuntimeError("no HID sink")

    pointer = BrokenPointer(events)
    driver = UvcHidDriver(_bare_session(pointer=pointer))

    data = asyncio.run(driver.get_screen_data())

    assert data.screenshot_bytes
    assert pointer.connects == 1


def test_an_unexpected_capture_failure_becomes_an_incident_not_an_exception():
    """A capture crash is data the caller can act on, not a lost run."""

    class ExplodingSource(RingSource):
        async def snapshot(self):
            raise RuntimeError("avfoundation exploded")

    driver = UvcHidDriver(_bare_session(source=ExplodingSource()))

    with pytest.raises(UnhealthyFrame) as excinfo:
        asyncio.run(driver.get_screen_data())

    assert excinfo.value.incident == incident_for_error(RuntimeError("avfoundation exploded"))


def test_press_key_routes_back_to_the_sink_gesture():
    sink = GestureSink()
    driver = UvcHidDriver(_bare_session(sink=sink), platform="ios")

    assert asyncio.run(driver.press_key(" Back ")) is True

    assert sink.calls == ["go_back"], "the keyboard would refuse BACK"


def test_other_keys_still_reach_the_hid_keyboard():
    sink = GestureSink()
    driver = UvcHidDriver(_bare_session(sink=sink), platform="ios")

    assert asyncio.run(driver.press_key("enter")) is True

    assert sink.calls == [("press_key", "enter")]


# --- the pointer must be connected before anyone observes (real-device finding) ---------


def test_prepare_pointer_once_runs_the_ritual_one_time():
    from artemis.drivers.uvc_hid import prepare_pointer_once

    events = []
    pointer = RitualPointer(events)
    session = _bare_session(pointer=pointer)

    prepare_pointer_once(session)
    prepare_pointer_once(session)

    assert pointer.connects == 1, "connect is idempotent: one ritual, not one per call"


def test_prepare_pointer_once_skips_a_target_that_asks_for_no_ritual():
    from artemis.drivers.uvc_hid import prepare_pointer_once

    events = []
    pointer = RitualPointer(events, home_screen=False, anchor_on_connect=False)

    prepare_pointer_once(_bare_session(pointer=pointer))

    assert pointer.connects == 0


def test_prepare_pointer_once_never_hides_the_screen_on_a_broken_hid_link():
    from artemis.drivers.uvc_hid import prepare_pointer_once

    class Broken:
        connected = False
        home_screen = True

        def connect(self):
            raise RuntimeError("ESP32 HID not ready: mounted=0")

    prepare_pointer_once(_bare_session(pointer=Broken()))  # must not raise


def test_connect_does_not_repeat_the_ritual_on_an_already_connected_pointer():
    events = []
    pointer = RitualPointer(events)
    driver = UvcHidDriver(_bare_session(pointer=pointer))

    asyncio.run(driver.connect())
    asyncio.run(driver.connect())

    assert pointer.connects == 1
