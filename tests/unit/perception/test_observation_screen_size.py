"""The Session reports the *device screen*, not the cropped capture frame.

Measured 2026-11-19 on the live iOS rig: the flash run's clicks all landed up-left of
the target. The trace recorded ``target_x=378`` for a model point of 791 on a 1080-wide
screen — because the observation port published the capture frame (449x974) as
``ctx.device.device_width/height``, and every normalized coordinate was then converted
against that. The cropped frame is mypy-blind here: both numbers look like pixels.

``DeviceSession.geometry`` already knows the device screen, so the port uses it.
"""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

from artemis.perception.observation import ScreenData, session_screen_data


class _Source:
    def __init__(self, *, cached: ScreenData | None = None):
        self._last_data = cached

    async def ui_tree(self):
        return []


def _frame():
    return SimpleNamespace(
        image=b"frame-bytes",
        width=449,
        height=974,
        captured_at=1.0,
        health="ok",
        frame_id="f1",
    )


def _session(*, screen_size=(1080, 2400), cached=None):
    source = _Source(cached=cached)

    class Session:
        perception = [source]
        geometry = SimpleNamespace(screen_size=screen_size) if screen_size else None

        async def snapshot(self):
            return _frame()

    return Session()


def _ctx(session):
    return SimpleNamespace(device_session=session)


def test_a_cached_frame_sized_screen_data_is_reported_as_the_device_screen():
    cached = ScreenData(base64="cGFnZQ==", width=449, height=974, platform="uvc")
    session = _session(cached=cached)

    data = asyncio.run(session_screen_data(_ctx(session)))

    assert (data.width, data.height) == (1080, 2400), "the action layer's coordinate grid"
    assert data.base64 == "cGFnZQ==", "the image itself is still the cropped frame"


def test_the_frame_fallback_also_reports_the_device_screen():
    session = _session()

    data = asyncio.run(session_screen_data(_ctx(session)))

    assert (data.width, data.height) == (1080, 2400)
    assert base64.b64decode(data.base64) == b"frame-bytes"


def test_a_session_without_geometry_keeps_the_size_it_observed():
    session = _session(screen_size=None)

    data = asyncio.run(session_screen_data(_ctx(session)))

    assert (data.width, data.height) == (449, 974)
