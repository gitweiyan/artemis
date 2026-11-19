"""The macOS interaction policy: the desktop policy plus macOS semantics (ADR-016)."""

from __future__ import annotations

from dataclasses import replace

from artemis.devices.uvc_hid import DESKTOP_POLICY, InteractionPolicy
from artemis.drivers.macos.extension import build_macos_extension

__all__ = ["MACOS_POLICY"]

#: macOS keeps the windowed-desktop pointer model (arrow / I-beam over text) and adds the
#: platform extension: Spotlight launch, ``Cmd+[`` back, ASCII text, prompt guidance.
MACOS_POLICY: InteractionPolicy = replace(
    DESKTOP_POLICY,
    policy_id="macos",
    extension_factory=build_macos_extension,
)
