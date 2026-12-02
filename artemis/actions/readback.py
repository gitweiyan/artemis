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

"""Did the text actually land in the field? Read it back and say so (2026-12-02).

The driver can only answer "did the screen change"; after an input that is not the question.
This module answers the one the next step depends on: *does the target field now hold the
payload?*  It reuses the frame the observation already captured — no extra grounding, no extra
capture — and returns three states:

* ``verified``      — a trustworthy box, a fresh frame and a usable OCR read say the field holds
                      the payload (``normalize(after) == normalize(payload)`` for replace,
                      ``normalize(after).endswith(normalize(payload))`` for append);
* ``not_verified``  — the same evidence says it does **not** hold it;
* ``unknown``       — any of those three is missing. Never dressed up as either verdict.

``unknown`` is not a failure: it means "this frame cannot answer", and the caller re-observes
instead of re-typing (a second injection is how ``AirPodsAirPods`` happens).
"""

from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from PIL import Image

__all__ = [
    "BOX_INSET_RATIO",
    "ENV_READBACK",
    "MODE_APPEND",
    "MODE_REPLACE",
    "STATE_NOT_VERIFIED",
    "STATE_UNKNOWN",
    "STATE_VERIFIED",
    "Readback",
    "default_reader",
    "enabled",
    "input_mode",
    "normalize",
    "readback",
]

ENV_READBACK = "ARTEMIS_INPUT_READBACK"

STATE_VERIFIED = "verified"
STATE_NOT_VERIFIED = "not_verified"
STATE_UNKNOWN = "unknown"

MODE_REPLACE = "replace"
MODE_APPEND = "append"

#: A frame this much older than the action is not evidence (the capture card lags 0.2-2 s).
FRAME_SLACK_S = 1.0
#: A line of text that ends this close to the crop's edge was cut by the box, not finished by
#: the field: the readback cannot compare a fragment (measured 2026-12-02: a box that stopped
#: after "AirPodsPro" read back as "AirPodsPro" while the field held "AirPods Pro 2").
EDGE_CLIP_RATIO = 0.03
#: Below this, a crop cannot hold readable text; OCR on it would be a guess.
MIN_CROP_PX = 8
#: Trim this share off each side of the box before OCR. A field's own affordances sit on its
#: edges — the search page's back arrow reads as "<", the clear button as "x" — and both join the
#: field text in OCR ("< AirPodsPrd", "AirPodsPro x"). Measured 2026-12-02: 4% inset reads
#: "AirPodsPro" where 0% reads "AirPodsPro x".
BOX_INSET_RATIO = 0.04


def enabled(env: dict[str, str] | None = None) -> bool:
    """``ARTEMIS_INPUT_READBACK=0`` turns the readback off; it records only, so default on."""

    source = os.environ if env is None else env
    raw = str(source.get(ENV_READBACK) or "").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def normalize(text: str) -> str:
    """What OCR spacing and case may not decide: everything else still counts.

    Whitespace is removed rather than collapsed: a field's OCR loses spaces far more often
    than it invents them ("AirPodsPro" for "AirPods Pro"), and the payload comparison must not
    fail over that.
    """

    return re.sub(r"\s+", "", str(text or "")).casefold()


def input_mode(action_item: dict[str, Any]) -> str:
    """Replace vs append, from whichever field the action carries.

    The Operator's verb writes ``clear_before_input`` (``names.py`` maps it to the wire's
    ``clear_exist``); the canonical tool uses ``clear_exist``. Absent both, the Operator verb's
    own default applies (append for ``focus_and_input_text``).
    """

    if "clear_exist" in action_item:
        cleared = bool(action_item["clear_exist"])
    elif "clear_before_input" in action_item:
        cleared = bool(action_item["clear_before_input"])
    else:
        cleared = str(action_item.get("action") or "") != "focus_and_input_text"
    return MODE_REPLACE if cleared else MODE_APPEND


@dataclass(frozen=True)
class Readback:
    """One verdict plus the evidence behind it (never a bare bool)."""

    state: str
    mode: str
    reason: str = ""
    payload: str = ""
    after_text: str = ""
    box: tuple[int, int, int, int] | None = None
    box_source: str = ""
    frame_age_s: float | None = None

    @property
    def verified(self) -> bool:
        return self.state == STATE_VERIFIED

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "mode": self.mode,
            "reason": self.reason,
            "payload": self.payload,
            "after_text": self.after_text,
            "box": list(self.box) if self.box else None,
            "box_source": self.box_source,
            "frame_age_s": self.frame_age_s,
        }


_reader_cache: list[Callable[[bytes], str | tuple[str, bool]] | None] = []


def default_reader() -> Callable[[bytes], str | tuple[str, bool]] | None:
    """OCR for a *field crop*: the topmost text line, not everything in the box.

    A grounding box drawn on a search bar routinely covers the row beneath it too — the JD search
    page's filter chips ("全部 秒送 店铺 口碑") were inside the box, and joining every line made a
    correct input read as "AirPodsPro 全部 秒送 店铺". An input field's own text is the highest
    line inside its box, so that line is what the readback compares.
    """

    if _reader_cache:
        return _reader_cache[0]
    reader: Callable[[bytes], str | tuple[str, bool]] | None = None
    try:
        from artemis.perception.ocr_engine import default_ocr_engine

        engine = default_ocr_engine()
        if engine is not None:

            def reader(image: bytes) -> tuple[str, bool]:
                size = Image.open(io.BytesIO(image)).size
                boxes = engine.recognize(image, width=size[0], height=size[1])
                if not boxes:
                    return "", False
                centres = []
                heights = []
                for found in boxes:
                    box = getattr(found, "box", None) or (0.0, 0.0, 0.0, 0.0)
                    centres.append((box[1] + box[3]) / 2)
                    heights.append(abs(box[3] - box[1]))
                ordered = sorted(heights)
                typical = ordered[len(ordered) // 2] or 0.05
                top = min(centres)
                line = sorted(
                    (found for found, centre in zip(boxes, centres) if centre <= top + typical / 2),
                    key=lambda found: getattr(found, "box", (0, 0, 0, 0))[0],
                )
                text = " ".join(getattr(found, "text", "") for found in line)
                edges = [
                    getattr(found, "box", (0.0, 0.0, 1.0, 1.0))
                    for found in line
                ]
                clipped = any(
                    box[2] >= 1.0 - EDGE_CLIP_RATIO or box[0] <= EDGE_CLIP_RATIO
                    for box in edges
                )
                return text, clipped

    except Exception:  # noqa: BLE001 - a missing engine must not fail the run
        reader = None
    _reader_cache.append(reader)
    return reader


def _box(action_item: dict[str, Any]) -> tuple[int, int, int, int] | None:
    """The grounding box, validated; a band or a malformed box is not a box."""

    raw = action_item.get("target_box")
    if not (isinstance(raw, (list, tuple)) and len(raw) == 4):
        return None
    try:
        left, top, right, bottom = (int(value) for value in raw)
    except (TypeError, ValueError):
        return None
    if not (0 <= left < right <= 1000 and 0 <= top < bottom <= 1000):
        return None
    return (left, top, right, bottom)


def _crop(frame: bytes, box: tuple[int, int, int, int]) -> bytes | None:
    try:
        image = Image.open(io.BytesIO(frame)).convert("RGB")
    except Exception:  # noqa: BLE001 - an undecodable frame is "cannot tell"
        return None
    width, height = image.size
    left, top, right, bottom = box
    x0 = max(0, min(width - 1, round(left / 1000 * width)))
    y0 = max(0, min(height - 1, round(top / 1000 * height)))
    x1 = max(x0 + 1, min(width, round(right / 1000 * width)))
    y1 = max(y0 + 1, min(height, round(bottom / 1000 * height)))
    inset_x = round((x1 - x0) * BOX_INSET_RATIO)
    inset_y = round((y1 - y0) * BOX_INSET_RATIO)
    x0, y0 = x0 + inset_x, y0 + inset_y
    x1, y1 = x1 - inset_x, y1 - inset_y
    if (x1 - x0) < MIN_CROP_PX or (y1 - y0) < MIN_CROP_PX:
        return None
    out = io.BytesIO()
    image.crop((x0, y0, x1, y1)).save(out, "PNG")
    return out.getvalue()


def readback(
    action_item: dict[str, Any],
    frame: bytes | None,
    *,
    ocr: Callable[[bytes], str | tuple[str, bool]] | None,
    frame_age_s: float | None = None,
) -> Readback:
    """The verdict for one input action, from the frame the observation already captured."""

    mode = input_mode(action_item)
    payload = str(action_item.get("text") or "")
    box = _box(action_item)
    base = {"mode": mode, "payload": payload, "frame_age_s": frame_age_s}
    if frame is None:
        return Readback(STATE_UNKNOWN, reason="no after frame", **base)
    if frame_age_s is not None and frame_age_s < -FRAME_SLACK_S:
        return Readback(STATE_UNKNOWN, reason="after frame predates the action", **base)
    if box is None:
        return Readback(STATE_UNKNOWN, reason="no trustworthy target_box", **base)
    if ocr is None:
        return Readback(STATE_UNKNOWN, reason="no OCR available", box=box, box_source="grounding_box", **base)
    crop = _crop(frame, box)
    if crop is None:
        return Readback(STATE_UNKNOWN, reason="box too small or frame undecodable", box=box, box_source="grounding_box", **base)
    try:
        reading = ocr(crop)
    except Exception as error:  # noqa: BLE001 - a failing OCR engine is "cannot tell"
        return Readback(
            STATE_UNKNOWN,
            reason=f"OCR failed: {type(error).__name__}",
            box=box,
            box_source="grounding_box",
            **base,
        )
    after_text, clipped = reading if isinstance(reading, tuple) else (reading, False)
    evidence = {"box": box, "box_source": "grounding_box", "after_text": after_text, **base}
    if clipped:
        return Readback(STATE_UNKNOWN, reason="box clips the field text", **evidence)
    wanted = normalize(payload)
    seen = normalize(after_text)
    # An input method types Latin and commits Han characters later, so the field legitimately
    # holds a fragment of the payload while the text is still being composed (measured
    # 2026-12-02: payload "lanyaerji" read back as "Lanyaer" a moment before it committed to
    # 蓝牙耳机). A strict prefix is "not finished yet", never "wrong content".
    tail = seen if len(seen) <= len(wanted) else seen[-len(wanted):]
    if tail != wanted and wanted.startswith(tail):
        return Readback(STATE_UNKNOWN, reason="input still being composed", **evidence)
    if mode == MODE_REPLACE:
        state = STATE_VERIFIED if seen == wanted else STATE_NOT_VERIFIED
        reason = "field equals the payload" if state == STATE_VERIFIED else "field differs from the payload"
    else:
        state = STATE_VERIFIED if seen.endswith(wanted) else STATE_NOT_VERIFIED
        reason = "field ends with the payload" if state == STATE_VERIFIED else "field does not end with the payload"
    if not wanted:
        return Readback(STATE_UNKNOWN, reason="empty payload", **evidence)
    return Readback(state, reason=reason, **evidence)
