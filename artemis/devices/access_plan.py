"""Two-axis access planning: observation and actuation are chosen separately (ADR-016).

Before this module the device selector produced a *pair* (``app`` / ``uvc-hid`` /
``camera-hid``): one label decided both what the device is seen through and what it is
driven with. A UVC capture card does not imply an ESP32 HID board, and an ESP32 HID
board does not imply UVC — the two choices only have to be *compatible*, not identical.

This planner keeps that split. The legacy ``Composition`` is a faithful projection of the
plan (see :mod:`artemis.devices.composition`), so behaviour is unchanged while the model
stops lying about what a composition is.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from artemis.core.capabilities import CapabilitySet
from artemis.core.identity import PlatformFamily
from artemis.devices.access_means import (
    AccessMeans,
    Backend,
    MeansError,
    means,
    target_family,
)

__all__ = [
    "CAPTURE_MODES",
    "AccessFacts",
    "AccessPlan",
    "AccessPlanError",
    "select_access_plan",
]

#: How a UVC source may be read: one live frame per grab, or one persistent stream.
CAPTURE_MODES = ("frame", "stream")

_APP_REASON = (
    "the device exposes a UI tree and absolute touch, so the app surface is"
    " the fastest and most stable composition"
)
_UVC_REASON = (
    "no UI tree on this device; a UVC frame plus a relative pointer is the"
    " best available composition, and the pointer is verified before clicking"
)
_CAMERA_REASON = (
    "no UI tree and no UVC signal configured; falling back to the physical"
    " camera with the relative pointer (slowest, needs its own calibration)"
)
_NO_CONTROL = (
    "no usable control for this device: it has neither absolute touch with a UI"
    " tree nor a relative pointer (perception alone cannot act)"
)
_NO_PERCEPTION = (
    "no usable perception for this device: it has no UI tree and neither a UVC"
    " capture card nor a camera is configured (set the UVC device, or a camera)"
)


class AccessPlanError(RuntimeError):
    """No access plan can be built for this request, and why.

    ``CompositionError`` is an alias of this class: the legacy selector projects the
    plan, so a planning failure must still be catchable as a composition failure.
    """


@dataclass(frozen=True)
class AccessFacts:
    """What the host knows before a device object exists.

    ``uvc_available`` / ``camera_available`` are the flattened environment facts the
    current composition root can probe. They are inputs to planning, not capabilities:
    ADR-016 replaces them with probeable requirement tokens in a later PR.
    """

    platform: str
    capabilities: CapabilitySet = field(default_factory=CapabilitySet)
    capture_mode: str = "frame"
    uvc_available: bool = False
    camera_available: bool = False
    capability_ids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class AccessPlan:
    """One observation channel, one actuation channel, and why they fit together."""

    observation: AccessMeans
    actuation: AccessMeans
    target_family: PlatformFamily | None
    backends: tuple[Backend, ...]
    capture_mode: str
    requires_pointer_precheck: bool
    requires: frozenset[str]
    reason: str

    @property
    def kind(self) -> str:
        """The display label (``app`` / ``uvc-hid`` / ``camera-hid``).

        It is derived from the two tokens, not chosen: a label must never decide which
        device is used.
        """

        if self.observation.token == self.actuation.token:
            return self.observation.token
        return f"{self.observation.token}-{self.actuation.token}"

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "observation": self.observation.means_id,
            "actuation": self.actuation.means_id,
            "target_family": (self.target_family.value if self.target_family is not None else None),
            "backends": [backend.backend_id for backend in self.backends],
            "capture_mode": self.capture_mode,
            "requires_pointer_precheck": self.requires_pointer_precheck,
            "requires": sorted(self.requires),
            "reason": self.reason,
        }


def _backends_for_family(observation: AccessMeans, family: PlatformFamily | None) -> tuple:
    if family is None:
        return ()
    return tuple(backend for backend in observation.backends if family in backend.scope)


def _plan(
    family: PlatformFamily | None,
    *,
    observation_id: str,
    actuation_id: str,
    capture_mode: str,
    reason: str,
) -> AccessPlan:
    try:
        observation = means(observation_id)
        actuation = means(actuation_id)
    except MeansError as exc:  # pragma: no cover - the catalog is static and tested
        raise AccessPlanError(str(exc)) from exc

    return AccessPlan(
        observation=observation,
        actuation=actuation,
        target_family=family,
        backends=_backends_for_family(observation, family),
        capture_mode=capture_mode,
        requires_pointer_precheck=actuation.requires_pointer_precheck,
        requires=frozenset(observation.requires) | frozenset(actuation.requires),
        reason=reason,
    )


def select_access_plan(facts: AccessFacts) -> AccessPlan:
    """The plan for ``facts``, or :class:`AccessPlanError` naming the missing axis."""

    capabilities = facts.capabilities
    family = target_family(facts.platform)

    if capabilities.supports_ui_tree and capabilities.supports_absolute_tap:
        return _plan(
            family,
            observation_id="ui.tree",
            actuation_id="absolute.input",
            capture_mode="n/a",
            reason=_APP_REASON,
        )

    if not capabilities.supports_relative_pointer:
        raise AccessPlanError(_NO_CONTROL)

    if facts.capture_mode not in CAPTURE_MODES:
        raise AccessPlanError(
            f"unknown capture mode {facts.capture_mode!r}; expected one of"
            f" {', '.join(CAPTURE_MODES)}"
        )

    if facts.uvc_available:
        return _plan(
            family,
            observation_id="uvc.frame",
            actuation_id="hid.pointer",
            capture_mode=facts.capture_mode,
            reason=_UVC_REASON,
        )

    if facts.camera_available:
        return _plan(
            family,
            observation_id="camera.frame",
            actuation_id="hid.pointer",
            capture_mode="n/a",
            reason=_CAMERA_REASON,
        )

    raise AccessPlanError(_NO_PERCEPTION)
