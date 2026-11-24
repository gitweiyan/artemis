"""The UVC+HID builder must not know what it is driving (ADR-016 §4.4).

One rig, two policies: the iOS policy installs AssistiveTouch/SpringBoard semantics, the
neutral policy installs none. Before this split the semantics were unconditional, so a
macOS session inherited a label lift, a Home chord and an iOS navigation extension it
never asked for.
"""

from __future__ import annotations

import time
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from artemis.control.hid import HidControlSink
from artemis.control.ios_hid import IOSControlSink
from artemis.devices.ios_uvc import build_ios_uvc_session
from dataclasses import replace

from artemis.devices.uvc_hid import (
    NEUTRAL_POLICY,
    InteractionPolicy,
    PointerModel,
    PointerVariant,
    UvcHidRig,
    build_uvc_hid_session,
    visual_check_owed,
)
from artemis.drivers.ios.extension import IOSPlatformExtension, IOSTargetAdjuster
from artemis.perception.locate_anything import LocateAnythingDetector
from artemis.perception.pointer_detection import BluePointerDetector, CompositePointerDetector


class Capture:
    def grab(self):
        buffer = BytesIO()
        Image.new("RGB", (10, 10), (200, 200, 200)).save(buffer, "PNG")
        return SimpleNamespace(image=buffer.getvalue(), width=10, height=10, captured_at=1.0)


class Control:
    def preflight(self):
        return {}

    def mouse_home(self):
        pass

    def mouse_move(self, dx, dy):
        pass

    def mouse_click(self):
        pass


class AbsoluteControl(Control):
    """A board with the absolute collection: ``amove``/``aclick``."""

    def preflight(self):
        return {}

    def mouse_move(self, dx, dy):
        pass

    def mouse_click(self):
        pass

    def mouse_move_abs(self, x, y):
        pass

    def mouse_click_abs(self):
        pass


class SpyDetector:
    def detect(self, image, near=None):
        return None


def _rig() -> UvcHidRig:
    return UvcHidRig(frame_size=(10, 10), screen_size=(100, 200), pointer_gain=(1.5, 1.25))


def _neutral_session(monkeypatch, **kwargs):
    monkeypatch.setenv("ARTEMIS_IOS_LOCATE_URL", "off")
    return build_uvc_hid_session(Capture(), Control(), rig=_rig(), policy=NEUTRAL_POLICY, **kwargs)


def _ios_session(monkeypatch, *, locate="off", **kwargs):
    # The neutral name wins over the legacy alias (conftest pins it to "off" so no test
    # reaches a real service by accident); a test that wants a locator opts in here.
    monkeypatch.setenv("ARTEMIS_LOCATE_URL", locate)
    return build_ios_uvc_session(Capture(), Control(), frame_size=(10, 10), **kwargs)


def test_a_neutral_session_installs_no_platform_semantics(monkeypatch):
    session = _neutral_session(monkeypatch)
    sink = session.control[0]

    assert "platform_extension" not in session.adapter_state
    assert type(sink) is HidControlSink
    assert not isinstance(sink, IOSControlSink)
    assert sink.controller.detector is None
    assert session.perception[0].target_adjuster is None
    assert session.adapter_state["pointer"].home_screen is False


def test_a_neutral_session_still_declares_the_precheck_requirement(monkeypatch):
    session = _neutral_session(monkeypatch)

    assert session.capabilities.supports_relative_pointer is True
    assert session.capabilities.requires_pointer_precheck is True


def test_the_rig_numbers_are_carried_through(monkeypatch):
    session = _neutral_session(monkeypatch)
    pointer = session.adapter_state["pointer"]

    assert session.geometry.frame_size == (10, 10)
    assert session.geometry.screen_size == (100, 200)
    assert pointer.frame_size == (10, 10)
    assert (pointer.gain_x, pointer.gain_y) == (1.5, 1.25)


def test_the_ios_policy_installs_the_ios_semantics(monkeypatch):
    session = _ios_session(monkeypatch)
    sink = session.control[0]

    assert isinstance(session.adapter_state["platform_extension"], IOSPlatformExtension)
    assert isinstance(sink, IOSControlSink)
    assert isinstance(session.perception[0].target_adjuster, IOSTargetAdjuster)
    assert session.adapter_state["pointer"].home_screen is True
    detectors = sink.controller.detector
    assert isinstance(detectors, CompositePointerDetector)
    assert any(
        isinstance(getattr(item, "detector", item), BluePointerDetector)
        for item in detectors.detectors
    )


def test_the_ios_policy_accepts_per_call_overrides(monkeypatch):
    session = _ios_session(monkeypatch, home_screen=False, assistive_button_box=(1, 2, 3, 4))
    sink = session.control[0]

    assert session.adapter_state["pointer"].home_screen is False
    assert sink.controller.tracker.menu_box == (1, 2, 3, 4)


def test_an_explicit_detector_wins_but_still_gets_target_resolution(monkeypatch):
    monkeypatch.setattr(
        "artemis.perception.locate_anything.warm_up_locate_anything", lambda *a, **k: None
    )
    spy = SpyDetector()
    session = _ios_session(monkeypatch, locate="http://127.0.0.1:9", detector=spy)

    assert session.control[0].controller.detector is spy
    # Aiming and perception are different decisions: overriding the pointer detector
    # must not silently remove the target locator.
    assert isinstance(session.adapter_state["target_locator"], LocateAnythingDetector)


def test_the_locator_serves_both_the_pointer_and_the_target(monkeypatch):
    monkeypatch.setattr(
        "artemis.perception.locate_anything.warm_up_locate_anything", lambda *a, **k: None
    )
    session = _ios_session(monkeypatch, locate="http://127.0.0.1:9")

    assert isinstance(session.adapter_state["target_locator"], LocateAnythingDetector)
    detectors = session.control[0].controller.detector.detectors
    assert isinstance(detectors[0].detector, LocateAnythingDetector)
    assert detectors[0].variant_id == "ring"


def test_locate_off_disables_both_locators(monkeypatch):
    session = _ios_session(monkeypatch)

    assert session.adapter_state["target_locator"] is None
    detectors = session.control[0].controller.detector.detectors
    assert not any(isinstance(item.detector, LocateAnythingDetector) for item in detectors)


def test_a_caller_can_declare_its_own_pointer_model(monkeypatch):
    monkeypatch.setenv("ARTEMIS_IOS_LOCATE_URL", "off")

    class Arrow:
        def detect(self, image, near=None):
            return None

    policy = InteractionPolicy(
        policy_id="test-arrow",
        pointer=PointerModel("os_arrow", (PointerVariant("arrow", lambda size, url: [Arrow()]),)),
    )
    session = build_uvc_hid_session(Capture(), Control(), rig=_rig(), policy=policy)

    assert session.control[0].controller.detector.detectors[0].detector.__class__ is Arrow
    assert "platform_extension" not in session.adapter_state


def test_a_pointer_model_without_detectors_is_honestly_blind(monkeypatch):
    session = _neutral_session(monkeypatch)

    assert session.control[0].controller.detector is None
    assert NEUTRAL_POLICY.pointer.model_id == "none"


def test_the_pointer_model_rejects_an_empty_id():
    with pytest.raises(ValueError):
        PointerModel("   ")


def test_a_pointer_model_can_declare_several_forms_in_order():
    # macOS shows an arrow over controls and an I-beam over text. Both forms are the
    # same pointer; the order says which one to look for first.
    model = PointerModel(
        "os_arrow",
        (
            PointerVariant("arrow", lambda size, url: ["arrow-detector"]),
            PointerVariant("i_beam", lambda size, url: ["ibeam-detector"], meaning="text_input"),
        ),
    )

    assert model.variant_ids == ("arrow", "i_beam")
    built = model.build_detectors((10, 10), "")
    assert [item.detector for item in built] == ["arrow-detector", "ibeam-detector"]
    assert [item.variant_id for item in built] == ["arrow", "i_beam"]


def test_a_pointer_variant_must_declare_a_known_meaning():
    with pytest.raises(ValueError):
        PointerVariant("i_beam", meaning="caret-position")


def test_a_pointer_model_rejects_duplicate_variant_ids():
    with pytest.raises(ValueError):
        PointerModel(
            "os_arrow",
            (PointerVariant("arrow"), PointerVariant("arrow", meaning="text_input")),
        )


def test_an_unknown_pointer_check_is_rejected():
    with pytest.raises(ValueError):
        InteractionPolicy(policy_id="x", pointer_check="sometimes")


def test_session_snapshot_still_works_through_the_shared_builder(monkeypatch):
    import asyncio

    session = _neutral_session(monkeypatch)

    frame = asyncio.run(session.snapshot())

    assert frame.health == "ok"
    assert frame.captured_at > 0
    assert frame.captured_at <= time.monotonic() + 1


def _arrow_policy(pointer_check: str) -> InteractionPolicy:
    return InteractionPolicy(
        policy_id=f"arrow-{pointer_check}",
        pointer=PointerModel(
            "os_arrow", (PointerVariant("arrow", lambda size, url: [SpyDetector()]),)
        ),
        pointer_check=pointer_check,
    )


def test_absolute_first_does_not_build_a_pointer_detector(monkeypatch):
    # A board with amove/aclick places the pointer deterministically: looking for the
    # cursor would only add latency and a way to refuse a click.
    monkeypatch.setattr(
        "artemis.perception.locate_anything.warm_up_locate_anything", lambda *a, **k: None
    )
    policy = replace(_arrow_policy("when_relative"), locate_url=lambda env: "http://x")
    session = build_uvc_hid_session(Capture(), AbsoluteControl(), rig=_rig(), policy=policy)

    assert session.control[0].controller.detector is None
    # Perception still gets its locator: aiming and observation are separate.
    assert isinstance(session.adapter_state["target_locator"], LocateAnythingDetector)


def test_a_relative_only_board_still_gets_the_detector():
    session = build_uvc_hid_session(
        Capture(), Control(), rig=_rig(), policy=_arrow_policy("when_relative")
    )

    assert session.control[0].controller.detector is not None


def test_the_ios_policy_keeps_looking_even_with_an_absolute_board():
    # ``always`` is the iOS default: its smoke precheck stage reads the detector.
    policy = replace(_arrow_policy("always"), locate_url=lambda env: "")
    session = build_uvc_hid_session(Capture(), AbsoluteControl(), rig=_rig(), policy=policy)

    assert session.control[0].controller.detector is not None


def test_never_skips_the_detector_even_without_absolute_support():
    session = build_uvc_hid_session(Capture(), Control(), rig=_rig(), policy=_arrow_policy("never"))

    assert session.control[0].controller.detector is None


def test_visual_check_owed_follows_the_policy_and_the_board():
    assert visual_check_owed(_arrow_policy("always"), Control()) is True
    assert visual_check_owed(_arrow_policy("always"), AbsoluteControl()) is True
    assert visual_check_owed(_arrow_policy("never"), Control()) is False
    assert visual_check_owed(_arrow_policy("when_relative"), Control()) is True
    assert visual_check_owed(_arrow_policy("when_relative"), AbsoluteControl()) is False


def test_the_sink_stops_requiring_a_precheck_once_absolute_is_available():
    relative = build_uvc_hid_session(
        Capture(), Control(), rig=_rig(), policy=_arrow_policy("when_relative")
    )
    absolute = build_uvc_hid_session(
        Capture(), AbsoluteControl(), rig=_rig(), policy=_arrow_policy("when_relative")
    )

    assert relative.capabilities.requires_pointer_precheck is True
    assert absolute.capabilities.requires_pointer_precheck is False


def test_a_detection_carries_the_pointer_form_that_found_it():
    from artemis.perception.pointer_detection import Pointer, VariantTaggedDetector

    class Arrow:
        def detect(self, image, near=None):
            return Pointer(0.5, 0.5, 0.9, "locate-anything")

    tagged = VariantTaggedDetector("i_beam", Arrow()).detect(b"frame")

    assert tagged.method == "locate-anything:i_beam"
    assert tagged.x == 0.5


def test_the_desktop_policy_declares_arrow_and_i_beam():
    from artemis.devices.uvc_hid import DESKTOP_POLICY

    assert DESKTOP_POLICY.policy_id == "desktop"
    assert DESKTOP_POLICY.pointer.model_id == "os_arrow"
    assert DESKTOP_POLICY.pointer.variant_ids == ("arrow", "i_beam")
    assert DESKTOP_POLICY.pointer.variants[1].meaning == "text_input"
    assert DESKTOP_POLICY.pointer_check == "when_relative"
    assert DESKTOP_POLICY.home_screen is False
    assert DESKTOP_POLICY.extension_factory is None
    assert DESKTOP_POLICY.target_adjuster is None


def test_only_the_aiming_form_is_used_to_place_a_click():
    from artemis.devices.uvc_hid import DESKTOP_POLICY

    aiming = DESKTOP_POLICY.pointer.build_detectors((10, 10), "http://x")
    classifying = DESKTOP_POLICY.pointer.build_classifiers((10, 10), "http://x")

    assert [item.variant_id for item in aiming] == ["arrow"]
    assert aiming[0].detector.prompt == "the arrow mouse cursor"
    # The I-beam is a description of the surface: a grounding detector always answers
    # with a point, so an absent I-beam would still produce a clickable coordinate.
    assert [item.variant_id for item in classifying] == ["i_beam"]
    assert classifying[0].detector.prompt == "the text insertion I-beam cursor"


def test_a_desktop_policy_without_a_service_is_honestly_blind():
    from artemis.devices.uvc_hid import DESKTOP_POLICY

    session = build_uvc_hid_session(
        Capture(), Control(), rig=_rig(), policy=DESKTOP_POLICY, env={"ARTEMIS_LOCATE_URL": "off"}
    )

    assert session.control[0].controller.detector is None


def test_the_neutral_locate_url_accepts_the_legacy_ios_name():
    from artemis.devices.uvc_hid import locate_url_from_env

    assert locate_url_from_env({"ARTEMIS_LOCATE_URL": "http://a"}) == "http://a"
    assert locate_url_from_env({"ARTEMIS_IOS_LOCATE_URL": "http://b"}) == "http://b"
    assert (
        locate_url_from_env({"ARTEMIS_LOCATE_URL": "", "ARTEMIS_IOS_LOCATE_URL": "http://b"})
        == "http://b"
    )
    assert locate_url_from_env({"ARTEMIS_LOCATE_URL": "off"}) == ""
    # Unset means "use the service", as on the iOS rig; only an explicit off opts out.
    assert locate_url_from_env({}).startswith("http://")


def test_an_absolute_rig_does_not_move_the_pointer_when_connecting():
    """The anchor report changes the screen, and the tap loop reads that as screen_changed."""

    class Absolute(Control):
        def __init__(self):
            self.abs_moves = []
            self.homes = []

        def mouse_move_abs(self, x, y):
            self.abs_moves.append((x, y))

        def mouse_click_abs(self):
            pass

        def mouse_home(self):
            self.homes.append(1)

    from artemis.devices.uvc_hid import DESKTOP_POLICY

    control = Absolute()
    session = build_uvc_hid_session(
        Capture(), control, rig=_rig(), policy=DESKTOP_POLICY, env={}
    )

    session.adapter_state["pointer"].connect()

    assert session.adapter_state["pointer"].connected is True
    assert control.abs_moves == [], "no anchor report: the observed screen must not move"
    assert control.homes == []


def test_the_ios_policy_still_anchors_on_connect(monkeypatch):
    monkeypatch.setenv("ARTEMIS_IOS_LOCATE_URL", "off")
    from artemis.devices.ios_uvc import build_ios_uvc_session

    class Relative(Control):
        def __init__(self):
            self.homes = 0

        def mouse_home(self):
            self.homes += 1

    control = Relative()
    session = build_ios_uvc_session(Capture(), control, frame_size=(10, 10))

    session.adapter_state["pointer"].connect()

    assert control.homes == 1
