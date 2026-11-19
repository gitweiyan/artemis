"""The UVC+HID adapter trio is a rig topology, not an iOS property (ADR-016 PR-3b)."""

from __future__ import annotations

from artemis.devices.capability_adapters import ios_adapters, uvc_hid_adapters


def test_uvc_hid_adapters_declares_the_rig_trio():
    ids = [factory.adapter_id for factory in uvc_hid_adapters()]

    assert ids == ["uvc.capture", "esp32_hid", "serial.command"]


def test_ios_adapters_is_the_compat_alias():
    legacy_ids = [factory.adapter_id for factory in ios_adapters()]
    new_ids = [factory.adapter_id for factory in uvc_hid_adapters()]

    assert legacy_ids == new_ids
