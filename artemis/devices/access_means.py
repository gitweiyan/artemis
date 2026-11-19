"""Declarative access means: what can observe, what can act, and under what terms (ADR-016).

Observation and actuation are two independent axes. A **means** is one channel on one
axis (``ui.tree``, ``uvc.frame``, ``hid.pointer``); a **backend** is a concrete
implementation of that channel with a narrower ``scope`` and its own ``requires``
(``android.helper``, ``android.uiautomator``, ``esp32_hid``).

The catalog is pure data: no device is opened, no environment is read. It exists so the
selector can stop encoding "a UVC rig is an iOS profile" and start reasoning about
*which channel can serve this target, and what must be true before it can*.

Vocabulary rules (ADR-016 §4.1):

- ``scope`` is a set of target families, never a platform name string. "Android only"
  is ``scope={PlatformFamily.ANDROID}``.
- ``requires`` entries are probeable facts (``adb.authorized``, ``uvc.device``), never
  constant booleans; a fact nobody can probe is a wish, not a precondition.
- ``provides`` uses the closed capability catalog (``core/capabilities.py``); this module
  may not invent capability strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from artemis.core.capabilities import CapabilityId, spec
from artemis.core.identity import PlatformFamily

__all__ = [
    "ACTUATION_MEANS",
    "ALL_TARGETS",
    "AXES",
    "OBSERVATION_MEANS",
    "AccessMeans",
    "Backend",
    "MeansError",
    "all_means",
    "backends_for",
    "find_backend",
    "means",
    "target_family",
]

#: A channel that can serve any target family. Narrow it per backend, not per channel.
ALL_TARGETS = frozenset(PlatformFamily)

AXES = ("observation", "actuation")


class MeansError(ValueError):
    """The access-means catalog is internally inconsistent or was asked for an unknown id."""


def target_family(value: object) -> PlatformFamily | None:
    """``PlatformFamily`` for a platform name, or ``None`` when the name is unmapped.

    ``None`` is a real answer: the planner keeps working from capabilities and simply
    finds no declared backend. It must never be silently coerced into "android".
    """

    text = str(getattr(value, "value", value) or "").strip().lower()
    if not text:
        return None
    try:
        return PlatformFamily(text)
    except ValueError:
        return None


def _capabilities(values: Iterable[object], *, field: str) -> frozenset[str]:
    resolved: set[str] = set()
    for value in values:
        text = str(getattr(value, "value", value))
        try:
            spec(text)
        except ValueError as exc:
            raise MeansError(f"{field}: unknown capability id {text!r}") from exc
        resolved.add(text)
    return frozenset(resolved)


def _scope(values: Iterable[object], *, field: str) -> frozenset[PlatformFamily]:
    resolved: set[PlatformFamily] = set()
    for value in values:
        if isinstance(value, PlatformFamily):
            resolved.add(value)
            continue
        try:
            resolved.add(PlatformFamily(str(value)))
        except ValueError as exc:
            raise MeansError(f"{field}: unknown target family {value!r}") from exc
    if not resolved:
        raise MeansError(f"{field}: scope must not be empty")
    return frozenset(resolved)


def _requirements(values: Iterable[object]) -> frozenset[str]:
    return frozenset(str(value).strip() for value in values if str(value).strip())


@dataclass(frozen=True)
class Backend:
    """One concrete implementation of a channel, with its own scope and preconditions."""

    backend_id: str
    means_id: str
    scope: frozenset[PlatformFamily]
    provides: frozenset[str] = frozenset()
    requires: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "backend_id", _text(self.backend_id, field="backend_id"))
        object.__setattr__(self, "means_id", _text(self.means_id, field="means_id"))
        object.__setattr__(self, "scope", _scope(self.scope, field=f"{self.backend_id}.scope"))
        object.__setattr__(
            self, "provides", _capabilities(self.provides, field=f"{self.backend_id}.provides")
        )
        object.__setattr__(self, "requires", _requirements(self.requires))


@dataclass(frozen=True)
class AccessMeans:
    """One channel on one axis (ADR-016 §4.1)."""

    means_id: str
    axis: str
    #: The short name this channel contributes to a plan/composition (``app``, ``uvc``…).
    token: str
    scope: frozenset[PlatformFamily]
    provides: frozenset[str]
    backends: tuple[Backend, ...] = ()
    requires: frozenset[str] = frozenset()
    requires_pointer_precheck: bool = False
    cost_ms: int = 0
    label: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "means_id", _text(self.means_id, field="means_id"))
        object.__setattr__(self, "token", _text(self.token, field="token"))
        object.__setattr__(self, "axis", _text(self.axis, field="axis"))
        if self.axis not in AXES:
            raise MeansError(f"{self.means_id}: axis must be one of {', '.join(AXES)}")
        object.__setattr__(self, "scope", _scope(self.scope, field=f"{self.means_id}.scope"))
        object.__setattr__(
            self, "provides", _capabilities(self.provides, field=f"{self.means_id}.provides")
        )
        object.__setattr__(self, "requires", _requirements(self.requires))
        if self.cost_ms < 0:
            raise MeansError(f"{self.means_id}: cost_ms must not be negative")
        for backend in self.backends:
            if backend.means_id != self.means_id:
                raise MeansError(
                    f"backend {backend.backend_id!r} claims channel {backend.means_id!r},"
                    f" but is listed under {self.means_id!r}"
                )
            if not backend.scope <= self.scope:
                raise MeansError(
                    f"backend {backend.backend_id!r} widens {self.means_id!r} scope:"
                    f" {sorted(backend.scope)} is not a subset of {sorted(self.scope)}"
                )
        object.__setattr__(self, "backends", tuple(self.backends))


def _text(value: object, *, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise MeansError(f"{field} must not be empty")
    return text


#: Observation channels. A tree can come from any platform; the backends say which.
OBSERVATION_MEANS: tuple[AccessMeans, ...] = (
    AccessMeans(
        means_id="ui.tree",
        axis="observation",
        token="app",
        scope=ALL_TARGETS,
        provides=frozenset({CapabilityId.UI_TREE_READ, CapabilityId.FRAME_CAPTURE}),
        backends=(
            Backend(
                backend_id="android.helper",
                means_id="ui.tree",
                scope=frozenset({PlatformFamily.ANDROID}),
                provides=frozenset({CapabilityId.UI_TREE_READ, CapabilityId.FRAME_CAPTURE}),
                requires=frozenset({"adb.authorized", "helper.installed"}),
            ),
            Backend(
                backend_id="android.uiautomator",
                means_id="ui.tree",
                scope=frozenset({PlatformFamily.ANDROID}),
                provides=frozenset({CapabilityId.UI_TREE_READ, CapabilityId.FRAME_CAPTURE}),
                requires=frozenset({"adb.authorized", "uiautomator2.installed"}),
            ),
            Backend(
                backend_id="android.screencap",
                means_id="ui.tree",
                scope=frozenset({PlatformFamily.ANDROID}),
                provides=frozenset({CapabilityId.FRAME_CAPTURE}),
                requires=frozenset({"adb.authorized"}),
            ),
        ),
        cost_ms=350,
        label="UI tree plus screenshot behind an automation helper",
    ),
    AccessMeans(
        means_id="uvc.frame",
        axis="observation",
        token="uvc",
        scope=ALL_TARGETS,
        provides=frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.CAPTURE_HEALTH}),
        backends=(
            Backend(
                backend_id="uvc.capture",
                means_id="uvc.frame",
                scope=ALL_TARGETS,
                provides=frozenset({CapabilityId.FRAME_CAPTURE, CapabilityId.CAPTURE_HEALTH}),
                requires=frozenset({"uvc.device"}),
            ),
        ),
        requires=frozenset({"uvc.device"}),
        cost_ms=900,
        label="one frame per grab from a capture card",
    ),
    AccessMeans(
        means_id="camera.frame",
        axis="observation",
        token="camera",
        scope=ALL_TARGETS,
        provides=frozenset({CapabilityId.FRAME_CAPTURE}),
        backends=(
            Backend(
                backend_id="camera.capture",
                means_id="camera.frame",
                scope=ALL_TARGETS,
                provides=frozenset({CapabilityId.FRAME_CAPTURE}),
                requires=frozenset({"camera.device"}),
            ),
        ),
        requires=frozenset({"camera.device"}),
        cost_ms=1200,
        label="the physical camera, the slowest and least stable observer",
    ),
)

#: Actuation channels.
ACTUATION_MEANS: tuple[AccessMeans, ...] = (
    AccessMeans(
        means_id="absolute.input",
        axis="actuation",
        token="app",
        scope=ALL_TARGETS,
        provides=frozenset(
            {
                CapabilityId.TOUCH_ABSOLUTE,
                CapabilityId.TEXT_INPUT,
                CapabilityId.KEYBOARD_KEY,
                CapabilityId.SHELL_EXEC,
            }
        ),
        backends=(
            Backend(
                backend_id="adb.input",
                means_id="absolute.input",
                scope=frozenset({PlatformFamily.ANDROID}),
                provides=frozenset(
                    {
                        CapabilityId.TOUCH_ABSOLUTE,
                        CapabilityId.TEXT_INPUT,
                        CapabilityId.KEYBOARD_KEY,
                        CapabilityId.SHELL_EXEC,
                    }
                ),
                requires=frozenset({"adb.authorized"}),
            ),
            Backend(
                backend_id="helper.rpc",
                means_id="absolute.input",
                scope=frozenset({PlatformFamily.ANDROID}),
                provides=frozenset(
                    {
                        CapabilityId.TOUCH_ABSOLUTE,
                        CapabilityId.TEXT_INPUT,
                        CapabilityId.KEYBOARD_KEY,
                    }
                ),
                requires=frozenset({"adb.authorized", "helper.installed"}),
            ),
        ),
        cost_ms=30,
        label="absolute taps and text through the device's own input channel",
    ),
    AccessMeans(
        means_id="hid.pointer",
        axis="actuation",
        token="hid",
        scope=ALL_TARGETS,
        provides=frozenset(
            {
                CapabilityId.POINTER_RELATIVE,
                CapabilityId.USB_HID,
                CapabilityId.KEYBOARD_KEY,
                CapabilityId.TEXT_INPUT,
            }
        ),
        backends=(
            Backend(
                backend_id="esp32_hid",
                means_id="hid.pointer",
                scope=ALL_TARGETS,
                provides=frozenset(
                    {
                        CapabilityId.POINTER_RELATIVE,
                        CapabilityId.USB_HID,
                        CapabilityId.KEYBOARD_KEY,
                        CapabilityId.TEXT_INPUT,
                    }
                ),
                requires=frozenset({"serial.port"}),
            ),
        ),
        requires=frozenset({"serial.port"}),
        requires_pointer_precheck=True,
        cost_ms=120,
        label="relative mouse and keyboard through the ESP32 HID bridge",
    ),
)


def all_means() -> tuple[AccessMeans, ...]:
    """Both catalogs, observation first."""

    return (*OBSERVATION_MEANS, *ACTUATION_MEANS)


def means(means_id: str) -> AccessMeans:
    """The channel with ``means_id``, or :class:`MeansError`."""

    for item in all_means():
        if item.means_id == means_id:
            return item
    raise MeansError(f"unknown access means {means_id!r}")


def backends_for(means_id: str) -> tuple[Backend, ...]:
    """Every declared backend of a channel, across platforms."""

    return means(means_id).backends


def find_backend(backend_id: str) -> Backend | None:
    """The backend with ``backend_id`` anywhere in the catalog, or ``None``."""

    for item in all_means():
        for backend in item.backends:
            if backend.backend_id == backend_id:
                return backend
    return None
