"""The one accessor for the composed L3 action service (ADR-017).

L2 reaches device actions only through ``ActionService.execute``; this module keeps that
lookup in a single place. The old ``ActionSession`` protocol and its ``get_action_session``
alias are gone on purpose — an alias that returns a different type is how the Validator
kept calling ``.call()``/``.screenshot_b64()`` for six days while every Pro run failed.
"""

from __future__ import annotations

from typing import Any


async def get_action_service(ctx: Any, actuator: Any = None) -> Any:
    """Return the composed L3 action service for an Agent run."""

    service = getattr(ctx, "action_service", None)
    if service is None:
        raise RuntimeError(
            "no action service is composed on this context; build a device profile first"
        )
    return service

