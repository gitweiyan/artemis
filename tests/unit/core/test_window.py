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

"""``ForegroundApp`` semantics (ADR-020): identity, ownership, and the honest unknown."""

from __future__ import annotations

import pytest

from artemis.core.window import ForegroundApp


def test_identity_is_the_bundle_not_the_display_name():
    assert ForegroundApp("com.apple.Safari", "Safari").same_app(
        ForegroundApp("com.apple.safari", "浏览器")
    )
    assert not ForegroundApp("com.apple.Safari", "Safari").same_app(
        ForegroundApp("com.apple.Terminal", "Terminal")
    )
    assert not ForegroundApp("com.apple.Safari").same_app(None)


def test_ownership_is_answered_only_when_the_rectangle_is_known():
    app = ForegroundApp("com.apple.Safari", "Safari", bounds=(272, 37, 963, 833))

    assert app.contains(584, 56) is True
    assert app.contains(173, 54) is False, "the 2026-11-19 locator hit was outside Safari"
    assert ForegroundApp("com.apple.Safari", "Safari").contains(584, 56) is None


def test_bounds_must_be_an_ordered_rectangle():
    with pytest.raises(ValueError, match="positive area"):
        ForegroundApp("com.apple.Safari", bounds=(500, 500, 500, 600))
    with pytest.raises(ValueError, match="four integers"):
        ForegroundApp("com.apple.Safari", bounds=(1, 2, 3))


def test_an_empty_app_id_is_a_programming_error():
    with pytest.raises(ValueError, match="app_id"):
        ForegroundApp("", "Safari")


def test_description_names_the_family_only_when_it_adds_information():
    assert ForegroundApp("com.apple.Safari", "Safari", "browser").describe() == "Safari (browser)"
    assert ForegroundApp("com.apple.Safari", "Safari").describe() == "Safari"
    assert ForegroundApp("com.tencent.xinWeChat", "微信").describe() == "微信"
