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

"""Shadow assertions (ADR-021 phase A): three-valued verdicts, no behaviour change."""

from __future__ import annotations

import io

import pytest

from artemis.actions.assertions import (
    Assertion,
    evaluate,
    infer_assertions,
)


def _png(size=(200, 100), colour=200, draw=None):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, (colour, colour, colour))
    if draw is not None:
        draw(ImageDraw.Draw(image))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


BOX = (0, 0, 500, 500)


def test_region_changed_passes_when_the_box_changes():
    before = _png()
    after = _png(draw=lambda d: d.rectangle((10, 10, 90, 90), fill=(20, 20, 20)))

    result = evaluate(Assertion("region_changed", box=BOX), before=before, after=after)

    assert result.ok is True
    assert result.evidence["changed_share"] > 0.01


def test_region_changed_fails_when_the_box_is_unchanged():
    before = _png()

    result = evaluate(Assertion("region_changed", box=BOX), before=before, after=before)

    assert result.ok is False
    assert result.failed


def test_region_changed_answers_unknown_without_frames():
    result = evaluate(Assertion("region_changed", box=BOX), before=None, after=None)

    assert result.ok is None, "missing data must never be read as failure"


def test_text_appeared_reads_the_box_and_matches_the_payload():
    after = _png()

    result = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro"),
        after=after,
        ocr=lambda image: "搜索框 airpods pro 已输入",
    )

    assert result.ok is True


def test_text_appeared_fails_when_the_field_still_shows_the_placeholder():
    after = _png()

    result = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro"),
        after=after,
        ocr=lambda image: "搜索或输入网站名称",
    )

    assert result.ok is False


def test_text_appeared_answers_unknown_without_ocr():
    result = evaluate(Assertion("text_appeared", box=BOX, text="x"), after=_png())

    assert result.ok is None
    assert result.evidence["reason"] == "no OCR available"


def test_overlay_absent_fails_when_a_flat_sheet_covers_the_box():
    def content(draw):  # a text-heavy field, not a flat sheet
        for index in range(6):
            draw.rectangle(
                (8, 6 + index * 15, 190 - index * 20, 12 + index * 15), fill=(40, 40, 40)
            )

    before = _png(draw=content)
    after = _png(colour=250)

    result = evaluate(Assertion("overlay_absent", box=BOX), before=before, after=after)

    assert result.ok is False
    assert result.evidence["flat_after"] >= 0.35


def test_overlay_absent_passes_when_only_content_changed():
    before = _png(colour=250)
    after = _png(colour=250, draw=lambda d: d.rectangle((40, 20, 160, 60), fill=(30, 30, 30)))

    result = evaluate(Assertion("overlay_absent", box=BOX), before=before, after=after)

    assert result.ok is True


def test_foreground_is_answers_unknown_without_a_port():
    result = evaluate(Assertion("foreground_is", app_family="browser"), foreground=None)

    assert result.ok is None


def test_foreground_is_compares_the_family():
    class App:
        family = "browser"

    assert evaluate(Assertion("foreground_is", app_family="browser"), foreground=App()).ok is True
    assert evaluate(Assertion("foreground_is", app_family="terminal"), foreground=App()).ok is False


def test_a_click_owes_a_region_change_around_its_target():
    assertions = infer_assertions({"action": "click", "normalized_coordinates": [500, 500]})

    assert [a.kind for a in assertions] == ["region_changed"]
    assert assertions[0].box == (420, 420, 580, 580)


def test_input_text_owes_the_payload_appearing_in_the_field():
    assertions = infer_assertions(
        {
            "action": "input_text",
            "normalized_coordinates": [438, 105],
            "text": "AirPods Pro\nignored",
        }
    )

    assert [a.kind for a in assertions] == ["caret_visible", "text_appeared"]
    assert assertions[1].text == "AirPods Pro"


def test_a_wait_owes_nothing():
    assert infer_assertions({"action": "wait_for_delay"}) == []


def test_an_action_without_a_target_owes_nothing():
    assert infer_assertions({"action": "click"}) == []


def test_an_unknown_kind_is_a_programming_error():
    with pytest.raises(ValueError, match="unknown assertion kind"):
        Assertion("looks_nice", box=BOX)


def test_a_box_is_required_for_geometry_assertions():
    with pytest.raises(ValueError, match="needs a box"):
        Assertion("region_changed")


def test_a_caret_sized_change_is_unknown_not_a_failure():
    """Measured 2026-11-24: a caret appearing moves ~0.2% of the box.

    Calling that a failure is what would have escalated a perfectly good click; calling
    it a success is what would hide a dead one. It is neither.
    """

    before = _png(size=(400, 100))
    after = _png(size=(400, 100), draw=lambda d: d.rectangle((100, 10, 101, 40), fill=(20, 20, 20)))

    result = evaluate(Assertion("region_changed", box=BOX), before=before, after=after)

    assert result.ok is None
    assert result.evidence["weak_change"] is True


def test_a_text_assertion_reads_a_band_not_a_square_around_the_point():
    assertions = infer_assertions(
        {"action": "input_text", "normalized_coordinates": [438, 105], "text": "AirPods"}
    )

    assert all(item.box == (0, 45, 1000, 165) for item in assertions)


def test_a_visible_caret_is_enough_on_a_single_frame():
    """2026-11-24: the operator's rule — a caret in the field *is* "typeable".

    One frame is the whole cost; requiring two frames to see a blink turns a cheap read
    into a 100 ms wait for information we already have.
    """

    frame = _png(size=(400, 100), draw=lambda d: d.rectangle((90, 20, 91, 80), fill=(20, 20, 20)))

    result = evaluate(Assertion("caret_visible", box=(0, 0, 500, 500)), before=frame)

    assert result.ok is True
    assert 1 <= result.evidence["caret_width_px"] <= 4


def test_an_empty_field_is_unknown_not_unfocused():
    """A caret blinks; a frame taken in its dark phase must not read as "not focused"."""

    result = evaluate(
        Assertion("caret_visible", box=(0, 0, 500, 500)), before=_png(size=(400, 100))
    )

    assert result.ok is None
    assert "dark phase" in result.evidence["reason"]


def test_a_wide_bar_is_not_a_caret():
    frame = _png(size=(400, 100), draw=lambda d: d.rectangle((80, 20, 120, 80), fill=(20, 20, 20)))

    result = evaluate(Assertion("caret_visible", box=(0, 0, 500, 500)), before=frame)

    assert result.ok is None


def test_ocr_spacing_does_not_decide_the_verdict():
    """2026-11-25, JD field: OCR returned '< AirPodsProx 全部 …' for 'AirPods Pro'."""

    after = _png()
    ocr_text = "< AirPodsProx 全部 ◎ 新城香悦奥.~ 秒送 综合推荐~ 销量 80 筛选了"

    result = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro"),
        after=after,
        ocr=lambda image: ocr_text,
    )

    assert result.ok is True


def test_a_longer_word_does_not_count_as_the_payload():
    """ADR-021 A4: `AirPods Pro Max` must not pass for `AirPods Pro`."""

    result = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro", match="full"),
        after=_png(),
        ocr=lambda image: "AirPods Pro Max",
    )

    assert result.ok is False


def test_a_cleared_field_must_hold_exactly_the_payload():
    exact = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro", match="full"),
        after=_png(),
        ocr=lambda image: "AirPods Pro",
    )
    stale = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro", match="full"),
        after=_png(),
        ocr=lambda image: "旧查询 AirPods Pro",
    )

    assert exact.ok is True
    assert stale.ok is False, "a cleared field holding a prefix means the clear failed"


def test_append_mode_accepts_a_prefix_and_rejects_a_longer_tail():
    appended = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro"),
        after=_png(),
        ocr=lambda image: "已选 红色 AirPods Pro",
    )
    extended = evaluate(
        Assertion("text_appeared", box=BOX, text="AirPods Pro"),
        after=_png(),
        ocr=lambda image: "已选 AirPods Pro Max",
    )

    assert appended.ok is True
    assert extended.ok is False


def test_grounding_box_replaces_the_band_and_switches_to_full_match():
    assertions = infer_assertions(
        {
            "action": "input_text",
            "normalized_coordinates": [438, 105],
            "target_box": [120, 88, 320, 118],
            "text": "AirPods",
        }
    )

    text_assertion = assertions[-1]
    assert text_assertion.box == (120, 88, 320, 118)
    assert text_assertion.match == "full"


def test_without_a_box_the_band_is_used_and_only_the_tail_is_trusted():
    assertions = infer_assertions(
        {"action": "input_text", "normalized_coordinates": [438, 105], "text": "AirPods"}
    )

    text_assertion = assertions[-1]
    assert text_assertion.box == (0, 45, 1000, 165)
    assert text_assertion.match == "suffix"


# --- The Operator's field is clear_before_input, not clear_exist (2026-12-02) ------------


def test_append_mode_is_recognised_from_the_operator_field():
    """`focus_and_input_text` carries `clear_before_input`; assertions read `clear_exist`.

    With a box, a cleared field must equal the payload (`full`) and an appended one may only
    keep it as a suffix. Reading the wrong field made every append look like a replacement.
    """

    appended = infer_assertions(
        {
            "action": "focus_and_input_text",
            "normalized_coordinates": [438, 105],
            "target_box": [120, 88, 320, 118],
            "clear_before_input": False,
            "text": "AirPods",
        }
    )
    replaced = infer_assertions(
        {
            "action": "focus_and_input_text",
            "normalized_coordinates": [438, 105],
            "target_box": [120, 88, 320, 118],
            "clear_before_input": True,
            "text": "AirPods",
        }
    )

    assert appended[-1].match == "suffix"
    assert replaced[-1].match == "full"


def test_the_canonical_field_still_wins_when_present():
    assertions = infer_assertions(
        {
            "action": "input_text",
            "normalized_coordinates": [438, 105],
            "target_box": [120, 88, 320, 118],
            "clear_exist": False,
            "text": "AirPods",
        }
    )

    assert assertions[-1].match == "suffix"
