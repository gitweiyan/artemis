"""Measure the content rectangle inside a capture card's letterboxed frame.

A card that receives a picture whose aspect is not 16:9 pads it with black bars: a
16:10 laptop arrives as 1728x1080 inside 1920x1080 (96 px on each side, measured
2026-11-17 on the macOS rig). Those bars do not just waste pixels — every normalized
coordinate is computed against the *frame*, so the pointer lands off-target by the bar
width. One native grab answers the question per run; the operator can still pin it with
``ARTEMIS_UVC_CROP`` (an explicit value is never overridden).
"""

from __future__ import annotations

from artemis.perception.frame_bounds import ASPECT_RANGE, detect_content_box

__all__ = ["DESKTOP_ASPECT_RANGE", "detect_uvc_crop"]

#: ``height / width`` accepted for a desktop display: landscape and portrait both exist,
#: unlike the phone range (1.2–3.0) which rejects every 16:10 Mac.
DESKTOP_ASPECT_RANGE = (0.3, 3.0)


def detect_uvc_crop(
    *,
    device: str,
    size: tuple[int, int],
    framerate: int = 30,
    timeout_s: float = 12.0,
    grab=None,
    aspect_range: tuple[float, float] = ASPECT_RANGE,
) -> tuple[tuple[int, int, int, int] | None, str]:
    """``(crop, why)`` for the card's current picture; ``crop`` is None when unsure.

    ``grab`` is a test seam: it must return an object with ``.image`` (PNG bytes) at the
    card's **native** size (no crop applied). Failing to measure is not an error — the
    caller falls back to its configured crop and logs the reason.
    """
    if grab is None:
        from artemis.adapters.uvc import UvcCapture

        capture = UvcCapture(
            device,
            size=size,
            framerate=framerate,
            crop=None,
            timeout_s=timeout_s,
        )

        def grab():
            return capture.grab()

    # ``CaptureError`` is a RuntimeError; ffmpeg/OS failures arrive as OSError or
    # SubprocessError. Anything else is a bug and should surface.
    try:
        frame = grab()
    except (RuntimeError, OSError, ValueError) as exc:
        return None, f"capture failed: {exc}"

    image = getattr(frame, "image", None)
    if not isinstance(image, (bytes, bytearray)):
        return None, "the grab returned no image bytes"
    box = detect_content_box(bytes(image), aspect_range=aspect_range)
    if box is None:
        return None, (
            "no content rectangle found in the frame (all black, or the picture has no"
            " letterbox edge to measure against)"
        )
    width, height = box[2] - box[0], box[3] - box[1]
    return box, f"{width}x{height} inside {size[0]}x{size[1]}"
