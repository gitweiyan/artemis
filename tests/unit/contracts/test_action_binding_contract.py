"""L2 → L3 动作绑定的契约测试（ADR-017）。

The Validator used to call ``session.call()``/``session.screenshot_b64()`` on an object
that had been silently swapped for ``ActionService``; the fake in the unit tests kept the
old shape so nothing failed. These tests bind the *real* service behind the Validator and
pin the one entry point, so an alias or a second API cannot come back unnoticed.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

import artemis.actions.session as session_module
from artemis.actions.results import ToolExecutionResult
from artemis.actions.service import ActionService
from artemis.agents.validator.action_execution import exec_action
from artemis.core.action_port import ActionDispatchResult
from artemis.core.action_types import ActionResult
from artemis.core.actions import ActionReceipt, ActionState, ActionCommand


class FakeActionPort:
    """A dispatch port that records the command instead of touching a device."""

    def __init__(self, *, ok: bool = True):
        self.commands: list[ActionCommand] = []
        self.ok = ok
        self.closed = False

    @property
    def action_tool_names(self) -> frozenset[str]:
        return frozenset({"click", "long_press", "swipe", "input_text", "press_key", "launch_app"})

    async def dispatch(self, command: ActionCommand) -> ActionDispatchResult:
        self.commands.append(command)
        receipt = ActionReceipt(
            action_id=command.command_id,
            intent_id=command.intent_id,
            command_id=command.command_id,
            attempt=command.attempt,
            adapter_id=command.adapter_id,
            state=ActionState.ADAPTER_ACKNOWLEDGED,
            dispatched_at=time.time(),
            acknowledged_at=time.time(),
        )
        result = (
            ActionResult.success(command.adapter_id, "Tapped.", metrics={"error_px": 0.0})
            if self.ok
            else ActionResult.failure(
                command.adapter_id, "refused", incident="no_effect", metrics={"error_px": 0.0}
            )
        )
        return ActionDispatchResult(receipt=receipt, result=result)

    async def observe(self, settle_ms: int = 400, include_image: bool = False):
        return SimpleNamespace(ok=False, screenshot_path=None, elements_text=None)

    async def close(self) -> None:
        self.closed = True


def _ctx() -> SimpleNamespace:
    return SimpleNamespace(
        device=SimpleNamespace(device_width=1080, device_height=2400, device_id="rig"),
        observation_port=None,
        data_engine=None,
    )


def test_the_action_service_exposes_exactly_one_entry_point():
    """A second shape (``call``/``screenshot_b64``) is how the drift stayed hidden."""

    public = {name for name in dir(ActionService) if not name.startswith("_")}

    assert "execute" in public
    assert not {"call", "screenshot_b64", "ui_hierarchy", "started"} & public


def test_the_alias_module_no_longer_offers_a_session_shape():
    assert not hasattr(session_module, "get_action_session")
    assert not hasattr(session_module, "ActionSession")
    assert callable(session_module.get_action_service)


@pytest.mark.asyncio
async def test_the_validator_dispatches_an_action_command_through_the_real_service():
    port = FakeActionPort()
    service = ActionService(_ctx(), port)
    action_item = {
        "action": "tap",
        "normalized_coordinates": [500, 500],
        "coordinates": [540, 1200],
        "target_description": "the confirm button",
    }

    ok, error = await exec_action(_ctx(), service, action_item)

    assert (ok, error) == (True, "")
    assert [command.adapter_id for command in port.commands] == ["click"]
    assert port.commands[0].parameters["target"] == [500, 500]
    assert action_item["action_state"] == "adapter_acknowledged"
    assert action_item["action_receipt"]["adapter_id"] == "click"


@pytest.mark.asyncio
async def test_a_refused_dispatch_surfaces_the_message_and_the_incident():
    port = FakeActionPort(ok=False)
    service = ActionService(_ctx(), port)
    action_item = {
        "action": "tap",
        "normalized_coordinates": [500, 500],
        "target_description": "the confirm button",
    }

    ok, message = await exec_action(_ctx(), service, action_item)

    assert ok is False
    assert message == "refused"
    assert action_item["action_metrics"]["error_px"] == 0.0


def test_the_service_returns_tool_execution_results_not_action_results():
    """The Validator reads ``status``/``text_summary``/``metadata`` — not ``.ok``."""

    port = FakeActionPort()
    service = ActionService(_ctx(), port)

    result = asyncio.run(
        service.execute(
            "click", {"target": [500, 500], "target_description": "the button"}, "call-1", None
        )
    )

    assert isinstance(result, ToolExecutionResult)
    assert result.status == "success"
    assert result.metadata["action_receipt"]["adapter_id"] == "click"
