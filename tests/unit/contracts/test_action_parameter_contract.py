"""The Operator's action item and the ActionService must agree on parameters (ADR-017 / R1).

2026-11-18: ``ActionService`` began requiring ``target_description`` for a coordinate
swipe (``026cd6a``) while ``to_canonical_call`` kept dropping it, so **every** Pro swipe
failed on every platform for six days, and no test noticed: the producer (names.py) and
the consumer (device_actions.py) were each tested alone.

This matrix runs the real translator: for each Operator verb it builds the action item the
Operator emits, converts it with ``to_canonical_call``, and hands the result to
``DeviceActionService._translate``. A field the consumer requires but the producer drops
fails here, not on a device.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from artemis.actions.device_actions import DeviceActionService
from artemis.actions.names import to_canonical_call


def _state() -> Any:
    return SimpleNamespace(
        indexed_elements=[
            {"text": "Wi-Fi", "bounds": [0, 0, 100, 100], "center": [540, 1200]},
            {"text": "蓝牙", "bounds": [0, 100, 100, 200], "center": [540, 1400]},
        ],
        latest_ui_hierarchy=None,
    )


def _service() -> DeviceActionService:
    """A service with no port: ``_translate`` is pure and needs no device."""

    return DeviceActionService(
        ctx=SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400)),
        port=None,
    )


#: Every Operator verb the model can emit, with the action item it emits.
#: ``expected`` is the canonical tool name the adapter must produce.
VERBS: list[tuple[str, dict[str, Any], str]] = [
    (
        "tap (coordinates)",
        {
            "action": "tap",
            "pixel_coordinates": [540, 1200],
            "normalized_coordinates": [500, 500],
            "target_description": "蓝色「我知道了」按钮",
        },
        "click",
    ),
    (
        "long_press_on",
        {
            "action": "long_press_on",
            "normalized_coordinates": [500, 500],
            "duration": 1200,
            "target_description": "桌面图标",
        },
        "long_press",
    ),
    (
        "swipe (coordinates)",
        {
            "action": "swipe",
            "normalized_coordinates": [600, 700, 600, 300],
            "duration": 550,
            "target_description": "携程航班列表区域",
        },
        "swipe",
    ),
    (
        "swipe (direction, no description)",
        {
            "action": "swipe",
            "direction": "up",
            "normalized_coordinates": [600, 700, 600, 300],
            "duration": 550,
        },
        "swipe",
    ),
    (
        "swipe (direction with description)",
        {
            "action": "swipe",
            "direction": "up",
            "normalized_coordinates": [600, 700, 600, 319],
            "duration": 900,
            "target_description": "携程航班列表区域",
        },
        "swipe",
    ),
    (
        "focus_and_input_text",
        {
            "action": "focus_and_input_text",
            "normalized_coordinates": [500, 700],
            "text": "https://flights.ctrip.com/",
            "target_description": "地址栏",
        },
        "input_text",
    ),
    (
        "focus_and_clear_text",
        {"action": "focus_and_clear_text", "normalized_coordinates": [500, 700]},
        "focus_and_clear_text",
    ),
    ("erase_one_char", {"action": "erase_one_char"}, "erase_one_char"),
    ("press_key", {"action": "press_key", "keycode": "KEYCODE_ENTER"}, "press_key"),
    ("back", {"action": "back"}, "press_key"),
    ("launch_app", {"action": "launch_app", "app_name": "Safari"}, "manage_app"),
    ("open_link", {"action": "open_link", "url": "https://example.com"}, "open_link"),
    ("wait_for_delay", {"action": "wait_for_delay", "time_in_ms": 800}, "wait_for_delay"),
]


@pytest.mark.parametrize(
    ("label", "item", "expected"), VERBS, ids=[row[0] for row in VERBS]
)
def test_the_translator_satisfies_every_requirement_of_the_service(label, item, expected):
    name, args = to_canonical_call(item)

    assert name == expected, f"{label}: adapter produced {name!r}, expected {expected!r}"
    # The consumer's own validation is the oracle: a required field the producer
    # dropped raises here with the field name in the message.
    wire_name, wire_args, _finalize, _recorded = _service()._translate(name, args, _state())

    assert wire_name == expected
    assert isinstance(wire_args, dict)


def test_the_matrix_catches_the_swipe_regression_it_was_written_for():
    """Drop the description and the matrix must fail — otherwise it proves nothing."""

    item = {
        "action": "swipe",
        "normalized_coordinates": [600, 700, 600, 300],
        "duration": 550,
    }
    name, args = to_canonical_call(item)

    with pytest.raises(ValueError, match="target_description"):
        _service()._translate(name, args, _state())
