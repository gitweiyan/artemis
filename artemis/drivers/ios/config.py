"""The UVC + ESP32 HID rig, described by validated configuration.

One place turns environment variables into a session description, so a run either
starts from a coherent rig or fails at configuration time naming the setting that is
wrong. The defaults are the measured iOS rig (2026-10-19/20): an HDMI capture card at
1920x1080 with the phone's picture at ``736,53,1185,1027`` (a 449x974 frame), an
iPhone 14 Pro Max at 1080x2400, and a pointer gain of 1.8 device pixels per HID unit.

No hardware is touched here: this module is importable and testable on any machine.

The ``ARTEMIS_UVC_HID_*`` names are the neutral ones; the ``ARTEMIS_IOS_*`` spellings
keep working so existing rig scripts do not break.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

__all__ = [
    "DEFAULT_UVC_CROP",
    "IosConfigError",
    "IosProfileConfig",
    "IosRuntimeConfig",
    "camera_available_from_env",
    "capture_mode_from_env",
    "ios_device_context",
]

#: The phone's rectangle inside the capture card's 1920x1080 letterboxed frame.
DEFAULT_UVC_CROP = (736, 53, 1185, 1027)
#: The card's frame; the phone's picture is cropped out of it.
DEFAULT_UVC_SIZE = (1920, 1080)
#: iPhone 14 Pro Max logical pixels, the rig's device frame.
DEFAULT_SCREEN_SIZE = (1080, 2400)
#: Device pixels travelled per HID pointer unit. Measured on the live rig with
#: ``artemis ios-calibrate`` (2026-10-21): 1.48 for small moves, 1.78 for large ones
#: (acceleration ×1.20). The tap loop estimates the ratio online, so this is only the
#: starting value; the measured number costs fewer correction steps.
DEFAULT_POINTER_GAIN = (1.48, 1.48)

#: The ESP32-S3 board's UART port. The only required setting.
ENV_ESP32_PORT = "ARTEMIS_ESP32_PORT"
ENV_UVC_DEVICE = "ARTEMIS_UVC_DEVICE"
ENV_UVC_PORT_HINT = "ARTEMIS_UVC_PORT_HINT"
ENV_UVC_CROP = "ARTEMIS_UVC_CROP"
ENV_SCREEN_SIZE = "ARTEMIS_IOS_SCREEN_SIZE"
ENV_POINTER_GAIN = "ARTEMIS_IOS_POINTER_GAIN"
ENV_OCR = "ARTEMIS_IOS_OCR"
ENV_CAPTURE = "ARTEMIS_IOS_CAPTURE"
#: A click is dispatched against a frame this old at most. One frame costs ~1 s on this
#: card and the LLM turn adds seconds, so the 5 s default refuses every action
#: (measured 2026-11-19: 4 of 21 steps came back ``stale_frame``).
ENV_MAX_OBSERVATION_AGE = "ARTEMIS_IOS_MAX_OBSERVATION_AGE_S"
#: Neutral names for the same settings (the legacy IOS_ spellings still work).
ENV_UVC_HID_SCREEN_SIZE = "ARTEMIS_UVC_HID_SCREEN_SIZE"
ENV_UVC_HID_POINTER_GAIN = "ARTEMIS_UVC_HID_POINTER_GAIN"
ENV_UVC_HID_OCR = "ARTEMIS_UVC_HID_OCR"
ENV_UVC_HID_CAPTURE = "ARTEMIS_UVC_HID_CAPTURE"
#: Whether a phone-camera observation source is available for this run.
ENV_CAMERA = "ARTEMIS_CAMERA"
ENV_IOS_CAMERA = "ARTEMIS_IOS_CAMERA"


class IosConfigError(RuntimeError):
    """The UVC + HID rig is not configured well enough to build a session."""


def _env(env: Mapping[str, str], name: str) -> str | None:
    value = env.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _ints(env: Mapping[str, str], name: str, count: int) -> tuple[int, ...] | None:
    raw = _env(env, name)
    if raw is None:
        return None
    try:
        parts = tuple(int(part.strip()) for part in raw.split(","))
    except ValueError as exc:
        raise IosConfigError(
            f"{name} must be {count} comma-separated integers, got {raw!r}"
        ) from exc
    if len(parts) != count:
        raise IosConfigError(f"{name} must be {count} comma-separated integers, got {raw!r}")
    return parts


def _size(env: Mapping[str, str], name: str) -> tuple[int, int] | None:
    raw = _env(env, name)
    if raw is None:
        return None
    for separator in ("x", "X", ","):
        if separator in raw:
            left, _, right = raw.partition(separator)
            break
    else:
        raise IosConfigError(f"{name} must be 'WIDTHxHEIGHT', got {raw!r}")
    try:
        width, height = int(left), int(right)
    except ValueError as exc:
        raise IosConfigError(f"{name} must be 'WIDTHxHEIGHT', got {raw!r}") from exc
    if width <= 0 or height <= 0:
        raise IosConfigError(f"{name} must be positive, got {raw!r}")
    return width, height


def _floats(env: Mapping[str, str], name: str) -> tuple[float, float] | None:
    raw = _env(env, name)
    if raw is None:
        return None
    try:
        parts = tuple(float(part.strip()) for part in raw.split(","))
    except ValueError as exc:
        raise IosConfigError(f"{name} must be 'x,y', got {raw!r}") from exc
    if len(parts) != 2 or any(part <= 0 for part in parts):
        raise IosConfigError(f"{name} must be two positive numbers, got {raw!r}")
    return parts


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _env(env, name)
    if raw is None:
        return default
    lowered = raw.lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise IosConfigError(f"{name} must be 0 or 1, got {raw!r}")


def _size_dual(env: Mapping[str, str], new_name: str, legacy_name: str):
    """Read ``new_name`` first; the legacy spelling only fills the gap.

    A bad value names the variable that supplied it, so a run driven by the new
    name gets the new name in the error.
    """
    if _env(env, new_name) is not None:
        return _size(env, new_name)
    return _size(env, legacy_name)


def _floats_dual(env: Mapping[str, str], new_name: str, legacy_name: str):
    if _env(env, new_name) is not None:
        return _floats(env, new_name)
    return _floats(env, legacy_name)


def _flag_dual(env: Mapping[str, str], new_name: str, legacy_name: str, default: bool):
    if _env(env, new_name) is not None:
        return _flag(env, new_name, default)
    return _flag(env, legacy_name, default)


def capture_mode_from_env(env: Mapping[str, str] | None = None) -> str:
    """The capture mode under either spelling (``ARTEMIS_UVC_HID_CAPTURE`` wins)."""
    env = os.environ if env is None else env
    value = _env(env, ENV_UVC_HID_CAPTURE)
    name = ENV_UVC_HID_CAPTURE
    if value is None:
        value = _env(env, ENV_CAPTURE)
        name = ENV_CAPTURE
    mode = (value or "frame").strip().lower()
    if mode not in ("stream", "frame"):
        raise IosConfigError(f"{name} must be 'stream' or 'frame', got {mode!r}")
    return mode


def camera_available_from_env(env: Mapping[str, str] | None = None) -> bool:
    """Whether a camera observation source is available (either spelling)."""
    env = os.environ if env is None else env
    return bool(_env(env, ENV_CAMERA) or _env(env, ENV_IOS_CAMERA))


def _seconds(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _env(env, name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise IosConfigError(f"{name} must be a number of seconds, got {raw!r}") from exc
    if value <= 0:
        raise IosConfigError(f"{name} must be positive, got {raw!r}")
    return value


def _crop(env: Mapping[str, str]) -> tuple[int, int, int, int]:
    raw = _ints(env, ENV_UVC_CROP, 4)
    if raw is None:
        return DEFAULT_UVC_CROP
    left, top, right, bottom = raw
    if left < 0 or top < 0 or left >= right or top >= bottom:
        raise IosConfigError(
            f"{ENV_UVC_CROP} must be 'left,top,right,bottom' with left<right and"
            f" top<bottom, got {raw!r}"
        )
    return left, top, right, bottom


@dataclass(frozen=True)
class IosProfileConfig:
    """Validated optional ``ios`` section from ``config/artemis.jsonc``."""

    uvc_port_hint: str | None = None

    @classmethod
    def from_payload(cls, payload: object) -> IosProfileConfig:
        if not isinstance(payload, dict):
            raise IosConfigError("artemis.jsonc root must be a JSON object")
        ios = payload.get("ios")
        if ios is None:
            return cls()
        if not isinstance(ios, dict):
            raise IosConfigError("ios config must be a JSON object")
        hint = ios.get("uvc_port_hint")
        if hint is not None and not isinstance(hint, str):
            raise IosConfigError("ios.uvc_port_hint must be a string or null")
        return cls(uvc_port_hint=(hint.strip() or None) if hint is not None else None)


@dataclass(frozen=True)
class IosRuntimeConfig:
    """Everything one iOS UVC + HID session needs, validated."""

    esp32_port: str
    uvc_device: str = "USB Video"
    uvc_port_hint: str | None = None
    uvc_size: tuple[int, int] = DEFAULT_UVC_SIZE
    uvc_crop: tuple[int, int, int, int] = DEFAULT_UVC_CROP
    #: True when ``ARTEMIS_UVC_CROP`` supplied the value. A defaulted crop may be
    #: replaced by a measurement from a frame; an explicit one is never second-guessed.
    uvc_crop_explicit: bool = False
    screen_size: tuple[int, int] = DEFAULT_SCREEN_SIZE
    pointer_gain: tuple[float, float] = DEFAULT_POINTER_GAIN
    enable_ocr: bool = True
    #: ``frame`` spawns one ffmpeg per grab (~0.9 s, always a live frame). ``stream``
    #: keeps one ffmpeg alive (faster when it works), but on this rig a persistent
    #: AVFoundation session returned the *same* frame forever while one-shot grabs
    #: stayed live (measured 2026-10-21), so per-frame is the honest default.
    capture_mode: str = "frame"
    #: The freshness budget a click is checked against (see ENV_MAX_OBSERVATION_AGE).
    max_observation_age_s: float = 30.0
    #: The cropped capture size a skill's coordinates are expressed in.
    frame_size: tuple[int, int] = field(init=False)

    def __post_init__(self) -> None:
        left, top, right, bottom = self.uvc_crop
        object.__setattr__(self, "frame_size", (right - left, bottom - top))

    @staticmethod
    def _profile_port_hint() -> str | None:
        """Optional ``ios.uvc_port_hint`` from the workspace JSONC config.

        Invalid JSON/config shape is a configuration error, not “no hint”.
        """

        try:
            from artemis.config.paths import get_config_path
            from third_party.mobile_use.utils.file import load_jsonc

            path = get_config_path("artemis.jsonc")
            if not path.is_file():
                return None
            with path.open(encoding="utf-8") as handle:
                payload = load_jsonc(handle)
        except (OSError, ValueError, TypeError) as exc:
            raise IosConfigError(f"could not read ios profile config: {exc}") from exc
        return IosProfileConfig.from_payload(payload).uvc_port_hint

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> IosRuntimeConfig:
        """Reads the rig description from ``env`` (defaults to ``os.environ``)."""
        env = os.environ if env is None else env
        port = _env(env, ENV_ESP32_PORT)
        if not port:
            raise IosConfigError(
                f"UVC + HID runs need {ENV_ESP32_PORT} (the ESP32-S3 board's serial"
                " port, e.g. /dev/tty.usbmodem1101). Without it Artemis would silently"
                " fall back to Android ADB, which cannot drive this rig."
            )
        gain = _floats_dual(env, ENV_UVC_HID_POINTER_GAIN, ENV_POINTER_GAIN) or DEFAULT_POINTER_GAIN
        mode = capture_mode_from_env(env)
        return cls(
            esp32_port=port,
            uvc_device=_env(env, ENV_UVC_DEVICE) or "USB Video",
            uvc_port_hint=_env(env, ENV_UVC_PORT_HINT) or cls._profile_port_hint(),
            uvc_crop=_crop(env),
            uvc_crop_explicit=_env(env, ENV_UVC_CROP) is not None,
            screen_size=_size_dual(env, ENV_UVC_HID_SCREEN_SIZE, ENV_SCREEN_SIZE) or DEFAULT_SCREEN_SIZE,
            pointer_gain=gain,
            enable_ocr=_flag_dual(env, ENV_UVC_HID_OCR, ENV_OCR, True),
            capture_mode=mode,
            max_observation_age_s=_seconds(env, ENV_MAX_OBSERVATION_AGE, 30.0),
        )

    def describe(self) -> str:
        """A one-line summary for startup logs (no secrets: the port path is local)."""
        crop = ",".join(str(value) for value in self.uvc_crop)
        gain = ",".join(f"{value:g}" for value in self.pointer_gain)
        return (
            f"UVC+HID port={self.esp32_port} device={self.uvc_device!r}"
            f" crop={crop} frame={self.frame_size[0]}x{self.frame_size[1]}"
            f" screen={self.screen_size[0]}x{self.screen_size[1]} gain={gain}"
            f" ocr={'on' if self.enable_ocr else 'off'} capture={self.capture_mode}"
        )


def ios_device_context(device_id: str, *, env: Mapping[str, str] | None = None):
    """The ``DeviceContext`` for an iOS run: no ADB, dimensions from the config."""
    from third_party.mobile_use.context import DeviceContext, DevicePlatform

    config = IosRuntimeConfig.from_env(env)
    return DeviceContext(
        mobile_platform=DevicePlatform.IOS,
        device_id=device_id or "ios-uvc",
        device_width=config.screen_size[0],
        device_height=config.screen_size[1],
    )
