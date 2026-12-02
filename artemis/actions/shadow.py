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

"""Shadow assertions on the live path: record, never block (ADR-021 phase A5).

``ARTEMIS_SHADOW_ASSERTIONS=1`` makes the Validator attach what each finished action
*should* have produced next to what actually happened. The verdicts go into the action
record as ``assertions_shadow`` — they never change ``success``, never retry, never
escalate. That constraint is the point: phase B may act on assertions only after a run
proves the shadow verdicts are worth acting on.

Frames are reused from the Validator's own before/after screenshots, so the switch costs
no extra capture; OCR runs only for ``text_appeared`` and only on the target's band.
"""

from __future__ import annotations

import base64
import os
from typing import Any, Callable

from artemis.actions.assertions import Assertion, evaluate, infer_assertions

__all__ = ["ENV_SHADOW", "enabled", "ocr_reader", "verdicts"]

ENV_SHADOW = "ARTEMIS_SHADOW_ASSERTIONS"

_TRUTHY = {"1", "true", "yes", "on"}

_ocr_cache: list[Callable[[bytes], str] | None] = []


def enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(ENV_SHADOW) or "").strip().lower() in _TRUTHY


def _ocr() -> Callable[[bytes], str] | None:
    """The OCR reader for text assertions, built once; ``None`` when unavailable."""

    if _ocr_cache:
        return _ocr_cache[0]
    reader: Callable[[bytes], str] | None = None
    try:
        from io import BytesIO

        from PIL import Image

        from artemis.perception.ocr_engine import default_ocr_engine

        engine = default_ocr_engine()
        if engine is not None:

            def reader(image: bytes) -> str:
                size = Image.open(BytesIO(image)).size
                boxes = engine.recognize(image, width=size[0], height=size[1])
                return " ".join(getattr(box, "text", "") for box in boxes)

    except Exception:  # noqa: BLE001 - a missing engine must not fail the run
        reader = None
    _ocr_cache.append(reader)
    return reader


def ocr_reader() -> Callable[[bytes], str] | None:
    """The shared OCR reader (built once); ``None`` when no engine is available."""

    return _ocr()


def _decode(frame_b64: str | None) -> bytes | None:
    if not frame_b64:
        return None
    try:
        return base64.b64decode(frame_b64)
    except (ValueError, TypeError):
        return None


def verdicts(
    action_item: dict[str, Any],
    *,
    before: bytes | None,
    after: bytes | None,
    env: dict[str, str] | None = None,
) -> list[dict[str, Any]] | None:
    """Shadow verdicts for one action, or ``None`` when the switch is off."""

    if not enabled(env):
        return None
    assertions: list[Assertion] = infer_assertions(action_item)
    if not assertions:
        return []
    reader = _ocr() if any(item.kind == "text_appeared" for item in assertions) else None
    out: list[dict[str, Any]] = []
    for assertion in assertions:
        try:
            result = evaluate(assertion, before=before, after=after, ocr=reader)
        except Exception as exc:  # noqa: BLE001 - shadow must never break the run
            out.append({"kind": assertion.kind, "ok": None, "evidence": {"error": repr(exc)}})
            continue
        out.append({"kind": result.kind, "ok": result.ok, "evidence": result.evidence})
    return out
