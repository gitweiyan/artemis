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

"""One rectangle, one point: the grounding box decides where a click goes (ADR-021 A1).

Before this, three numbers described the same target: the model's own guess (what the
pixel pre-check validated), the locator's answer (what was dispatched), and — for a text
field — whatever rectangle the assertion happened to crop. The 2026-11-24 runs show the
cost: a pre-check passing on a point nobody clicked, and text assertions reading a band
that did not contain the text.

A grounding service that returns a box gives one answer to all three: the click goes to
the box's centre, the pre-check judges that centre, and the assertion crops the box. The
box is also *validated* before use — a locator that boxes the whole screen, or a sliver,
is treated as "no box" rather than trusted.
"""

from __future__ import annotations

import os
from typing import Any

__all__ = [
    "ENV_CENTRE",
    "centre_in_grid",
    "centre_enabled",
    "validated_box",
]

#: ``ARTEMIS_GROUNDING_CENTER=0`` keeps the historical behaviour (the locator's point).
ENV_CENTRE = "ARTEMIS_GROUNDING_CENTER"

#: Reject boxes that cannot be a control: bigger than this share of the frame, thinner
#: than this, or with an aspect ratio outside this range.
#:
#: The ratios are measured in the action layer's 0..1000 grid, where a portrait screen is
#: stretched 2.2x vertically: a phone search bar at pixel aspect 7.7 is 16.8 here, and a
#: square button is 2.2. A pixel-space rule would have rejected the JD search bar on the
#: 2026-11-27 run (aspect 16.8 > 12), so the limits are grid-space limits.
MAX_BOX_AREA = 0.40
MIN_ASPECT = 1.5
MAX_ASPECT = 40.0
#: No side shorter than this (8/1000 of the screen): a two-pixel sliver is a stroke, not a
#: control.
MIN_BOX_SIDE = 0.008


def centre_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    raw = str(source.get(ENV_CENTRE) or "").strip().lower()
    if raw in {"0", "false", "off", "no"}:
        return False
    return True


def validated_box(raw: Any) -> tuple[float, float, float, float] | None:
    """A normalized (0..1) box, or ``None`` when it cannot be a control's rectangle."""

    if not raw or len(raw) < 4:
        return None
    try:
        left, top, right, bottom = (float(value) for value in raw[:4])
    except (TypeError, ValueError):
        return None
    if not (0.0 <= left < right <= 1.0 and 0.0 <= top < bottom <= 1.0):
        return None
    width, height = right - left, bottom - top
    if width < MIN_BOX_SIDE or height < MIN_BOX_SIDE:
        return None
    if width * height > MAX_BOX_AREA:
        return None
    if height <= 0:
        return None
    aspect = width / height
    if not (MIN_ASPECT <= aspect <= MAX_ASPECT):
        return None
    return (left, top, right, bottom)


def centre_in_grid(box: tuple[float, float, float, float]) -> list[int]:
    """The box centre on the action layer's 0..1000 grid."""

    left, top, right, bottom = box
    return [
        int(round((left + right) / 2 * 1000)),
        int(round((top + bottom) / 2 * 1000)),
    ]


def box_in_grid(box: tuple[float, float, float, float]) -> list[int]:
    """The box itself on the 0..1000 grid (what assertions crop)."""

    return [int(round(value * 1000)) for value in box]
