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

"""One caret reading for the whole codebase (``artemis/perception/caret.py``).

The assertion layer and the action layer must answer the same question — "does this box
hold a text caret right now?" — from the same pixels and the same thresholds. Two copies
would drift (the 2026-11-30 pre-check bug was exactly that kind of duplication).

The public entry takes the **frame plus the 0..1000 box** and crops internally: box ->
pixel conversion is where a duplicate implementation gets it wrong (device pixels vs frame
pixels). Tests that want a synthetic crop drive the private ``_read_caret``.
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from artemis.perception.caret import CaretReading, _read_caret, caret_in_box

FRAME = (450, 974)


def _png(size=(400, 100), draw=None) -> bytes:
    image = Image.new("RGB", size, (250, 250, 250))
    if draw is not None:
        draw(ImageDraw.Draw(image))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def test_a_thin_tall_line_inside_the_box_is_a_caret():
    reading = _read_caret(
        Image.open(
            io.BytesIO(_png(draw=lambda d: d.rectangle((90, 20, 91, 80), fill=(20, 20, 20))))
        ),
        policy="lenient",
    )

    assert reading.state == "present"
    assert 1 <= reading.width_px <= 4


def test_an_empty_box_is_absent_but_an_unreadable_one_is_unknown():
    empty = _read_caret(Image.open(io.BytesIO(_png())), policy="lenient")
    tiny = _read_caret(Image.new("RGB", (2, 4), (250, 250, 250)), policy="lenient")

    assert empty.state == "absent", "no line at all: the caret may be in its dark phase"
    assert tiny.state == "unknown", "a 2x4 box cannot contain a caret; say so"


def test_a_wide_bar_is_not_a_caret():
    reading = _read_caret(
        Image.open(
            io.BytesIO(_png(draw=lambda d: d.rectangle((80, 20, 120, 80), fill=(20, 20, 20))))
        ),
        policy="lenient",
    )

    assert reading.state == "absent"


def test_a_one_pixel_edge_is_present_for_an_assertion_but_not_for_an_action():
    """Lenient is "positive evidence"; strict is "accept the action as done".

    A 1 px line at near-black/near-white contrast is a border far more often than a caret
    (measured 2026-11-30: 24 of 32 True readings were 1 px wide, contrast up to 243), so
    only the lenient policy may treat it as a hint.
    """

    edge = Image.open(
        io.BytesIO(_png(draw=lambda d: d.rectangle((100, 10, 100, 90), fill=(0, 0, 0))))
    )

    assert _read_caret(edge, policy="lenient").state == "present"
    assert _read_caret(edge, policy="strict").state == "absent"


def test_strict_ignores_a_line_touching_the_box_edge():
    """A field's own border sits on the box edge; a caret never does."""

    bordered = Image.open(
        io.BytesIO(
            _png(size=(200, 60), draw=lambda d: d.rectangle((0, 0, 1, 59), fill=(140, 140, 140)))
        )
    )

    assert _read_caret(bordered, policy="lenient").state == "present"
    assert _read_caret(bordered, policy="strict").state == "absent"


def test_the_public_entry_converts_the_grid_box_to_frame_pixels():
    """The box is 0..1000; the frame is 450x974. Crop where the field actually is."""

    # 一条横线放在 grid y≈103 的位置（frame y≈100）；框 [100,95,300,115] 应把它包住。
    frame = _png(
        size=FRAME,
        draw=lambda d: d.rectangle((62, 96, 63, 108), fill=(20, 20, 20)),
    )

    reading = caret_in_box(frame, (100, 95, 300, 115), policy="lenient")

    assert reading.state == "present", f"expected the caret inside the box, got {reading}"


def test_no_frame_is_unknown_not_absent():
    assert caret_in_box(None, (100, 95, 300, 115)).state == "unknown"
    assert caret_in_box(b"not-an-image", (100, 95, 300, 115)).state == "unknown"


def test_the_reading_is_comparable_and_carries_its_evidence():
    reading = CaretReading(state="present", width_px=3, contrast=41.5)

    assert reading.visible is True
    assert reading.width_px == 3 and reading.contrast == 41.5
