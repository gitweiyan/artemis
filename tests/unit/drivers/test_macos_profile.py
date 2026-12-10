"""The macOS profile: one topology, selected by capability and scope (ADR-016)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from artemis.core.capabilities import CapabilityId
from artemis.core.identity import PlatformFamily
from artemis.devices.composition import CompositionRequest
from artemis.devices.descriptors import build_macos_descriptor
from artemis.devices.registry import builtin_registry, select_device_profile
from artemis.drivers.factory import build_macos_profile
from artemis.drivers.macos.config import MacosConfigError, MacosRuntimeConfig
from artemis.drivers.uvc_hid import UvcHidDriver


def _request(**overrides):
    values = {
        "platform": "macos",
        "device_id": "macos-uvc",
        "capability_ids": frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_ABSOLUTE}),
        "uvc_available": True,
    }
    values.update(overrides)
    return CompositionRequest(**values)


def _ctx(width=1920, height=1080):
    return SimpleNamespace(
        device=SimpleNamespace(
            device_id="macos-uvc",
            device_width=width,
            device_height=height,
        ),
        device_session=None,
        device_descriptor=None,
    )


def test_the_registry_selects_uvc_hid_for_a_macos_request():
    selection = select_device_profile(_request(), builtin_registry())

    assert selection.profile_id == "uvc_hid"
    # The topology serves every family the rig is wired to (ADR-016 §7 / PR-3b); iOS
    # additionally keeps its more specific ``ios.uvc_hid`` alias profile.
    assert selection.profile.scope == frozenset({PlatformFamily.IOS, PlatformFamily.MACOS})
    assert selection.profile.platform_family == "ios,macos"


def test_a_relative_only_board_also_selects_the_same_profile():
    selection = select_device_profile(
        _request(
            capability_ids=frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_RELATIVE})
        ),
        builtin_registry(),
    )

    assert selection.profile_id == "uvc_hid"


def test_an_android_request_never_lands_on_the_macos_profile():
    selection = select_device_profile(
        CompositionRequest(
            platform="android",
            device_id="emulator-5554",
            capability_ids=frozenset({CapabilityId.UI_TREE_READ, CapabilityId.TOUCH_ABSOLUTE}),
        ),
        builtin_registry(),
    )

    assert selection.profile_id == "android.app"


def test_the_builder_assembles_a_session_and_a_generic_driver(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/cu.fake")

    with (
        patch("artemis.adapters.uvc.UvcCapture") as capture,
        patch("artemis.adapters.esp32_control.Esp32BridgeControl") as control,
        patch("artemis.drivers.factory.default_ocr_engine", return_value=None),
        patch(
            "artemis.adapters.crop.detect_uvc_crop",
            return_value=((96, 0, 1824, 1080), "1728x1080 inside 1920x1080"),
        ),
    ):
        ctx = _ctx()
        build = build_macos_profile(ctx, _request(), builtin_registry())

    assert build.profile_id == "uvc_hid"
    assert isinstance(build.driver, UvcHidDriver)
    # the letterbox bars are gone: 1728x1080 (16:10) is both frame and screen
    assert build.driver.screen_size == (1728, 1080)
    assert ctx.device_session is build.session
    assert ctx.device_descriptor.platform_family is PlatformFamily.MACOS
    control.assert_called_once_with("/dev/cu.fake", ack_timeout_s=3.0)
    capture.assert_called_once()
    # the measured content rectangle is handed to the capture (no bars downstream)
    assert capture.call_args.kwargs["crop"] == (96, 0, 1824, 1080)


def test_the_profile_requires_the_esp32_port(monkeypatch):
    monkeypatch.delenv("ARTEMIS_ESP32_PORT", raising=False)

    with pytest.raises(MacosConfigError, match="ARTEMIS_ESP32_PORT"):
        build_macos_profile(_ctx(), _request(), builtin_registry())


def test_the_rig_config_reads_the_expected_environment():
    config = MacosRuntimeConfig.from_env(
        {
            "ARTEMIS_ESP32_PORT": "  /dev/cu.usbmodem1  ",
            "ARTEMIS_UVC_DEVICE": "USB Video",
            "ARTEMIS_MACOS_SCREEN_SIZE": "2560x1440",
        }
    )

    assert config.esp32_port == "/dev/cu.usbmodem1"
    assert config.screen_size == (2560, 1440)
    assert config.capture_mode == "frame"


def test_the_macos_descriptor_names_its_platform_and_profile():
    descriptor = build_macos_descriptor(
        device_id="macos-uvc",
        host_id="host-1",
        screen_size=(1920, 1080),
        uvc_device="USB Video",
        esp32_port="/dev/cu.usbmodem1",
    )

    assert descriptor.platform_family is PlatformFamily.MACOS
    assert descriptor.profile_id == "uvc_hid"
    assert len(descriptor.endpoints) == 2
    assert descriptor.display.width_px == 1920


def test_an_explicit_crop_is_never_measured(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/cu.fake")
    monkeypatch.setenv("ARTEMIS_UVC_CROP", "96,0,1824,1080")

    with (
        patch("artemis.adapters.uvc.UvcCapture") as capture,
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine", return_value=None),
        patch("artemis.adapters.crop.detect_uvc_crop") as detector,
    ):
        build = build_macos_profile(_ctx(), _request(), builtin_registry())

    detector.assert_not_called()
    assert capture.call_args.kwargs["crop"] == (96, 0, 1824, 1080)
    assert build.driver.screen_size == (1728, 1080)


def test_an_invalid_crop_is_a_configuration_error():
    from artemis.drivers.macos.config import MacosConfigError

    with pytest.raises(MacosConfigError, match="ARTEMIS_UVC_CROP"):
        MacosRuntimeConfig.from_env(
            {"ARTEMIS_ESP32_PORT": "/dev/x", "ARTEMIS_UVC_CROP": "10,20,5,30"}
        )


@pytest.fixture(autouse=True)
def _restore_process_env():
    """The macOS builder publishes rig defaults into ``os.environ``; undo them here."""

    import os

    keys = ("ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", "ARTEMIS_FLASH_STEP_SUMMARIZER")
    before = {key: os.environ.get(key) for key in keys}
    try:
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_the_macos_profile_publishes_slow_rig_defaults(monkeypatch):
    """A 1080p capture plus an LLM turn cannot fit the 5 s click-freshness default."""
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/cu.fake")
    monkeypatch.delenv("ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", raising=False)
    monkeypatch.delenv("ARTEMIS_FLASH_STEP_SUMMARIZER", raising=False)

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine", return_value=None),
        patch("artemis.adapters.crop.detect_uvc_crop", return_value=(None, "no signal")),
    ):
        build_macos_profile(_ctx(), _request(), builtin_registry())

    import os

    assert os.environ["ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S"] == "30"
    assert os.environ["ARTEMIS_FLASH_STEP_SUMMARIZER"] == "0"


def test_an_operator_pinned_budget_wins(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/cu.fake")
    monkeypatch.setenv("ARTEMIS_MACOS_MAX_OBSERVATION_AGE_S", "12")
    monkeypatch.setenv("ARTEMIS_MACOS_STEP_SUMMARIZER", "1")
    monkeypatch.delenv("ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", raising=False)
    monkeypatch.delenv("ARTEMIS_FLASH_STEP_SUMMARIZER", raising=False)

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine", return_value=None),
        patch("artemis.adapters.crop.detect_uvc_crop", return_value=(None, "no signal")),
    ):
        build_macos_profile(_ctx(), _request(), builtin_registry())

    import os

    assert os.environ["ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S"] == "12"
    assert os.environ["ARTEMIS_FLASH_STEP_SUMMARIZER"] == "1"
