"""Android platform extension: identity for prompts, no extra ports (ADR-010).

The Android app surface is still driven through the driver/actuator path, so this
extension declares no ports — only what the prompt needs to call the target what it is.
Declaring capabilities here would also shadow the real backend in the capability view
(``manifest:android.helper``), so the manifest stays empty on purpose.
"""

from __future__ import annotations

from artemis.core.capabilities import CapabilityManifest
from artemis.core.platform_extension import PlatformExtension

__all__ = ["ANDROID_EXTENSION_ID", "build_android_extension"]

ANDROID_EXTENSION_ID = "android.app_surface"


def build_android_extension() -> PlatformExtension:
    return PlatformExtension(
        extension_id=ANDROID_EXTENSION_ID,
        platform_family="android",
        capabilities=CapabilityManifest(
            adapter_id=ANDROID_EXTENSION_ID,
            adapter_version="1",
            declarations=(),
        ),
        metadata={
            "role_title": "Android Device Operator",
            "device_noun": "phone",
        },
    )
