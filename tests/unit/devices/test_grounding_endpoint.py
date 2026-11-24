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

"""One name for the grounding endpoint on every platform (2026-11-24).

The iOS profile used to read only ``ARTEMIS_IOS_LOCATE_URL``, so a run that set
``ARTEMIS_LOCATE_URL`` to a different model silently stayed on the default port. These
tests pin the precedence and the opt-out, for the iOS policy and the desktop one alike.
"""

from __future__ import annotations

import pytest

from artemis.devices.ios_uvc import ENV_LOCATE_URL, IOS_POLICY, ios_locate_url
from artemis.devices.uvc_hid import locate_url_from_env
from artemis.perception.locate_anything import DEFAULT_LOCATE_URL, probe_grounding

LEGACY = ENV_LOCATE_URL


@pytest.mark.parametrize(
    "env, expected",
    [
        ({}, DEFAULT_LOCATE_URL),
        ({"ARTEMIS_LOCATE_URL": "http://127.0.0.1:7862"}, "http://127.0.0.1:7862"),
        ({LEGACY: "http://127.0.0.1:7863"}, "http://127.0.0.1:7863"),
        # the neutral name wins when both are set
        (
            {"ARTEMIS_LOCATE_URL": "http://127.0.0.1:7862", LEGACY: "http://127.0.0.1:7863"},
            "http://127.0.0.1:7862",
        ),
        ({"ARTEMIS_LOCATE_URL": "off"}, ""),
        ({LEGACY: "none"}, ""),
        ({"ARTEMIS_LOCATE_URL": "0"}, ""),
        ({"ARTEMIS_LOCATE_URL": "  "}, DEFAULT_LOCATE_URL),
    ],
)
def test_the_ios_profile_accepts_the_neutral_variable(env, expected):
    assert ios_locate_url(env) == expected


def test_the_two_platforms_agree():
    """Same env in, same endpoint out: no per-platform surprise."""

    env = {"ARTEMIS_LOCATE_URL": "http://127.0.0.1:7862"}
    assert ios_locate_url(env) == locate_url_from_env(env) == "http://127.0.0.1:7862"


def test_the_ios_policy_still_resolves_through_the_shared_helper():
    assert IOS_POLICY.locate_url is ios_locate_url


def test_probe_grounding_returns_empty_for_an_unreachable_endpoint():
    # Nothing listens on port 1: the probe must answer "unknown", never raise.
    assert probe_grounding("http://127.0.0.1:1", timeout_s=0.2) == {}


def test_probe_grounding_reads_a_health_payload(monkeypatch):
    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"ok": true, "model": "GroundingPI/GroundingPI", "device": "mps:0"}'

    monkeypatch.setattr(
        "urllib.request.urlopen", lambda url, timeout: _Response(), raising=True
    )

    info = probe_grounding("http://127.0.0.1:7862")

    assert info["model"] == "GroundingPI/GroundingPI"
