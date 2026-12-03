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

"""The review path for an input the readback could not confirm (ADR-022 D6).

`unknown` means the field could not be read: an input method is still composing, a dialog covers
it, the region is not a field. That is a question about *what happened on screen*, and the
repository already answers those with the `video_analyzer` subagent — so this module hands it the
question and nothing else. It never retypes, never clears, never changes a verdict; the Operator
decides what to do with the observation, which is why the default is to record the verdict and let
the Operator ask (`ARTEMIS_READBACK_ESCALATION=0`).
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

__all__ = ["ENV_ESCALATION", "ESCALATION_TIMEOUT_S", "escalation_enabled", "review_unknown"]

ENV_ESCALATION = "ARTEMIS_READBACK_ESCALATION"
#: Enough for one short clip; the caller must not wait longer than the branch it is explaining.
ESCALATION_TIMEOUT_S = 3.0
#: The observation is evidence, not prose.
MAX_OBSERVES_CHARS = 200


def escalation_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(ENV_ESCALATION) or "").strip().lower() in {"1", "true", "on", "yes"}


def _video_tool(ctx: Any):
    """The existing subagent, as a tool — the same one the Operator can call itself."""

    from artemis.tools.video_tool import get_video_analyzer_tool

    return get_video_analyzer_tool(ctx, role="diagnoser")


def _purpose(readback: dict[str, Any]) -> str:
    payload = str(readback.get("payload") or "")
    return (
        "A text input was dispatched to a field and its content could not be read back"
        f" (reason: {readback.get('reason')}). Look at the seconds right after the input and say"
        f" what the field actually contains and what state the keyboard/IME is in. Expected text:"
        f" {payload!r}. Answer in one short sentence about what you see; do not propose actions."
    )


async def review_unknown(ctx: Any, readback: dict[str, Any]) -> dict[str, Any] | None:
    """One bounded observation of an unconfirmed input, or ``None``.

    ``None`` is the fail-safe answer: no switch, not an ``unknown`` verdict, no tool, a timeout, or
    an error all mean "no escalation" — which is exactly the behaviour of the run without this
    module.
    """

    if not escalation_enabled():
        return None
    if str(readback.get("state") or "") != "unknown":
        return None
    try:
        tool = _video_tool(ctx)
    except Exception:  # noqa: BLE001 - a missing subagent must not fail an action
        return None
    started = time.monotonic()
    try:
        answer = await asyncio.wait_for(
            tool.ainvoke(
                {
                    "time_description": "the last 6 seconds, up to now",
                    "purpose": _purpose(readback),
                }
            ),
            timeout=ESCALATION_TIMEOUT_S,
        )
    except TimeoutError:
        return None
    except Exception:  # noqa: BLE001 - the observation is optional
        return None
    text = str(getattr(answer, "content", answer) or "").strip()
    if not text:
        return None
    return {
        "source": "video_analyzer",
        "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
        "observes": text[:MAX_OBSERVES_CHARS],
    }
