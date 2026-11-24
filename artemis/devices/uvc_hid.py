"""Compose a UVC observation + HID actuation session (ADR-016).

A capture card and an ESP32 HID board are two independent channels: the card only sees
pixels, the board only types and moves a pointer. Neither knows what the target runs, so
this module must not either — everything platform-specific arrives as an
:class:`InteractionPolicy` supplied by the Profile.

Two orthogonal inputs:

``UvcHidRig``
    Numbers measured on (or configured for) the physical rig: the cropped frame, the
    target screen, the pointer gain. Nothing here is semantic.

``InteractionPolicy``
    The declared semantics for one target family: which control sink to use, which
    pointer model to look for, whether to send a "home" chord, whether to install a
    :class:`~artemis.core.platform_extension.PlatformExtension`.

``NEUTRAL_POLICY`` is the honest default: generic HID primitives, no platform extension,
no appearance detector (so no click is ever claimed verified when the pointer cannot be
seen). A target family that wants more declares it — see ``IOS_POLICY``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

from artemis.adapters.pointer import RelativePointerAdapter
from artemis.adapters.relative_pointer import PointerSession, SessionTapController
from artemis.control.base import ActionResult, ControlSink
from artemis.control.hid import HidControlSink
from artemis.devices.geometry import ScreenGeometry
from artemis.devices.session import DeviceSession
from artemis.perception.base import Target
from artemis.perception.pointer_detection import (
    CompositePointerDetector,
    PointerTracker,
    VariantTaggedDetector,
)
from artemis.perception.uvc import UvcSource
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from artemis.core.identity import DeviceDescriptor
    from artemis.runtime.resource_lease import LeaseSet

__all__ = [
    "DESKTOP_POLICY",
    "DRAG_SCROLL",
    "WHEEL_SCROLL",
    "ScrollModel",
    "NEUTRAL_POLICY",
    "POINTER_CHECKS",
    "POINTER_MEANINGS",
    "InteractionPolicy",
    "PointerModel",
    "PointerVariant",
    "UvcHidRig",
    "build_uvc_hid_session",
    "control_places_absolutely",
    "locate_url_from_env",
    "tap_target",
    "visual_check_owed",
]


class _GrabLatest:
    """Adapt the UVC capture to SessionTapController's ``grab_latest`` seam.

    A persistent stream can hand over its newest queued frame; a one-shot capture can
    only grab a fresh one. Preferring ``grab_latest`` is what lets the controller see
    the pointer right after the move that woke it, instead of a frame that predates it.
    """

    def __init__(self, capture):
        self.capture = capture

    def grab_latest(self):
        latest = getattr(self.capture, "grab_latest", None)
        if callable(latest):
            return latest()
        return self.capture.grab()


#: What a cursor form tells you about the surface under it. On macOS the arrow sits
#: over controls (a click activates) while the I-beam sits over editable text (a click
#: sets a caret); the form is therefore an observation about the *target*, not only
#: about the pointer.
POINTER_MEANINGS = ("activate", "text_input")
#: When a visual pointer check is owed (see ``InteractionPolicy.pointer_check``).
POINTER_CHECKS = ("always", "when_relative", "never")


@dataclass(frozen=True)
class PointerVariant:
    """One appearance a pointer model can take (ADR-016 §4.4).

    macOS alone has two: the arrow over controls and the I-beam over text. Each variant
    names its own detectors, because the appearance — and therefore the prompt, template
    or shape rule — is different.
    """

    variant_id: str
    detectors: Callable[[tuple[int, int], str], Sequence[Any] | None] | None = None
    meaning: str = "activate"
    #: Whether this form may be used to *aim* a click. A grounding detector always
    #: answers with a point, so a form that is absent from the screen would still
    #: produce one (measured 2026-11-17: the I-beam prompt returned a menu-bar point on
    #: a desktop with no I-beam). Such a form is a classifier, not an aim source.
    for_aiming: bool = True

    def __post_init__(self) -> None:
        if not str(self.variant_id).strip():
            raise ValueError("pointer variant id must not be empty")
        if self.meaning not in POINTER_MEANINGS:
            raise ValueError(
                f"pointer variant {self.variant_id!r} has unknown meaning"
                f" {self.meaning!r}; expected one of {', '.join(POINTER_MEANINGS)}"
            )

    def build_detectors(self, frame_size: tuple[int, int], locate_url: str) -> list[Any]:
        if self.detectors is None:
            return []
        found = list(self.detectors(frame_size, locate_url) or [])
        return [VariantTaggedDetector(self.variant_id, item) for item in found]


@dataclass(frozen=True)
class PointerModel:
    """How the pointer on *this* target family can look (ADR-016 §4.4).

    ``assistivetouch_ring`` (iOS: one form), ``os_arrow`` (macOS/Windows/Linux: arrow over
    controls, I-beam over text), ``none`` (a target reached without a visible pointer).
    The model is a *declaration*: whether a form is really visible is decided per frame by
    the detectors it names, and recorded as ``declared`` → ``available`` → ``verified``.
    """

    model_id: str
    variants: tuple[PointerVariant, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.model_id).strip():
            raise ValueError("pointer model id must not be empty")
        ids = [variant.variant_id for variant in self.variants]
        if len(ids) != len(set(ids)):
            raise ValueError(f"pointer model {self.model_id!r} repeats a variant id")
        object.__setattr__(self, "variants", tuple(self.variants))

    @property
    def variant_ids(self) -> tuple[str, ...]:
        return tuple(variant.variant_id for variant in self.variants)

    def build_detectors(self, frame_size: tuple[int, int], locate_url: str) -> list[Any]:
        """Aiming detectors, in declaration order; ``[]`` when the policy is blind."""

        detectors: list[Any] = []
        for variant in self.variants:
            if not variant.for_aiming:
                continue
            detectors.extend(variant.build_detectors(frame_size, locate_url))
        return detectors

    def build_classifiers(self, frame_size: tuple[int, int], locate_url: str) -> list[Any]:
        """Non-aiming detectors: forms that describe the surface, not the position."""

        detectors: list[Any] = []
        for variant in self.variants:
            if variant.for_aiming:
                continue
            detectors.extend(variant.build_detectors(frame_size, locate_url))
        return detectors


_NO_POINTER = PointerModel("none")


@dataclass(frozen=True)
class UvcHidRig:
    """The measured numbers of one capture-card + HID-board rig. No semantics."""

    frame_size: tuple[int, int] = (449, 974)
    screen_size: tuple[int, int] = (1080, 2400)
    pointer_gain: tuple[float, float] = (1.8, 1.8)


@dataclass(frozen=True)
class ScrollModel:
    """How *this* target family scrolls content (ADR-016 §4.1, ADR-018).

    A phone scrolls by dragging its content; a desktop has a wheel, and a dragged
    button selects text instead (measured 2026-11-18 on macOS: the ``mswipe`` stroke
    highlighted the page). The model is a declaration, like ``PointerModel``: the
    driver honours it, the platform does not branch.
    """

    kind: str = "drag"  # "drag" | "wheel"
    #: Wheel pixels per tick. Measured on the macOS rig 2026-11-18: 15 ticks moved
    #: the page ~294 px (~20 px/tick) once each tick was its own HID report.
    px_per_tick: int = 80
    #: macOS "natural" scrolling: a swipe up (content up) is a positive wheel delta.
    natural: bool = True

    def __post_init__(self) -> None:
        if self.kind not in ("drag", "wheel"):
            raise ValueError(f"unknown scroll kind {self.kind!r}; expected drag|wheel")
        if self.px_per_tick <= 0:
            raise ValueError("px_per_tick must be positive")


DRAG_SCROLL = ScrollModel("drag")
#: Desktops: a swipe up moves the wheel "down" (natural scrolling on by default).
WHEEL_SCROLL = ScrollModel("wheel", px_per_tick=80, natural=True)


@dataclass(frozen=True)
class InteractionPolicy:
    """What one target family asks for, declared as data (ADR-016 §4.1).

    Everything here is a *choice*, not a measurement: the same rig driven into a phone,
    a Mac or a PC differs only in this object.
    """

    policy_id: str
    #: ``(pointer, controller, *, geometry) -> ControlSink``.
    control_sink: Callable[..., ControlSink] = HidControlSink
    pointer: PointerModel = _NO_POINTER
    #: ``env -> locate service URL``; ``""`` disables the service for this policy.
    locate_url: Callable[[Mapping[str, str]], str] | None = None
    #: SpringBoard-style label→icon lift, or ``None`` to tap exactly where the target is.
    target_adjuster: Any | None = None
    #: ``(control, *, sink, capture, locator) -> PlatformExtension``; ``None`` installs
    #: no platform semantics at all.
    extension_factory: Callable[..., Any] | None = None
    #: An overlay rectangle (e.g. an AssistiveTouch menu) the tracker must ignore.
    tracker_menu_box: tuple[int, int, int, int] | None = None
    #: Send the target's "back to home" chord before the first observation.
    home_screen: bool = False
    #: Move the pointer to the top-left when connecting. An absolute rig does not need it,
    #: and the move itself would be reported as ``screen_changed`` by the tap loop.
    anchor_on_connect: bool = True
    #: When a visual pointer check is owed: ``always`` (a relative rig), ``when_relative``
    #: (skip it when the firmware can place the pointer absolutely), ``never``.
    pointer_check: str = "always"
    #: Pay the locator model load in the background at build time.
    warm_up_locator: bool = True
    #: How a swipe gesture scrolls content on this target family (ADR-018).
    scroll: ScrollModel = DRAG_SCROLL

    def __post_init__(self) -> None:
        if not str(self.policy_id).strip():
            raise ValueError("policy_id must not be empty")
        if self.pointer_check not in POINTER_CHECKS:
            raise ValueError(
                f"unknown pointer_check {self.pointer_check!r};"
                f" expected one of {', '.join(POINTER_CHECKS)}"
            )


#: No platform semantics: generic HID primitives, no extension, no appearance detector.
NEUTRAL_POLICY = InteractionPolicy(policy_id="neutral")


def locate_url_from_env(env: Mapping[str, str], *, default: str | None = None) -> str:
    """The grounding-service URL for a desktop rig, or ``""`` when switched off.

    ``ARTEMIS_LOCATE_URL`` is the neutral name; ``ARTEMIS_IOS_LOCATE_URL`` keeps the
    existing rig scripts working during the rename.
    """

    from artemis.perception.locate_anything import DEFAULT_LOCATE_URL

    raw = ""
    for key in ("ARTEMIS_LOCATE_URL", "ARTEMIS_IOS_LOCATE_URL"):
        value = str(env.get(key) or "").strip()
        if value:
            raw = value
            break
    if not raw:
        # The grounding service is the primary locator, as on the iOS rig; ``off`` is how
        # a run opts out (an unset variable is not an opt-out).
        return DEFAULT_LOCATE_URL
    if raw.lower() in ("off", "none", "0"):
        return ""
    return raw


def _desktop_variant_detector(prompt: str):
    """One cursor form, asked of the grounding service by its own description."""

    def build(frame_size: tuple[int, int], locate_url: str) -> Sequence[Any]:
        if not locate_url:
            # No service, no way to see the cursor: the model stays honestly blind
            # instead of guessing a template that no one measured.
            return []
        from artemis.perception.locate_anything import LocateAnythingDetector

        return [LocateAnythingDetector(locate_url, prompt=prompt)]

    return build


#: macOS / Windows / Linux: a windowed desktop reached over HDMI + HID. The pointer is a
#: system arrow (an I-beam over editable text), and the board's absolute collection is the
#: primary way to place it — looking for the cursor is only the fallback.
DESKTOP_POLICY = InteractionPolicy(
    policy_id="desktop",
    pointer=PointerModel(
        "os_arrow",
        (
            PointerVariant("arrow", _desktop_variant_detector("the arrow mouse cursor")),
            PointerVariant(
                "i_beam",
                _desktop_variant_detector("the text insertion I-beam cursor"),
                meaning="text_input",
                for_aiming=False,
            ),
        ),
    ),
    locate_url=locate_url_from_env,
    pointer_check="when_relative",
    anchor_on_connect=False,
    scroll=WHEEL_SCROLL,
)


def _locate_url_for(policy: InteractionPolicy, env: Mapping[str, str]) -> str:
    """The grounding URL in force, logged once so a run never misreports its model.

    2026-11-24: the iOS profile read only ``ARTEMIS_IOS_LOCATE_URL``, so a run that set
    ``ARTEMIS_LOCATE_URL`` looked like a GroundingPI test while every call went to
    LocateAnything on the default port. The endpoint and what answers on it are now part
    of the run's own record.
    """

    if policy.locate_url is None:
        return ""
    url = str(policy.locate_url(env) or "").strip()
    if url:
        from artemis.perception.locate_anything import probe_grounding

        info = probe_grounding(url)
        identity = info.get("model") or info.get("name") or "health n/a"
        logger.info(f"grounding endpoint: {url} ({identity}) [policy={policy.policy_id}]")
    else:
        logger.info(f"grounding endpoint: off [policy={policy.policy_id}]")
    return url


def control_places_absolutely(control) -> bool:
    """Whether the firmware can place the pointer in one report (``amove``/``aclick``).

    A capability question, not a probe: the alternate collection either exists in this
    build or it does not.
    """

    return callable(getattr(control, "mouse_move_abs", None)) and callable(
        getattr(control, "mouse_click_abs", None)
    )


def visual_check_owed(policy: InteractionPolicy, control) -> bool:
    """Whether a pre-click pointer check has to be possible for this policy/board."""

    if policy.pointer_check == "never":
        return False
    if policy.pointer_check == "always":
        return True
    return not control_places_absolutely(control)


def build_uvc_hid_session(
    capture,
    control,
    *,
    rig: UvcHidRig | None = None,
    policy: InteractionPolicy = NEUTRAL_POLICY,
    ocr_engine=None,
    detector=None,
    env: Mapping[str, str] | None = None,
    descriptor: DeviceDescriptor | None = None,
    leases: LeaseSet | None = None,
    session_id: str | None = None,
) -> DeviceSession:
    """One observation source, one control sink, and the policy that chose them."""

    rig = rig or UvcHidRig()
    env = os.environ if env is None else env
    locate_url = _locate_url_for(policy, env)
    pointer = PointerSession(
        control,
        frame_size=rig.frame_size,
        gain=rig.pointer_gain,
        home_screen=policy.home_screen,
        anchor_on_connect=policy.anchor_on_connect,
    )

    # The target locator serves perception (OCR fallback), the pointer detectors serve
    # aiming. They share one service but not one decision: passing an explicit pointer
    # detector must not silently remove target resolution (and vice versa).
    target_locator = None
    if locate_url:
        from artemis.perception.locate_anything import LocateAnythingDetector
        from artemis.perception.locate_anything import warm_up_locate_anything

        # A cold model load inside a click's 10 s budget used to time the click out and
        # disable target resolution for the rest of the run (2026-11-06 15:58).
        target_locator = LocateAnythingDetector(
            locate_url, timeout_s=10.0, cooldown_s=4.0, max_cooldown_s=60.0
        )
        if policy.warm_up_locator:
            warm_up_locate_anything(locate_url)

    if detector is None:
        # Pointer detectors are the policy's business: the builder must not invent one
        # (that is how the blue ring ended up on every target family).
        detectors = (
            policy.pointer.build_detectors(rig.frame_size, locate_url)
            if visual_check_owed(policy, control)
            else []
        )
        # An empty list would fall back to the "try blue then red ring" default inside
        # CompositePointerDetector, i.e. silently inherit the iOS model. ``None`` is the
        # honest "this policy is blind / does not need to look" value.
        detector = CompositePointerDetector(detectors) if detectors else None

    tracker = PointerTracker(menu_box=policy.tracker_menu_box or (0, 0, 0, 0))
    controller = SessionTapController(
        pointer,
        capture=_GrabLatest(capture),
        detector=detector,
        tracker=tracker,
    )
    geometry = ScreenGeometry(rig.frame_size, rig.screen_size)
    pointer_adapter = RelativePointerAdapter(
        pointer,
        controller,
        capture=capture,
        geometry=geometry,
        detector=detector,
        tracker=tracker,
    )
    session = DeviceSession(
        perception=[
            UvcSource(
                capture,
                ocr_engine=ocr_engine,
                target_adjuster=policy.target_adjuster,
                locator=target_locator,
            )
        ],
        control=[policy.control_sink(pointer, controller, geometry=geometry)],
        geometry=geometry,
        descriptor=descriptor,
        leases=leases,
        session_id=session_id,
        adapter_state={
            "policy_id": policy.policy_id,
            "scroll": policy.scroll,
            "pointer": pointer,
            "pointer_adapter": pointer_adapter,
            "target_locator": target_locator,
        },
    )
    if policy.extension_factory is not None:
        session.adapter_state["platform_extension"] = policy.extension_factory(
            control,
            sink=session.control_for(absolute=False),
            capture=capture,
            locator=target_locator,
        )
    return session


async def tap_target(session: DeviceSession, target: Target) -> ActionResult:
    """Map a normalized OCR target to screen pixels and tap via relative HID."""

    if session.geometry is None:
        raise ValueError("session has no ScreenGeometry")
    session.validate_target(target)
    x, y = session.geometry.normalized_box_center(target.box)
    sink = session.control_for(absolute=False)
    return await sink.tap_abs(x, y)
