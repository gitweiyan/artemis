"""Letterbox detection: a 16:10 desktop arrives as 1728x1080 inside 1920x1080."""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

from PIL import Image, ImageDraw

from artemis.adapters.crop import DESKTOP_ASPECT_RANGE, detect_uvc_crop
from artemis.perception.frame_bounds import ASPECT_RANGE


def _letterboxed(size=(1920, 1080), box=(96, 0, 1824, 1080)) -> bytes:
    image = Image.new("RGB", size, (0, 0, 0))
    draw = ImageDraw.Draw(image)
    left, top, right, bottom = box
    draw.rectangle((left, top, right - 1, bottom - 1), fill=(40, 90, 160))
    # a band of "content" so the rectangle is not uniformly quiet at every row
    draw.rectangle((left + 40, top + 200, right - 40, top + 240), fill=(230, 230, 230))
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _grab(png: bytes):
    return lambda: SimpleNamespace(image=png, width=1920, height=1080, captured_at=1.0)


def test_the_desktop_bars_are_measured_with_the_desktop_aspect_range():
    crop, why = detect_uvc_crop(
        device="fake",
        size=(1920, 1080),
        grab=_grab(_letterboxed()),
        aspect_range=DESKTOP_ASPECT_RANGE,
    )

    assert crop == (96, 0, 1824, 1080)
    assert "1728x1080" in why


def test_the_phone_aspect_range_rejects_a_desktop_frame():
    """The phone detector demands 1.2–3.0 (portrait); a 16:10 desktop is 0.625."""
    crop, why = detect_uvc_crop(
        device="fake",
        size=(1920, 1080),
        grab=_grab(_letterboxed()),
        aspect_range=ASPECT_RANGE,
    )

    assert crop is None
    assert "no content rectangle" in why


def test_an_all_black_frame_is_not_a_measurement():
    black = Image.new("RGB", (1920, 1080), (0, 0, 0))
    buffer = BytesIO()
    black.save(buffer, "PNG")

    crop, why = detect_uvc_crop(
        device="fake",
        size=(1920, 1080),
        grab=_grab(buffer.getvalue()),
        aspect_range=DESKTOP_ASPECT_RANGE,
    )

    assert crop is None
    assert "no content rectangle" in why


def test_a_failed_grab_is_reported_not_raised():
    def boom():
        raise OSError("USB Video: no signal")

    crop, why = detect_uvc_crop(device="fake", size=(1920, 1080), grab=boom)

    assert crop is None
    assert "capture failed" in why
