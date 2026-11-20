"""The macOS extension: Spotlight launch, Cmd+[ back, ASCII text, prompt guidance."""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from artemis.core.capabilities import CapabilityId
from artemis.devices.uvc_hid import UvcHidRig, build_uvc_hid_session
from artemis.drivers.macos.extension import (
    MacosTextInput,
    build_macos_extension,
)
from artemis.drivers.macos.policy import MACOS_POLICY
from artemis.drivers.uvc_hid import UvcHidDriver


class Capture:
    def grab(self):
        buffer = BytesIO()
        Image.new("RGB", (10, 10), (200, 200, 200)).save(buffer, "PNG")
        return SimpleNamespace(image=buffer.getvalue(), width=10, height=10, captured_at=1.0)


class RecordingControl:
    def __init__(self):
        self.events = []

    def preflight(self):
        return {}

    def press_named_key(self, key):
        self.events.append(("key", key))

    def type_text(self, text):
        self.events.append(("type", text))

    def _timed(self, command):
        self.events.append(("cmd", command))
        return 0.0

    def mouse_home(self):
        pass

    def mouse_move(self, dx, dy):
        pass

    def mouse_click(self):
        pass

    def mouse_move_abs(self, x, y):
        pass

    def mouse_click_abs(self):
        pass


def test_the_extension_declares_launch_keys_and_text():
    extension = build_macos_extension(RecordingControl())

    assert extension.platform_family == "macos"
    assert set(extension.declared) >= {
        CapabilityId.APP_LAUNCH,
        CapabilityId.KEYBOARD_KEY,
        CapabilityId.TEXT_INPUT,
    }
    assert CapabilityId.GROUNDING_LOCATE not in set(extension.declared)


def test_a_locator_is_declared_only_when_one_is_installed():
    extension = build_macos_extension(RecordingControl(), locator=object())

    assert CapabilityId.GROUNDING_LOCATE in set(extension.declared)


def test_launch_goes_through_spotlight():
    control = RecordingControl()
    extension = build_macos_extension(control)

    result = extension.app_lifecycle.launch("Safari")

    assert result.accepted is True
    assert result.needs_observation is True
    assert control.events == [
        ("key", "spotlight"),
        ("type", "Safari"),
        ("key", "enter"),
    ]


def test_launch_refuses_a_non_ascii_name_before_touching_the_board():
    control = RecordingControl()
    extension = build_macos_extension(control)

    result = extension.app_lifecycle.launch("微信")

    assert result.accepted is False
    assert control.events == []


def test_navigation_uses_the_macos_chords():
    control = RecordingControl()
    navigation = build_macos_extension(control).navigation

    navigation.back()
    navigation.home()
    navigation.app_switch()

    assert control.events == [
        ("cmd", "keymod 8 47"),  # Cmd+[
        ("cmd", "keymod 8 11"),  # Cmd+H (hide)
        ("cmd", "keymod 8 43"),  # Cmd+Tab
    ]


def test_text_input_passes_ascii_and_refuses_chinese():
    policy = MacosTextInput()

    assert policy.prepare("https://a.b/c?d=1").text == "https://a.b/c?d=1"
    with pytest.raises(ValueError, match="ASCII"):
        policy.prepare("杭州到北京")


def test_the_guidance_speaks_macos_and_not_ios():
    guidance = build_macos_extension(RecordingControl()).prompt_guidance

    assert guidance is not None
    body = "\n".join(section.body for section in guidance.sections)
    # ADR-019: the guidance teaches the agent dialect, never the wire chord. ``cmd+l``
    # used to be taught here while the Operator rejected it, which is how the
    # 2026-11-19 run was pushed from the address bar into a locator hit on a terminal.
    assert 'press_key(key="address_bar")' in body
    assert 'press_key(key="cmd+l")' not in body
    assert "spotlight" in body.lower() or "manage_app" in body
    assert "AssistiveTouch" not in body


def test_the_macos_policy_is_the_desktop_policy_plus_semantics():
    assert MACOS_POLICY.policy_id == "macos"
    assert MACOS_POLICY.extension_factory is not None
    assert MACOS_POLICY.pointer.model_id == "os_arrow"
    assert MACOS_POLICY.anchor_on_connect is False


def test_the_driver_launches_through_the_session_extension():
    control = RecordingControl()
    session = build_uvc_hid_session(
        Capture(),
        control,
        rig=UvcHidRig(frame_size=(10, 10), screen_size=(100, 200), pointer_gain=(1.0, 1.0)),
        policy=MACOS_POLICY,
        env={},
    )
    driver = UvcHidDriver(session, platform="macos")

    assert asyncio.run(driver.launch_app("Finder")) is True
    assert ("key", "spotlight") in control.events
    assert ("type", "Finder") in control.events
