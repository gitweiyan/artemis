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

"""Does this box hold a text caret? One reading, one place (2026-11-30).

Two layers ask the same question: the assertion layer wants *positive evidence* that a
field takes text, and the action layer wants to know whether a focus tap is even necessary.
Keeping two implementations of "a thin tall line inside the box" would drift — the 2026-11-30
pre-check bug was exactly that: two places computing the same rectangle differently.

The public entry takes the **frame and the 0..1000 box** and crops internally. Box -> pixel
conversion is where a second implementation gets it wrong (device pixels on a capture frame,
2.46x too low), so callers never do it themselves. ``_read_caret`` is the algorithm proper and
takes an already-cropped image; unit tests drive it with synthetic pixels.

Two policies, one algorithm:

* ``lenient`` — "I can see a caret": width 1-4 px, contrast >= 25. Used by
  ``caret_visible`` where a false positive merely adds a hint.
* ``strict`` — "accept the action as done": width 2-4 px, contrast 25-120, and the line must
  sit at least ``EDGE_MARGIN_PX`` from the box's left/right edge. Measured 2026-11-30:
  24 of 32 True readings were 1 px wide with contrast up to 243 — a border, not a caret.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image

__all__ = ["CaretReading", "EDGE_MARGIN_PX", "POLICIES", "caret_in_box"]

#: Contrast below this (grey levels) is not a line at all.
MIN_CONTRAST = 25
#: Above this, the "line" is a hard black/white edge — a border, not a blinking caret.
MAX_STRICT_CONTRAST = 120
#: A caret spans most of the field's text line; a glyph stroke does not.
MIN_HEIGHT_FRACTION = 0.55
#: A caret is 1-4 px wide at capture scale (measured 1 px on 微信, 3-4 px on 京东/淘宝).
MAX_WIDTH_PX = 4
#: Strict policy: below 2 px it is a border (24 of 32 historical True readings were 1 px).
MIN_STRICT_WIDTH_PX = 2
#: A box's own border sits on its edge; a caret never does.
EDGE_MARGIN_PX = 3
#: A box thinner/shorter than this cannot contain a caret (mirrors the assertion guard).
MIN_BOX_WIDTH_PX = 3
MIN_BOX_HEIGHT_PX = 8

POLICIES = ("lenient", "strict")


@dataclass(frozen=True)
class CaretReading:
    """What one frame says about the box.

    ``state`` is three-valued on purpose: ``absent`` means "no line in this frame" (the
    caret blinks, so that is not proof of an unfocused field), ``unknown`` means the frame or
    box could not be judged at all.
    """

    state: str
    width_px: int = 0
    contrast: float = 0.0
    reason: str = ""

    @property
    def visible(self) -> bool:
        return self.state == "present"


def caret_in_box(
    frame: bytes | None,
    box: tuple[int, int, int, int] | list[int],
    *,
    policy: str = "lenient",
) -> CaretReading:
    """Read the caret inside a 0..1000 box of ``frame`` (the space the action layer speaks)."""

    if frame is None:
        return CaretReading("unknown", reason="no frame")
    try:
        image = Image.open(io.BytesIO(frame)).convert("L")
    except Exception:  # noqa: BLE001 - undecodable bytes are a fact, not a crash
        return CaretReading("unknown", reason="frame not decodable")
    width, height = image.size
    try:
        left, top, right, bottom = (int(value) for value in box[:4])
    except (TypeError, ValueError, IndexError):
        return CaretReading("unknown", reason="box not readable")
    x0 = max(0, min(width - 1, round(left / 1000 * width)))
    y0 = max(0, min(height - 1, round(top / 1000 * height)))
    x1 = max(x0 + 1, min(width, round(right / 1000 * width)))
    y1 = max(y0 + 1, min(height, round(bottom / 1000 * height)))
    return _read_caret(image.crop((x0, y0, x1, y1)), policy=policy)


def _read_caret(crop: Image.Image, *, policy: str = "lenient") -> CaretReading:
    """The column-profile algorithm on one cropped box."""

    if policy not in POLICIES:
        raise ValueError(f"unknown caret policy {policy!r}; use one of {POLICIES}")
    image = crop if crop.mode == "L" else crop.convert("L")
    width, height = image.size
    if width < MIN_BOX_WIDTH_PX or height < MIN_BOX_HEIGHT_PX:
        return CaretReading("unknown", reason="box too small")

    pixels = image.load()
    columns = []
    for x in range(width):
        total = 0
        for y in range(height):
            total += pixels[x, y]
        columns.append(total / height)
    baseline = sum(columns) / width

    best: tuple[int, float, int] | None = None  # (width, contrast, start_x)
    x = 0
    while x < width:
        if abs(columns[x] - baseline) < MIN_CONTRAST:
            x += 1
            continue
        start, brighter = x, columns[x] > baseline
        while (
            x < width
            and abs(columns[x] - baseline) >= MIN_CONTRAST
            and (columns[x] > baseline) == brighter
        ):
            x += 1
        end = x - 1
        run_width = end - start + 1
        if run_width > MAX_WIDTH_PX:
            continue
        tall = 0
        for y in range(height):
            for cx in range(start, end + 1):
                if abs(pixels[cx, y] - baseline) >= MIN_CONTRAST:
                    tall += 1
                    break
        if tall / height < MIN_HEIGHT_FRACTION:
            continue
        contrast = abs(columns[start] - baseline)
        if best is None or (run_width, contrast) > (best[0], best[1]):
            best = (run_width, round(contrast, 1), start)

    if best is None:
        return CaretReading("absent", reason="no line (caret may be in its dark phase)")

    run_width, contrast, start = best
    if policy == "strict":
        if run_width < MIN_STRICT_WIDTH_PX:
            return CaretReading("absent", reason="1px edge, not a caret", width_px=run_width)
        if contrast > MAX_STRICT_CONTRAST:
            return CaretReading("absent", reason="hard edge, not a caret", width_px=run_width)
        if start < EDGE_MARGIN_PX or (start + run_width) > width - EDGE_MARGIN_PX:
            return CaretReading("absent", reason="line touches the box edge", width_px=run_width)
    return CaretReading("present", width_px=run_width, contrast=contrast)
