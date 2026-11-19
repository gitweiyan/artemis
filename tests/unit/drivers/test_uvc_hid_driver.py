"""The generic UVC+HID driver: one shape, platform behaviour only via the extension."""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace

from PIL import Image

from artemis.adapters.esp32_control import Esp32BridgeControl  # noqa: F401 - patched in tests
from artemis.devices.uvc_hid import (
    DESKTOP_POLICY,
    NEUTRAL_POLICY,
    InteractionPolicy,
    UvcHidRig,
    build_uvc_hid_session,
)
from artemis.core.capabilities import CapabilityManifest
from artemis.core.platform_extension import PlatformExtension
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
