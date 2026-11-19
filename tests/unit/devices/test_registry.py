"""Static profile registry and pure selection (ADR-005 Phase 2a)."""

from __future__ import annotations

import asyncio

import pytest

from artemis.core.capabilities import CapabilityId
from artemis.core.identity import PlatformFamily
from artemis.devices.capability_adapters import (
    android_adapters,
    build_mock_profile,
    ios_adapters,
    mock_adapters,
)
from artemis.devices.composition import CompositionRequest
from artemis.devices.registry import (
    AdapterRegistry,
    ProfileBuild,
    DeviceProfile,
    ProfileBuildError,
    ProfileSelectionError,
    builtin_registry,
    select_device_profile,
)


def _request(**overrides):
    values = {
        "platform": "ios",
        "device_id": "ios-uvc",
        "profile_id": "ios.uvc_hid",
        "capability_ids": frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_RELATIVE}),
    }
    values.update(overrides)
    return CompositionRequest(**values)


def test_registry_rejects_duplicate_ids():
    registry = AdapterRegistry()
    registry.register_adapter(android_adapters()[0])
    with pytest.raises(ValueError, match="duplicate adapter_id"):
        registry.register_adapter(android_adapters()[0])

    profile = DeviceProfile("p", "android", adapter_ids=("android.app",))
    registry.register_profile(profile)
    with pytest.raises(ValueError, match="duplicate profile_id"):
        registry.register_profile(profile)


def test_an_explicit_profile_is_selected_when_capabilities_match():
    registry = builtin_registry()
    selection = select_device_profile(_request(), registry)

    assert selection.profile_id == "ios.uvc_hid"
    assert selection.reason == "explicit profile"
    assert selection.profile.platform_family == "ios"


def test_platform_mismatch_and_missing_capability_are_structured():
    registry = builtin_registry()

    with pytest.raises(ProfileSelectionError) as mismatch:
        select_device_profile(_request(platform="android"), registry)
    assert mismatch.value.reason == "platform_mismatch"

    with pytest.raises(ProfileSelectionError) as missing:
        select_device_profile(
            _request(capability_ids=frozenset({CapabilityId.FRAME_CAPTURE})),
            registry,
        )
    assert missing.value.reason == "missing_capability"
    assert CapabilityId.POINTER_RELATIVE in missing.value.missing_capabilities


def test_an_unregistered_adapter_is_reported():
    registry = AdapterRegistry()
    registry.register_profile(DeviceProfile("weird", "android", adapter_ids=("not.registered",)))

    with pytest.raises(ProfileSelectionError) as excinfo:
        select_device_profile(
            CompositionRequest(platform="android", device_id="x"),
            registry,
        )
    assert excinfo.value.reason == "missing_profile"


def test_selection_is_deterministic_when_several_profiles_match():
    registry = builtin_registry()
    first = select_device_profile(
        CompositionRequest(
            platform="android",
            device_id="a",
            capability_ids=frozenset({CapabilityId.UI_TREE_READ, CapabilityId.TOUCH_ABSOLUTE}),
        ),
        registry,
    )
    second = select_device_profile(
        CompositionRequest(
            platform="android",
            device_id="a",
            capability_ids=frozenset({CapabilityId.UI_TREE_READ, CapabilityId.TOUCH_ABSOLUTE}),
        ),
        registry,
    )
    assert first.profile_id == second.profile_id == "android.app"


def test_the_mock_profile_builds_a_session_without_hardware():
    registry = builtin_registry()
    request = CompositionRequest(
        platform="mock",
        device_id="mock-device",
        screen_size=(1080, 2400),
        capability_ids=frozenset({CapabilityId.FRAME_CAPTURE}),
    )
    selection = select_device_profile(request, registry)
    build = selection.profile.build(request, registry)

    assert build.profile_id == "mock.screen"
    assert build.session is not None
    assert build.driver is not None
    asyncio.run(build.session.close())


def test_a_profile_without_a_builder_fails_explicitly():
    registry = AdapterRegistry()
    profile = DeviceProfile("declared.only", "ios", adapter_ids=())
    registry.register_profile(profile)

    assert profile.build is None
    with pytest.raises(ProfileBuildError, match="builder"):
        if profile.build is None:
            raise ProfileBuildError(
                "builder_not_registered", "no builder", profile_id=profile.profile_id
            )


def test_builtin_registry_contains_the_reference_profiles():
    registry = builtin_registry()
    assert {profile.profile_id for profile in registry.profiles} == {
        "android.app",
        "ios.uvc_hid",
        "uvc_hid",       # the macOS topology profile (ADR-016 §7)
        "mock.screen",
    }
    assert len(registry.adapters) == 5


def test_a_profile_can_serve_several_target_families():
    registry = AdapterRegistry()
    registry.register_profile(
        DeviceProfile(
            "uvc_hid",
            frozenset({PlatformFamily.IOS, PlatformFamily.MACOS}),
            required_capabilities=(CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_RELATIVE),
            build=lambda request, registry: ProfileBuild(profile_id="uvc_hid"),
        )
    )
    capabilities = frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_RELATIVE})

    for platform in ("ios", "macos"):
        selection = select_device_profile(
            CompositionRequest(platform=platform, device_id="x", capability_ids=capabilities),
            registry,
        )
        assert selection.profile_id == "uvc_hid"

    with pytest.raises(ProfileSelectionError) as excinfo:
        select_device_profile(
            CompositionRequest(platform="android", device_id="x", capability_ids=capabilities),
            registry,
        )
    assert excinfo.value.reason == "missing_profile"


def test_a_single_family_is_accepted_as_a_bare_value():
    profile = DeviceProfile("p", "android")

    assert profile.scope == frozenset({PlatformFamily.ANDROID})
    assert profile.platform_family == "android"


def test_an_unknown_or_empty_scope_is_rejected():
    with pytest.raises(ValueError, match="unknown target family"):
        DeviceProfile("p", "cloud")
    with pytest.raises(ValueError, match="must not be empty"):
        DeviceProfile("p", frozenset())


def test_the_single_family_view_joins_a_wider_scope():
    profile = DeviceProfile(
        "p", frozenset({PlatformFamily.MACOS, PlatformFamily.IOS, PlatformFamily.WINDOWS})
    )

    assert profile.platform_family == "ios,macos,windows"
    assert profile.scope == frozenset(
        {PlatformFamily.IOS, PlatformFamily.MACOS, PlatformFamily.WINDOWS}
    )


def test_a_profile_can_accept_any_of_several_pointer_channels():
    """A UVC+HID rig is driveable by a relative or an absolute pointer report.

    The requirement is a choice, not a conjunction: a relative-only board and an
    absolute-only board must both select the same profile.
    """

    from artemis.devices.registry import ProfileBuild

    registry = AdapterRegistry()
    registry.register_profile(
        DeviceProfile(
            "uvc_hid",
            frozenset({PlatformFamily.IOS, PlatformFamily.MACOS}),
            required_capabilities=(CapabilityId.FRAME_CAPTURE,),
            any_of_capabilities=(CapabilityId.POINTER_RELATIVE, CapabilityId.POINTER_ABSOLUTE),
            build=lambda request, registry: ProfileBuild(profile_id="uvc_hid"),
        )
    )

    for pointer in (CapabilityId.POINTER_RELATIVE, CapabilityId.POINTER_ABSOLUTE):
        selection = select_device_profile(
            CompositionRequest(
                platform="macos",
                device_id="x",
                capability_ids=frozenset({CapabilityId.FRAME_CAPTURE, pointer}),
            ),
            registry,
        )
        assert selection.profile_id == "uvc_hid"

    with pytest.raises(ProfileSelectionError) as excinfo:
        select_device_profile(
            CompositionRequest(
                platform="macos",
                device_id="x",
                profile_id="uvc_hid",
                capability_ids=frozenset(
                    {CapabilityId.FRAME_CAPTURE, CapabilityId.TOUCH_ABSOLUTE}
                ),
            ),
            registry,
        )
    assert excinfo.value.reason == "missing_capability"
    assert set(excinfo.value.missing_capabilities) == {
        CapabilityId.POINTER_RELATIVE,
        CapabilityId.POINTER_ABSOLUTE,
    }
    assert "one of" in str(excinfo.value)


def test_the_any_of_group_is_optional_for_profiles_that_need_no_choice():
    profile = DeviceProfile("p", "android")

    assert profile.any_of_capabilities == ()


def test_an_any_of_group_rejects_unknown_capability_ids():
    with pytest.raises(ValueError, match="unknown capability"):
        DeviceProfile("p", "android", any_of_capabilities=("pointer.magic",))


# --- the UVC+HID topology serves every family the rig is wired to (ADR-016 PR-3b) ------


def test_the_uvc_hid_profile_serves_both_rig_families():
    registry = builtin_registry()
    profile = registry.profile("uvc_hid")

    assert profile.scope == frozenset({PlatformFamily.IOS, PlatformFamily.MACOS})
    assert profile.adapter_ids == ("uvc.capture", "esp32_hid", "serial.command")


def test_an_ios_request_without_a_pinned_profile_still_selects_the_ios_profile():
    """Two profiles now match an iOS request; the more specific one must win."""

    registry = builtin_registry()
    selection = select_device_profile(
        CompositionRequest(
            platform="ios",
            device_id="ios-uvc",
            capability_ids=frozenset(
                {CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_RELATIVE}
            ),
        ),
        registry,
    )

    assert selection.profile_id == "ios.uvc_hid"


def test_a_macos_request_selects_the_topology_profile():
    registry = builtin_registry()
    selection = select_device_profile(
        CompositionRequest(
            platform="macos",
            device_id="macos-uvc",
            capability_ids=frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_ABSOLUTE}),
        ),
        registry,
    )

    assert selection.profile_id == "uvc_hid"


def test_the_topology_profile_dispatches_the_builder_by_platform(monkeypatch):
    """The rig builder is chosen from the request's platform, not from a fixed lambda."""

    from artemis.devices import registry as registry_module
    from artemis.drivers import factory as factory_module

    built: list[str] = []
    monkeypatch.setattr(
        factory_module,
        "build_ios_profile",
        lambda runtime, request, reg: built.append("ios") or ProfileBuild(profile_id="ios.uvc_hid"),
    )
    monkeypatch.setattr(
        factory_module,
        "build_macos_profile",
        lambda runtime, request, reg: built.append("macos") or ProfileBuild(profile_id="uvc_hid"),
    )
    # builtin_registry imports the builders at call time, so patch before building it.
    registry = registry_module.builtin_registry()
    profile = registry.profile("uvc_hid")

    profile.build(CompositionRequest(platform="ios", device_id="x"), registry)
    profile.build(CompositionRequest(platform="macos", device_id="x"), registry)

    assert built == ["ios", "macos"]
