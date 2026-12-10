"""A desktop scrolls with the wheel, not by dragging the page (ADR-018).

Measured 2026-11-18 on the macOS rig: ``mswipe`` (press, move, release) highlighted
page text instead of scrolling. The policy declares the gesture; the driver honours it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from artemis.control.base import ActionResult
from artemis.devices.uvc_hid import DESKTOP_POLICY, DRAG_SCROLL, NEUTRAL_POLICY, WHEEL_SCROLL
from artemis.drivers.uvc_hid import UvcHidDriver


class _Sink:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def swipe(self, *args, **kwargs):
        self.calls.append(("swipe", args, kwargs))
        return ActionResult(True, "swipe")

    async def wheel(self, ticks: int):
        self.calls.append(("wheel", ticks))
        return ActionResult(True, "wheel")

    async def move_abs(self, nx: int, ny: int):
        self.calls.append(("move_abs", nx, ny))
        return ActionResult(True, "move_abs")


def _driver(scroll, sink: _Sink) -> UvcHidDriver:
    session = SimpleNamespace(
        adapter_state={"scroll": scroll} if scroll is not None else {},
        capabilities=None,
        geometry=SimpleNamespace(screen_size=(1730, 1080)),
    )
    driver = UvcHidDriver(session)
    driver._relative_sink = lambda: sink  # type: ignore[method-assign]
    return driver


def test_the_desktop_policy_declares_wheel_scrolling():
    assert DESKTOP_POLICY.scroll.kind == "wheel"
    assert NEUTRAL_POLICY.scroll.kind == "drag"


def test_a_swipe_up_scrolls_the_content_up_with_positive_ticks():
    sink = _Sink()
    driver = _driver(WHEEL_SCROLL, sink)

    ok = asyncio.run(driver.swipe(1038, 756, 1038, 324, duration_ms=0))

    assert ok is True
    # The pointer is placed on the content first: a wheel scrolls the window under it.
    assert sink.calls[0] == ("move_abs", 600, 700)
    assert [call[0] for call in sink.calls[1:]] == ["wheel"] * (len(sink.calls) - 1)
    assert sum(call[1] for call in sink.calls) > 0  # swipe up -> content up
    assert sum(call[1] for call in sink.calls if call[0] == "wheel") == round(
        432 / WHEEL_SCROLL.px_per_tick
    )


def test_a_swipe_down_scrolls_the_content_down():
    sink = _Sink()
    driver = _driver(WHEEL_SCROLL, sink)

    asyncio.run(driver.swipe(1038, 324, 1038, 756, duration_ms=0))

    assert sum(call[1] for call in sink.calls if call[0] == "wheel") < 0


def test_classic_scrolling_inverts_the_direction():
    sink = _Sink()
    driver = _driver(WHEEL_SCROLL.__class__("wheel", px_per_tick=40, natural=False), sink)

    asyncio.run(driver.swipe(1038, 756, 1038, 324, duration_ms=0))

    assert sum(call[1] for call in sink.calls if call[0] == "wheel") < 0


def test_a_short_delta_still_scrolls_once():
    sink = _Sink()
    driver = _driver(WHEEL_SCROLL, sink)

    asyncio.run(driver.swipe(500, 500, 500, 490, duration_ms=0))

    assert sum(call[1] for call in sink.calls if call[0] == "wheel") == 1


@pytest.mark.parametrize("scroll", [DRAG_SCROLL, None])
def test_a_touch_target_still_drags(scroll):
    sink = _Sink()
    driver = _driver(scroll, sink)

    asyncio.run(driver.swipe(600, 700, 600, 300, duration_ms=550))

    assert [call[0] for call in sink.calls] == ["swipe"]
    assert sink.calls[0][1][:4] == (600, 700, 600, 300)


def test_the_gesture_is_paced_in_chunks_not_one_jump():
    sink = _Sink()
    driver = _driver(WHEEL_SCROLL, sink)

    asyncio.run(driver.swipe(1038, 756, 1038, 324, duration_ms=120))

    wheels = [call for call in sink.calls if call[0] == "wheel"]
    assert 1 < len(wheels) <= 12
