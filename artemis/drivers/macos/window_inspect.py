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

"""macOS frontmost-application inspection (ADR-020).

On this rig the desktop under the capture card may be the very machine the runner
executes on (the 2026-11-19 run drove its own Terminal), so the OS can answer
"which application is in front" exactly instead of the runner inferring it from a
menu-bar crop: ``NSWorkspace`` answers in microseconds and ``CGWindowList`` supplies
the window rectangles.

That shortcut is a **declared precondition, not a general capability**:

* it is only right when host == target; on a Mac reached only through HDMI-in /
  HID-out, the local ``NSWorkspace`` describes the *wrong* machine, so the port is
  left out entirely (``ARTEMIS_MACOS_FOREGROUND=0``) and the guards stay dormant;
* the capability is declared with the ``host==target`` precondition so the capability
  view never claims more than the smoke evidence supports (contract §5.3).

Both readers are injectable so the logic is testable without AppKit.
"""

from __future__ import annotations

import os
from typing import Callable

from artemis.core.window import ForegroundApp

__all__ = [
    "BUNDLE_FAMILIES",
    "ENV_FOREGROUND",
    "MacosWindowInspect",
    "appkit_available",
    "family_for_bundle",
    "foreground_enabled",
]

#: Bundle id (lower-case) -> :class:`artemis.core.keyboard.AppFamily` value. Only the
#: applications the rig actually drives are listed; everything else reports ``""``
#: (unknown family), which is a fact rather than an error.
BUNDLE_FAMILIES: dict[str, str] = {
    "com.apple.safari": "browser",
    "com.google.chrome": "browser",
    "com.microsoft.edgemac": "browser",
    "org.mozilla.firefox": "browser",
    "com.brave.browser": "browser",
    "com.vivaldi.vivaldi": "browser",
    "com.apple.finder": "finder",
    "com.apple.terminal": "terminal",
    "com.googlecode.iterm2": "terminal",
    "dev.warp.warp-stable": "terminal",
    "com.apple.systempreferences": "settings",
    "com.apple.systemsettings": "settings",
}

#: ``ARTEMIS_MACOS_FOREGROUND=0`` turns the local read off for a remote Mac, where the
#: local frontmost application says nothing about the target.
ENV_FOREGROUND = "ARTEMIS_MACOS_FOREGROUND"


def family_for_bundle(bundle_id: str | None) -> str:
    """``com.google.Chrome`` -> ``browser``; unknown bundles -> ``""``."""

    return BUNDLE_FAMILIES.get(str(bundle_id or "").strip().lower(), "")


def foreground_enabled() -> bool:
    raw = str(os.environ.get(ENV_FOREGROUND, "1")).strip().lower()
    return raw not in {"0", "false", "off", "no"}


def appkit_available() -> bool:
    """Whether this interpreter can talk to AppKit/Quartz (offline, no TCC prompt)."""

    try:
        import AppKit  # noqa: F401
        import Quartz  # noqa: F401
    except Exception:  # noqa: BLE001 - a missing framework is an expected answer
        return False
    return True


def _read_frontmost() -> tuple[str, str, int] | None:
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        return None
    bundle = str(app.bundleIdentifier() or "").strip()
    name = str(app.localizedName() or "").strip()
    if not bundle and not name:
        return None
    return bundle or name, name, int(app.processIdentifier())


def _read_bounds(pid: int) -> tuple[float, float, float, float] | None:
    """Union of the application's on-screen layer-0 windows, in screen points."""

    from Quartz import (
        CGWindowListCopyWindowInfo,
        kCGNullWindowID,
        kCGWindowBounds,
        kCGWindowLayer,
        kCGWindowListOptionOnScreenOnly,
        kCGWindowOwnerPID,
    )

    infos = CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID) or []
    left = top = float("inf")
    right = bottom = float("-inf")
    for info in infos:
        try:
            if int(info.get(kCGWindowOwnerPID, -1)) != pid:
                continue
            if int(info.get(kCGWindowLayer, 0)) != 0:
                continue
            rect = dict(info.get(kCGWindowBounds) or {})
            x, y = float(rect.get("X", 0.0)), float(rect.get("Y", 0.0))
            width, height = float(rect.get("Width", 0.0)), float(rect.get("Height", 0.0))
        except (TypeError, ValueError):
            continue
        if width <= 0 or height <= 0:
            continue
        left, top = min(left, x), min(top, y)
        right, bottom = max(right, x + width), max(bottom, y + height)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def _read_screen() -> tuple[float, float] | None:
    from AppKit import NSScreen

    screens = NSScreen.screens() or []
    if not screens:
        return None
    frame = screens[0].frame()
    width, height = float(frame.size.width), float(frame.size.height)
    if width <= 0 or height <= 0:
        return None
    return width, height


def _to_normalized(
    rect: tuple[float, float, float, float], screen: tuple[float, float]
) -> tuple[int, int, int, int] | None:
    """Screen points -> the action layer's 0-1000 grid, clamped to the screen."""

    screen_width, screen_height = screen
    left, top, right, bottom = rect

    def clamp(value: float) -> int:
        return int(max(0, min(1000, round(value))))

    normalized = (
        clamp(left * 1000.0 / screen_width),
        clamp(top * 1000.0 / screen_height),
        clamp(right * 1000.0 / screen_width),
        clamp(bottom * 1000.0 / screen_height),
    )
    if normalized[2] <= normalized[0] or normalized[3] <= normalized[1]:
        return None
    return normalized


class MacosWindowInspect:
    """The macOS ``window.inspect`` port: who is frontmost, and where its windows are."""

    def __init__(
        self,
        *,
        read_frontmost: Callable[[], tuple[str, str, int] | None] | None = None,
        read_bounds: Callable[[int], tuple[float, float, float, float] | None] | None = None,
        read_screen: Callable[[], tuple[float, float] | None] | None = None,
    ) -> None:
        self._read_frontmost = read_frontmost or _read_frontmost
        self._read_bounds = read_bounds or _read_bounds
        self._read_screen = read_screen or _read_screen

    def foreground(self) -> ForegroundApp | None:
        read = self._read_frontmost()
        if read is None:
            return None
        app_id, name, pid = read
        try:
            screen = self._read_screen()
            rect = self._read_bounds(pid) if screen is not None else None
        except (OSError, RuntimeError, ValueError, AttributeError, ImportError):
            screen, rect = None, None
        bounds = _to_normalized(rect, screen) if (rect is not None and screen is not None) else None
        return ForegroundApp(
            app_id=app_id,
            name=name,
            family=family_for_bundle(app_id),
            bounds=bounds,
        )


def build_macos_window_inspect() -> MacosWindowInspect | None:
    """The port when the framework is present and the operator did not opt out."""

    if not foreground_enabled() or not appkit_available():
        return None
    return MacosWindowInspect()
