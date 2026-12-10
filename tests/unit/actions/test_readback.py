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

"""Input Readback v1: after == payload is the verdict (2026-12-02).

The rule the operator set: after a dispatched input, crop the field with the grounding box and
OCR it. replace → exact match, append → suffix match, and anything that keeps us from reading
the field honestly is ``unknown`` rather than a verdict.
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from artemis.actions.readback import (
    AUTHORITY_GROUNDING_BOX,
    AUTHORITY_UI_TREE,
    ENV_READBACK,
    MODE_APPEND,
    MODE_REPLACE,
    STATE_NOT_VERIFIED,
    STATE_UNKNOWN,
    STATE_VERIFIED,
    enabled,
    input_mode,
    normalize,
    readback,
)

BOX = [100, 200, 600, 260]


def _frame(size=(800, 400)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (250, 250, 250)).save(buffer, "PNG")
    return buffer.getvalue()


def _short_frame(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (30, 30, 30)).save(buffer, "PNG")
    return buffer.getvalue()


def _replace(**extra):
    item = {
        "action": "focus_and_input_text",
        "clear_before_input": True,
        "text": "AirPods Pro",
        "target_box": BOX,
    }
    item.update(extra)
    return item


def _append(**extra):
    item = {
        "action": "focus_and_input_text",
        "clear_before_input": False,
        "text": "AirPods Pro",
        "target_box": BOX,
    }
    item.update(extra)
    return item


def test_ocr_spacing_and_case_do_not_decide_the_verdict():
    assert normalize("  AirPods   Pro ") == normalize("airpodspro")


def test_the_mode_comes_from_whichever_field_the_action_carries():
    assert (
        input_mode({"action": "focus_and_input_text", "clear_before_input": True}) == MODE_REPLACE
    )
    assert (
        input_mode({"action": "focus_and_input_text", "clear_before_input": False}) == MODE_APPEND
    )
    assert input_mode({"action": "input_text", "clear_exist": True}) == MODE_REPLACE
    assert input_mode({"action": "focus_and_input_text"}) == MODE_APPEND, (
        "the Operator verb defaults to append"
    )


def test_replace_is_verified_only_when_the_field_equals_the_payload(monkeypatch):
    assert readback(_replace(), _frame(), ocr=lambda _c: "airpods pro").state == STATE_VERIFIED
    assert (
        readback(_replace(), _frame(), ocr=lambda _c: "AirPods Pro Max").state == STATE_NOT_VERIFIED
    )
    assert readback(_replace(), _frame(), ocr=lambda _c: "旧查询").state == STATE_NOT_VERIFIED


def test_append_is_verified_by_its_suffix():
    assert (
        readback(_append(), _frame(), ocr=lambda _c: "已选 红色 AirPods Pro").state
        == STATE_VERIFIED
    )
    assert (
        readback(_append(), _frame(), ocr=lambda _c: "AirPods Pro Max").state == STATE_NOT_VERIFIED
    )


def test_the_full_payload_is_compared_not_its_first_40_characters():
    payload = "a" * 40 + "b" * 20
    item = _replace(text=payload)

    assert readback(item, _frame(), ocr=lambda _c: "a" * 39 + "x").state == STATE_NOT_VERIFIED
    assert readback(item, _frame(), ocr=lambda _c: payload).state == STATE_VERIFIED


def test_a_multiline_payload_is_compared_as_a_whole():
    item = _replace(text="AirPods Pro\n红色")

    assert readback(item, _frame(), ocr=lambda _c: "AirPods Pro 红色").state == STATE_VERIFIED
    assert readback(item, _frame(), ocr=lambda _c: "AirPods Pro 蓝色").state == STATE_NOT_VERIFIED
    assert readback(item, _frame(), ocr=lambda _c: "AirPods Pro").state == STATE_UNKNOWN


@pytest.mark.parametrize(
    "item, frame, ocr, reason",
    [
        (
            _replace(target_box=None),
            _frame(),
            lambda _c: "AirPods Pro",
            "no trustworthy target_box",
        ),
        (
            _replace(target_box=[0, 0, 1000, 1000][:2]),
            _frame(),
            lambda _c: "x",
            "no trustworthy target_box",
        ),
        (_replace(), None, lambda _c: "AirPods Pro", "no after frame"),
        (_replace(), _frame(), None, "no OCR available"),
        (_replace(text=""), _frame(), lambda _c: "x", "empty payload"),
    ],
)
def test_unreliable_evidence_is_unknown_never_a_verdict(item, frame, ocr, reason):
    result = readback(item, frame, ocr=ocr)

    assert result.state == STATE_UNKNOWN
    assert result.reason == reason


def test_a_stale_frame_is_unknown():
    result = readback(_replace(), _frame(), ocr=lambda _c: "AirPods Pro", frame_age_s=-3.0)

    assert result.state == STATE_UNKNOWN
    assert "predates" in result.reason


def test_a_box_too_small_to_read_is_unknown():
    result = readback(_replace(target_box=[0, 0, 3, 3]), _frame(), ocr=lambda _c: "x")

    assert result.state == STATE_UNKNOWN


def test_a_failing_ocr_engine_is_unknown_not_a_failure():
    def _boom(_crop):
        raise RuntimeError("engine crashed")

    assert readback(_replace(), _frame(), ocr=_boom).state == STATE_UNKNOWN


def test_the_result_carries_its_evidence():
    result = readback(_replace(), _frame(), ocr=lambda _c: "airpodspro")

    assert result.as_dict()["state"] == STATE_VERIFIED
    assert result.as_dict()["box"] == BOX
    assert result.as_dict()["after_text"] == "airpodspro"
    assert result.verified is True


def test_the_readback_records_by_default_and_can_be_switched_off():
    assert enabled({}) is True
    assert enabled({ENV_READBACK: "0"}) is False


def test_the_box_is_inset_so_its_own_affordances_do_not_join_the_text():
    """A field's back arrow and clear button read as glyphs; the crop must exclude them.

    Measured 2026-12-02 on the JD search page: the grounding box spans the whole bar, OCR at 0%
    inset returns "< AirPodsPrd" (back arrow) or "AirPodsPro x" (clear button); a 4% inset
    returns "AirPodsPro".
    """

    seen: list[tuple[int, int]] = []

    def _size_reading(crop_bytes):
        image = Image.open(io.BytesIO(crop_bytes))
        seen.append(image.size)
        return "AirPods Pro"

    frame = _frame(size=(1000, 1000))
    # box is 800x100 px on a 1000x1000 frame; 4% of each side is 32 px horizontally, 4 px vertically
    readback(_replace(target_box=[100, 400, 900, 500]), frame, ocr=_size_reading)

    assert seen == [(800 - 2 * 32, 100 - 2 * 4)]  # 4% of each side, in pixels


def _text_box(text, box):
    from types import SimpleNamespace

    return SimpleNamespace(text=text, box=box)


def test_the_field_line_wins_over_the_row_below_it(monkeypatch):
    """The JD search bar's grounding box also covers the filter chips row.

    Measured 2026-12-02: crop (360x63) returned "AirPodsPro" at y 0.00-0.19 and "全部 秒送 店铺
    口碑" at y 0.56-0.94. Joining them made a correct input read as not_verified.
    """

    from artemis.actions import readback as module
    from artemis.perception import ocr_engine

    class _Engine:
        def recognize(self, _image, width=0, height=0):
            return [
                _text_box("AirPodsPro", (0.07, 0.0, 0.26, 0.19)),
                _text_box("全部", (0.0, 0.56, 0.12, 0.94)),
                _text_box("秒送", (0.29, 0.59, 0.42, 0.94)),
                _text_box("店铺", (0.60, 0.63, 0.70, 0.94)),
            ]

    monkeypatch.setattr(module, "_reader_cache", [])
    monkeypatch.setattr(ocr_engine, "default_ocr_engine", lambda: _Engine())

    assert module.default_reader()(_frame()) == ("AirPodsPro", False)


def test_a_single_line_crop_is_returned_whole(monkeypatch):
    from artemis.actions import readback as module
    from artemis.perception import ocr_engine

    class _Engine:
        def recognize(self, _image, width=0, height=0):
            return [
                _text_box("AirPods", (0.05, 0.2, 0.45, 0.8)),
                _text_box("Pro", (0.50, 0.2, 0.75, 0.8)),
            ]

    monkeypatch.setattr(module, "_reader_cache", [])
    monkeypatch.setattr(ocr_engine, "default_ocr_engine", lambda: _Engine())

    assert module.default_reader()(_frame()) == ("AirPods Pro", False)


def test_a_box_that_cuts_the_text_is_unknown_not_a_mismatch():
    """Measured 2026-12-02: the grounding box stopped after "AirPodsPro" while the field held
    "AirPods Pro 2" — the honest answer is "this crop cannot answer", not "content wrong"."""

    result = readback(_replace(), _frame(), ocr=lambda _c: ("AirPodsPro", True))

    assert result.state == STATE_UNKNOWN
    assert result.reason == "box clips the field text"
    assert result.after_text == "AirPodsPro"


def test_a_reader_that_reports_no_clipping_is_judged_normally():
    result = readback(_replace(), _frame(), ocr=lambda _c: ("AirPods Pro", False))

    assert result.state == STATE_VERIFIED


def test_text_still_being_composed_is_unknown_not_a_mismatch():
    """An input method types Latin and commits later.

    Measured 2026-12-02: payload "lanyaerji" (蓝牙耳机) read back as "Lanyaer" a moment before the
    field showed 蓝牙耳机 — the input was fine, the read was early.
    """

    result = readback(_replace(text="lanyaerji"), _frame(), ocr=lambda _c: "Lanyaer")

    assert result.state == STATE_UNKNOWN
    assert result.reason == "input still being composed"


def test_a_wrong_word_that_is_not_a_prefix_is_still_not_verified():
    result = readback(_replace(text="lanyaerji"), _frame(), ocr=lambda _c: "Lanyaerx")

    assert result.state == STATE_NOT_VERIFIED


# --- OCR-feedback expansion: a box that stops inside the text gets one more chance -----------


def _width_reader(reads: dict[int, tuple]):
    """A reader keyed by crop width, so a test can script what expanding reveals."""

    calls: list[int] = []

    def _read(crop_bytes):
        image = Image.open(io.BytesIO(crop_bytes))
        calls.append(image.width)
        for min_width in sorted(reads, reverse=True):
            if image.width >= min_width:
                return reads[min_width]
        return reads[min(reads)]  # type: ignore[index]

    return _read, calls


def test_a_clipped_box_is_expanded_until_the_text_is_whole():
    """Record 4 on the rig: box [68,93,325,113] stopped after "AirPodsPro", the field held
    "AirPods Pro 2". Expanding the clipped side must recover the whole text."""

    reader, calls = _width_reader(
        {400: ("AirPodsPro 2", False, False), 0: ("AirPodsPro", False, True)}
    )
    item = _replace(text="AirPods Pro 2", target_box=[100, 400, 500, 460])
    result = readback(item, _frame(size=(1000, 1000)), ocr=reader)

    assert result.state == STATE_VERIFIED
    assert len(calls) == 2, "one read, one expand"
    assert result.as_dict()["expand_steps"] == 1
    assert result.box[2] > 500, "the recorded box is the one that was actually read"


def test_an_expansion_that_reveals_a_neighbour_is_not_trusted():
    """Growing the crop can pull in the search button's label; that is a different text."""

    reader, _ = _width_reader({400: ("搜索", False, False), 0: ("AirPodsPro", False, True)})
    item = _replace(text="AirPods Pro 2", target_box=[100, 400, 500, 460])
    result = readback(item, _frame(size=(1000, 1000)), ocr=reader)

    assert result.state == STATE_UNKNOWN
    assert "clips" in result.reason, "the crop is still the thing we cannot trust"


def test_still_clipped_after_two_expansions_is_unknown():
    reader, calls = _width_reader({0: ("AirPodsPro", False, True)})
    result = readback(
        _replace(target_box=[100, 400, 500, 460]), _frame(size=(1000, 1000)), ocr=reader
    )

    assert result.state == STATE_UNKNOWN
    assert len(calls) == 3, "the first read plus two expansions, never more"


def test_a_read_that_is_not_clipped_is_never_expanded():
    reader, calls = _width_reader({0: ("AirPods Pro", False, False)})
    result = readback(_replace(), _frame(), ocr=reader)

    assert result.state == STATE_VERIFIED
    assert len(calls) == 1, "the common path must stay one OCR call"


def test_a_short_crop_is_upscaled_before_ocr(monkeypatch):
    """Small text is where the engine glues the field's icons into the text.

    Measured 2026-12-02 on the WeChat search bar: the 355x49 crop read "Q AirPods" (the magnifier
    became a Q); at 2x it reads "AirPods".
    """

    from artemis.actions import readback as module
    from artemis.perception import ocr_engine

    sizes: list[tuple[int, int]] = []

    class _Engine:
        def recognize(self, _image, width=0, height=0):
            sizes.append((width, height))
            return [_text_box("AirPods", (0.06, 0.1, 0.4, 0.9))]

    monkeypatch.setattr(module, "_reader_cache", [])
    monkeypatch.setattr(ocr_engine, "default_ocr_engine", lambda: _Engine())

    reader = module.default_reader()
    reader(_short_frame(355, 49))
    reader(_short_frame(400, 200))

    assert sizes[0] == (710, 98), "a field-height crop is rendered at 2x"
    assert sizes[1] == (400, 200), "a tall crop is passed through untouched"


def test_the_verdict_also_says_how_far_to_trust_it_and_what_to_do_next():
    """ADR-022 D1/D3: the record carries dispatch, readback and control as three facts."""

    verified = readback(_replace(), _frame(), ocr=lambda _c: "AirPods Pro")
    refused = readback(_replace(), _frame(), ocr=lambda _c: "蓝牙耳机")
    blind = readback(_replace(), _frame(), ocr=lambda _c: None)

    assert verified.authority == "grounding_box", "a UVC rig has no UI tree to trust"
    assert verified.control_decision == "continue"
    assert refused.control_decision == "stop_and_review"
    assert blind.state == STATE_UNKNOWN
    assert blind.control_decision == "stop_and_review", "an unreadable field is not a green light"
    assert refused.as_dict()["authority"] == "grounding_box"
    assert blind.as_dict()["control_decision"] == "stop_and_review"


# --- Evidence Trust Gate (ADR-022 D3/PR-2): a region we cannot trust is not a verdict --------


def test_a_box_that_excludes_its_own_point_is_not_trusted():
    """The rig produced this: a box around the search *button*, and one around a result title."""

    item = _replace(target_box=[795, 133, 936, 166], model_normalized_coordinates=[236, 100])
    result = readback(item, _frame(size=(448, 973)), ocr=lambda _c: "AirPods Pro")

    assert result.state == STATE_UNKNOWN
    assert "point" in result.reason


def test_a_box_that_is_not_field_shaped_is_not_trusted():
    square = _replace(target_box=[400, 400, 500, 500], model_normalized_coordinates=[450, 450])
    tall = _replace(target_box=[100, 100, 900, 600], model_normalized_coordinates=[500, 300])

    assert readback(square, _frame(size=(448, 973)), ocr=lambda _c: "x").state == STATE_UNKNOWN
    assert readback(tall, _frame(size=(448, 973)), ocr=lambda _c: "x").state == STATE_UNKNOWN


def test_a_trustworthy_region_still_gets_its_verdict():
    item = _replace(target_box=[65, 91, 933, 161], model_normalized_coordinates=[209, 106])

    assert (
        readback(item, _frame(size=(448, 973)), ocr=lambda _c: "AirPods Pro").state
        == STATE_VERIFIED
    )


def test_an_authoritative_source_is_marked_as_such():
    plain = readback(_replace(), _frame(), ocr=lambda _c: "AirPods Pro")
    tree = readback(_replace(target_box_source="ui_tree"), _frame(), ocr=lambda _c: "AirPods Pro")

    assert plain.authority == AUTHORITY_GROUNDING_BOX
    assert tree.authority == AUTHORITY_UI_TREE
