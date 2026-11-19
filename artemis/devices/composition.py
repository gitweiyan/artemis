"""Pure device composition selection (ADR-005, moved to L4; two axes per ADR-016).

The rule is a table over two independent axes, not a platform branch:

    observation = closest channel the device actually offers
                  ui tree + screenshot > UVC frame > camera frame
    actuation   = the input channel that matches what the device exposes
                  absolute input (tree + absolute tap) > relative HID pointer

The chosen pair keeps the legacy shape (``app`` / ``uvc-hid`` / ``camera-hid``) so callers
and tests are unchanged, but the pair is now a *projection* of
:class:`~artemis.devices.access_plan.AccessPlan`. Adding a channel or a backend is a
catalog entry plus a builder — not another platform branch in the driver factory.

This module reads no environment, opens no device and imports no capture/control
implementation. The Profile builder turns a :class:`Composition` into objects.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from artemis.devices.access_plan import (
    CAPTURE_MODES,
    AccessFacts,
    AccessPlanError,
    select_access_plan,
)
from artemis.devices.capabilities import CapabilitySet

__all__ = [
    "CAPTURE_MODES",
    "Composition",
    "CompositionError",
    "CompositionRequest",
    "select_composition",
]

#: The planning failure, under its historical name. ``select_composition`` only ever
#: fails because no plan exists, so the two names must stay interchangeable.
CompositionError = AccessPlanError  # alias: legacy selector name (ADR-016)


@dataclass(frozen=True)
class CompositionRequest:
    """What the host knows before a device object exists (ADR-005).

    ``capability_ids`` uses the ADR-001 catalog; an empty set means "not probed
    yet" and lets the selector fall back to the legacy CapabilitySet view.
    """

    platform: str
    device_id: str
    capabilities: CapabilitySet = field(default_factory=CapabilitySet)
    screen_size: tuple[int, int] | None = None
    uvc_available: bool = False
    camera_available: bool = False
    capture_mode: str = "frame"
    profile_id: str | None = None
    capability_ids: frozenset[str] = frozenset()

    def as_facts(self) -> AccessFacts:
        """The planning facts this request carries (registry-only fields dropped)."""

        return AccessFacts(
            platform=self.platform,
            capabilities=self.capabilities,
            capture_mode=self.capture_mode,
            uvc_available=self.uvc_available,
            camera_available=self.camera_available,
            capability_ids=self.capability_ids,
        )


@dataclass(frozen=True)
class Composition:
    """The chosen perception/control composition, and why.

    ``perception`` and ``control`` are the *tokens* of two independently selected
    channels; ``kind`` is their display label (ADR-016 §4.2). Do not branch on ``kind``:
    read the capability view, or the plan, when a decision is needed.
    """

    kind: str
    perception: tuple[str, ...]
    control: tuple[str, ...]
    requires_pointer_precheck: bool
    capture_mode: str
    reason: str


def select_composition(request: CompositionRequest) -> Composition:
    """The composition for ``request``, or :class:`CompositionError` naming the gap."""

    plan = select_access_plan(request.as_facts())
    return Composition(
        kind=plan.kind,
        perception=(plan.observation.token,),
        control=(plan.actuation.token,),
        requires_pointer_precheck=plan.requires_pointer_precheck,
        capture_mode=plan.capture_mode,
        reason=plan.reason,
    )
