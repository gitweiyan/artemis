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

"""A refused target is escalated, not repeated (ADR-021 D3, partial approval)."""

from __future__ import annotations

from types import SimpleNamespace

from artemis.agents.operator.prompts import render_execution_incident
from artemis.agents.validator.refusals import (
    ENV_ESCALATE,
    ESCALATE_TWICE,
    REFUSAL_THRESHOLD,
    RefusalLedger,
    escalate_enabled,
    refusal_key,
)

SEARCH_BAR = {"action": "tap", "target_description": "京东顶部搜索输入框"}


def test_the_same_target_is_escalated_after_two_refusals():
    ledger = RefusalLedger()

    first = ledger.note_refusal(SEARCH_BAR)
    second = ledger.note_refusal(dict(SEARCH_BAR))

    assert first == 1
    assert second == REFUSAL_THRESHOLD
    assert ledger.should_escalate(second, SEARCH_BAR) is True


def test_one_refusal_alone_does_not_escalate():
    ledger = RefusalLedger()

    count = ledger.note_refusal(SEARCH_BAR)

    assert ledger.should_escalate(count, SEARCH_BAR) is False


def test_a_successful_dispatch_clears_the_count():
    ledger = RefusalLedger()
    ledger.note_refusal(SEARCH_BAR)
    ledger.note_refusal(SEARCH_BAR)

    ledger.note_success(SEARCH_BAR)

    assert ledger.count(SEARCH_BAR) == 0, "the target works again; the history is stale"


def test_two_different_targets_do_not_share_a_count():
    other = {"action": "tap", "target_description": "购物车图标"}
    ledger = RefusalLedger()

    ledger.note_refusal(SEARCH_BAR)
    ledger.note_refusal(SEARCH_BAR)
    count = ledger.note_refusal(other)

    assert count == 1
    assert ledger.should_escalate(count, other) is False


def test_targets_without_a_description_are_kept_apart_by_position():
    a = {"action": "tap", "normalized_coordinates": [100, 100]}
    b = {"action": "tap", "normalized_coordinates": [800, 900]}

    assert refusal_key(a) != refusal_key(b)


def test_whitespace_and_case_do_not_look_like_a_new_target():
    assert refusal_key({"action": "tap", "target_description": "WeChat Search"}) == refusal_key(
        {"action": "tap", "target_description": "  wechat   search "}
    )


def test_the_escalation_can_be_switched_off():
    assert escalate_enabled({}) is True
    assert escalate_enabled({ENV_ESCALATE: "0"}) is False


def test_the_operator_is_told_to_change_the_description():
    """The point of the escalation: the next plan must differ from the refused one."""

    incident = {
        "kind": "safety_net",
        "category": "target_disappeared",
        "reason": "no red dot on the crop",
        "action_description": "tap the JD search bar",
        "consecutive_failures": 2,
        "evidence": {
            "escalate": {
                "reason": ESCALATE_TWICE,
                "refusals": 2,
                "target_description": "京东顶部搜索输入框",
            }
        },
    }

    rendered = render_execution_incident(incident, [])

    assert "Escalated" in rendered
    assert "京东顶部搜索输入框" in rendered
    assert "Repeating" in rendered


def test_an_ordinary_incident_carries_no_escalation_line():
    incident = {
        "kind": "exec_error",
        "category": "no_effect",
        "reason": "screen unchanged",
        "action_description": "tap the search button",
        "evidence": {},
    }

    assert "Escalated" not in render_execution_incident(incident, [])


def test_the_refusal_is_counted_on_the_action_item(monkeypatch):
    """Wiring: the loop marks the item, and the incident carries the evidence."""

    from artemis.agents.validator import execution_loop

    monkeypatch.setenv(ENV_ESCALATE, "1")
    node = SimpleNamespace()
    item = {"action": "tap", "target_description": "京东顶部搜索输入框"}

    execution_loop._note_refusal(node, item)
    execution_loop._note_refusal(node, item)

    assert item["refusal_count"] == 2
    assert item["escalate"] is True
    assert item["escalate_reason"] == ESCALATE_TWICE


def test_the_ledger_survives_steps_on_one_node(monkeypatch):
    """Refusals arrive one per step: a per-step counter would never reach the threshold."""

    from artemis.agents.validator import execution_loop

    monkeypatch.setenv(ENV_ESCALATE, "1")
    node = SimpleNamespace()

    execution_loop._note_refusal(node, {"action": "tap", "target_description": "搜索框"})
    execution_loop._note_refusal(node, {"action": "tap", "target_description": "搜索框"})

    assert (
        execution_loop._refusal_ledger(node).count(
            {"action": "tap", "target_description": "搜索框"}
        )
        == 2
    )
