"""Every device action reports where its wall time went (I9).

A tap measured 10-13 s on the macOS rig while the firmware click is 40-400 ms, and
nothing in the record said whether the time went to target resolution, the dispatch or
the post-action observation. The record now carries ``action_timings``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from artemis.actions.device_actions import DeviceActionService
from artemis.actions.results import ToolExecutionResult
from artemis.core.action_types import ActionResult


class _Port:
    """A dispatch port whose phases take measurable, distinct time."""

    def __init__(self, *, dispatch_s: float = 0.03, observe_s: float = 0.02):
        self.dispatch_s = dispatch_s
        self.observe_s = observe_s

    @property
    def action_tool_names(self) -> frozenset[str]:
        return frozenset({"click", "swipe", "press_key"})

    async def dispatch(self, command):
        await asyncio.sleep(self.dispatch_s)
        return ActionResult.success(command.adapter_id, "Tapped at [500, 500] (normalized).")

    async def observe(self, settle_ms: int = 400, include_image: bool = False):
        await asyncio.sleep(self.observe_s)
        return SimpleNamespace(ok=False, screenshot_path=None, elements_text=None)


def _ctx():
    return SimpleNamespace(
        device=SimpleNamespace(device_width=1080, device_height=2400, device_id="rig"),
        observation_port=None,
        data_engine=None,
    )


def _service(port) -> DeviceActionService:
    return DeviceActionService(ctx=_ctx(), port=port)


def _state():
    return SimpleNamespace(indexed_elements=[], indexed_points=[], latest_screenshot=None)


def _timings_of(result: ToolExecutionResult) -> dict:
    return (result.metadata or {}).get("action_timings") or {}


def test_a_click_records_locate_dispatch_and_observe():
    port = _Port()

    result = asyncio.run(
        _service(port).execute(
            "click", {"target": [500, 500], "target_description": "clock"}, "tc1", _state()
        )
    )

    timings = _timings_of(result)
    assert set(timings) == {"locate_ms", "dispatch_ms", "observe_ms"}
    assert timings["dispatch_ms"] >= 25.0, timings
    assert timings["observe_ms"] >= 15.0, timings
    # locate is a no-op without a grounding extension, but it is still measured
    assert timings["locate_ms"] >= 0.0


def test_a_swipe_records_the_same_split():
    result = asyncio.run(
        _service(_Port()).execute(
            "swipe",
            {
                "start": [600, 700],
                "end": [600, 300],
                "duration_ms": 550,
                "target_description": "the list",
            },
            "tc2",
            _state(),
        )
    )

    assert set(_timings_of(result)) == {"locate_ms", "dispatch_ms", "observe_ms"}


@pytest.mark.parametrize("tool", ["press_key"])
def test_a_non_point_action_still_reports_timings(tool):
    result = asyncio.run(
        _service(_Port()).execute(tool, {"key": "enter"}, "tc3", _state())
    )

    assert "dispatch_ms" in _timings_of(result)
