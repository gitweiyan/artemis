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

"""The macOS frontmost-application port (ADR-020).

The readers are injected, so these tests describe the conversion and the failure modes
without AppKit: screen points -> the action layer's 0-1000 grid, unknown bundles, and a
missing framework all have a defined answer.
"""

from __future__ import annotations

import pytest

from artemis.drivers.macos.window_inspect import (
    MacosWindowInspect,
    build_macos_window_inspect,
    family_for_bundle,
    foreground_enabled,
)

#: This rig's primary display, in points (the card scaled it to a 1672x1080 frame).
SCREEN = (1728.0, 1117.0)


def _inspect(frontmost, bounds=None, screen=SCREEN, error=None):
    def read_frontmost():
        return frontmost

    def read_bounds(pid):
        if error is not None:
            raise error
        return bounds

    return MacosWindowInspect(
        read_frontmost=read_frontmost,
        read_bounds=read_bounds,
        read_screen=lambda: screen,
    )


@pytest.mark.parametrize(
    "bundle, family",
    [
        ("com.apple.Safari", "browser"),
        ("com.google.Chrome", "browser"),
        ("com.apple.Terminal", "terminal"),
        ("com.googlecode.iterm2", "terminal"),
        ("com.apple.finder", "finder"),
        ("com.tencent.xinWeChat", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_bundle_ids_map_to_the_declared_families(bundle, family):
    assert family_for_bundle(bundle) == family


def test_window_bounds_are_reported_on_the_action_layers_normalized_grid():
    inspect = _inspect(
        ("com.apple.Safari", "Safari", 1234),
        # the union rectangle: left, top, right, bottom in screen points
        bounds=(455.0, 40.0, 1610.0, 900.0),
    )

    app = inspect.foreground()

    assert app is not None
    assert app.family == "browser"
    # 455/1728 -> 263, 40/1117 -> 36, 1610/1728 -> 932, 900/1117 -> 806
    assert app.bounds == (263, 36, 932, 806)


def test_an_unknown_application_still_reports_identity():
    app = _inspect(("com.tencent.xinWeChat", "微信", 99), bounds=None).foreground()

    assert app is not None
    assert app.name == "微信"
    assert app.family == ""
    assert app.bounds is None


def test_no_frontmost_application_is_none():
    assert _inspect(None).foreground() is None


def test_a_failing_window_query_leaves_bounds_unknown_instead_of_fabricating_one():
    app = _inspect(
        ("com.apple.Safari", "Safari", 1234),
        error=OSError("window server unavailable"),
    ).foreground()

    assert app is not None
    assert app.bounds is None, "an unknown rectangle must not become an ownership verdict"


def test_a_window_that_does_not_overlap_the_screen_has_no_usable_bounds():
    app = _inspect(
        ("com.apple.Safari", "Safari", 1234),
        bounds=(2000.0, 2000.0, 2100.0, 2100.0),
    ).foreground()

    assert app is not None
    assert app.bounds is None


def test_the_port_can_be_switched_off_for_a_remote_mac(monkeypatch):
    monkeypatch.setenv("ARTEMIS_MACOS_FOREGROUND", "0")

    assert foreground_enabled() is False
    assert build_macos_window_inspect() is None


def test_the_port_is_built_when_the_framework_is_present(monkeypatch):
    monkeypatch.setenv("ARTEMIS_MACOS_FOREGROUND", "1")

    port = build_macos_window_inspect()

    if port is None:  # pragma: no cover - only on a host without pyobjc
        pytest.skip("AppKit/Quartz unavailable in this interpreter")
    assert isinstance(port, MacosWindowInspect)
