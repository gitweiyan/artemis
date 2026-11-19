"""Static adapter/profile registry and pure profile selection (ADR-005).

Phase 2a registers metadata and the Mock profile; Android/iOS builders are
wired in Phase 2c/4. Registration is explicit (``builtin_registry()``), never an
import-time side effect, and duplicate IDs fail loudly.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, cast

from artemis.core.capabilities import CapabilityId, CapabilityManifest
from artemis.core.identity import PlatformFamily
from artemis.devices.composition import CompositionRequest

__all__ = [
    "AdapterFactory",
    "AdapterRegistry",
    "DeviceProfile",
    "ProfileBuild",
    "ProfileBuildError",
    "ProfileSelection",
    "ProfileSelectionError",
    "builtin_registry",
    "select_device_profile",
]


class ProfileSelectionError(RuntimeError):
    """No profile matches the request; ``reason`` is a stable category."""

    def __init__(
        self,
        reason: str,
        detail: str,
        *,
        missing_capabilities: Iterable[str] = (),
        profile_id: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.reason = reason
        self.missing_capabilities = tuple(missing_capabilities)
        self.profile_id = profile_id


class ProfileBuildError(RuntimeError):
    """A selected profile could not be built (adapter/config/handle/capability)."""

    def __init__(
        self,
        reason: str,
        detail: str,
        *,
        profile_id: str | None = None,
        adapter_id: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.reason = reason
        self.profile_id = profile_id
        self.adapter_id = adapter_id


@dataclass(frozen=True)
class AdapterFactory:
    adapter_id: str
    version: str
    manifest: CapabilityManifest
    build: Callable[[CompositionRequest], Any] | None = None

    def __post_init__(self) -> None:
        if not str(self.adapter_id).strip():
            raise ValueError("adapter_id must not be empty")
        if not str(self.version).strip():
            raise ValueError("adapter version must not be empty")


def _scope(value: object) -> frozenset[PlatformFamily]:
    """Coerce a profile scope (one family or a set) into a validated set (ADR-016 §7)."""

    if isinstance(value, (str, PlatformFamily)):
        items: list[object] = [value]
    elif isinstance(value, Iterable):
        items = list(value)
    else:
        raise ValueError(f"profile scope must be a family or a set, got {value!r}")
    resolved: set[PlatformFamily] = set()
    for item in items:
        try:
            resolved.add(
                item
                if isinstance(item, PlatformFamily)
                else PlatformFamily(str(item).strip().lower())
            )
        except ValueError as exc:
            raise ValueError(f"profile scope has unknown target family {item!r}") from exc
    if not resolved:
        raise ValueError("profile scope must not be empty")
    return frozenset(resolved)


@dataclass(frozen=True)
class DeviceProfile:
    """One composition a profile builder can construct, for one or more target families.

    ``scope`` is a set, not a name: a topology profile such as ``uvc_hid`` serves iOS,
    macOS, Windows and Linux alike, and the registry must be able to say so. A bare
    family is accepted for callers and tests that only ever serve one.
    """

    profile_id: str
    scope: frozenset[PlatformFamily] | str | PlatformFamily
    required_capabilities: tuple[str, ...] = ()
    #: At least one of these must be present ("any of"), unlike ``required_capabilities``
    #: which are all required. A UVC+HID rig accepts a relative or an absolute pointer
    #: report, so demanding one specific channel would exclude valid hardware.
    any_of_capabilities: tuple[str, ...] = ()
    optional_capabilities: tuple[str, ...] = ()
    adapter_ids: tuple[str, ...] = ()
    build: Callable[[CompositionRequest, AdapterRegistry], ProfileBuild] | None = None

    @property
    def platform_family(self) -> str:
        """Single-family view for logs and pre-scope callers.

        A wider scope has no single family; it is joined instead of picking one and
        pretending the others do not exist.
        """

        scope = cast("frozenset[PlatformFamily]", self.scope)
        families = sorted(family.value for family in scope)
        return families[0] if len(families) == 1 else ",".join(families)

    def __post_init__(self) -> None:
        if not str(self.profile_id).strip():
            raise ValueError("profile_id must not be empty")
        object.__setattr__(self, "scope", _scope(self.scope))
        for capability in (
            *self.required_capabilities,
            *self.any_of_capabilities,
            *self.optional_capabilities,
        ):
            # Raises for ids outside the ADR-001 catalog.
            from artemis.core.capabilities import spec

            spec(capability)
        object.__setattr__(self, "required_capabilities", tuple(self.required_capabilities))
        object.__setattr__(self, "any_of_capabilities", tuple(self.any_of_capabilities))
        object.__setattr__(self, "optional_capabilities", tuple(self.optional_capabilities))
        object.__setattr__(self, "adapter_ids", tuple(self.adapter_ids))


@dataclass(frozen=True)
class ProfileBuild:
    profile_id: str
    session: Any | None = None
    driver: Any | None = None
    adapters: Mapping[str, Any] = field(default_factory=dict)
    leases: Any | None = None


@dataclass(frozen=True)
class ProfileSelection:
    profile_id: str
    reason: str
    profile: DeviceProfile
    missing_capabilities: tuple[str, ...] = ()


class AdapterRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, AdapterFactory] = {}
        self._profiles: dict[str, DeviceProfile] = {}

    def register_adapter(self, factory: AdapterFactory) -> None:
        if factory.adapter_id in self._adapters:
            raise ValueError(f"duplicate adapter_id {factory.adapter_id!r}")
        self._adapters[factory.adapter_id] = factory

    def register_profile(self, profile: DeviceProfile) -> None:
        if profile.profile_id in self._profiles:
            raise ValueError(f"duplicate profile_id {profile.profile_id!r}")
        self._profiles[profile.profile_id] = profile

    def adapter(self, adapter_id: str) -> AdapterFactory:
        try:
            return self._adapters[adapter_id]
        except KeyError as exc:
            raise ProfileSelectionError(
                "adapter_unavailable",
                f"adapter {adapter_id!r} is not registered",
            ) from exc

    def profile(self, profile_id: str) -> DeviceProfile:
        try:
            return self._profiles[profile_id]
        except KeyError as exc:
            raise ProfileSelectionError(
                "missing_profile",
                f"profile {profile_id!r} is not registered",
                profile_id=profile_id,
            ) from exc

    @property
    def adapters(self) -> tuple[AdapterFactory, ...]:
        return tuple(self._adapters.values())

    @property
    def profiles(self) -> tuple[DeviceProfile, ...]:
        return tuple(self._profiles.values())


def _requested_capabilities(request: CompositionRequest) -> frozenset[str]:
    if request.capability_ids:
        return frozenset(request.capability_ids)
    # Legacy planning view: only the flags that map to catalog ids.
    from artemis.devices.capabilities_compat import declared_capability_ids

    return frozenset(declared_capability_ids(request.capabilities))


def _missing(profile: DeviceProfile, capabilities: frozenset[str]) -> tuple[str, ...]:
    return tuple(
        capability for capability in profile.required_capabilities if capability not in capabilities
    )


def _missing_any(profile: DeviceProfile, capabilities: frozenset[str]) -> tuple[str, ...]:
    """The unsatisfied "any of" group, or ``()`` when it is satisfied or empty."""

    group = profile.any_of_capabilities
    if not group or any(capability in capabilities for capability in group):
        return ()
    return group


def _adapters_missing(profile: DeviceProfile, registry: AdapterRegistry) -> tuple[str, ...]:
    return tuple(
        adapter_id
        for adapter_id in profile.adapter_ids
        if adapter_id not in {adapter.adapter_id for adapter in registry.adapters}
    )


def select_device_profile(
    request: CompositionRequest,
    registry: AdapterRegistry,
) -> ProfileSelection:
    """Pick a profile without touching hardware or the environment."""

    capabilities = _requested_capabilities(request)
    platform = str(request.platform or "").strip().lower()

    if request.profile_id:
        profile = registry.profile(request.profile_id)
        if platform and platform not in {family.value for family in profile.scope}:
            raise ProfileSelectionError(
                "platform_mismatch",
                f"profile {profile.profile_id!r} targets {profile.platform_family},"
                f" not {platform!r}",
                profile_id=profile.profile_id,
            )
        missing = _missing(profile, capabilities)
        if missing and capabilities:
            raise ProfileSelectionError(
                "missing_capability",
                f"profile {profile.profile_id!r} needs {', '.join(missing)}",
                missing_capabilities=missing,
                profile_id=profile.profile_id,
            )
        missing_any = _missing_any(profile, capabilities)
        if missing_any and capabilities:
            raise ProfileSelectionError(
                "missing_capability",
                f"profile {profile.profile_id!r} needs one of {', '.join(missing_any)}",
                missing_capabilities=missing_any,
                profile_id=profile.profile_id,
            )
        missing_adapters = _adapters_missing(profile, registry)
        if missing_adapters:
            raise ProfileSelectionError(
                "adapter_unavailable",
                f"profile {profile.profile_id!r} needs adapters {', '.join(missing_adapters)}",
                profile_id=profile.profile_id,
            )
        return ProfileSelection(profile.profile_id, "explicit profile", profile)

    candidates: list[tuple[DeviceProfile, tuple[str, ...]]] = []
    for profile in sorted(registry.profiles, key=lambda item: item.profile_id):
        if platform and platform not in {family.value for family in profile.scope}:
            continue
        missing_adapters = _adapters_missing(profile, registry)
        if missing_adapters:
            continue
        missing = _missing(profile, capabilities)
        if capabilities and missing:
            continue
        if capabilities and _missing_any(profile, capabilities):
            continue
        candidates.append((profile, missing))

    if not candidates:
        raise ProfileSelectionError(
            "missing_profile",
            f"no profile matches platform {platform!r} and the requested capabilities",
        )

    # More required capabilities covered first, then stable profile id.
    candidates.sort(key=lambda item: (-len(item[0].required_capabilities), item[0].profile_id))
    profile, _ = candidates[0]
    return ProfileSelection(profile.profile_id, "capability match", profile)


def builtin_registry(runtime: Any | None = None) -> AdapterRegistry:
    """Register the built-in adapters/profiles; safe to call per composition root."""

    from artemis.devices.capability_adapters import (
        android_adapters,
        mock_adapters,
        uvc_hid_adapters,
    )
    from artemis.drivers.factory import (
        build_android_profile,
        build_ios_profile,
        build_macos_profile,
        build_mock_profile,
    )

    registry = AdapterRegistry()
    for adapter in (*android_adapters(), *uvc_hid_adapters(), *mock_adapters()):
        registry.register_adapter(adapter)

    def build_uvc_hid_topology(request, registry):
        """One topology, one rig: the target family picks which wrapper assembles it.

        The platform branch belongs here and nowhere else: a capture card plus a HID
        board is the same rig whether a phone or a desktop sits behind it, and only the
        assembly wrapper knows that family's policy and driver surface.
        """

        platform = str(getattr(request, "platform", "") or "").strip().lower()
        builder = {
            PlatformFamily.IOS.value: build_ios_profile,
            PlatformFamily.MACOS.value: build_macos_profile,
        }.get(platform)
        if builder is None:
            raise ProfileBuildError(
                "unknown_platform",
                f"profile 'uvc_hid' has no builder for {platform!r}",
                profile_id="uvc_hid",
            )
        return builder(runtime, request, registry)

    registry.register_profile(
        DeviceProfile(
            profile_id="android.app",
            scope=PlatformFamily.ANDROID,
            required_capabilities=(CapabilityId.UI_TREE_READ, CapabilityId.TOUCH_ABSOLUTE),
            adapter_ids=("android.app",),
            build=lambda request, registry: build_android_profile(runtime, request, registry),
        )
    )
    registry.register_profile(
        DeviceProfile(
            profile_id="ios.uvc_hid",
            scope=PlatformFamily.IOS,
            required_capabilities=(CapabilityId.FRAME_CAPTURE, CapabilityId.POINTER_RELATIVE),
            adapter_ids=("uvc.capture", "esp32_hid", "serial.command"),
            build=lambda request, registry: build_ios_profile(runtime, request, registry),
        )
    )
    registry.register_profile(
        DeviceProfile(
            # The topology profile: a capture card in, a HID board out. It serves every
            # family the rig is physically wired to; ``ios.uvc_hid`` stays as the
            # more specific alias an iOS request still selects first (ADR-016 §7).
            profile_id="uvc_hid",
            scope=frozenset({PlatformFamily.IOS, PlatformFamily.MACOS}),
            required_capabilities=(CapabilityId.FRAME_CAPTURE,),
            any_of_capabilities=(
                CapabilityId.POINTER_RELATIVE,
                CapabilityId.POINTER_ABSOLUTE,
            ),
            adapter_ids=("uvc.capture", "esp32_hid", "serial.command"),
            build=build_uvc_hid_topology,
        )
    )
    registry.register_profile(
        DeviceProfile(
            profile_id="mock.screen",
            scope=PlatformFamily.MOCK,
            required_capabilities=(CapabilityId.FRAME_CAPTURE,),
            adapter_ids=("mock.screen",),
            build=lambda request, registry: build_mock_profile(runtime, request, registry),
        )
    )
    return registry
