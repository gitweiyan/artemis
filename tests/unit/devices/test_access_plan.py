"""Access planning: observation and actuation chosen independently (ADR-016).

The old selector fused both axes into one label. These tests pin the two-axis plan and
prove the legacy ``select_composition`` result is a faithful projection of it, so the
refactor cannot change device behavior.
"""

from __future__ import annotations

import pytest

from artemis.core.capabilities import CapabilityId
from artemis.core.identity import PlatformFamily
from artemis.devices.access_plan import (
    AccessFacts,
    AccessPlan,
    AccessPlanError,
    select_access_plan,
)
from artemis.devices.capabilities import CapabilitySet
from artemis.devices.composition import (
    CAPTURE_MODES,
    Composition,
    CompositionError,
    CompositionRequest,
    select_composition,
)

ANDROID = CapabilitySet(
    supports_ui_tree=True,
    supports_absolute_tap=True,
    supports_text_input=True,
    supports_shell=True,
)

IOS_RIG = CapabilitySet(
    supports_relative_pointer=True,
    requires_pointer_precheck=True,
    supports_text_input=True,
    supports_app_launch=False,
)


def _facts(**overrides) -> AccessFacts:
    values = {
        "platform": "ios",
        "capabilities": IOS_RIG,
        "capture_mode": "frame",
        "uvc_available": True,
        "camera_available": False,
    }
    values.update(overrides)
    return AccessFacts(**values)


def test_an_app_surface_selects_tree_observation_and_absolute_input():
    plan = select_access_plan(_facts(platform="android", capabilities=ANDROID))

    assert plan.observation.means_id == "ui.tree"
    assert plan.actuation.means_id == "absolute.input"
    assert plan.kind == "app"
    assert plan.requires_pointer_precheck is False
    assert plan.capture_mode == "n/a"


def test_a_rig_without_a_tree_selects_uvc_observation_and_hid_actuation():
    plan = select_access_plan(_facts())

    assert plan.observation.means_id == "uvc.frame"
    assert plan.actuation.means_id == "hid.pointer"
    assert plan.kind == "uvc-hid"
    assert plan.requires_pointer_precheck is True
    assert plan.capture_mode == "frame"


def test_a_camera_is_the_last_resort():
    plan = select_access_plan(_facts(uvc_available=False, camera_available=True))

    assert plan.observation.means_id == "camera.frame"
    assert plan.actuation.means_id == "hid.pointer"
    assert plan.kind == "camera-hid"
    assert plan.capture_mode == "n/a"


def test_the_plan_lists_the_backends_that_can_serve_the_target_family():
    android = select_access_plan(_facts(platform="android", capabilities=ANDROID))
    backend_ids = {backend.backend_id for backend in android.backends}
    assert backend_ids == {"android.helper", "android.uiautomator", "android.screencap"}

    ios = select_access_plan(_facts())
    assert {backend.backend_id for backend in ios.backends} == {"uvc.capture"}


def test_a_means_without_a_backend_for_the_target_family_says_so_by_omission():
    # ui.tree exists for any platform that exposes a tree, but only Android declares
    # backends today. An iOS device with a tree must not silently inherit Android's.
    plan = select_access_plan(_facts(platform="ios", capabilities=ANDROID))

    assert plan.observation.means_id == "ui.tree"
    assert plan.backends == ()


def test_the_plan_carries_the_union_of_the_two_axes_preconditions():
    plan = select_access_plan(_facts())

    assert "uvc.device" in plan.requires
    assert "serial.port" in plan.requires


def test_the_plan_is_immutable():
    plan = select_access_plan(_facts())

    with pytest.raises(Exception):
        plan.capture_mode = "stream"  # frozen: a plan must not be edited after selecting


def test_a_device_without_a_control_axis_fails_naming_the_axis():
    blind = CapabilitySet(supports_ui_tree=False, supports_ocr=True)

    with pytest.raises(AccessPlanError) as excinfo:
        select_access_plan(_facts(platform="ios", capabilities=blind))

    assert "control" in str(excinfo.value).lower()


def test_no_perception_means_available_is_an_error_not_a_fallback():
    with pytest.raises(AccessPlanError) as excinfo:
        select_access_plan(_facts(uvc_available=False, camera_available=False))

    message = str(excinfo.value).lower()
    assert "no usable perception" in message
    assert "uvc" in message and "camera" in message


def test_an_unknown_capture_mode_is_rejected_by_the_planner():
    with pytest.raises(AccessPlanError):
        select_access_plan(_facts(capture_mode="hologram"))


def test_the_app_surface_does_not_require_a_capture_mode():
    plan = select_access_plan(
        _facts(platform="android", capabilities=ANDROID, capture_mode="hologram")
    )

    assert plan.capture_mode == "n/a"


REQUESTS = (
    CompositionRequest(platform="android", device_id="d", capabilities=ANDROID),
    CompositionRequest(platform="ios", device_id="d", capabilities=IOS_RIG, uvc_available=True),
    CompositionRequest(
        platform="ios",
        device_id="d",
        capabilities=IOS_RIG,
        uvc_available=True,
        capture_mode="stream",
    ),
    CompositionRequest(
        platform="ios",
        device_id="d",
        capabilities=IOS_RIG,
        uvc_available=False,
        camera_available=True,
    ),
)


@pytest.mark.parametrize("composition_request", REQUESTS)
def test_the_legacy_composition_is_a_projection_of_the_plan(composition_request):
    request = composition_request
    plan = select_access_plan(
        AccessFacts(
            platform=request.platform,
            capabilities=request.capabilities,
            capture_mode=request.capture_mode,
            uvc_available=request.uvc_available,
            camera_available=request.camera_available,
        )
    )
    composition = select_composition(request)

    assert isinstance(composition, Composition)
    assert composition.kind == plan.kind
    assert composition.perception == (plan.observation.token,)
    assert composition.control == (plan.actuation.token,)
    assert composition.requires_pointer_precheck is plan.requires_pointer_precheck
    assert composition.capture_mode == plan.capture_mode
    assert composition.reason == plan.reason


def test_the_legacy_error_type_still_catches_planning_failures():
    with pytest.raises(CompositionError):
        select_composition(
            CompositionRequest(
                platform="ios",
                device_id="d",
                capabilities=IOS_RIG,
                uvc_available=False,
                camera_available=False,
            )
        )


def test_the_plan_exposes_both_axes_and_their_capabilities():
    plan = select_access_plan(_facts())

    assert CapabilityId.FRAME_CAPTURE in plan.observation.provides
    assert CapabilityId.POINTER_RELATIVE in plan.actuation.provides
    assert plan.as_dict()["observation"] == "uvc.frame"
    assert plan.as_dict()["actuation"] == "hid.pointer"
    assert plan.as_dict()["kind"] == "uvc-hid"


def test_capture_modes_are_still_exported_for_callers():
    assert CAPTURE_MODES == ("frame", "stream")


def test_plan_target_family_matches_the_request():
    assert select_access_plan(_facts()).target_family is PlatformFamily.IOS
    assert (
        select_access_plan(_facts(platform="android", capabilities=ANDROID)).target_family
        is PlatformFamily.ANDROID
    )
    # An unmapped platform name still plans (capability-driven), it just matches no
    # declared backend; it must not silently become "android".
    assert select_access_plan(_facts(platform="beos")).target_family is None
    assert select_access_plan(_facts(platform="tv")).target_family is PlatformFamily.TV


def test_access_plan_type_cannot_be_built_from_half_a_plan():
    with pytest.raises(TypeError):
        AccessPlan()  # type: ignore[call-arg]
