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


# --- MC1: a moving window on the desktop must not cost clicks (2026-11-27) -----------


def _control():
    calls: list[str] = []

    class _Control:
        def press_named_key(self, name):
            calls.append(f"key:{name}")
            return 1.0

        def type_text(self, text):
            calls.append(f"type:{text}")
            return 1.0

        def _timed(self, command):
            calls.append(command)
            return 1.0

    return _Control(), calls


def _inspect(apps):
    """A window.inspect whose frontmost app walks through ``apps`` (None = unknown)."""

    state = {"index": 0}

    class _Inspect:
        def foreground(self):
            index = min(state["index"], len(apps) - 1)
            state["index"] += 1
            return apps[index]

    return _Inspect()


def test_launch_goes_full_screen_once_the_app_is_frontmost(monkeypatch):
    from artemis.drivers.macos.extension import MacosAppLifecycle

    monkeypatch.delenv("ARTEMIS_MACOS_FULLSCREEN_LAUNCH", raising=False)
    control, calls = _control()
    frontmost = SimpleNamespace(
        name="Google Chrome", app_id="com.google.Chrome", bounds=(0, 0, 800, 900)
    )
    lifecycle = MacosAppLifecycle(control, window_inspect=_inspect([frontmost]))

    result = lifecycle.launch("Chrome")

    assert result.accepted is True
    assert "key:ctrl+cmd+f" in calls, "the launched app is full-screened"
    assert "went full screen" in result.detail


def test_launch_does_not_full_screen_the_wrong_app(monkeypatch):
    """The chord is a toggle: sending it before Chrome is frontmost hits the terminal."""

    from artemis.drivers.macos.extension import MacosAppLifecycle

    monkeypatch.delenv("ARTEMIS_MACOS_FULLSCREEN_LAUNCH", raising=False)
    control, calls = _control()
    terminal = SimpleNamespace(
        name="Terminal", app_id="com.apple.Terminal", bounds=(0, 0, 500, 500)
    )
    import artemis.drivers.macos.extension as extension

    lifecycle = MacosAppLifecycle(control, window_inspect=_inspect([terminal]))
    original = extension.FULLSCREEN_SETTLE_S
    extension.FULLSCREEN_SETTLE_S = 0.05
    try:
        result = lifecycle.launch("Chrome")
    finally:
        extension.FULLSCREEN_SETTLE_S = original

    assert "key:ctrl+cmd+f" not in calls
    assert "did not become frontmost" in result.detail


def test_an_already_full_screen_app_is_left_alone(monkeypatch):
    from artemis.drivers.macos.extension import MacosAppLifecycle

    monkeypatch.delenv("ARTEMIS_MACOS_FULLSCREEN_LAUNCH", raising=False)
    control, calls = _control()
    chrome = SimpleNamespace(
        name="Google Chrome", app_id="com.google.Chrome", bounds=(0, 0, 1000, 1000)
    )
    lifecycle = MacosAppLifecycle(control, window_inspect=_inspect([chrome]))

    result = lifecycle.launch("Chrome")

    assert "key:ctrl+cmd+f" not in calls, "the chord is a toggle; re-sending leaves full screen"
    assert "already full screen" in result.detail


def test_without_window_inspect_the_chord_is_not_sent(monkeypatch):
    from artemis.drivers.macos.extension import MacosAppLifecycle

    monkeypatch.delenv("ARTEMIS_MACOS_FULLSCREEN_LAUNCH", raising=False)
    control, calls = _control()

    result = MacosAppLifecycle(control).launch("Chrome")

    assert "key:ctrl+cmd+f" not in calls
    assert "no window.inspect" in result.detail


def test_the_full_screen_launch_can_be_switched_off(monkeypatch):
    from artemis.drivers.macos.extension import MacosAppLifecycle

    monkeypatch.setenv("ARTEMIS_MACOS_FULLSCREEN_LAUNCH", "0")
    control, calls = _control()
    chrome = SimpleNamespace(
        name="Google Chrome", app_id="com.google.Chrome", bounds=(0, 0, 800, 900)
    )

    MacosAppLifecycle(control, window_inspect=_inspect([chrome])).launch("Chrome")

    assert "key:ctrl+cmd+f" not in calls


def test_the_vocabulary_declares_fullscreen():
    from artemis.core.keyboard import resolve_press_key
    from artemis.drivers.macos.extension import MACOS_VOCABULARY

    assert resolve_press_key("fullscreen", MACOS_VOCABULARY) == "ctrl+cmd+f"


def test_the_prompt_teaches_how_to_describe_an_input_field():
    """Neither the schema note nor a docstring changes what the Operator writes.

    The locator answers in rectangles; a bare noun ("Chrome 地址栏") came back as a box
    269 grid units tall that included the tab strip, the bookmarks bar and the page's own
    search box, while the same frame with "地址栏里显示网址的白条" came back 31 units tall
    (2026-11-27). The rule lives in the prompt, so the prompt is what gets pinned.
    """

    from artemis.drivers.macos.extension import build_macos_extension

    body = "\n".join(
        section.body
        for section in build_macos_extension(RecordingControl()).prompt_guidance.sections
    )

    assert "Describing an input field" in body
    assert "where" in body and "literal" in body and "shape" in body
    assert "Never a bare noun" in body
