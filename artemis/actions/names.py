# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""The one place where the historical verb split is resolved.

Canonical tool names are the agent-facing ones (``click``, ``long_press``,
``input_text``, ``manage_app``, ...) because those are what the prompts teach and the
prompts are the contract. The Operator/Validator-internal vocabulary
(``tap``, ``long_press_on``, ``focus_and_input_text``, ``launch_app``/``stop_app``,
``back``) is translated here and nowhere else.

``to_canonical_call`` converts a Validator action item (the dicts Operator writes into
``state.structured_decisions``) into a canonical ``(name, kwargs)`` pair for the
actuator/session layer, using the ``normalized_coordinates`` the Operator already
computed so the canonical surface never needs a pixel escape hatch.
"""

from typing import Any

__all__ = ["OPERATOR_ACTION_TO_CANONICAL", "to_canonical_call"]


#: Operator-internal action verb -> canonical tool name.
def _with_description(args: dict[str, Any], action_item: dict[str, Any]) -> dict[str, Any]:
    """Forward the model's own ``target_description`` (ADR-017).

    ``ActionService`` demands it for every coordinate target ("what is the target, in a
    few words"); the Validator's canonical call used to drop it, so fixing the execution
    entry alone would still have failed every Pro tap.
    """

    description = str(action_item.get("target_description") or "").strip()
    if description:
        args["target_description"] = description
    # A target the Validator already located before the pre-check (ADR-021 A1) travels
    # with the call so the executor does not locate a second, different point.
    box = action_item.get("target_box")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        args["target_box"] = [int(value) for value in box]
    resolved = action_item.get("target_resolved")
    if isinstance(resolved, dict) and resolved:
        args["target_resolved"] = dict(resolved)
    return args


OPERATOR_ACTION_TO_CANONICAL: dict[str, str] = {
    "tap": "click",
    "long_press_on": "long_press",
    "swipe": "swipe",
    "focus_and_input_text": "input_text",
    "focus_and_clear_text": "focus_and_clear_text",
    "erase_one_char": "erase_one_char",
    "press_key": "press_key",
    "back": "press_key",
    "launch_app": "manage_app",
    "stop_app": "manage_app",
    "open_link": "open_link",
    "wait_for_delay": "wait_for_delay",
}


def _norm_pair(
    action_item: dict[str, Any], dims: tuple[int, int] | None = None
) -> tuple[int, int] | None:
    """Reads the Operator-computed normalized [nx, ny] off an action item.

    Falls back to converting the pixel ``coordinates`` when the item predates the
    ``normalized_coordinates`` field and screen ``dims`` are provided.
    """
    coords = action_item.get("normalized_coordinates")
    if isinstance(coords, (list, tuple)) and len(coords) >= 2:
        return int(coords[0]), int(coords[1])

    pixel = action_item.get("coordinates")
    if dims and isinstance(pixel, (list, tuple)) and len(pixel) >= 2:
        width, height = dims
        nx = int(max(0, min(1000, round(int(pixel[0]) * 1000 / max(1, width)))))
        ny = int(max(0, min(1000, round(int(pixel[1]) * 1000 / max(1, height)))))
        return nx, ny
    return None


def to_canonical_call(
    action_item: dict[str, Any], dims: tuple[int, int] | None = None
) -> tuple[str, dict[str, Any]]:
    """Translates a Validator action item into a canonical (tool, kwargs) call.

    Args:
        action_item: One entry of the Operator's structured decisions.
        dims: Optional (width, height) for pixel->normalized fallback on legacy items
            lacking ``normalized_coordinates``.

    Raises:
        ValueError: for an unknown action verb or an item missing the coordinates the
            canonical call requires.
    """
    verb = str(action_item.get("action", ""))
    canonical = OPERATOR_ACTION_TO_CANONICAL.get(verb)
    if canonical is None:
        raise ValueError(f"Unsupported action: {verb}")

    if verb == "tap":
        pair = _norm_pair(action_item, dims)
        if pair is None:
            raise ValueError("Invalid coords")
        return "click", _with_description(
            {
                "target": [pair[0], pair[1]],
                "times": action_item.get("times") or action_item.get("click_times") or 1,
                "delay_ms": action_item.get("delay_ms") or action_item.get("delay") or 100,
            },
            action_item,
        )

    if verb == "long_press_on":
        pair = _norm_pair(action_item, dims)
        if pair is None:
            raise ValueError("Invalid coords")
        return "long_press", _with_description(
            {
                "target": [pair[0], pair[1]],
                "duration_ms": action_item.get("duration", 1000),
            },
            action_item,
        )

    if verb == "swipe":
        # A directional swipe carries no target, so it owes no description: the
        # service only demands one of a *coordinate* swipe. Translating "swipe up"
        # into start/end made it a coordinate swipe and failed it (2026-11-18:
        # steps 8/9/12 of session fb642efb).
        direction = str(action_item.get("direction") or "").strip().lower()
        described = bool(str(action_item.get("target_description") or "").strip())
        if direction in ("up", "down", "left", "right") and not described:
            return "swipe", {
                "direction": direction,
                "duration": action_item.get("duration", 400),
            }
        coords = action_item.get("normalized_coordinates")
        if not (isinstance(coords, (list, tuple)) and len(coords) == 4):
            pixel = action_item.get("coordinates")
            if dims and isinstance(pixel, (list, tuple)) and len(pixel) == 4:
                width, height = dims
                coords = [
                    int(max(0, min(1000, round(int(pixel[0]) * 1000 / max(1, width))))),
                    int(max(0, min(1000, round(int(pixel[1]) * 1000 / max(1, height))))),
                    int(max(0, min(1000, round(int(pixel[2]) * 1000 / max(1, width))))),
                    int(max(0, min(1000, round(int(pixel[3]) * 1000 / max(1, height))))),
                ]
            else:
                raise ValueError("Invalid coords")
        return "swipe", _with_description(
            {
                "start": [int(coords[0]), int(coords[1])],
                "end": [int(coords[2]), int(coords[3])],
                "duration_ms": action_item.get("duration", 400),
            },
            action_item,
        )

    if verb == "focus_and_input_text":
        pair = _norm_pair(action_item, dims)
        if pair is None:
            raise ValueError("Invalid coords")
        return "input_text", _with_description(
            {
                "text": action_item.get("text", ""),
                "target": [pair[0], pair[1]],
                "clear_exist": bool(action_item.get("clear_before_input", False)),
            },
            action_item,
        )

    if verb == "focus_and_clear_text":
        pair = _norm_pair(action_item, dims)
        if pair is None:
            raise ValueError("Invalid coords")
        return "focus_and_clear_text", {"target": [pair[0], pair[1]]}

    if verb == "erase_one_char":
        return "erase_one_char", {}

    if verb == "press_key":
        keycode = str(action_item.get("keycode", ""))
        # Operator emits Android-style KEYCODE_* names; the canonical tool takes the
        # bare key word for the common keys. Anything else keeps its original spelling
        # so the driver can forward it verbatim (arbitrary KEYCODE_* / numeric codes).
        bare = keycode.removeprefix("KEYCODE_").lower() if keycode else ""
        # Android's DPAD_* names are the arrow keys; the rig presses them by name.
        if bare.startswith("dpad_"):
            bare = bare.removeprefix("dpad_")
        # Names the canonical press_key tool understands across platforms. ``search``
        # opens Spotlight on iOS (Cmd+Space) and the search UI on Android; the arrows let
        # a model pick a Spotlight result before pressing enter. The union comes from
        # ``artemis.core.keyboard.SEMANTIC_KEYS`` (ADR-019) so a newly declared
        # platform key (``address_bar``, ``refresh``) is not mistaken for an opaque
        # ``KEYCODE_*`` and handed to the wire verbatim.
        from artemis.core.keyboard import SEMANTIC_KEYS

        known = set(SEMANTIC_KEYS)
        return "press_key", {"key": bare if bare in known else keycode}

    if verb == "back":
        return "press_key", {"key": "back"}

    if verb in ("launch_app", "stop_app"):
        return "manage_app", {
            "action": "launch" if verb == "launch_app" else "stop",
            "app_name": action_item.get("app_name", ""),
        }

    if verb == "open_link":
        return "open_link", {"url": action_item.get("url", "")}

    if verb == "wait_for_delay":
        return "wait_for_delay", {"time_in_ms": action_item.get("time_in_ms", 0)}

    raise ValueError(f"Unsupported action: {verb}")
