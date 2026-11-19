"""The iOS surface of the shared UVC + HID rig driver (ADR-016 §4.4).

Everything a capture card plus a HID board can do — the filtered frame, the verified
tap, the pointer precheck, the reflex control entry point, the connect ritual, the
BACK-is-a-gesture route — lives in :class:`artemis.drivers.uvc_hid.UvcHidDriver`.

What is left here is what iOS alone adds: an app launcher that reaches the phone
through Spotlight, because an iOS target has no package manager to ask.
"""

from __future__ import annotations

import asyncio

from artemis.devices.capabilities import CapabilitySet
from artemis.drivers.ios.apps import AppLaunchResult, IOSAppLauncher
from artemis.drivers.uvc_hid import PointerValidation, UvcHidDriver  # noqa: F401 - re-exported
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

__all__ = ["IOSUvcHidDriver", "PointerValidation"]


class IOSUvcHidDriver(UvcHidDriver):
    """iOS perception via UVC, control via relative ESP32 HID, launch via Spotlight."""

    capabilities = CapabilitySet(
        supports_relative_pointer=True,
        requires_pointer_precheck=True,
        supports_text_input=True,
        supports_app_launch=True,
    )

    def __init__(self, session, *, device_id: str = "ios-uvc-hid", detector=None):
        super().__init__(session, device_id=device_id, platform="ios", detector=detector)

    async def open_app(self, app_name: str) -> AppLaunchResult:
        """iOS app launch through Spotlight, verified by the UVC frame when available."""
        sink = self._relative_sink()
        control = getattr(sink, "_control", None)
        if control is None:
            return AppLaunchResult(False, app_name, app_name, error="no_hid_control")
        source = self.session.perception[0] if self.session.perception else None
        capture = getattr(source, "capture", None)
        launcher = IOSAppLauncher(control)
        return await asyncio.to_thread(launcher.open_app, app_name, capture=capture)

    async def launch_app(self, package_name) -> bool:
        result = await self.open_app(package_name)
        return bool(result.ok)
