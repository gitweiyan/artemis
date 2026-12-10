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

"""ValidatorNode tests over the in-process unified action session.

The Validator no longer spawns a stdio MCP subprocess; it calls a shared
``ActionSession`` whose device actions return structured ``ActionResult`` objects.
``FakeActionSession`` below stands in for it: ``action_handler`` decides each
action's ``(ok, message)``, ``screenshot`` feeds the polling loop, and ``hierarchy``
feeds the safety-net XML validation.
"""

import asyncio
import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from langchain_core.messages import AIMessage
import pytest

from artemis.agents.validator.categories import ValidationErrorCategory
from artemis.agents.validator.validator import ValidatorNode
from artemis.context import ArtemisContext
from artemis.mcp.action_types import ActionCode, ActionResult
from artemis.actions.results import ToolExecutionResult


class DummyState:
    def __init__(
        self,
        structured_decisions,
        current_step_id=None,
        latest_screenshot=None,
        open_incident=None,
    ):
        self.structured_decisions = structured_decisions
        self.current_step_id = current_step_id
        self.latest_screenshot = latest_screenshot
        self.open_incident = open_incident


class FakeActionService:
    """Test double for the L3 ``ActionService`` (ADR-017): one entry, ``execute``."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        # (name, args) -> (ok, message)
        self.action_handler = lambda name, args: (True, "")
        self.metrics: dict | None = None
        self.incident: str | None = None

    action_tool_names = frozenset()

    async def execute(self, name, args, tool_call_id="", state=None, *, index_elements=None):
        self.calls.append((name, args))
        ok, msg = self.action_handler(name, args)
        metadata: dict = {}
        if self.metrics:
            metadata["action_metrics"] = self.metrics
        if self.incident:
            metadata["incident"] = self.incident
        return ToolExecutionResult(
            tool_call_id=tool_call_id or "test-call",
            tool_name=name,
            status="success" if ok else "error",
            text_summary=msg,
            metadata=metadata,
        )

    async def close(self):
        pass

    def calls_for(self, name: str) -> list[dict]:
        return [args for n, args in self.calls if n == name]


class FakeObservationPort:
    """The observation authority the Validator reads screenshots and trees from."""

    def __init__(self):
        self.screenshot = "ZHVtbXlfZGF0YQ=="  # b64("dummy_data")
        self.hierarchy: list | Exception = []
        self.screens = 0

    async def screen_data(self):
        self.screens += 1
        if isinstance(self.screenshot, Exception):
            raise self.screenshot
        if isinstance(self.hierarchy, Exception):
            raise self.hierarchy
        return SimpleNamespace(
            screenshot_base64=self.screenshot,
            ui_elements=self.hierarchy,
        )

    async def observe(self, settle_ms: int = 400, ocr_results=None):
        return (
            SimpleNamespace(
                ok=True,
                screenshot_path=None,
                elements_text=None,
                hierarchy_ok=False,
                elements=[],
                image=None,
            ),
            None,
        )


@pytest.fixture
def mock_context(tmp_path):
    ctx = Mock(spec=ArtemisContext)
    ctx.llm_config = Mock()
    ctx.data_engine = Mock()
    ctx.data_engine.base_dir = tmp_path
    ctx.data_engine.get_relative_time.return_value = 1.0
    ctx.device = Mock()
    ctx.device.device_width = 1080
    ctx.device.device_height = 2400
    ctx.observation_port = FakeObservationPort()
    return ctx


@pytest.fixture
def temp_screenshot(tmp_path):
    p = tmp_path / "screenshot.png"
    p.write_bytes(b"dummy_data")
    return str(p)


@pytest.fixture
def mock_mcp():
    fake = FakeActionService()

    async def _get_service(ctx, actuator=None):
        return fake

    with patch("artemis.agents.validator.validator.get_action_service", _get_service):
        yield fake


@pytest.mark.asyncio
async def test_validator_success(mock_mcp, mock_context, temp_screenshot):
    """Test that ValidatorNode executes actions successfully."""
    decisions = json.dumps([{"action": "tap", "coordinates": [105, 205]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    with patch("artemis.utils.image_diff.check_ui_change", return_value=True):
        node = ValidatorNode(mock_context)
        result = await node(state)

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert "execution" in report
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "tap"
    assert "attempts" not in report["execution"][0]
    # The Operator's tap verb was translated to the canonical click tool.
    assert len(mock_mcp.calls_for("click")) == 1


# NOTE: upstream's test_failed_mcp_handshake_exits_contexts_and_disables_child_awake_policy
# guarded the stdio-subprocess handshake teardown, machinery this migration removed
# entirely. Its hazard class (leaked AnyIO cancel scopes) is now pinned by
# tests/unit/mcp/test_action_session.py against the in-process ActionSession.


@pytest.mark.asyncio
async def test_validator_exec_error_opens_incident(mock_mcp, mock_context, temp_screenshot):
    """A vetted single action that the device rejects is retried once, then an
    execution incident is opened for the Operator (no repair agent)."""
    mock_mcp.action_handler = lambda name, args: (
        (False, "Error: Element not found") if name == "click" else (True, "")
    )

    decisions = json.dumps([{"action": "tap", "coordinates": [105, 205]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)
    with patch("artemis.utils.image_diff.check_ui_change", return_value=False):
        result = await node(state)

    report = result["last_execution_result"]
    assert report["status"] == "failed"
    assert report["burst"] is False
    assert len(report["execution"]) == 1
    assert report["execution"][0]["attempts"] == [
        "Error: Element not found",
        "Error: Element not found",
    ]
    assert "repair" not in report["execution"][0]

    incident = report["incident"]
    assert incident["kind"] == "exec_error"
    assert incident["category"] == "general"
    assert incident["reason"] == "Error: Element not found"
    assert incident["consecutive_failures"] == 1
    assert incident["burst_size"] == 1
    # The Operator reads the incident: the pixel target [105, 205] is rendered
    # in its own 0-1000 space (1080x2400 frame).
    assert incident["action_description"] == "Tapped element at [97, 85]"
    # The same record rides in graph state for the Operator prompt.
    assert result["open_incident"] == incident


@pytest.mark.asyncio
async def test_validator_burst_skips_safety_net_and_aborts_on_first_failure(
    mock_mcp, mock_context, temp_screenshot
):
    """Two or more actions form a fast-action burst: no precondition gate, a
    single dispatch per member, and the first failure aborts the rest."""
    calls = []

    def handler(name, args):
        calls.append(name)
        if name == "click" and len([c for c in calls if c == "click"]) == 2:
            return False, "Error: tap rejected"
        return True, ""

    mock_mcp.action_handler = handler

    decisions = json.dumps(
        [
            {"action": "tap", "coordinates": [105, 205]},
            {"action": "tap", "coordinates": [205, 305]},
            {"action": "press_key", "keycode": "BACK"},
        ]
    )
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)
    with (
        patch(
            "artemis.agents.validator.execution_loop._run_precondition_gate",
            new_callable=AsyncMock,
        ) as mock_gate,
        patch("artemis.utils.image_diff.check_ui_change", return_value=False),
    ):
        result = await node(state)

    mock_gate.assert_not_called()

    report = result["last_execution_result"]
    assert report["burst"] is True
    assert report["status"] == "failed"
    assert len(report["execution"]) == 3
    # First member executed cleanly.
    assert "attempts" not in report["execution"][0]
    # Second member failed after exactly one dispatch (bursts never retry).
    assert report["execution"][1]["attempts"] == ["Error: tap rejected"]
    # Third member never fired.
    assert report["execution"][2]["attempts"] == ["Skipped (burst aborted)"]
    assert len(mock_mcp.calls_for("click")) == 2
    assert mock_mcp.calls_for("press_key") == []

    incident = report["incident"]
    assert incident["kind"] == "exec_error"
    assert incident["action_index"] == 1
    assert incident["burst_size"] == 3
    assert result["open_incident"] == incident


@pytest.mark.asyncio
async def test_validator_burst_success_executes_every_member(
    mock_mcp, mock_context, temp_screenshot
):
    decisions = json.dumps(
        [
            {"action": "tap", "coordinates": [105, 205]},
            {"action": "wait_for_delay", "time_in_ms": 1},
            {"action": "tap", "coordinates": [205, 305]},
        ]
    )
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)
    with patch("artemis.utils.image_diff.check_ui_change", return_value=True):
        result = await node(state)

    report = result["last_execution_result"]
    assert report["status"] == "dispatched"
    assert report["burst"] is True
    assert report["incident"] is None
    assert result["open_incident"] is None
    assert result["last_closed_incident"] is None
    assert len(mock_mcp.calls_for("click")) == 2


@pytest.mark.asyncio
async def test_validator_success_closes_open_incident(mock_mcp, mock_context, temp_screenshot):
    """A successful turn closes whatever incident was still open."""
    previous = {
        "kind": "safety_net",
        "category": "target_disappeared",
        "reason": "gone",
        "action": {"action": "tap"},
        "action_description": "Tapped element",
        "consecutive_failures": 2,
    }
    decisions = json.dumps([{"action": "tap", "coordinates": [105, 205]}])
    state = DummyState(
        structured_decisions=decisions,
        latest_screenshot=temp_screenshot,
        open_incident=previous,
    )

    node = ValidatorNode(mock_context)
    with patch("artemis.utils.image_diff.check_ui_change", return_value=True):
        result = await node(state)

    assert result["last_execution_result"]["status"] == "dispatched"
    assert result["open_incident"] is None
    # The closed record is handed over once so the Operator settles the intent.
    assert result["last_closed_incident"]["kind"] == "safety_net"
    assert "closed_at_step" in result["last_closed_incident"]


@pytest.mark.asyncio
async def test_validator_consecutive_failures_escalate_incident(
    mock_mcp, mock_context, temp_screenshot
):
    """Failing again while an incident is open continues its failure count."""
    previous = {
        "kind": "exec_error",
        "category": "general",
        "reason": "Error: Element not found",
        "action": {"action": "tap"},
        "action_description": "Tapped element",
        "consecutive_failures": 2,
    }
    mock_mcp.action_handler = lambda name, args: (False, "Error: Element not found")
    decisions = json.dumps([{"action": "tap", "coordinates": [105, 205]}])
    state = DummyState(
        structured_decisions=decisions,
        latest_screenshot=temp_screenshot,
        open_incident=previous,
    )

    node = ValidatorNode(mock_context)
    with patch("artemis.utils.image_diff.check_ui_change", return_value=False):
        result = await node(state)

    assert result["open_incident"]["consecutive_failures"] == 3


@pytest.mark.asyncio
async def test_validator_wait_for_delay(mock_mcp, mock_context, temp_screenshot):
    """Test that wait_for_delay executes successfully."""
    decisions = json.dumps([{"action": "wait_for_delay", "time_in_ms": 10}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    with patch("artemis.utils.image_diff.check_ui_change", return_value=False):
        node = ValidatorNode(mock_context)
        result = await node(state)

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert "execution" in report
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "wait_for_delay"
    # wait_for_delay is a pure client-side sleep, never a session call.
    assert mock_mcp.calls_for("wait_for_delay") == []


@pytest.mark.asyncio
async def test_validator_focus_and_clear_text_no_ui_change(mock_mcp, mock_context, temp_screenshot):
    """Test that focus_and_clear_text executes successfully even if no UI change is detected."""
    decisions = json.dumps([{"action": "focus_and_clear_text", "coordinates": [400, 500]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    with patch("artemis.utils.image_diff.check_ui_change", return_value=False):
        node = ValidatorNode(mock_context)
        result = await node(state)

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert "execution" in report
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "focus_and_clear_text"
    assert len(mock_mcp.calls_for("focus_and_clear_text")) == 1


@pytest.mark.asyncio
async def test_validator_silent_failure_treated_as_success(mock_mcp, mock_context, temp_screenshot):
    """Test that silent failure (exec succeeds but no UI change) is treated as
    success and does not open an execution incident.
    """
    decisions = json.dumps([{"action": "tap", "coordinates": [105, 205]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)

    with (
        patch("artemis.agents.validator.validator.VALIDATOR_POLL_TIMEOUT", 0.1),
        patch("artemis.agents.validator.validator.VALIDATOR_POLL_INTERVAL", 0.01),
        patch("artemis.utils.image_diff.check_ui_change", return_value=False),  # No UI change
    ):
        result = await node(state)

    # No incident is opened for a silent (no-UI-change) success.
    assert result["open_incident"] is None

    # Assert the action is considered executed successfully
    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert "execution" in report
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "tap"
    assert "attempts" not in report["execution"][0]


@pytest.mark.asyncio
async def test_validator_burst_first_member_failure_marks_rest_skipped(
    mock_mcp, mock_context, temp_screenshot
):
    mock_mcp.action_handler = lambda name, args: (False, "Error: Connection lost")

    decisions = json.dumps(
        [
            {"action": "tap", "coordinates": [100, 200]},
            {"action": "press_key", "keycode": "ENTER"},
        ]
    )
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)
    with patch("artemis.utils.image_diff.check_ui_change", return_value=False):
        result = await node(state)

    report = result["last_execution_result"]
    assert len(report["execution"]) == 2
    assert report["execution"][0]["action"] == "tap"
    # A burst member is dispatched exactly once.
    assert report["execution"][0]["attempts"] == ["Error: Connection lost"]
    assert "repair" not in report["execution"][0]
    assert report["execution"][1]["action"] == "press_key"
    assert report["execution"][1]["attempts"] == ["Skipped (burst aborted)"]
    assert report["incident"]["action_index"] == 0
    assert report["incident"]["burst_size"] == 2


@pytest.mark.asyncio
async def test_validator_pre_execution_validation_opens_incident(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that pre-execution validation fails when the element changes, and the
    interception is handed to the Operator as an execution incident.
    """
    mock_context.observation_port.hierarchy = [
        {
            "text": "Sign Up",
            "bounds": "[100,200][300,300]",
            "resource-id": "btn_signup",
        }
    ]

    decisions = json.dumps(
        [
            {
                "action": "tap",
                "coordinates": [200, 250],
                "target_text": "Login",
                "target_bounds": [100, 200, 300, 300],
                "target_resource_id": "btn_login",
            }
        ]
    )

    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with (
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
        patch.object(
            ValidatorNode,
            "_validate_action_precondition_pixel",
            new_callable=AsyncMock,
        ) as mock_pixel,
    ):
        mock_pixel.return_value = (
            False,
            ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED,
            "Pixel check failed",
        )
        result = await node(state)

    incident = result["last_execution_result"]["incident"]
    assert "Pre-execution validation failed" in incident["reason"]
    assert "Login" in incident["reason"]
    assert incident["category"] == ValidationErrorCategory.TARGET_OCCUPIED.value

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "tap"
    assert "Pre-execution validation failed" in report["execution"][0]["attempts"][0]
    assert report["incident"]["kind"] == "safety_net"
    assert report["status"] == "failed"


@pytest.mark.asyncio
async def test_validator_pre_execution_validation_self_healing(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that pre-execution validation succeeds and self-heals when element shifts slightly."""
    mock_context.observation_port.hierarchy = [
        {
            "text": "Login",
            "bounds": "[100,220][300,320]",
            "resource-id": "btn_login",
        }
    ]

    decisions = json.dumps(
        [
            {
                "action": "tap",
                "coordinates": [200, 250],
                "target_text": "Login",
                "target_bounds": [100, 200, 300, 300],
                "target_resource_id": "btn_login",
            }
        ]
    )

    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with patch("artemis.utils.image_diff.check_ui_change", return_value=True):
        result = await node(state)

    # Center of [100, 220][300, 320] is pixel [200, 270]; the healed coordinates
    # travel to the canonical click tool normalized to 0-1000 on a 1080x2400 screen:
    # round(200 * 1000 / 1080) = 185, round(270 * 1000 / 2400) = 112.
    clicks = mock_mcp.calls_for("click")
    assert len(clicks) == 1
    assert clicks[0]["target"] == [185, 112]


@pytest.mark.asyncio
async def test_validator_pre_execution_validation_anonymous_occupant(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that pre-execution validation correctly flags TARGET_OCCUPIED
    when coordinates are blocked by an anonymous clickable view.
    """
    # The live screen contains an anonymous clickable view covering
    # target coordinates [200, 250]
    mock_context.observation_port.hierarchy = [
        {
            "text": "",
            "bounds": "[150,200][250,300]",
            "clickable": True,
            "resource-id": "",
        }
    ]

    decisions = json.dumps(
        [
            {
                "action": "tap",
                "coordinates": [200, 250],
                "target_text": "Login",
                "target_bounds": [100, 200, 300, 300],
                "target_resource_id": "btn_login",
            }
        ]
    )

    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with (
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
        patch.object(
            ValidatorNode,
            "_validate_action_precondition_pixel",
            new_callable=AsyncMock,
        ) as mock_pixel,
    ):
        mock_pixel.return_value = (
            False,
            ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED,
            "Pixel check failed",
        )
        result = await node(state)

    # Assert that the validator correctly classified this as TARGET_OCCUPIED
    # (due to the clickable anonymous view blocking the click)
    incident = result["last_execution_result"]["incident"]
    assert incident["category"] == ValidationErrorCategory.TARGET_OCCUPIED.value
    assert (
        "occupied/intercepted by a different element: interactive anonymous element"
        in incident["reason"]
    )


@pytest.mark.asyncio
async def test_validator_pixel_validation_success(mock_mcp, mock_context, temp_screenshot):
    """Test that the pixel safety net succeeds when Gemini reports target is present."""
    decisions = json.dumps([{"action": "tap", "coordinates": [100, 200]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    mock_agent_cfg = Mock()
    mock_agent_cfg.provider = "google"
    mock_agent_cfg.model = "gemini-3.5-flash-lite"
    mock_context.llm_config.get_agent.return_value = mock_agent_cfg

    mock_response = Mock()
    mock_response.text = json.dumps(
        {
            "is_present": True,
            "reason": "Button is clearly visible and clickable.",
            "confidence": 0.95,
        }
    )

    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value=AIMessage(content=mock_response.text))

    # Mock crop and draw helpers to return dummy bytes
    with (
        patch(
            "artemis.utils.visualization.crop_and_annotate_target",
            return_value=b"dummy_bytes",
        ),
        patch("artemis.agents.validator.validator.get_llm", return_value=mock_llm),
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
    ):
        node = ValidatorNode(mock_context)
        result = await node(state)

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert len(report["execution"]) == 1
    assert "attempts" not in report["execution"][0]


@pytest.mark.asyncio
async def test_validator_pixel_validation_failure(mock_mcp, mock_context, temp_screenshot):
    """Test that the pixel safety net fails and opens an execution incident
    when Gemini reports target is missing.
    """
    decisions = json.dumps([{"action": "tap", "coordinates": [100, 200]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    mock_agent_cfg = Mock()
    mock_agent_cfg.provider = "google"
    mock_agent_cfg.model = "gemini-3.5-flash-lite"
    mock_context.llm_config.get_agent.return_value = mock_agent_cfg

    mock_response = Mock()
    mock_response.text = json.dumps(
        {
            "is_present": False,
            "reason": "The button has completely disappeared from the screen.",
            "confidence": 0.90,
        }
    )

    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(return_value=AIMessage(content=mock_response.text))

    with (
        patch(
            "artemis.utils.visualization.crop_and_annotate_target",
            return_value=b"dummy_bytes",
        ),
        patch("artemis.agents.validator.validator.get_llm", return_value=mock_llm),
        patch("artemis.utils.image_diff.check_ui_change", return_value=False),
    ):
        node = ValidatorNode(mock_context)
        result = await node(state)

    incident = result["last_execution_result"]["incident"]
    assert "Pixel-level validation failed" in incident["reason"]
    assert incident["category"] == ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED.value


@pytest.mark.asyncio
async def test_validator_launch_app_routes_through_manage_app(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that a launch_app action item routes to the canonical manage_app tool.

    Package resolution (find_package with use_fallback=False) now happens inside the
    actuator's manage_app implementation and is covered by the failure-analyzer tool
    tests; the Validator's contract is the translation and single dispatch.
    """
    decisions = json.dumps([{"action": "launch_app", "app_name": "My App"}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    with patch("artemis.utils.image_diff.check_ui_change", return_value=True):
        node = ValidatorNode(mock_context)
        result = await node(state)

    manage_calls = mock_mcp.calls_for("manage_app")
    assert manage_calls == [{"action": "launch", "app_name": "My App"}]
    assert "last_execution_result" in result


@pytest.mark.asyncio
async def test_validator_launch_app_failure_no_retry(mock_mcp, mock_context, temp_screenshot):
    """Test that ValidatorNode does NOT retry launch_app action on failure."""
    mock_mcp.action_handler = lambda name, args: (
        (False, "Error: Force close") if name == "manage_app" else (True, "")
    )

    decisions = json.dumps([{"action": "launch_app", "app_name": "My App"}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    with (
        patch("artemis.agents.validator.validator.VALIDATOR_POLL_TIMEOUT", 0.05),
        patch("artemis.agents.validator.validator.VALIDATOR_POLL_INTERVAL", 0.01),
        patch("artemis.utils.image_diff.check_ui_change", return_value=False),
    ):
        node = ValidatorNode(mock_context)
        result = await node(state)

    # launch_app allows a single attempt -- no validator-level retry.
    assert len(mock_mcp.calls_for("manage_app")) == 1

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "launch_app"
    assert report["execution"][0]["attempts"] == ["Error: Force close"]


@pytest.mark.asyncio
async def test_validator_pre_execution_validation_disappeared_not_shifted(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that a disappeared small button matching text in a giant container
    is classified as TARGET_DISAPPEARED, not TARGET_SHIFTED.
    """
    # Live hierarchy only contains a giant background/container
    # containing the text "Sign Up"
    mock_context.observation_port.hierarchy = [
        {
            "text": "Sign Up",
            "bounds": "[0,0][1080,2400]",
            "resource-id": "root_container",
        }
    ]

    decisions = json.dumps(
        [
            {
                "action": "tap",
                "coordinates": [200, 250],
                "target_text": "Sign Up",
                "target_bounds": [100, 200, 300, 300],
                "target_resource_id": "btn_signup",
            }
        ]
    )

    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with (
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
        patch.object(
            ValidatorNode,
            "_validate_action_precondition_pixel",
            new_callable=AsyncMock,
        ) as mock_pixel,
    ):
        mock_pixel.return_value = (
            False,
            ValidationErrorCategory.PIXEL_TARGET_DISAPPEARED,
            "Pixel check failed",
        )
        result = await node(state)

    # Assert that the validator correctly classified this as TARGET_DISAPPEARED
    # (since size mismatch prevents shift matching)
    incident = result["last_execution_result"]["incident"]
    assert incident["category"] == ValidationErrorCategory.TARGET_DISAPPEARED.value


@pytest.mark.asyncio
async def test_validator_pre_execution_validation_ocr_direct_to_pixel(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that OCR-derived elements bypass XML validation and
    directly use pixel-based validation.
    """
    decisions = json.dumps(
        [
            {
                "action": "tap",
                "coordinates": [200, 250],
                "target_text": "Login",
                "target_bounds": [100, 200, 300, 300],
                "target_class": "android.view.View [OCR]",
            }
        ]
    )

    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with (
        patch.object(
            ValidatorNode,
            "_validate_action_precondition",
            new_callable=AsyncMock,
        ) as mock_xml,
        patch.object(
            ValidatorNode,
            "_validate_action_precondition_pixel",
            new_callable=AsyncMock,
        ) as mock_pixel,
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
    ):
        mock_pixel.return_value = (True, ValidationErrorCategory.NONE, "")

        result = await node(state)

    # Assert XML validation was NOT called
    mock_xml.assert_not_called()
    # Assert Pixel validation WAS called
    mock_pixel.assert_called_once()

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert report["status"] == "dispatched"


@pytest.mark.asyncio
async def test_validator_pre_execution_xml_failure_not_overridden_when_pixel_bypassed(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that when XML validation fails AND Pixel validation is bypassed
    (PIXEL_BYPASSED), the XML failure is NOT overridden.
    """
    mock_context.observation_port.hierarchy = [
        {
            "text": "Sign Up",
            "bounds": "[100,200][300,300]",
            "resource-id": "btn_signup",
        }
    ]

    decisions = json.dumps(
        [
            {
                "action": "tap",
                "coordinates": [200, 250],
                "target_text": "Login",
                "target_bounds": [100, 200, 300, 300],
                "target_resource_id": "btn_login",
            }
        ]
    )

    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with (
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
        patch.object(
            ValidatorNode,
            "_validate_action_precondition_pixel",
            new_callable=AsyncMock,
        ) as mock_pixel,
    ):
        # Pixel check was bypassed due to VLM error or low confidence
        mock_pixel.return_value = (
            True,
            ValidationErrorCategory.PIXEL_BYPASSED,
            "",
        )
        result = await node(state)

    # An incident SHOULD be opened because XML validation failed
    # and PIXEL_BYPASSED did not override it
    incident = result["last_execution_result"]["incident"]
    assert "Pre-execution validation failed" in incident["reason"]


@pytest.mark.asyncio
async def test_validator_failure_screenshot_mcp_error_handled_safely(
    mock_mcp, mock_context, temp_screenshot
):
    """Test that when take_screenshot fails on the session, the ValidatorNode does
    not crash -- the failure screenshot is simply absent.
    """
    mock_context.observation_port.screenshot = RuntimeError("Error: ADB connection lost")
    mock_mcp.action_handler = lambda name, args: (
        (False, "Error: Target not found") if name == "click" else (True, "")
    )

    decisions = json.dumps([{"action": "tap", "coordinates": [105, 205]}])
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)
    node = ValidatorNode(mock_context)

    with (
        patch("artemis.utils.image_diff.check_ui_change", return_value=False),
    ):
        result = await node(state)

    assert "last_execution_result" in result
    report = result["last_execution_result"]
    assert report["status"] == "failed"
    assert len(report["execution"]) == 1
    assert report["execution"][0]["action"] == "tap"


# --- Structured driver incidents (iOS UVC + HID) -------------------------------------


@pytest.mark.asyncio
async def test_exec_action_records_a_driver_incident():
    """A driver that knows why a tap failed returns a structured incident (ADR-017)."""
    from artemis.agents.validator.action_execution import exec_action, incident_category

    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=name,
                status="error",
                text_summary="Tap failed: pointer not detected before click; refusing to click",
                metadata={"incident": "pointer_missing"},
            )

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    action_item = {
        "action": "tap",
        "normalized_coordinates": [500, 500],
        "coordinates": [540, 1200],
    }

    ok, error = await exec_action(ctx, _Service(), action_item)

    assert ok is False
    assert "Tap failed" in error
    assert action_item["incident"] == "pointer_missing"
    assert action_item["action_result"] == {
        "ok": False,
        "action": "click",
        "incident": "pointer_missing",
        "detail": "Tap failed: pointer not detected before click; refusing to click",
        "metrics": None,
    }
    assert incident_category("pointer_missing") is ValidationErrorCategory.POINTER_MISSING
    assert incident_category("pointer_not_centered") is (
        ValidationErrorCategory.POINTER_NOT_CENTERED
    )
    assert incident_category("no_effect") is ValidationErrorCategory.NO_EFFECT
    assert incident_category("screen_changed") is ValidationErrorCategory.SCREEN_CHANGED
    assert incident_category("something_new") is ValidationErrorCategory.GENERAL
    assert incident_category(None) is ValidationErrorCategory.GENERAL


@pytest.mark.asyncio
async def test_exec_action_leaves_android_results_untouched():
    from artemis.agents.validator.action_execution import exec_action

    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=name,
                status="success",
                text_summary="Tapped.",
            )

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    action_item = {"action": "tap", "normalized_coordinates": [500, 500]}

    ok, _error = await exec_action(ctx, _Service(), action_item)

    assert ok is True
    assert "incident" not in action_item
    assert "action_result" not in action_item


def test_capture_failures_map_to_their_own_categories():
    from artemis.agents.validator.action_execution import incident_category
    from artemis.agents.validator.categories import ValidationErrorCategory

    assert incident_category("uvc_no_signal") is ValidationErrorCategory.UVC_NO_SIGNAL
    assert incident_category("uvc_decode_error") is ValidationErrorCategory.UVC_NO_SIGNAL
    assert incident_category("capture_timeout") is ValidationErrorCategory.CAPTURE_TIMEOUT
    assert incident_category("stale_frame") is ValidationErrorCategory.STALE_FRAME


@pytest.mark.asyncio
async def test_exec_action_records_the_driver_metrics():
    """Telemetry: the pointer evidence rides on the action item for the trace."""
    from artemis.agents.validator.action_execution import exec_action

    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=name,
                status="error",
                text_summary="Error executing click: Tap failed at (540, 1200)",
                metadata={
                    "incident": "pointer_missing",
                    "action_metrics": {"target_x": 540.0, "error_px": 12.5, "frame_age_s": 0.9},
                },
            )

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    action_item = {"action": "tap", "normalized_coordinates": [500, 500]}

    await exec_action(ctx, _Service(), action_item)

    assert action_item["action_metrics"]["error_px"] == 12.5
    assert action_item["action_result"]["metrics"]["target_x"] == 540.0


# --- ADR-020: a burst must notice when an earlier member changed the frontmost app ----


def _window_extension(port):
    from artemis.core.capabilities import (
        CapabilityDeclaration,
        CapabilityId,
        CapabilityManifest,
    )
    from artemis.core.platform_extension import PlatformExtension

    return PlatformExtension(
        extension_id="test.window",
        platform_family="test",
        capabilities=CapabilityManifest(
            adapter_id="test.window",
            adapter_version="1",
            declarations=(CapabilityDeclaration(CapabilityId.WINDOW_INSPECT),),
        ),
        window_inspect=port,
    )


class _ScriptedWindowInspect:
    def __init__(self, *apps):
        self.apps = list(apps)
        self.reads = 0

    def foreground(self):
        app = self.apps[min(self.reads, len(self.apps) - 1)]
        self.reads += 1
        return app


_SAFARI = None
_TERMINAL = None


def _foreground_pair():
    from artemis.core.window import ForegroundApp

    safari = ForegroundApp(
        app_id="com.apple.Safari", name="Safari", family="browser", bounds=(272, 37, 963, 833)
    )
    terminal = ForegroundApp(
        app_id="com.apple.Terminal", name="Terminal", family="terminal", bounds=(0, 26, 1000, 1000)
    )
    return safari, terminal


@pytest.mark.asyncio
async def test_a_burst_aborts_when_an_earlier_member_changes_the_frontmost_app(
    mock_mcp, mock_context, temp_screenshot
):
    """2026-11-19: the first click raised the full-screen Terminal over Safari; the
    remaining actions were planned against a screen that no longer existed."""

    safari, terminal = _foreground_pair()
    mock_context.device_session = SimpleNamespace(
        adapter_state={
            "platform_extension": _window_extension(_ScriptedWindowInspect(safari, terminal))
        }
    )
    decisions = json.dumps(
        [
            {"action": "tap", "coordinates": [173, 54], "target_description": "Safari 地址栏"},
            {"action": "focus_and_input_text", "coordinates": [495, 49], "text": "https://x"},
            {"action": "press_key", "keycode": "KEYCODE_ENTER"},
        ]
    )
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)
    with (
        patch(
            "artemis.agents.validator.execution_loop._run_precondition_gate",
            new_callable=AsyncMock,
        ),
        patch("artemis.utils.image_diff.check_ui_change", return_value=True),
    ):
        result = await node(state)

    report = result["last_execution_result"]
    assert report["burst"] is True
    assert "Terminal" in report["burst_aborted"]
    assert len(report["execution"]) == 3
    assert report["execution"][1]["attempts"] == [
        f"Skipped (burst aborted): {report['burst_aborted']}"
    ]
    assert mock_mcp.calls_for("input_text") == []
    assert mock_mcp.calls_for("press_key") == []


@pytest.mark.asyncio
async def test_a_burst_runs_to_completion_when_the_frontmost_app_is_stable(
    mock_mcp, mock_context, temp_screenshot
):
    safari, _ = _foreground_pair()
    mock_context.device_session = SimpleNamespace(
        adapter_state={"platform_extension": _window_extension(_ScriptedWindowInspect(safari))}
    )
    decisions = json.dumps(
        [
            {"action": "tap", "coordinates": [105, 205]},
            {"action": "tap", "coordinates": [205, 305]},
        ]
    )
    state = DummyState(structured_decisions=decisions, latest_screenshot=temp_screenshot)

    node = ValidatorNode(mock_context)
    with patch("artemis.utils.image_diff.check_ui_change", return_value=True):
        result = await node(state)

    report = result["last_execution_result"]
    assert report["burst_aborted"] is None
    assert len(mock_mcp.calls_for("click")) == 2


# --- ADR-021 A6: the shadow layer only judges frames it can trust --------------------


def test_the_shadow_layer_drops_a_frame_from_before_the_action(tmp_path, monkeypatch):
    from artemis.agents.validator.execution_loop import _shadow_frame

    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "1")
    image = tmp_path / "old.jpg"
    image.write_bytes(b"stale")
    state = SimpleNamespace(latest_screenshot=str(image))

    assert _shadow_frame(state, since=image.stat().st_mtime + 30) is None


def test_the_shadow_layer_accepts_this_actions_own_frame(tmp_path, monkeypatch):
    from artemis.agents.validator.execution_loop import _shadow_frame

    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "1")
    image = tmp_path / "fresh.jpg"
    image.write_bytes(b"fresh")
    state = SimpleNamespace(latest_screenshot=str(image))

    assert _shadow_frame(state, since=image.stat().st_mtime - 1) is not None


def test_a_refused_action_records_no_shadow_verdict(monkeypatch):
    """A precondition refusal never reached the device: its frame proves nothing."""

    from unittest.mock import patch

    from artemis.agents.validator.execution_loop import _ActionOutcome, _record_action_end

    monkeypatch.setenv("ARTEMIS_SHADOW_ASSERTIONS", "1")
    recorded: list[dict] = []

    class _Engine:
        def get_relative_time(self, _now):
            return "1.0s"

        def record_trace(self, **kwargs):
            recorded.append(kwargs.get("payload") or {})

    ctx = SimpleNamespace(data_engine=_Engine(), device_session=None)
    outcome = _ActionOutcome(
        action_item={"action": "tap", "normalized_coordinates": [105, 205]},
        success=False,
        error_msg="Pre-execution validation failed: red dot is not on it",
        intercepted=True,
    )

    with (
        patch("artemis.agents.validator.execution_loop._action_evidence", return_value={}),
        patch("artemis.agents.validator.execution_loop._record_action_telemetry"),
    ):
        _record_action_end(
            ctx,
            "step-1",
            "tap",
            outcome,
            None,
            None,
            "trace-1",
            time.time(),
            burst=False,
        )

    assert recorded, "the action record must still be written"
    assert recorded[0]["shadow_skipped"] == "precondition_refused"
    assert "assertions_shadow" not in recorded[0]


# --- F2-1: the coordinate the action actually used must reach the record ---------------


@pytest.mark.asyncio
async def test_exec_action_keeps_where_the_action_went():
    """Flash records these four; the Pro path used to drop them (session c9321e6c: 0/113).

    Without them a trace can only say "the model asked for [500, 90]", never "the click
    went to [476, 132] on the locator's answer" — and a locator failure leaves no mark at
    all.
    """
    from artemis.agents.validator.action_execution import exec_action

    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=name,
                status="success",
                text_summary="Tapped at [476, 132] (normalized).",
                metadata={
                    "action_state": "adapter_acknowledged",
                    "target_coordinates": [476, 132],
                    "target_semantics": {
                        "kind": "point",
                        "target_description": "地址栏里显示网址的白条",
                        "locate_anything": {
                            "source": "locate-anything",
                            "point": [476, 132],
                            "box": [118, 107, 858, 138],
                            "elapsed_ms": 1421,
                        },
                    },
                    "action_timings": {"locate_ms": 1421.0, "dispatch_ms": 2180.0},
                },
            )

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    item = {
        "action": "tap",
        "normalized_coordinates": [500, 90],
        "coordinates": [540, 216],
        "target_description": "地址栏里显示网址的白条",
    }

    ok, _error = await exec_action(ctx, _Service(), item)

    assert ok is True
    assert item["target_coordinates"] == [476, 132], "the dispatched point, not the model's"
    assert item["target_semantics"]["locate_anything"]["box"] == [118, 107, 858, 138]
    assert item["action_timings"]["locate_ms"] == 1421.0
    assert "target_unverified" not in item, "a locator-confirmed target is not unverified"


@pytest.mark.asyncio
async def test_exec_action_marks_an_unconfirmed_target():
    """The crash-vs-guess distinction has to survive into the record."""

    from artemis.agents.validator.action_execution import exec_action

    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=name,
                status="success",
                text_summary="Tapped at [500, 90] (normalized). Target was NOT verified.",
                metadata={
                    "target_unverified": True,
                    "target_semantics": {
                        "locate_anything": {"error": "cooling down after repeated failures"}
                    },
                },
            )

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    item = {"action": "tap", "normalized_coordinates": [500, 90], "coordinates": [540, 216]}

    await exec_action(ctx, _Service(), item)

    assert item["target_unverified"] is True
    assert "cooling down" in item["target_semantics"]["locate_anything"]["error"]


@pytest.mark.asyncio
async def test_exec_action_does_not_invent_coordinate_fields():
    """Android's executor says nothing about a locator: the record stays as it was."""

    from artemis.agents.validator.action_execution import exec_action

    class _Service:
        async def execute(self, name, args, tool_call_id="", state=None, **kwargs):
            return ToolExecutionResult(
                tool_call_id=tool_call_id, tool_name=name, status="success", text_summary="ok"
            )

    ctx = SimpleNamespace(device=SimpleNamespace(device_width=1080, device_height=2400))
    item = {"action": "tap", "normalized_coordinates": [500, 500], "coordinates": [540, 1200]}

    await exec_action(ctx, _Service(), item)

    for key in ("target_semantics", "target_coordinates", "target_unverified", "action_timings"):
        assert key not in item
