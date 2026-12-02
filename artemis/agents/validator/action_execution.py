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

"""Single-action execution and turn-input helpers for the Validator.

Extracted from ``validator.py``; the public entry points remain the
``ValidatorNode`` methods, which delegate here.
"""

import asyncio
import base64
import json
from pathlib import Path
import uuid

from artemis.agents.validator.categories import ValidationErrorCategory
from artemis.context import ArtemisContext
from artemis.graph.state import State
from artemis.actions.names import to_canonical_call
from artemis.actions.service import ActionService
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

#: Driver incident codes (relative-pointer platforms) and the Validator category each one
#: maps to. A driver reports *why* a tap failed; the safety net reports the same facts as
#: categories so the Operator gets one taxonomy regardless of how the failure was found.
_INCIDENT_CATEGORIES: dict[str, ValidationErrorCategory] = {
    "pointer_missing": ValidationErrorCategory.POINTER_MISSING,
    "pointer_off_target": ValidationErrorCategory.POINTER_OFF_TARGET,
    "pointer_not_centered": ValidationErrorCategory.POINTER_NOT_CENTERED,
    "screen_changed": ValidationErrorCategory.SCREEN_CHANGED,
    "no_effect": ValidationErrorCategory.NO_EFFECT,
    "uvc_no_signal": ValidationErrorCategory.UVC_NO_SIGNAL,
    "uvc_decode_error": ValidationErrorCategory.UVC_NO_SIGNAL,
    "capture_timeout": ValidationErrorCategory.CAPTURE_TIMEOUT,
    "stale_frame": ValidationErrorCategory.STALE_FRAME,
    "capability_unavailable": ValidationErrorCategory.CAPABILITY_UNAVAILABLE,
    "command_unsupported": ValidationErrorCategory.COMMAND_UNSUPPORTED,
    "device_disconnected": ValidationErrorCategory.DEVICE_DISCONNECTED,
    "transport_error": ValidationErrorCategory.TRANSPORT_ERROR,
    "firmware_error": ValidationErrorCategory.FIRMWARE_ERROR,
    "resource_busy": ValidationErrorCategory.RESOURCE_BUSY,
    "decode_error": ValidationErrorCategory.DECODE_ERROR,
    "coordinate_space_mismatch": ValidationErrorCategory.COORDINATE_SPACE_MISMATCH,
    "target_unverified": ValidationErrorCategory.TARGET_UNVERIFIED,
    "action_rejected": ValidationErrorCategory.ACTION_REJECTED,
    "verification_failed": ValidationErrorCategory.VERIFICATION_FAILED,
    "cancelled": ValidationErrorCategory.CANCELLED,
    "deadline_exceeded": ValidationErrorCategory.DEADLINE_EXCEEDED,
    "safety_interlock": ValidationErrorCategory.SAFETY_INTERLOCK,
}


def incident_category(incident: str | None) -> ValidationErrorCategory:
    """The Validator category for a driver incident code (``GENERAL`` if unknown)."""
    value = str(incident or "")
    if value in _INCIDENT_CATEGORIES:
        return _INCIDENT_CATEGORIES[value]
    try:
        return ValidationErrorCategory(value)
    except ValueError:
        return ValidationErrorCategory.GENERAL


def parse_decisions(structured_decisions: str) -> tuple[list[dict] | None, str | None]:
    """Parses the Operator's structured decisions JSON into a list of actions."""
    if not structured_decisions:
        return None, "No structured decisions found, nothing to execute."
    try:
        return json.loads(structured_decisions), None
    except json.JSONDecodeError as e:
        return None, f"Failed to parse structured decisions: {e}"


async def read_initial_screenshot(state: State) -> tuple[str, str | None]:
    """Loads the turn-initial screenshot (what the Operator saw) from state."""
    screenshot_path = getattr(state, "latest_screenshot", None)
    if not screenshot_path:
        logger.error("No screenshot path found in state.latest_screenshot")
        raise ValueError("No screenshot path found in state.latest_screenshot")

    if not Path(screenshot_path).exists():
        logger.error(f"Screenshot file does not exist: {screenshot_path}")
        raise FileNotFoundError(f"Screenshot file does not exist: {screenshot_path}")

    try:
        with open(screenshot_path, "rb") as f:
            screenshot_b64 = base64.b64encode(f.read()).decode("utf-8")
    except Exception as e:
        logger.error(f"Failed to read screenshot from {screenshot_path}: {e}")
        raise e

    screenshot_name = Path(screenshot_path).stem
    return screenshot_b64, screenshot_name


async def exec_action(
    ctx: ArtemisContext,
    service: ActionService,
    action_item: dict,
    state: State | None = None,
) -> tuple[bool, str]:
    """Executes one Operator action item through the L3 action service (ADR-017).

    The Operator's internal verbs (tap, long_press_on, focus_and_input_text, ...)
    are translated to canonical tool calls in ``to_canonical_call``; the service
    performs the semantic translation, dispatches through its Port and returns a
    ``ToolExecutionResult`` carrying the receipt, metrics and incident. Success
    comes from ``status`` -- no string parsing, and no MCP vocabulary.
    """
    action_name = action_item.get("action")
    action_id = action_item.setdefault("action_id", uuid.uuid4().hex)
    attempt = int(action_item.get("action_attempt", 1) or 1)

    if action_name == "wait_for_delay":
        time_in_ms = action_item.get("time_in_ms", 0)
        logger.info(f"Validator performing wait_for_delay for {time_in_ms}ms...")
        await asyncio.sleep(time_in_ms / 1000.0)
        return True, ""

    width = getattr(ctx.device, "device_width", 1080) if ctx.device else 1080
    height = getattr(ctx.device, "device_height", 2400) if ctx.device else 2400

    try:
        tool_name, wire_args = to_canonical_call(action_item, dims=(width, height))
    except ValueError as e:
        return False, str(e)

    try:
        result = await service.execute(tool_name, wire_args, action_id, state)
    except Exception as e:
        return False, f"Action dispatch failed: {e}"
    metadata = dict(getattr(result, "metadata", None) or {})
    ok = str(getattr(result, "status", "")) == "success"
    message = str(getattr(result, "text_summary", "") or "")
    metrics = metadata.get("action_metrics")
    incident = metadata.get("incident")

    # A driver that knows why a tap failed (relative pointer platforms) returns a
    # structured incident. Record it on the action item so the execution loop can open
    # the matching incident and the trace keeps the evidence. Platforms that report
    # nothing leave the action item byte-identical to before.
    # Where the action actually went, and whether the locator confirmed it (F2-1).
    # ``_execute_device_action`` computes all of this and Flash already records it
    # (``flash/runner.py:816-830``); the Pro path used to drop it here, so a run's trace
    # could say "coordinates: [500, 90]" while the click went to [476, 132] with nothing
    # to compare against. Measured on session c9321e6c: 0/113 action records carried
    # ``target_semantics`` / ``target_coordinates`` / ``target_unverified``.
    semantics = metadata.get("target_semantics")
    if isinstance(semantics, dict) and semantics:
        action_item["target_semantics"] = dict(semantics)
        # The executor may have re-located on a newer frame; the box it actually used is the
        # only rectangle the assertion may crop. Keeping the pre-located box (A) while the
        # dispatch used B is how the crop and the click drift apart (2026-12-02).
        locate = semantics.get("locate_anything")
        if isinstance(locate, dict):
            box = locate.get("box")
            if isinstance(box, (list, tuple)) and len(box) == 4:
                action_item["target_box"] = [int(value) for value in box]
            else:
                # This dispatch has no rectangle: the old one describes a different answer.
                action_item.pop("target_box", None)
    dispatched = metadata.get("target_coordinates")
    if (
        isinstance(dispatched, (list, tuple))
        and len(dispatched) == 2
        and all(isinstance(value, (int, float)) for value in dispatched)
    ):
        action_item["target_coordinates"] = [int(dispatched[0]), int(dispatched[1])]
    if metadata.get("target_unverified"):
        # The locator could not confirm the target: the coordinates are the model's own
        # estimate. Flash records it too; the field is what makes the two profiles
        # comparable instead of one being silently optimistic.
        action_item["target_unverified"] = True
    timings = metadata.get("action_timings")
    if isinstance(timings, dict) and timings:
        action_item["action_timings"] = dict(timings)

    action_item["action_state"] = metadata.get("action_state") or (
        "adapter_acknowledged" if ok else "unknown"
    )
    action_item["action_id"] = action_id
    action_item["action_attempt"] = attempt
    if metadata.get("action_receipt") is not None:
        action_item["action_receipt"] = metadata["action_receipt"]
    if metrics:
        action_item["action_metrics"] = dict(metrics)
    if incident:
        action_item["incident"] = incident
        action_item["action_result"] = {
            "ok": ok,
            "action": tool_name,
            "incident": incident,
            "detail": message or None,
            "metrics": dict(metrics) if metrics else None,
        }

    return (True, "") if ok else (False, message)
