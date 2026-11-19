"""The macOS rig described by validated configuration.

One target Mac: an HDMI capture card on the host side and an ESP32 HID board between the
host and the Mac. Nothing here is iOS-specific — there is no crop (the captured frame *is*
the desktop), no pointer gain (absolute reports need none) and no screen-size guess beyond
what the capture and the config agree on.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

__all__ = [
    "DEFAULT_MACOS_SIZE",
    "ENV_UVC_CROP",
    "MacosConfigError",
    "MacosRuntimeConfig",
    "macos_device_context",
]

#: The card's frame, and the desktop it carries when the display is not letterboxed.
DEFAULT_MACOS_SIZE = (1920, 1080)

ENV_ESP32_PORT = "ARTEMIS_ESP32_PORT"
ENV_UVC_DEVICE = "ARTEMIS_UVC_DEVICE"
ENV_SCREEN_SIZE = "ARTEMIS_MACOS_SCREEN_SIZE"
ENV_CAPTURE = "ARTEMIS_MACOS_CAPTURE"
ENV_OCR = "ARTEMIS_MACOS_OCR"
ENV_MAX_OBSERVATION_AGE = "ARTEMIS_MACOS_MAX_OBSERVATION_AGE_S"
ENV_STEP_SUMMARIZER = "ARTEMIS_MACOS_STEP_SUMMARIZER"
ENV_SCROLL_PX_PER_TICK = "ARTEMIS_MACOS_SCROLL_PX_PER_TICK"
ENV_SCROLL_NATURAL = "ARTEMIS_MACOS_SCROLL_NATURAL"
#: The content rectangle inside the card's frame; measured when unset.
ENV_UVC_CROP = "ARTEMIS_UVC_CROP"


class MacosConfigError(RuntimeError):
    """The macOS rig is not configured well enough to build a session."""


def _env(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    if value is None:
        return None
    return value.strip() or None


def _size(env: Mapping[str, str], name: str) -> tuple[int, int] | None:
    raw = _env(env, name)
    if raw is None:
        return None
    for separator in ("x", "X", ","):
        if separator in raw:
            left, _, right = raw.partition(separator)
            break
    else:
        raise MacosConfigError(f"{name} must be 'WIDTHxHEIGHT', got {raw!r}")
    try:
        width, height = int(left), int(right)
    except ValueError as exc:
        raise MacosConfigError(f"{name} must be 'WIDTHxHEIGHT', got {raw!r}") from exc
    if width <= 0 or height <= 0:
        raise MacosConfigError(f"{name} must be positive, got {raw!r}")
    return width, height


def _crop(env: Mapping[str, str]) -> tuple[int, int, int, int] | None:
    raw = _ints(env, ENV_UVC_CROP, 4)
    if raw is None:
        return None
    left, top, right, bottom = raw
    if left < 0 or top < 0 or left >= right or top >= bottom:
        raise MacosConfigError(
            f"{ENV_UVC_CROP} must be 'left,top,right,bottom' with left<right and"
            f" top<bottom, got {raw!r}"
        )
    return left, top, right, bottom


def _ints(env: Mapping[str, str], name: str, count: int) -> tuple[int, ...] | None:
    raw = _env(env, name)
    if raw is None:
        return None
    try:
        parts = tuple(int(part.strip()) for part in raw.split(","))
    except ValueError as exc:
        raise MacosConfigError(
            f"{name} must be {count} comma-separated integers, got {raw!r}"
        ) from exc
    if len(parts) != count:
        raise MacosConfigError(f"{name} must be {count} comma-separated integers, got {raw!r}")
    return parts


def _seconds(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _env(env, name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise MacosConfigError(f"{name} must be a number of seconds, got {raw!r}") from exc
    if value <= 0:
        raise MacosConfigError(f"{name} must be positive, got {raw!r}")
    return value


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _env(env, name)
    if raw is None:
        return default
    lowered = raw.lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise MacosConfigError(f"{name} must be 0 or 1, got {raw!r}")


@dataclass(frozen=True)
class MacosRuntimeConfig:
    """Everything one macOS UVC + HID session needs, validated."""

    esp32_port: str
    uvc_device: str = "USB Video"
    uvc_size: tuple[int, int] = DEFAULT_MACOS_SIZE
    #: The desktop's rectangle inside the card's frame. ``None`` means "measure it from a
    #: frame at build time"; an explicit value is never overridden.
    uvc_crop: tuple[int, int, int, int] | None = None
    uvc_crop_explicit: bool = False
    screen_size: tuple[int, int] = DEFAULT_MACOS_SIZE
    capture_mode: str = "frame"
    enable_ocr: bool = True
    #: A click is dispatched against a frame this old at most. The macOS pipeline pays
    #: ~1 s per capture plus a multi-second LLM turn, so the 5 s default refuses every
    #: action (measured 2026-11-18: 4 of 6 clicks refused as stale_frame at 10 s).
    max_observation_age_s: float = 30.0
    #: The Flash step summarizer is one extra LLM call per step (~7-10 s on this rig).
    step_summarizer: bool = False
    #: A swipe is a wheel on this target (ADR-018): how many pixels one tick scrolls.
    scroll_px_per_tick: int = 80
    #: macOS "natural scrolling": a swipe up is a positive wheel delta.
    scroll_natural: bool = True

    @property
    def frame_size(self) -> tuple[int, int]:
        """The captured desktop, after the letterbox bars are removed."""

        if self.uvc_crop is None:
            return self.uvc_size
        left, top, right, bottom = self.uvc_crop
        return right - left, bottom - top

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> MacosRuntimeConfig:
        env = os.environ if env is None else env
        port = _env(env, ENV_ESP32_PORT)
        if not port:
            raise MacosConfigError(
                f"macOS UVC + HID runs need {ENV_ESP32_PORT} (the ESP32-S3 board's serial"
                " port). Without it Artemis would fall back to Android ADB, which cannot"
                " drive this rig."
            )
        mode = (_env(env, ENV_CAPTURE) or "frame").lower()
        if mode not in ("stream", "frame"):
            raise MacosConfigError(f"{ENV_CAPTURE} must be 'stream' or 'frame', got {mode!r}")
        uvc_size = _size(env, "ARTEMIS_UVC_SIZE") or DEFAULT_MACOS_SIZE
        crop = _crop(env)
        frame = (
            (crop[2] - crop[0], crop[3] - crop[1])
            if crop is not None
            else uvc_size
        )
        return cls(
            esp32_port=port,
            uvc_device=_env(env, ENV_UVC_DEVICE) or "USB Video",
            uvc_size=uvc_size,
            uvc_crop=crop,
            uvc_crop_explicit=crop is not None,
            screen_size=_size(env, ENV_SCREEN_SIZE) or frame,
            capture_mode=mode,
            enable_ocr=_flag(env, ENV_OCR, True),
            max_observation_age_s=_seconds(env, ENV_MAX_OBSERVATION_AGE, 30.0),
            step_summarizer=_flag(env, ENV_STEP_SUMMARIZER, False),
            scroll_px_per_tick=int(_seconds(env, ENV_SCROLL_PX_PER_TICK, 80.0) or 80),
            scroll_natural=_flag(env, ENV_SCROLL_NATURAL, True),
        )

    def describe(self) -> str:
        return (
            f"macOS UVC+HID port={self.esp32_port} device={self.uvc_device!r}"
            f" capture={self.uvc_size[0]}x{self.uvc_size[1]}"
            f" frame={self.frame_size[0]}x{self.frame_size[1]}"
            f" screen={self.screen_size[0]}x{self.screen_size[1]}"
            f" ocr={'on' if self.enable_ocr else 'off'} capture={self.capture_mode}"
        )


def macos_device_context(device_id: str, *, env: Mapping[str, str] | None = None):
    """The ``DeviceContext`` for a macOS run: no ADB, dimensions from the rig config."""

    from third_party.mobile_use.context import DeviceContext, DevicePlatform

    config = MacosRuntimeConfig.from_env(env)
    return DeviceContext(
        mobile_platform=DevicePlatform.MACOS,
        device_id=device_id or "macos-uvc",
        device_width=config.screen_size[0],
        device_height=config.screen_size[1],
    )
