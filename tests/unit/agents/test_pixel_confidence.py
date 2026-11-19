"""Missing confidence must not be invented as a high-confidence failure (ADR-007/§7)."""

from __future__ import annotations

import asyncio
import base64
from unittest.mock import AsyncMock, patch

import pytest

from artemis.agents.validator.categories import ValidationErrorCategory


def _port():
    """The observation port the pixel gate reads its live screenshot from (ADR-017)."""

    class Port:
        async def screen_data(self):
            from types import SimpleNamespace

            return SimpleNamespace(screenshot_base64=base64.b64encode(b"live").decode())

    return Port()


def _run(verdict):
    from artemis.agents.validator import precondition_pixel

    action = {"action": "tap", "coordinates": [100, 200], "target_description": "button"}
    with (
        patch.object(
            precondition_pixel.visualization,
            "crop_and_annotate_target",
            return_value=b"crop",
        ),
        patch.object(
            precondition_pixel,
            "acomplete_structured",
            AsyncMock(return_value=verdict),
        ),
    ):
        return asyncio.run(
            precondition_pixel._run_attempt(
                _port(), object(), "prompt", b"orig", [100, 200], action, None, 1
            )
        )


def test_missing_confidence_bypasses_instead_of_claiming_a_low_or_high_failure():
    result = _run({"is_present": False, "reasoning": "cannot tell"})

    assert result is not None
    assert result[0] is True
    assert result[1] is ValidationErrorCategory.PIXEL_BYPASSED


def test_numeric_high_confidence_still_blocks_an_absent_target():
    result = _run({"is_present": False, "reasoning": "gone", "confidence": 0.9})

    assert result is not None
    assert result[0] is False
    assert result[1] is ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED


def test_a_bypassed_safety_net_is_counted_on_the_run(monkeypatch):
    """G4: a bypass the model never sees must still reach ``degradations``."""

    from types import SimpleNamespace

    from artemis.agents.validator import precondition_pixel
    from artemis.runtime import degradations

    ctx = SimpleNamespace()
    action = {"action": "tap", "coordinates": [10, 20], "target_description": "clock"}

    verdict = asyncio.run(
        precondition_pixel.validate_action_precondition_pixel(
            ctx,
            None,
            action,
            "not-base64",  # forces the crop step to fail -> bypass
            [10, 20],
            None,
            get_llm_fn=lambda *_a, **_k: object(),
        )
    )

    assert verdict[1] is ValidationErrorCategory.PIXEL_BYPASSED
    counts = degradations.log_for(ctx).summary()["failure_counts"]
    assert counts.get(degradations.PRECHECK_BYPASSED) == 1
