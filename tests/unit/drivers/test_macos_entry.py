"""PR-B: the macOS target reaches Artemis through the normal platform entry points."""

from __future__ import annotations

import pytest

from artemis.runtime.device_pool import MACOS_DEVICE_ID, resolve_target
from third_party.mobile_use.context import DeviceContext, DevicePlatform


def test_resolve_target_accepts_macos_without_consulting_the_adb_pool():
    called = []

    platform, device_id = resolve_target("macos", None, select=lambda: called.append(1))

    assert platform is DevicePlatform.MACOS
    assert device_id == MACOS_DEVICE_ID
    assert called == [], "a macOS rig must never ask the ADB pool for a device"


def test_an_explicit_macos_device_id_wins():
    platform, device_id = resolve_target("macos", "mac-studio")

    assert platform is DevicePlatform.MACOS
    assert device_id == "mac-studio"


def test_an_unknown_platform_still_fails_loudly():
    with pytest.raises(ValueError) as excinfo:
        resolve_target("beos")

    assert "android" in str(excinfo.value)
    assert "macos" in str(excinfo.value)


def test_the_device_context_carries_the_macos_family_and_screen(monkeypatch):
    from artemis.drivers.macos.config import macos_device_context

    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/cu.fake")
    monkeypatch.setenv("ARTEMIS_MACOS_SCREEN_SIZE", "2560x1440")

    context = macos_device_context("macos-uvc")

    assert isinstance(context, DeviceContext)
    assert context.mobile_platform is DevicePlatform.MACOS
    assert (context.device_width, context.device_height) == (2560, 1440)


def test_the_factory_request_for_macos_names_the_topology_profile():
    from types import SimpleNamespace

    from artemis.drivers.factory import _composition_request

    ctx = SimpleNamespace(
        device=SimpleNamespace(
            mobile_platform=DevicePlatform.MACOS,
            device_id="macos-uvc",
            device_width=1920,
            device_height=1080,
        )
    )

    request = _composition_request(ctx)

    assert request.platform == "macos"
    assert request.profile_id == "uvc_hid"
    assert request.capability_ids
