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

"""Shadow assertions on the live path: they record, and they never block (ADR-021 A5)."""

from __future__ import annotations

import base64
import io

from artemis.actions.assertions import _changed_share  # noqa: PLC2701 - same package test
from artemis.actions.shadow import ENV_SHADOW, enabled, verdicts


def _png_b64(colour=200, draw=None):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (200, 100), (colour, colour, colour))
    if draw is not None:
        draw(ImageDraw.Draw(image))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode()


CLICK = {"action": "click", "normalized_coordinates": [500, 500]}


def test_the_switch_is_off_unless_asked_for():
    assert enabled({}) is False
    assert enabled({ENV_SHADOW: "0"}) is False
    assert enabled({ENV_SHADOW: "1"}) is True
    assert enabled({ENV_SHADOW: "on"}) is True


def test_without_the_switch_nothing_is_computed():
    assert verdicts(CLICK, before_b64=_png_b64(), after_b64=_png_b64()) is None


def test_with_the_switch_the_verdict_is_recorded():
    before = _png_b64()
    after = _png_b64(draw=lambda d: d.rectangle((20, 20, 180, 80), fill=(10, 10, 10)))

    recorded = verdicts(CLICK, before_b64=before, after_b64=after, env={ENV_SHADOW: "1"})

    assert recorded is not None
    assert [item["kind"] for item in recorded] == ["region_changed"]
    assert recorded[0]["ok"] is True


def test_missing_frames_answer_unknown_and_never_fail_the_action():
    recorded = verdicts(CLICK, before_b64=None, after_b64=None, env={ENV_SHADOW: "1"})

    assert recorded is not None
    assert recorded[0]["ok"] is None


def test_a_wait_records_nothing_because_it_promises_nothing():
    assert verdicts({"action": "wait_for_delay"}, before_b64=None, after_b64=None,
                    env={ENV_SHADOW: "1"}) == []


def test_the_verdict_never_touches_the_action_item():
    item = dict(CLICK)
    verdicts(item, before_b64=_png_b64(), after_b64=_png_b64(), env={ENV_SHADOW: "1"})

    assert item == CLICK, "shadow mode is read-only on the action record"
