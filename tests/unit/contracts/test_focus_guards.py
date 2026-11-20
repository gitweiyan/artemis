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

"""ADR-020 guards: the burst must notice a focus change, and typing must not follow it.

Both guards exist because keystrokes go to whatever is frontmost and a click can change
that *inside* an action. The 2026-11-19 macOS run is the fixture: a locator hit at
[173, 54] raised the full-screen Terminal over Safari, and the rest of the burst typed
a URL and an Enter into it. The numbers below are that run's.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from artemis.core.capabilities import (
    CapabilityDeclaration,
    CapabilityId,
    CapabilityManifest,
)
from artemis.core.platform_extension import PlatformExtension
from artemis.core.window import ForegroundApp

#: Safari's window union in the 2026-11-19 frames, normalized (the frame was 1672x1080).
SAFARI = ForegroundApp(
    app_id="com.apple.Safari",
    name="Safari",
    family="browser",
    bounds=(272, 37, 963, 833),
)
#: The terminal raised over it by the mislocated click at [173, 54].
TERMINAL = ForegroundApp(
    app_id="com.apple.Terminal",
    name="Terminal",
    family="terminal",
    bounds=(0, 26, 1000, 1000),
)


class ScriptedWindowInspect:
    """Answers ``foreground()`` from a script; the last value repeats."""

    def __init__(self, *apps: ForegroundApp | None) -> None:
        self.apps = list(apps)
        self.reads = 0

    def foreground(self):
        app = self.apps[min(self.reads, len(self.apps) - 1)]
        self.reads += 1
        return app


def _ctx_with(port) -> SimpleNamespace:
    extension = PlatformExtension(
        extension_id="test.window",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.window",
            adapter_version="1",
            declarations=(
                CapabilityDeclaration(CapabilityId.WINDOW_INSPECT),
                CapabilityDeclaration(CapabilityId.TEXT_INPUT),
            ),
        ),
        window_inspect=port,
    )
    return SimpleNamespace(
        device=SimpleNamespace(device_width=1672, device_height=1080),
        device_session=SimpleNamespace(adapter_state={"platform_extension": extension}),
    )


class FakeController:
    def __init__(self) -> None:
        self.taps: list[tuple[int, int]] = []
        self.typed: list[str] = []

    async def tap_at(self, x, y, times=1, delay_ms=100):
        self.taps.append((int(x), int(y)))
        return SimpleNamespace(error=None)

    async def erase_text(self):
        return True

    async def type_text(self, text, clear_existing=True):
        self.typed.append(text)
        return True


def _actuator(port):
    from artemis.mcp.actuators.adb import AdbActuator

    controller = FakeController()
    return AdbActuator(_ctx_with(port), controller), controller


# --- the typing gate ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_typing_is_refused_when_the_target_point_is_outside_the_frontmost_app():
    """[173, 54] is the Terminal's tab strip, not Safari's address bar."""

    actuator, controller = _actuator(ScriptedWindowInspect(SAFARI))

    result = await actuator.input_text("https://flights.ctrip.com", target=(173, 54))

    assert not result.ok
    assert result.code.value == "PRECONDITION_FAILED"
    assert result.incident == "unexpected_focus_change"
    assert "outside Safari" in result.message
    assert controller.taps == [], "nothing may be clicked, let alone typed"
    assert controller.typed == []


@pytest.mark.asyncio
async def test_typing_is_refused_when_the_focus_click_moves_the_frontmost_app():
    """The click lands in Safari's address bar, but the Terminal comes forward."""

    actuator, controller = _actuator(ScriptedWindowInspect(SAFARI, TERMINAL))

    result = await actuator.input_text("https://flights.ctrip.com", target=(584, 56))

    assert not result.ok
    assert result.code.value == "PRECONDITION_FAILED"
    assert "nothing was typed" in result.message
    assert controller.typed == []


@pytest.mark.asyncio
async def test_typing_proceeds_when_the_application_does_not_change():
    actuator, controller = _actuator(ScriptedWindowInspect(SAFARI, SAFARI))

    result = await actuator.input_text("https://flights.ctrip.com", target=(584, 56))

    assert result.ok
    assert controller.typed == ["https://flights.ctrip.com"]


@pytest.mark.asyncio
async def test_a_target_without_the_port_types_exactly_as_before():
    """Android/iOS and a remote Mac have no port: the guard stays dormant."""

    port = ScriptedWindowInspect(SAFARI)
    actuator, controller = _actuator(port)
    actuator.ctx = SimpleNamespace(
        device=SimpleNamespace(device_width=1672, device_height=1080),
        device_session=SimpleNamespace(adapter_state={}),
    )

    result = await actuator.input_text("hello", target=(173, 54))

    assert result.ok
    assert controller.typed == ["hello"]
    assert port.reads == 0
