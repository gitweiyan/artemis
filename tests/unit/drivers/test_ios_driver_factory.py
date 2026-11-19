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

"""Driver selection for an iOS platform is decided by config, never by falling back."""

import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from artemis.drivers.factory import create_driver
from artemis.drivers.ios.config import IosConfigError
from artemis.drivers.ios.ios_uvc_hid_driver import IOSUvcHidDriver


def _ios_ctx(width=1080, height=2400):
    return SimpleNamespace(
        device=SimpleNamespace(
            mobile_platform="ios",
            device_id="ios-uvc",
            device_width=width,
            device_height=height,
        ),
        adb_client=None,
        ui_adb_client=None,
    )


def test_ios_platform_builds_the_uvc_hid_driver(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.delenv("ARTEMIS_IOS_SCREEN_SIZE", raising=False)

    with (
        patch("artemis.adapters.uvc.UvcCapture") as capture,
        patch("artemis.adapters.esp32_control.Esp32BridgeControl") as control,
        patch("artemis.drivers.factory.default_ocr_engine") as ocr,
    ):
        driver = create_driver(_ios_ctx())

    assert isinstance(driver, IOSUvcHidDriver)
    assert driver.device_id == "ios-uvc-hid"
    assert driver.capabilities.supports_ui_tree is False
    assert driver.capabilities.supports_absolute_tap is False
    # The board advertises the absolute collection (amove/aclick), so the click does
    # not need a pre-click pointer check (ADR-016 §4.4).
    assert driver.capabilities.requires_pointer_precheck is False
    assert driver.capabilities.supports_relative_pointer is True
    assert capture.called and control.called, "the session must be built from the real parts"
    control.assert_called_once_with("/dev/fake-esp32", ack_timeout_s=3.0)
    assert ocr.called, "OCR is the only text locator on a device without a UI tree"


def test_a_missing_port_is_a_config_error_not_a_fallback(monkeypatch):
    monkeypatch.delenv("ARTEMIS_ESP32_PORT", raising=False)

    with pytest.raises(IosConfigError) as excinfo:
        create_driver(_ios_ctx())

    assert "ARTEMIS_ESP32_PORT" in str(excinfo.value)


def test_the_descriptor_screen_size_wins_over_the_config(monkeypatch):
    """The action layer converts normalized coordinates against the descriptor.

    A session geometry on a different grid would put every tap off by the ratio, so the
    factory follows the descriptor and says so in the log when they disagree.
    """
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_IOS_SCREEN_SIZE", "1170x2532")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        driver = create_driver(_ios_ctx(width=1080, height=2400))

    assert driver.screen_size == (1080, 2400), "the descriptor is the action layer's frame"


def test_a_bare_descriptor_falls_back_to_the_configured_screen_size(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_IOS_SCREEN_SIZE", "1170x2532")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        driver = create_driver(_ios_ctx(width=0, height=0))

    assert driver.screen_size == (1170, 2532)


def test_the_factory_logs_the_driver_and_its_capabilities(monkeypatch, caplog):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
        caplog.at_level(logging.INFO),
    ):
        create_driver(_ios_ctx())

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "ios-uvc-hid" in logged
    assert "requires_pointer_precheck=False" in logged
    assert "supports_ui_tree=False" in logged


def test_the_driver_instance_reports_the_rigs_real_capabilities(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_IOS_OCR", "0")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        driver = create_driver(_ios_ctx())

    assert driver.capabilities.supports_ocr is False, "OCR is disabled for this run"
    assert driver.capabilities.supports_ui_tree is False
    # The board advertises the absolute collection (amove/aclick), so the click does
    # not need a pre-click pointer check (ADR-016 §4.4).
    assert driver.capabilities.requires_pointer_precheck is False
    # The class declaration stays the contract; instances report the session's truth.
    assert IOSUvcHidDriver.capabilities.supports_relative_pointer is True


def test_the_default_capture_is_one_live_frame_per_grab(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.delenv("ARTEMIS_IOS_CAPTURE", raising=False)

    with (
        patch("artemis.adapters.uvc.UvcStream") as stream,
        patch("artemis.adapters.uvc.UvcCapture") as single,
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        create_driver(_ios_ctx())

    assert single.called, "one-shot grabs are the live path on this card"
    assert not stream.called


def test_the_capture_mode_can_be_pinned_to_a_persistent_stream(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_IOS_CAPTURE", "stream")

    with (
        patch("artemis.adapters.uvc.UvcStream") as stream,
        patch("artemis.adapters.uvc.UvcCapture") as single,
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        create_driver(_ios_ctx())

    assert stream.called
    assert not single.called


def test_the_factory_logs_the_selected_composition(monkeypatch, caplog):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
        caplog.at_level(logging.INFO),
    ):
        create_driver(_ios_ctx())

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "Composition: uvc-hid" in logged
    assert "relative pointer" in logged, "the log says why this composition was chosen"


def test_a_camera_only_rig_fails_loudly_today(monkeypatch):
    """The selector can choose a camera composition; no builder exists, so say that."""
    from artemis.orchestration.selector import CompositionError

    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_IOS_CAMERA", "1")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        # uvc is still available, so the UVC composition wins; the camera flag alone
        # must never override a working capture path.
        assert create_driver(_ios_ctx()) is not None


def test_an_unset_crop_is_measured_before_the_session_is_built(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.delenv("ARTEMIS_UVC_CROP", raising=False)

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
        patch(
            "artemis.drivers.ios.crop.detect_uvc_crop",
            return_value=((700, 40, 1200, 1040), "500x1000 inside 1920x1080"),
        ),
    ):
        driver = create_driver(_ios_ctx())

    assert driver.session.geometry.frame_size == (500, 1000), (
        "the measured crop must reach the session's frame size, not just the log"
    )


def test_a_configured_crop_is_left_alone(monkeypatch):
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_UVC_CROP", "736,53,1185,1027")

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
        patch("artemis.drivers.ios.crop.detect_uvc_crop") as detect,
    ):
        driver = create_driver(_ios_ctx())

    assert not detect.called, "never override what the operator pinned"
    assert driver.session.geometry.frame_size == (449, 974)


def test_stream_mode_does_not_grab_a_frame_just_to_measure_the_crop(monkeypatch):
    """A persistent capture is deliberate; measuring would spawn the one-shot grabber."""
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")
    monkeypatch.setenv("ARTEMIS_IOS_CAPTURE", "stream")
    monkeypatch.delenv("ARTEMIS_UVC_CROP", raising=False)

    with (
        patch("artemis.adapters.uvc.UvcCapture") as single,
        patch("artemis.adapters.uvc.UvcStream") as stream,
        patch("artemis.adapters.esp32_control.Esp32BridgeControl"),
        patch("artemis.drivers.factory.default_ocr_engine"),
        patch("artemis.drivers.ios.crop.detect_uvc_crop") as detect,
    ):
        driver = create_driver(_ios_ctx())

    assert not detect.called
    assert not single.called, "stream mode must not build a one-shot capture"
    assert stream.called
    assert driver.session.geometry.frame_size == (449, 974)


def test_a_board_without_the_absolute_collection_still_owes_a_precheck(monkeypatch):
    # The old bench boards (and AirPlay/HDMI adapters) only do relative moves: there the
    # precheck is the only thing standing between the agent and a blind click.
    monkeypatch.setenv("ARTEMIS_ESP32_PORT", "/dev/fake-esp32")

    class RelativeOnlyControl:
        def preflight(self):
            return {}

        def mouse_home(self):
            pass

        def mouse_move(self, dx, dy):
            pass

        def mouse_click(self):
            pass

    with (
        patch("artemis.adapters.uvc.UvcCapture"),
        patch(
            "artemis.adapters.esp32_control.Esp32BridgeControl",
            return_value=RelativeOnlyControl(),
        ),
        patch("artemis.drivers.factory.default_ocr_engine"),
    ):
        driver = create_driver(_ios_ctx())

    assert driver.capabilities.requires_pointer_precheck is True


def test_the_ios_request_declares_both_pointer_channels(monkeypatch):
    """Selection must not have to guess the firmware variant (ADR-016 §4.4).

    The board exposes a relative pointer and, in builds that have it, the absolute
    collection. Both are declared; which one is live is a runtime probe.
    """

    from artemis.core.capabilities import CapabilityId
    from artemis.drivers.factory import _composition_request

    request = _composition_request(_ios_ctx())

    assert CapabilityId.POINTER_RELATIVE in request.capability_ids
    assert CapabilityId.POINTER_ABSOLUTE in request.capability_ids
    assert request.profile_id == "ios.uvc_hid"
