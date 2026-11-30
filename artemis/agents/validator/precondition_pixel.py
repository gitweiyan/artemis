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

"""Pixel-level Safety Net: VLM comparison of the target crop before execution.

Validates that the visual target button/component at the action coordinates is
still present, visible, and interactive on the live screen compared to the
original (decision-time) screenshot.

Extracted from ``validator.py``; the public entry point remains the
``ValidatorNode`` method, which delegates here. The ``get_llm_fn`` dependency
is injected by the facade so that tests patching
``artemis.agents.validator.validator.get_llm`` keep working.
"""

import asyncio
import base64
import io
import math
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from PIL import Image

from artemis.agents.validator.categories import ValidationErrorCategory
from artemis.context import ArtemisContext
from artemis.graph.state import State
from artemis.services.llm import acomplete_structured
from artemis.runtime import degradations
from artemis.utils import visualization
from third_party.mobile_use.llm_service import GetLLM
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

# Only interactive, element-focused actions are subject to pixel validation.
PIXEL_VALIDATED_ACTIONS = (
    "tap",
    "long_press_on",
    "focus_and_input_text",
    "input_text",
    "click_coordinate",
    "click",
    "long_press",
)

_MAX_ATTEMPTS = 3
_RETRY_DELAY_SECONDS = 0.3


def _init_llm_and_prompt(ctx: ArtemisContext, get_llm_fn: GetLLM):
    """Resolves the VLM and loads the prompt template (once per validation).

    The judge node is normally available, but when it is not, the operator is the
    run's main vision model and therefore the correct fallback. The previous
    fallback name ("validator") is not a field of ``LLMConfig``, so it raised
    ``AttributeError`` instead of recovering, and the caller — which treats any
    failure here as ``PIXEL_BYPASSED`` — let every coordinate action through
    unvalidated.
    """
    try:
        llm = get_llm_fn(ctx, name="validator_pixel_safety_net")
    except Exception as e:
        logger.warning(
            f"Pixel safety net judge unavailable ({e}); falling back to the operator model."
        )
        llm = get_llm_fn(ctx, name="operator")

    prompt_path = Path(__file__).parent.joinpath("pixel_safety_net.md")
    prompt = prompt_path.read_text(encoding="utf-8")
    return llm, prompt


def _describe_target(action_item: dict) -> str:
    """Describe the structured action target for the pixel judge.

    Three kinds, keyed on provenance: an index-addressed target carries observed
    element metadata; a coordinate target carries only the Operator's own
    statement of what it aimed at (``target_description``); a legacy record may
    carry neither.
    """
    label = action_item.get("target_text")
    resource_id = action_item.get("target_resource_id")
    class_name = action_item.get("target_class")
    bounds = action_item.get("target_bounds")
    description = action_item.get("target_description")
    lines = ["[Target]", f"Action: {action_item.get('action')}"]
    if label or resource_id or class_name or bounds:
        lines.append("Kind: specific UI control")
        if label:
            lines.append(f"Label: {label}")
        if resource_id:
            lines.append(f"Resource ID: {resource_id}")
        if class_name:
            lines.append(f"Class: {class_name}")
        if not label and not resource_id:
            lines.append("Label: (unlabelled; identify it by its shape in Image 1)")
        if bounds:
            lines.append(f"Bounds at decision time: {bounds}")
    elif description:
        lines.append("Kind: described target")
        lines.append(f"Operator's description: {description}")
    else:
        lines.append(
            "Kind: coordinates only (no target metadata recorded;"
            " inspect Image 1 for a control at the red dot)"
        )
    return "\n".join(lines)


def _build_messages(
    prompt: str,
    orig_crop_bytes: bytes,
    live_crop_bytes: bytes,
    action_item: dict,
    state: State | None,
) -> list:
    """Formulates the multi-modal verification message pair."""
    orig_b64 = base64.b64encode(orig_crop_bytes).decode("utf-8")
    live_b64 = base64.b64encode(live_crop_bytes).decode("utf-8")
    action_name = action_item.get("action")

    user_content = [
        {"type": "text", "text": _describe_target(action_item)},
        {"type": "text", "text": "[Image 1 (Reference)]"},
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{orig_b64}"},
        },
        {"type": "text", "text": "[Image 2 (Current State)]"},
        {
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{live_b64}"},
        },
    ]
    if state:
        thoughts = []
        native_thought = getattr(state, "operator_native_thinking", None)
        if native_thought and native_thought.strip():
            thoughts.append(native_thought.strip())
        raw_thought = getattr(state, "operator_raw_thinking", None)
        if raw_thought and raw_thought.strip():
            thoughts.append(raw_thought.strip())

        operator_thought = "\n\n".join(thoughts)
        if operator_thought.strip():
            context_text = (
                "[Planned Action & Original Thinking]\nAction:"
                f" {action_name}\nOriginal"
                f" Thinking:\n{operator_thought.strip()}"
            )
            user_content.append({"type": "text", "text": f"\n{context_text.strip()}"})

    return [
        SystemMessage(content=prompt),
        HumanMessage(content=user_content),
    ]


async def _live_screenshot(port) -> str | None:
    """One live frame through the observation authority (ADR-013/ADR-017)."""

    screen_data = getattr(port, "screen_data", None)
    if not callable(screen_data):
        return None
    data = await screen_data()
    # The observation-level ScreenData carries ``base64``; the driver-level one
    # carries ``screenshot_base64``. Accept both, in that order.
    return getattr(data, "base64", None) or getattr(data, "screenshot_base64", None) or None


async def _run_attempt(
    port,
    llm,
    prompt: str,
    orig_crop_bytes: bytes,
    current_coords,
    action_item: dict,
    state: State | None,
    attempt: int,
    device_size: tuple[int, int] | None = None,
) -> tuple[bool, ValidationErrorCategory, str] | None:
    """Runs one pixel validation attempt.

    Returns a final (passed, category, reason) verdict, or None when the
    attempt yielded no verdict (never happens today: every branch is final).
    Raises on infrastructure errors so the caller's retry loop can decide.
    """
    # A. Take fresh live screenshot (captures state changes / dynamic loading settling)
    live_screenshot_b64 = None
    failure: str = "the port returned no image"
    try:
        live_screenshot_b64 = await _live_screenshot(port)
        success_img = bool(live_screenshot_b64)
    except Exception as exc:  # noqa: BLE001 - reported below with its cause
        success_img, live_screenshot_b64 = False, None
        failure = f"{type(exc).__name__}: {exc}"

    if not success_img or not live_screenshot_b64:
        raise Exception(
            f"Failed to acquire a live screenshot from the observation port ({failure})."
        )

    # B. Decode and crop the live screen target — in the live frame's own space, which may
    # differ from the original frame's (a rotated capture, a different downscale).
    live_bytes = base64.b64decode(live_screenshot_b64)
    _live_size = _image_size(live_bytes)
    live_coords = (
        frame_point(action_item, _live_size, device_size) if _live_size else None
    ) or current_coords
    live_crop_bytes = visualization.crop_and_annotate_target(
        live_bytes, live_coords, crop_size=None, dot_radius=15
    )

    # C. Formulate multi-modal verification message
    messages = _build_messages(prompt, orig_crop_bytes, live_crop_bytes, action_item, state)

    # D. Invoke Universal VLM. Parsing (fences, repair) and one
    # corrective re-ask on unparseable JSON are handled by the
    # structured-output layer; a StructuredOutputError lands in
    # the attempt loop's except like any other attempt failure.
    res_json = await acomplete_structured(llm, messages)
    if not isinstance(res_json, dict):
        raise ValueError(
            "Pixel validation response parsed to"
            f" {type(res_json).__name__}, expected a JSON object."
        )
    reasoning = res_json.get("reasoning", "")
    is_present = res_json.get("is_present", True)
    raw_confidence = res_json.get("confidence")
    confidence = (
        float(raw_confidence)
        if isinstance(raw_confidence, (int, float))
        and not isinstance(raw_confidence, bool)
        and math.isfinite(float(raw_confidence))
        and 0.0 <= float(raw_confidence) <= 1.0
        else None
    )
    confidence_text = f"{confidence:.2f}" if confidence is not None else "unknown"

    logger.info(
        f"Pixel validation attempt {attempt}/{_MAX_ATTEMPTS} result:"
        f" is_present={is_present}, confidence={confidence_text}, reasoning={reasoning}"
    )

    # E. Branching based on outcome
    if is_present:
        logger.info(f"Pixel validation SUCCESS on attempt {attempt}/{_MAX_ATTEMPTS}.")
        return True, ValidationErrorCategory.NONE, ""

    # Target not present: only a provided, numeric confidence may justify a
    # high-confidence failure. Missing confidence is unknown evidence, not a
    # fabricated "low_confidence" verdict.
    if confidence is not None and confidence >= 0.7:
        reason_msg = (
            f"Pixel-level validation failed: {reasoning}"
            if reasoning
            else (
                "Pixel-level validation failed: The target UI"
                " element at the exact coordinates has disappeared,"
                " changed, or is blocked."
            )
        )
        return (
            False,
            ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED,
            reason_msg,
        )

    if confidence is None:
        logger.warning(
            "Pixel validation reported absence without confidence;"
            " treating the result as unverified and bypassing the block."
        )
    else:
        logger.warning(
            f"Pixel validation failed but confidence ({confidence:.2f}) is below 0.7."
            " Bypassing check."
        )
    return True, ValidationErrorCategory.PIXEL_BYPASSED, ""


def _image_size(image_bytes: bytes) -> tuple[int, int] | None:
    """The captured frame's pixel size, or ``None`` when the bytes are not an image.

    Undecodable bytes are the caller's problem (the VLM path reports them); here they only
    mean "cannot convert", which keeps the historical coordinates in play.
    """

    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            return image.size
    except Exception:  # noqa: BLE001 - a non-image frame is not this function's failure
        return None


def _device_size(ctx) -> tuple[int, int] | None:
    """The device's own pixel size, when the context knows it (``1080x2400`` on iOS)."""

    device = getattr(ctx, "device", None)
    width = getattr(device, "device_width", None)
    height = getattr(device, "device_height", None)
    if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
        return width, height
    return None


def frame_point(
    action_item: dict,
    frame_size: tuple[int, int],
    device_size: tuple[int, int] | None = None,
) -> list[int] | None:
    """The action's target in **frame** pixels, or ``None`` when the item has no grid point.

    An action item speaks two spaces: ``normalized_coordinates`` (the agent's 0..1000 grid)
    and ``coordinates`` (device pixels — 1080x2400 on the iOS rig). The captured frame is a
    third space (450x974), and ``visualization.crop_and_annotate_target`` takes whatever it
    is given as *frame* pixels. Handing it device pixels drew the dot 2400/974 = 2.46x too
    low, so on 2026-11-30 the gate refused a valid search-bar tap with "the red dot sits on
    a search-history row" — true about the dot, false about the action.

    The grid point is the only unambiguous description of the target, so it is preferred.
    An item without one may still carry device pixels — the XML gate's self-heal pops
    ``normalized_coordinates`` on purpose — and with the device size known those convert
    exactly too. Without either, the answer is ``None`` rather than a guess.
    """

    width, height = frame_size
    grid = action_item.get("normalized_coordinates")
    if isinstance(grid, (list, tuple)) and len(grid) == 2:
        try:
            x, y = float(grid[0]), float(grid[1])
        except (TypeError, ValueError):
            return None
        return [round(x / 1000 * width), round(y / 1000 * height)]

    pixel = action_item.get("coordinates")
    if (
        device_size
        and isinstance(pixel, (list, tuple))
        and len(pixel) == 2
    ):
        dev_w, dev_h = device_size
        if dev_w and dev_h:
            try:
                x, y = float(pixel[0]), float(pixel[1])
            except (TypeError, ValueError):
                return None
            return [round(x / dev_w * width), round(y / dev_h * height)]
    return None


async def validate_action_precondition_pixel(
    ctx: ArtemisContext,
    session,
    action_item: dict,
    pre_screenshot_b64: str,
    original_coords: list[int] | None = None,
    state: State | None = None,
    *,
    get_llm_fn: GetLLM,
) -> tuple[bool, ValidationErrorCategory, str]:
    """Pixel-level Safety Net entry point (see module docstring)."""
    action_name = action_item.get("action")

    # 1. White-list filtering: Only validate interactive, element-focused actions
    if action_name not in PIXEL_VALIDATED_ACTIONS:
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    current_coords = action_item.get("coordinates")
    orig_coords = original_coords or current_coords

    if not orig_coords or len(orig_coords) != 2:
        logger.info("Pixel safety net skipped: no valid coordinates.")
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    if not current_coords or len(current_coords) != 2:
        current_coords = orig_coords

    logger.info(
        "Pre-execution pixel validation: checking target position"
        f" {orig_coords} in original image vs {current_coords} on live"
        " screen..."
    )

    # 2. Decode and crop the static reference (original) image ONCE outside the loop to save CPU
    try:
        orig_bytes = base64.b64decode(pre_screenshot_b64)
        _orig_size = _image_size(orig_bytes)
        orig_coords = (
            frame_point(action_item, _orig_size, _device_size(ctx)) if _orig_size else None
        ) or orig_coords
        logger.info(
            f"Pre-execution pixel validation: dot on the original frame at {orig_coords}"
            f" (grid {action_item.get('normalized_coordinates')},"
            f" device {action_item.get('coordinates')})"
        )
        orig_crop_bytes = visualization.crop_and_annotate_target(
            orig_bytes, orig_coords, crop_size=None, dot_radius=15
        )
    except Exception as e:
        degradations.record(ctx, degradations.PRECHECK_BYPASSED, "original crop")
        logger.error(f"Failed to prepare original crop for pixel safety net: {e}. Bypassing check.")
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    # 3. Get LLM Configuration once outside the loop
    try:
        llm, prompt = _init_llm_and_prompt(ctx, get_llm_fn)
    except Exception as e:
        degradations.record(ctx, degradations.PRECHECK_BYPASSED, "llm init")
        logger.error(f"Failed to initialize LLM/prompt for pixel safety net: {e}. Bypassing check.")
        return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    # 4. Start high-precision execution validation retry loop
    last_error = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        logger.info(f"Pre-execution pixel validation: Attempt {attempt}/{_MAX_ATTEMPTS}...")
        try:
            verdict = await _run_attempt(
                getattr(ctx, "observation_port", None),
                llm,
                prompt,
                orig_crop_bytes,
                current_coords,
                action_item,
                state,
                attempt,
                _device_size(ctx),
            )
            if verdict is not None:
                return verdict
        except Exception as attempt_err:
            logger.warning(
                f"Error during pixel validation attempt {attempt}/{_MAX_ATTEMPTS}: {attempt_err}"
            )
            last_error = attempt_err
            if attempt < _MAX_ATTEMPTS:
                await asyncio.sleep(_RETRY_DELAY_SECONDS)
                continue
            degradations.record(ctx, degradations.PRECHECK_BYPASSED, f"attempts: {last_error}")
            logger.error(
                "Pixel validation repeatedly failed with errors. Last"
                f" error: {last_error}. Bypassing check to avoid"
                " blocking flow."
            )
            return True, ValidationErrorCategory.PIXEL_BYPASSED, ""

    return True, ValidationErrorCategory.PIXEL_BYPASSED, ""
