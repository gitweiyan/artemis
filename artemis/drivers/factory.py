# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Device Driver Factory & Registry."""

import os
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable

from adbutils import AdbClient

from artemis._version import get_version
from artemis.config import settings
from artemis.core.capability_registry import CapabilityRegistry
from artemis.data_engine.capability_evidence import (
    SqliteCapabilityEvidenceStore,
    capability_evidence_enabled,
)
from artemis.devices.composition import CompositionRequest
from artemis.devices.descriptors import (
    build_macos_descriptor,
    build_mock_descriptor,
    capability_fields_for,
    descriptor_from_device_context,
    device_alias,
)
from artemis.drivers.android.adb_driver import AndroidAdbDriver
from artemis.drivers.base import BaseDeviceDriver
from artemis.drivers.mock.mock_driver import MockDeviceDriver
from artemis.drivers.uvc_hid import prepare_pointer_once
from artemis.perception.ocr_engine import default_ocr_engine
from artemis.devices.registry import (
    ProfileBuild,
    ProfileBuildError,
    builtin_registry,
    select_device_profile,
)
from artemis.runtime.host_identity import host_id as resolve_host_id
from artemis.runtime.resource_lease import LeaseSet, leases_enabled
from third_party.mobile_use.utils.logger import get_logger

if TYPE_CHECKING:
    from artemis.context import ArtemisContext

logger = get_logger(__name__)


def _describe_capabilities(capabilities) -> str:
    """The capability flags that decide perception/control composition, for the log."""
    return ", ".join(
        f"{name}={getattr(capabilities, name)}" for name in capabilities.__dataclass_fields__
    )


def _close_quietly(obj) -> None:
    closer = getattr(obj, "close", None)
    if not callable(closer):
        return
    try:
        closer()
    except (OSError, RuntimeError, ValueError, AttributeError) as exc:
        logger.debug(f"Closing {type(obj).__name__} during factory cleanup failed: {exc}")


def _attach_descriptor(ctx: "ArtemisContext", descriptor) -> None:
    """Record the read-only descriptor on the context (never selects a driver)."""

    ctx.device_descriptor = descriptor
    logger.info(
        f"Device descriptor: {descriptor.device_id}"
        f" ({descriptor.platform_family.value}, {len(descriptor.endpoints)} endpoint(s))"
    )


def _descriptor_screen_size(ctx: "ArtemisContext") -> tuple[int, int] | None:
    """The device descriptor's screen size, when it is usable."""

    device = getattr(ctx, "device", None)
    try:
        width = int(getattr(device, "device_width", 0) or 0)
        height = int(getattr(device, "device_height", 0) or 0)
    except (TypeError, ValueError):
        return None
    return (width, height) if width > 0 and height > 0 else None


def _build_uvc_hid_profile(
    runtime,
    request,
    registry,
    *,
    profile_id: str,
    config_factory: Callable[[], Any],
    screen_size_for: Callable[[Any, Any], tuple[int, int]],
    descriptor_factory: Callable[[Any, Any, str, tuple[int, int]], Any],
    policy_factory: Callable[[Any], Any],
    rig_for: Callable[[Any, tuple[int, int]], Any],
    driver_factory: Callable[[Any, Any], BaseDeviceDriver],
    crop_probe: Callable[[Any], Any] | None = None,
    compose: Callable[[Any, Any], None] | None = None,
    before_descriptor: Callable[[Any, Any], None] | None = None,
    adapter_state: Callable[[Any], dict[str, Any]] | None = None,
    lease_description: str | None = None,
) -> ProfileBuild:
    """Assemble one UVC-observed, HID-actuated target (ADR-016 §4.4).

    A capture card and a HID board are the same rig whatever runs behind them, so the
    assembly order lives here once. A platform wrapper supplies only the callables that
    actually differ: its config, how it measures its crop, whether it reconciles the
    screen size against the capture, which policy drives the pointer, and the driver
    surface. Everything else — descriptor fingerprint, leases, capture/control
    construction, capability evidence, cleanup and the context attach — is shared.
    """

    ctx = runtime
    if ctx is None:
        raise ProfileBuildError(
            "runtime_required", f"{profile_id} needs a runtime context", profile_id=profile_id
        )

    config = config_factory()
    if crop_probe is not None:
        config = crop_probe(config)
    if compose is not None:
        compose(ctx, config)
    if before_descriptor is not None:
        before_descriptor(ctx, config)

    host = resolve_host_id()
    session_id = os.environ.get("ARTEMIS_SESSION_ID") or None
    screen_size = screen_size_for(ctx, config)
    descriptor = descriptor_factory(ctx, config, host, screen_size)
    descriptor = replace(
        descriptor,
        fingerprint=capability_fields_for(
            descriptor,
            adapter_id="esp32_hid",
            adapter_version=get_version(),
        ),
    )
    leases = LeaseSet(
        host_id=host,
        description=lease_description or profile_id,
        session_id=session_id,
    )
    if leases_enabled():
        leases.acquire(descriptor.resource_ids)

    capture = None
    control = None
    completed = False
    try:
        from artemis.adapters.esp32_control import Esp32BridgeControl
        from artemis.adapters.uvc import UvcCapture, UvcStream
        from artemis.devices.uvc_hid import build_uvc_hid_session

        capture_factory = UvcStream if config.capture_mode == "stream" else UvcCapture
        capture = capture_factory(
            config.uvc_device,
            size=config.uvc_size,
            framerate=30,
            crop=config.uvc_crop,
            timeout_s=3.0 if config.capture_mode == "stream" else 12.0,
        )
        control = Esp32BridgeControl(config.esp32_port, ack_timeout_s=3.0)
        session = build_uvc_hid_session(
            capture,
            control,
            rig=rig_for(config, screen_size),
            policy=policy_factory(config),
            ocr_engine=default_ocr_engine() if config.enable_ocr else None,
            descriptor=descriptor,
            leases=leases,
            session_id=session_id,
        )
        # Before anyone observes: the pointer's connect ritual sends the Home chord,
        # which replaces the screen. A run that let the first *click* do this aimed at
        # a screen that no longer existed (measured 2026-11-19: the first tap came back
        # ``screen_changed`` with zero attempts, then the run stalled on no-ops).
        prepare_pointer_once(session)
        if capability_evidence_enabled():
            try:
                session.capability_registry = CapabilityRegistry(SqliteCapabilityEvidenceStore())
            except (OSError, RuntimeError, ValueError) as exc:
                logger.warning(f"Capability evidence store unavailable: {exc}")
        driver = driver_factory(session, config)
        completed = True
    finally:
        if not completed:
            _close_quietly(control)
            _close_quietly(capture)
            leases.release()

    ctx.device_session = session
    _attach_descriptor(ctx, descriptor)
    logger.info(
        f"Device driver: {driver.device_id} ({config.describe()}); "
        f"capabilities: {_describe_capabilities(driver.capabilities)}"
    )
    return ProfileBuild(
        profile_id=profile_id,
        session=session,
        driver=driver,
        adapters=adapter_state(session) if adapter_state is not None else {},
        leases=leases,
    )


def build_ios_profile(runtime, request, registry):
    """One iPhone behind a capture card and an ESP32 HID board (ADR-016 PR-3b).

    iOS supplies: its validated rig config, a crop measured from a native frame, the
    SpringBoard policy, a device descriptor carrying the UVC identity, and the
    Spotlight-capable driver. The assembly is the shared one.
    """

    ctx = runtime
    if ctx is None:
        raise ProfileBuildError(
            "runtime_required", "iOS profile needs a runtime context", profile_id="ios.uvc_hid"
        )

    from artemis.devices.ios_uvc import IOS_POLICY
    from artemis.devices.uvc_hid import UvcHidRig
    from artemis.devices.composition import (
        CompositionError,
        CompositionRequest,
        select_composition,
    )
    from artemis.drivers.ios.config import IosRuntimeConfig, camera_available_from_env
    from artemis.drivers.ios.crop import detect_uvc_crop
    from artemis.drivers.ios.ios_uvc_hid_driver import IOSUvcHidDriver
    from artemis.drivers.ios.uvc_identity import resolve_uvc_identity

    def crop_probe(config):
        if config.uvc_crop_explicit:
            if config.capture_mode == "stream":
                # Stream mode owns one persistent capture; a second one-shot grab to
                # measure the crop would defeat the point. Keep the pinned value and let
                # the smoke's frame_fit stage report a crop that no longer frames the phone.
                logger.info(
                    "UV C crop stays as configured (stream mode): run"
                    " ARTEMIS_UVC_HID_CAPTURE=frame artemis rig-smoke to measure it"
                    " (legacy: ARTEMIS_IOS_CAPTURE, artemis ios-smoke)"
                )
            return config
        if config.capture_mode == "stream":
            logger.info(
                "UV C crop stays as configured (stream mode): run"
                " ARTEMIS_UVC_HID_CAPTURE=frame artemis rig-smoke to measure it"
                " (legacy: ARTEMIS_IOS_CAPTURE, artemis ios-smoke)"
            )
            return config
        # The crop is a property of where the phone sits on the card, not of this code.
        # Measure it once from a native frame instead of trusting a constant that a
        # re-seat or a card swap silently invalidates; an explicit ARTEMIS_UVC_CROP
        # always wins (a bad measurement is worse than a pin).
        measured, why = detect_uvc_crop(device=config.uvc_device, size=config.uvc_size)
        if measured is not None:
            logger.info(
                f"UV C crop measured from a frame: {measured} ({why});"
                " pin it with ARTEMIS_UVC_CROP"
            )
            return replace(config, uvc_crop=measured)
        logger.warning(f"UV C crop could not be measured ({why}); using {config.uvc_crop}")
        return config

    def compose(context, config):
        composition = select_composition(
            CompositionRequest(
                platform="ios",
                device_id=getattr(getattr(context, "device", None), "device_id", "ios-uvc"),
                capabilities=IOSUvcHidDriver.capabilities,
                screen_size=_descriptor_screen_size(context) or config.screen_size,
                uvc_available=True,
                camera_available=camera_available_from_env(),
                capture_mode=config.capture_mode,
            )
        )
        logger.info(f"Composition: {composition.kind} — {composition.reason}")
        if composition.kind != "uvc-hid":
            # Only the UVC + HID builder exists today; saying so beats pretending.
            raise CompositionError(
                f"composition {composition.kind!r} is not buildable yet ({composition.reason})"
            )

    def before_descriptor(context, config):
        # One frame costs ~1 s on this card and the LLM turn adds seconds, so the 5 s
        # freshness default refuses most clicks (measured 2026-11-19: 4 of 21 steps
        # came back ``stale_frame``). The operator's explicit value always wins.
        os.environ.setdefault(
            "ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", f"{config.max_observation_age_s:g}"
        )
        logger.info(
            "iOS run parameters: observation budget"
            f" {os.environ['ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S']}s"
        )

    def screen_size_for(context, config):
        # The action layer converts normalized coordinates against the *device
        # descriptor*, so the session geometry must use the same screen size or every
        # tap lands off by the ratio. The descriptor is itself derived from this config
        # (ios_device_context); a disagreement is a bug worth seeing in the log.
        screen_size = _descriptor_screen_size(context) or config.screen_size
        if screen_size != config.screen_size:
            logger.warning(
                f"iOS descriptor screen size {screen_size} differs from configured"
                f" {config.screen_size}; using the descriptor (the action layer's frame)."
            )
        return screen_size

    def descriptor_factory(context, config, host, screen_size):
        from artemis.core.identity import IdentitySource

        explicit_uvc_key = (os.environ.get("ARTEMIS_UVC_IDENTITY_KEY") or "").strip() or None
        strict_uvc = (os.environ.get("ARTEMIS_UVC_IDENTITY_STRICT") or "").strip() == "1"
        uvc_identity = resolve_uvc_identity(
            config.uvc_device,
            explicit_key=explicit_uvc_key,
            strict=strict_uvc,
            host_id=host,
            port_hint=config.uvc_port_hint,
        )
        if uvc_identity.source is IdentitySource.CONFIG_HINT:
            logger.warning(
                f"UVC identity for {config.uvc_device!r} is a config hint"
                f" ({uvc_identity.key}); set a stable USB serial/port path before"
                " exclusive multi-rig use"
            )
        return descriptor_from_device_context(
            context,
            host_id=host,
            alias=device_alias(),
            ios_config=config,
            uvc_hardware_key=uvc_identity.key,
            uvc_identity_source=uvc_identity.source,
        )

    return _build_uvc_hid_profile(
        runtime,
        request,
        registry,
        profile_id="ios.uvc_hid",
        config_factory=IosRuntimeConfig.from_env,
        crop_probe=crop_probe,
        compose=compose,
        before_descriptor=before_descriptor,
        screen_size_for=screen_size_for,
        descriptor_factory=descriptor_factory,
        policy_factory=lambda config: IOS_POLICY,
        rig_for=lambda config, screen_size: UvcHidRig(
            frame_size=config.frame_size,
            screen_size=screen_size,
            pointer_gain=config.pointer_gain,
        ),
        driver_factory=lambda session, config: IOSUvcHidDriver(session),
        adapter_state=lambda session: {
            "platform_extension": session.adapter_state.get("platform_extension")
        },
    )


def build_macos_profile(runtime, request, registry):
    """A macOS target behind an HDMI capture card and an ESP32 HID board (ADR-016).

    macOS supplies: a config with no pointer gain (the board places the pointer
    absolutely), a desktop aspect range for the crop measurement, a whole-desktop frame
    as the fallback when the crop cannot be measured, its own observation budget, and
    the desktop policy with wheel scrolling. The assembly is the shared one.
    """

    ctx = runtime
    if ctx is None:
        raise ProfileBuildError(
            "runtime_required", "macOS profile needs a runtime context", profile_id="uvc_hid"
        )

    from artemis.adapters.crop import DESKTOP_ASPECT_RANGE, detect_uvc_crop
    from artemis.devices.uvc_hid import ScrollModel, UvcHidRig
    from artemis.drivers.macos.config import MacosRuntimeConfig
    from artemis.drivers.macos.policy import MACOS_POLICY
    from artemis.drivers.uvc_hid import UvcHidDriver

    def crop_probe(config):
        if config.uvc_crop_explicit:
            return config
        # The card letterboxes a 16:10 desktop into a 16:9 frame; those bars shift every
        # normalized coordinate, so measure the content rectangle once instead of
        # trusting a constant that a display-mode change silently invalidates.
        measured, why = detect_uvc_crop(
            device=config.uvc_device,
            size=config.uvc_size,
            aspect_range=DESKTOP_ASPECT_RANGE,
        )
        if measured is not None:
            logger.info(
                f"UVC crop measured from a frame: {measured} ({why});"
                " pin it with ARTEMIS_UVC_CROP"
            )
            return replace(config, uvc_crop=measured)
        logger.warning(f"UVC crop could not be measured ({why}); capturing the full frame")
        return config

    def before_descriptor(context, config):
        # The rig's own budget, unless the operator pinned the generic knobs: a 1080p
        # capture (~1 s) plus a multi-second LLM turn cannot fit the 5 s default, and the
        # step summarizer is the largest single per-turn cost here.
        os.environ.setdefault(
            "ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S", f"{config.max_observation_age_s:g}"
        )
        os.environ.setdefault(
            "ARTEMIS_FLASH_STEP_SUMMARIZER", "1" if config.step_summarizer else "0"
        )
        logger.info(
            f"macOS run parameters: observation budget"
            f" {os.environ['ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S']}s,"
            f" step summarizer={os.environ['ARTEMIS_FLASH_STEP_SUMMARIZER']}"
        )

    def screen_size_for(context, config):
        from artemis.perception.frame_bounds import frame_aspect_mismatch

        screen_size = _descriptor_screen_size(context) or config.screen_size
        if frame_aspect_mismatch(config.frame_size, screen_size) > 0.05:
            # A device context that still carries the card's letterboxed size would map
            # every normalized coordinate onto the bars. The captured desktop is the
            # truth here.
            logger.warning(
                f"macOS screen size {screen_size} does not match the captured frame"
                f" {config.frame_size}; using the frame (the action layer's grid)."
            )
            return config.frame_size
        return screen_size

    def descriptor_factory(context, config, host, screen_size):
        return build_macos_descriptor(
            device_id=str(
                getattr(getattr(context, "device", None), "device_id", None) or "macos-uvc"
            ),
            host_id=host,
            screen_size=screen_size,
            uvc_device=config.uvc_device,
            esp32_port=config.esp32_port,
            alias=device_alias(),
        )

    def policy_factory(config):
        return replace(
            MACOS_POLICY,
            scroll=ScrollModel(
                "wheel",
                px_per_tick=config.scroll_px_per_tick,
                natural=config.scroll_natural,
            ),
        )

    return _build_uvc_hid_profile(
        runtime,
        request,
        registry,
        profile_id="uvc_hid",
        config_factory=MacosRuntimeConfig.from_env,
        crop_probe=crop_probe,
        before_descriptor=before_descriptor,
        screen_size_for=screen_size_for,
        descriptor_factory=descriptor_factory,
        policy_factory=policy_factory,
        rig_for=lambda config, screen_size: UvcHidRig(
            frame_size=config.frame_size,
            screen_size=screen_size,
            pointer_gain=(1.0, 1.0),
        ),
        driver_factory=lambda session, config: UvcHidDriver(
            session, device_id="macos-uvc", platform="macos"
        ),
    )


def build_mock_profile(runtime, request, registry):
    ctx = runtime
    device = getattr(ctx, "device", None)
    device_id = getattr(device, "device_id", None) or request.device_id or "mock-device"
    width, height = request.screen_size or (
        (
            getattr(device, "device_width", 0) or 1080,
            getattr(device, "device_height", 0) or 2400,
        )
        if device
        else (1080, 2400)
    )
    driver = MockDeviceDriver(device_id=device_id, width=width, height=height)
    from artemis.devices.app_session import build_app_session

    session = build_app_session(driver, screen_size=(width, height))
    if ctx is not None:
        _attach_descriptor(
            ctx,
            build_mock_descriptor(
                device_id=device_id,
                screen_size=(width, height),
                alias=device_alias(),
            ),
        )
    return ProfileBuild(profile_id="mock.screen", session=session, driver=driver)


def build_android_profile(runtime, request, registry):
    ctx = runtime
    if ctx is None:
        raise ProfileBuildError(
            "runtime_required", "Android profile needs a runtime context", profile_id="android.app"
        )

    if ctx.adb_client is None:
        ctx.adb_client = AdbClient(
            host=settings.ADB_HOST or "localhost", port=settings.ADB_PORT or 5037
        )

    width = getattr(ctx.device, "device_width", 1080)
    height = getattr(ctx.device, "device_height", 2400)
    width = int(width) if isinstance(width, (int, float)) and width > 0 else 1080
    height = int(height) if isinstance(height, (int, float)) and height > 0 else 2400
    driver = AndroidAdbDriver(
        device_id=ctx.device.device_id,
        adb_client=ctx.adb_client,
        ui_adb_client=getattr(ctx, "ui_adb_client", None),
        width=width,
        height=height,
    )
    from artemis.devices.app_session import build_app_session
    from artemis.devices.composition import select_composition

    composition = select_composition(
        CompositionRequest(
            platform="android",
            device_id=driver.device_id,
            capabilities=driver.capabilities,
            screen_size=driver.screen_size,
        )
    )
    logger.info(f"Composition: {composition.kind} — {composition.reason}")
    session = build_app_session(driver)
    # The driver facade and the Session share the same adapters; the Session is
    # the runtime-owned observation/action surface (ADR-003/Phase 3R).
    driver._session_cache = session
    # Identity only: the prompt calls this an Android device, and nothing else changes
    # (no ports, no capability declarations, so the backend stays visible in the view).
    from artemis.drivers.android.extension import build_android_extension

    session.adapter_state["platform_extension"] = build_android_extension()
    ctx.device_session = session
    _attach_descriptor(
        ctx,
        descriptor_from_device_context(
            ctx,
            host_id=resolve_host_id(),
            alias=device_alias(),
            adb_host=settings.ADB_HOST or "127.0.0.1",
            adb_port=settings.ADB_PORT or 5037,
        ),
    )
    return ProfileBuild(profile_id="android.app", session=session, driver=driver)


def _composition_request(ctx: "ArtemisContext") -> CompositionRequest:
    from artemis.core.capabilities import CapabilityId
    from artemis.devices.capabilities import CapabilitySet
    from artemis.devices.composition import CompositionRequest

    device = getattr(ctx, "device", None)
    raw = getattr(device, "mobile_platform", "android") if device else "android"
    platform = str(getattr(raw, "value", raw) or "android").lower()
    if os.environ.get("ARTEMIS_MOCK_DRIVER") == "1":
        platform = "mock"

    if platform == "macos":
        from artemis.drivers.uvc_hid import UvcHidDriver

        capabilities = UvcHidDriver.capabilities
        capability_ids = frozenset(
            {
                CapabilityId.FRAME_CAPTURE,
                CapabilityId.POINTER_RELATIVE,
                CapabilityId.POINTER_ABSOLUTE,
                CapabilityId.USB_HID,
                CapabilityId.SERIAL_COMMAND,
            }
        )
        profile_id = "uvc_hid"
        uvc_available = True
        capture_mode = (os.environ.get("ARTEMIS_MACOS_CAPTURE") or "frame").strip().lower()
    elif platform == "ios":
        from artemis.drivers.ios.ios_uvc_hid_driver import IOSUvcHidDriver

        capabilities = IOSUvcHidDriver.capabilities
        capability_ids = frozenset(
            {
                CapabilityId.FRAME_CAPTURE,
                CapabilityId.POINTER_RELATIVE,
                # The board also exposes the absolute collection (amove/aclick); whether
                # this build has it is a runtime probe, not a selection-time fact, so the
                # request declares both channels (see the `esp32_hid` adapter manifest).
                CapabilityId.POINTER_ABSOLUTE,
                CapabilityId.USB_HID,
                CapabilityId.SERIAL_COMMAND,
            }
        )
        profile_id = "ios.uvc_hid"
        uvc_available = True
        from artemis.drivers.ios.config import capture_mode_from_env

        capture_mode = capture_mode_from_env()
    elif platform == "mock":
        capabilities = CapabilitySet()
        capability_ids = frozenset({CapabilityId.FRAME_CAPTURE})
        profile_id = "mock.screen"
        uvc_available = False
        capture_mode = "frame"
    else:
        from artemis.drivers.android.adb_driver import AndroidAdbDriver

        capabilities = AndroidAdbDriver.capabilities
        capability_ids = frozenset(
            {
                CapabilityId.UI_TREE_READ,
                CapabilityId.TOUCH_ABSOLUTE,
                CapabilityId.TEXT_INPUT,
                CapabilityId.APP_LAUNCH,
                CapabilityId.SHELL_EXEC,
            }
        )
        profile_id = "android.app"
        uvc_available = False
        capture_mode = "n/a"

    return CompositionRequest(
        platform=platform,
        device_id=str(getattr(device, "device_id", "default") or "default"),
        capabilities=capabilities,
        screen_size=_descriptor_screen_size(ctx),
        uvc_available=uvc_available,
        capture_mode=capture_mode,
        profile_id=profile_id,
        capability_ids=capability_ids,
    )


def create_driver(ctx: "ArtemisContext") -> BaseDeviceDriver:
    """Instantiates the appropriate BaseDeviceDriver based on the runtime context."""
    # 1. Cloud mode check. Cloud devices are reached through the gateway's
    # RemoteUIAutomatorClient; ARTEMIS_HIERARCHY_BACKEND does not apply there
    # because the Accessibility Helper needs a local adb forward.
    if os.environ.get("ARTEMIS_CLOUD_MODE") == "1":
        if ctx.adb_client is None:
            from cloud_service.virtualization import RemoteAdbClient

            ctx.adb_client = RemoteAdbClient()
        if ctx.ui_adb_client is None:
            from cloud_service.virtualization import RemoteUIAutomatorClient

            ctx.ui_adb_client = RemoteUIAutomatorClient(adb_client=ctx.adb_client)

    # ADR-005 Phase 2c: the factory only selects a registered profile and calls its
    # builder; platform/config/handle code lives in build_*_profile below.
    request = _composition_request(ctx)
    registry = builtin_registry(runtime=ctx)
    selection = select_device_profile(request, registry)
    profile = selection.profile
    if profile.build is None:
        raise ProfileBuildError(
            "builder_not_registered",
            f"profile {profile.profile_id!r} has no builder",
            profile_id=profile.profile_id,
        )
    build = profile.build(request, registry)
    if build.driver is None:
        raise ProfileBuildError(
            "driver_missing",
            f"profile {profile.profile_id!r} built no driver",
            profile_id=profile.profile_id,
        )
    return build.driver


def get_driver(ctx: "ArtemisContext") -> BaseDeviceDriver:
    """Cached accessor for device driver in the current context."""
    if not hasattr(ctx, "_active_driver") or getattr(ctx, "_active_driver") is None:
        driver = create_driver(ctx)
        setattr(ctx, "_active_driver", driver)
    return getattr(ctx, "_active_driver")
