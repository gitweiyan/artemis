"""The capability view must name the observation backend that is actually serving.

Before ADR-016 the Android session declared ``manifest:AppAutomationSource`` no matter
whether the helper or UIAutomator2 produced the frame. These tests pin the honest name.
"""

from __future__ import annotations

import pytest

from artemis.core.capabilities import CapabilityId, CapabilityState
from artemis.core.capability_registry import ProbeResult
from artemis.core.identity import PlatformFamily
from artemis.devices.access_means import Backend, find_backend
from artemis.devices.app_session import build_app_session
from artemis.perception.app_automation import AppAutomationSource


class FakeDriver:
    """The part of ``BaseDeviceDriver`` an app source needs."""

    capabilities = None

    def __init__(self, backend=None, screen_size=(1080, 2400)):
        self.observation_means = backend
        self.screen_size = screen_size
        self.last_capture_error = False

    async def get_screen_data(self):
        raise AssertionError("these tests never touch the device")


def _backend(backend_id: str) -> Backend:
    backend = find_backend(backend_id)
    assert backend is not None, backend_id
    return backend


def test_the_manifest_names_the_active_backend():
    source = AppAutomationSource(FakeDriver(_backend("android.helper")))

    assert source.capability_manifest.adapter_id == "android.helper"


def test_the_manifest_falls_back_to_the_channel_when_no_backend_is_known_yet():
    source = AppAutomationSource(FakeDriver(None))

    assert source.capability_manifest.adapter_id == "ui.tree"


def test_the_declaration_carries_the_backend_preconditions():
    source = AppAutomationSource(FakeDriver(_backend("android.helper")))
    declaration = next(
        item
        for item in source.capability_manifest.declarations
        if item.capability_id == CapabilityId.UI_TREE_READ
    )

    assert declaration.preconditions == ("adb.authorized", "helper.installed")


def test_a_backend_without_preconditions_declares_none_of_its_own():
    bare = Backend(
        backend_id="custom.backend",
        means_id="ui.tree",
        scope=frozenset({PlatformFamily.ANDROID}),
        provides=frozenset({CapabilityId.UI_TREE_READ}),
    )
    source = AppAutomationSource(FakeDriver(bare))

    assert source.capability_manifest.adapter_id == "custom.backend"
    assert all(item.preconditions == () for item in source.capability_manifest.declarations)


def test_a_driver_that_does_not_serve_the_app_channel_is_ignored():
    # A relative-pointer rig has no tree backend; a stray `observation_means` attribute
    # must not be mistaken for one.
    source = AppAutomationSource(FakeDriver(object()))

    assert source.observation_means is None
    assert source.capability_manifest.adapter_id == "ui.tree"


def test_probing_reports_the_serving_backend_only_when_one_is_known():
    unknown = AppAutomationSource(FakeDriver(None))
    assert unknown.probe_capabilities() == {}

    known = AppAutomationSource(FakeDriver(_backend("android.helper")))
    probes = known.probe_capabilities()

    assert probes[CapabilityId.UI_TREE_READ] == ProbeResult(True, "android.helper")
    assert probes[CapabilityId.FRAME_CAPTURE].source == "android.helper"


def test_the_session_capability_view_names_the_serving_backend():
    session = build_app_session(FakeDriver(_backend("android.uiautomator")))

    record = session.capability_view[CapabilityId.UI_TREE_READ]

    assert record.source == "manifest:android.uiautomator"
    assert record.state is CapabilityState.DECLARED
    assert record.preconditions == ("adb.authorized", "uiautomator2.installed")


def test_a_fallback_switches_the_name_in_the_view():
    driver = FakeDriver(_backend("android.helper"))
    session = build_app_session(driver)
    assert session.capability_view[CapabilityId.UI_TREE_READ].source.endswith("android.helper")

    # The client fell back to UIAutomator2 mid-run; the view must follow.
    driver.observation_means = _backend("android.uiautomator")
    assert session.capability_view[CapabilityId.UI_TREE_READ].source.endswith("android.uiautomator")


def test_the_source_still_declares_its_generic_capabilities():
    source = AppAutomationSource(FakeDriver(_backend("android.helper")))

    assert source.capabilities.supports_ui_tree is True
    assert source.capabilities.supports_absolute_tap is False
    assert source.means_id == "ui.tree"


def test_probes_never_touch_the_device():
    source = AppAutomationSource(FakeDriver(_backend("android.helper")))

    # FakeDriver.get_screen_data raises; probing must not reach for a frame.
    assert source.probe_capabilities()


@pytest.mark.parametrize("backend_id", ["android.helper", "android.uiautomator"])
def test_both_android_backends_declare_the_same_channel(backend_id):
    source = AppAutomationSource(FakeDriver(_backend(backend_id)))
    declared = {item.capability_id for item in source.capability_manifest.declarations}

    assert declared == {CapabilityId.UI_TREE_READ, CapabilityId.FRAME_CAPTURE}
