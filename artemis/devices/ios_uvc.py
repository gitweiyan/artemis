"""The iOS policy for the shared UVC + HID builder (ADR-016 §4.4).

Nothing here composes a device any more: the wiring lives in
:mod:`artemis.devices.uvc_hid`. This module only declares *what iOS asks for* — the
AssistiveTouch pointer model, the SpringBoard label lift, the keyboard/Spotlight
extension, the Home chord — and keeps ``build_ios_uvc_session`` as the compatible entry
point for the profile builder, the smoke/calibrate commands, and existing tests.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Mapping, Sequence

from artemis.control.ios_hid import IOSControlSink
from artemis.devices.session import DeviceSession
from artemis.devices.uvc_hid import (
    InteractionPolicy,
    PointerModel,
    PointerVariant,
    UvcHidRig,
    _GrabLatest,  # noqa: F401 - re-exported for existing imports of this module
    build_uvc_hid_session,
    locate_url_from_env,
    tap_target,  # noqa: F401 - re-exported for existing imports of this module
)
from artemis.drivers.ios.extension import IOSTargetAdjuster, build_ios_extension
from artemis.perception.locate_anything import DEFAULT_LOCATE_URL
from artemis.perception.pointer_detection import BluePointerDetector

if TYPE_CHECKING:  # pragma: no cover - typing only
    from artemis.core.identity import DeviceDescriptor
    from artemis.runtime.resource_lease import LeaseSet

__all__ = [
    "IOS_POLICY",
    "ENV_LOCATE_URL",
    "_GrabLatest",
    "build_ios_uvc_session",
    "ios_locate_url",
    "tap_target",
]

#: Legacy alias. ``ARTEMIS_LOCATE_URL`` is the neutral name and takes precedence, so
#: swapping the grounding model is one variable on every platform -- before 2026-11-24
#: the iOS profile read only this alias, and `ARTEMIS_LOCATE_URL=http://…:7862` silently
#: kept traffic on LocateAnything at the default port.
ENV_LOCATE_URL = "ARTEMIS_IOS_LOCATE_URL"


def ios_locate_url(env: Mapping[str, str]) -> str:
    """The grounding-service URL for this run, or ``""`` when it is switched off."""

    return locate_url_from_env(env)


def _ios_pointer_detectors(frame_size: tuple[int, int], locate_url: str) -> Sequence[object]:
    """The AssistiveTouch ring, sized for this capture, grounded first.

    The grounding detector is asked first (it was trained on this rig's wording); the
    colour/shape ring is the fallback that needs no service.
    """

    ring = BluePointerDetector.scaled_for(frame_size)
    if not locate_url:
        return [ring]
    from artemis.perception.locate_anything import LocateAnythingDetector

    return [LocateAnythingDetector(locate_url), ring]


#: What the iOS rig declares. Every field is a choice; the numbers live in ``UvcHidRig``.
IOS_POLICY = InteractionPolicy(
    policy_id="ios",
    control_sink=IOSControlSink,
    pointer=PointerModel("assistivetouch_ring", (PointerVariant("ring", _ios_pointer_detectors),)),
    locate_url=ios_locate_url,
    target_adjuster=IOSTargetAdjuster(),
    extension_factory=build_ios_extension,
    home_screen=True,
)


def build_ios_uvc_session(
    capture,
    control,
    *,
    frame_size: tuple[int, int] = (449, 974),
    screen_size: tuple[int, int] = (1080, 2400),
    pointer_gain: tuple[float, float] = (1.8, 1.8),
    detector=None,
    ocr_engine=None,
    target_adjuster=None,
    assistive_button_box: tuple[int, int, int, int] | None = None,
    descriptor: DeviceDescriptor | None = None,
    leases: LeaseSet | None = None,
    session_id: str | None = None,
    home_screen: bool = True,
) -> DeviceSession:
    """Build the iOS UVC + HID session (compatible signature, policy-driven inside).

    ``None`` means "the iOS default" for ``target_adjuster``: a caller of this legacy
    entry point cannot opt out of the label lift. Use
    :func:`artemis.devices.uvc_hid.build_uvc_hid_session` with an explicit policy for
    that.
    """

    policy = replace(
        IOS_POLICY,
        target_adjuster=target_adjuster or IOS_POLICY.target_adjuster,
        tracker_menu_box=assistive_button_box,
        home_screen=home_screen,
    )
    return build_uvc_hid_session(
        capture,
        control,
        rig=UvcHidRig(frame_size=frame_size, screen_size=screen_size, pointer_gain=pointer_gain),
        policy=policy,
        ocr_engine=ocr_engine,
        detector=detector,
        descriptor=descriptor,
        leases=leases,
        session_id=session_id,
    )
