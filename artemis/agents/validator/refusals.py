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

"""A refused action must change the plan, not be repeated (ADR-021 D3, partial approval).

The pre-check refusing an action is *information*: the target the model described does not
look like the target it drew the click on. The 2026-11-24 JD run refused the same search
bar seven times in seven steps, and every repeat cost a full observation plus a T3 call
(~2.9 s of model time and 820 ms of OCR) to learn the same fact again.

This ledger counts refusals **by target description across steps** and, at the threshold,
marks the action so the Operator is told plainly: stop describing it that way. It is an
orchestration judgement only — the ActionReceipt state machine is untouched, and a refused
action still never reached the device (ADR-004).
"""

from __future__ import annotations

import os
import re
from typing import Any

__all__ = [
    "ENV_ESCALATE",
    "ESCALATE_TWICE",
    "REFUSAL_THRESHOLD",
    "RefusalLedger",
    "escalate_enabled",
    "refusal_key",
]

#: ``ARTEMIS_ESCALATE_ON_REFUSAL=0`` restores "record the refusal and try it again".
ENV_ESCALATE = "ARTEMIS_ESCALATE_ON_REFUSAL"

#: Two refusals of the same description is enough: one can be a stale frame, two cannot.
REFUSAL_THRESHOLD = 2

#: The escalation reason written on the action record and read by the Operator prompt.
ESCALATE_TWICE = "precondition_refused_twice"


def escalate_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    raw = str(source.get(ENV_ESCALATE) or "").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def refusal_key(action_item: dict[str, Any]) -> str | None:
    """What "the same target" means across steps.

    The description is the whole point of the refusal ("this is not the search bar"), so
    it leads. Without one, the verb alone would collapse unrelated clicks on a screen, so
    the point is used instead — coarser, but never conflates two different targets.
    """

    if not isinstance(action_item, dict):
        return None
    action = str(action_item.get("action") or "").strip()
    description = _squash(str(action_item.get("target_description") or ""))
    if description:
        return f"{action}|{description}"
    coords = action_item.get("normalized_coordinates") or action_item.get("coordinates")
    if isinstance(coords, (list, tuple)) and len(coords) >= 2:
        return f"{action}|{int(coords[0]) // 20}x{int(coords[1]) // 20}"
    return None


class RefusalLedger:
    """Consecutive refusals per target, reset by any successful dispatch of it."""

    def __init__(self, threshold: int = REFUSAL_THRESHOLD):
        self.threshold = threshold
        self._counts: dict[str, int] = {}

    def note_refusal(self, action_item: dict[str, Any]) -> int:
        key = refusal_key(action_item)
        if key is None:
            return 0
        self._counts[key] = self._counts.get(key, 0) + 1
        return self._counts[key]

    def note_success(self, action_item: dict[str, Any]) -> None:
        key = refusal_key(action_item)
        if key is not None:
            self._counts.pop(key, None)

    def should_escalate(self, count: int, action_item: dict[str, Any]) -> bool:
        return count >= self.threshold and refusal_key(action_item) is not None

    def count(self, action_item: dict[str, Any]) -> int:
        key = refusal_key(action_item)
        return self._counts.get(key, 0) if key else 0
