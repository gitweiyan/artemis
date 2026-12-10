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

"""Per-turn action execution loop for the Validator.

Two execution tiers, selected by how many turn-ending actions the Operator
emitted in the turn:

* **Vetted single action** (one action): the pre-execution Safety Net runs
  first (XML-first with pixel fallback), then the action executes locally with
  a short retry loop.
* **Fast-action burst** (two or more actions): the actions fire back to back
  with no safety net, no retries and no screenshots in between. The burst is
  the Operator's tool against turn latency (transient menus, toasts, control
  bars); the Operator owns the risk. The first failure aborts the rest.

Either way, a failure does not spawn a repair agent. The loop opens an
*execution incident* (:mod:`artemis.agents.validator.incidents`) that rides in
graph state and in the step's execution report, and the Operator resolves it
on its next turn with the live screen in front of it.

Extracted from ``validator.py``; the public entry point remains
``ValidatorNode.__call__``, which delegates here. All patchable seams
(_exec_action, _validate_action_precondition*, _get_initial_screenshot, ...)
are dispatched through the node so existing test patches keep working.
"""

import asyncio
import base64
from collections.abc import Awaitable, Callable
import os
from pathlib import Path
from dataclasses import dataclass
import time
from typing import Any
import uuid
from uuid import UUID

from artemis.agents.validator.action_execution import incident_category
from artemis.runtime import degradations, observation_clock
from artemis.agents.validator.categories import ValidationErrorCategory
from artemis.agents.validator.incidents import (
    KIND_EXEC_ERROR,
    KIND_SAFETY_NET,
    KIND_VERIFICATION,
    open_incident,
)
from artemis.data_engine.ids import ActionEvidence, ArtifactRef, DataIds
from artemis.actions.shadow import verdicts as shadow_verdicts
from artemis.core.platform_extension import foreground_app
from artemis.data_engine.trace import CURRENT_TRACE_ID
from artemis.graph.state import State
from artemis.utils.coordinates import normalize_action_dict
from artemis.utils.task_tree import format_action_clean
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

#: ``attempts`` marker for actions a burst never reached.
BURST_SKIPPED_MARKER = "Skipped (burst aborted)"

#: High-value actions get post-action verification by default (ADR-007/Phase 5).
#: Pointer taps still rely on their verified pointer loop; launch/link actions are
#: one-shot and otherwise only have an adapter ACK.
DEFAULT_POST_VERIFY_ACTIONS = frozenset({"manage_app", "launch_app", "open_link"})


@dataclass
class _ActionOutcome:
    """Result of processing a single action item (pre-check + execution)."""

    action_item: dict
    success: bool = False
    error_msg: str = ""
    error_category: ValidationErrorCategory = ValidationErrorCategory.GENERAL
    intercepted: bool = False
    post_screenshot_b64: str | None = None
    #: The frame the action was planned from, kept only for shadow assertions (ADR-021 A5).
    pre_screenshot_b64: str | None = None
    #: The executor's own post frame, read from disk for the shadow layer. Deliberately a
    #: separate field: writing ``post_screenshot_b64`` would make the loop archive it and
    #: change the run (ADR-021 A5 is inert).
    shadow_after_b64: str | None = None
    #: Input Readback v1 verdict (record only in R1): the field's text read back from the
    #: post frame. Never changes ``success`` — see ``actions/readback.py``.
    readback: dict[str, Any] | None = None


async def _run_precondition_gate(
    node, session, action_item: dict, state: State, pre_screenshot_b64: str, original_coords: list
) -> tuple[bool, ValidationErrorCategory, str]:
    """Run the task-mode ActionGate (XML-first with pixel fallback)."""

    from artemis.safety.gate import SafetyRequest

    gate = getattr(node, "safety_gate", None)
    if gate is None:
        from artemis.agents.validator.safety_gate import ValidatorActionGate

        gate = ValidatorActionGate(node)
    request = SafetyRequest(
        action=str(action_item.get("action") or "action"),
        target=action_item.get("coordinates"),
        metadata={
            "session": session,
            "action_item": action_item,
            "state": state,
            "pre_screenshot_b64": pre_screenshot_b64,
            "original_coords": original_coords,
        },
    )
    decision = await gate.check(request)
    raw_category = decision.evidence.get("category", "general")
    try:
        category = ValidationErrorCategory(str(raw_category))
    except ValueError:
        category = ValidationErrorCategory.GENERAL
    return bool(decision.allowed), category, decision.reason


async def _attempt_local_execution(
    node,
    session,
    action_item: dict,
    action_name,
    attempts_log: list,
    state: State,
    *,
    max_local_retries: int,
) -> tuple[bool, str]:
    """Executes the action locally with a short retry loop."""
    success = False
    error_msg = ""
    for attempt in range(max_local_retries):
        action_item["action_attempt"] = attempt + 1
        try:
            exec_success, exec_error = await node._exec_action(session, action_item, state)
        except Exception as e:
            exec_success = False
            exec_error = str(e)

        # No effect polling: "dispatched" only says the device accepted the
        # command; whether it had the intended effect is the Operator's call.
        if exec_success:
            success = True
            error_msg = ""
            attempts_log.append("Dispatched")
            break
        else:
            success = False
            error_msg = exec_error
            attempts_log.append(error_msg)

        # A structured driver incident (pointer_missing/no_effect) means the controller
        # already exhausted its own bounded correction loop; retrying here would only
        # multiply single-frame UVC grabs. Report it once.
        if action_item.get("incident"):
            break

        if attempt < max_local_retries - 1:
            await asyncio.sleep(0.5)

    return success, error_msg


def _observation_port(node) -> object | None:
    ctx = getattr(node, "ctx", None)
    return getattr(ctx, "observation_port", None) if ctx is not None else None


async def _capture_live_screenshot(port: Any, context_desc: str) -> str | None:
    """One live screenshot through the observation authority (ADR-013), never the action port."""

    screen_data: Any = getattr(port, "screen_data", None)
    if screen_data is None:
        logger.error(f"Failed to capture {context_desc}: no ObservationPort composed")
        return None
    try:
        data = await screen_data()
    except Exception as e:  # noqa: BLE001 - observation failure is data, not a crash
        logger.error(f"Failed to capture {context_desc}: {e!r}")
        return None
    # The observation-level ScreenData carries ``base64``; the driver-level one
    # carries ``screenshot_base64``. Accept both, in that order.
    return getattr(data, "base64", None) or getattr(data, "screenshot_base64", None) or None


async def _verify_after(
    node,
    session,
    outcome: _ActionOutcome,
    pre_screenshot_b64: str,
    action_item: dict,
) -> None:
    """Optional post-action probe for explicitly high-value actions.

    This is opt-in via ``verify_after`` so existing turns keep their latency. The
    gate receives the turn-initial and post-action screenshots; a missing/empty
    probe is an incident, not a silent dispatch-only success.
    """

    explicit = action_item.get("verify_after")
    should_verify = (
        bool(explicit)
        if explicit is not None
        else str(action_item.get("action") or "") in DEFAULT_POST_VERIFY_ACTIONS
    )
    if not should_verify:
        return
    try:
        after_b64 = await _capture_live_screenshot(_observation_port(node), "post-action screen")
        if not after_b64:
            raise RuntimeError("no live screenshot from the observation port")
    except (OSError, RuntimeError, ValueError, AttributeError) as exc:
        outcome.success = False
        outcome.error_msg = f"Post-action verification could not capture the screen: {exc}"
        outcome.error_category = ValidationErrorCategory.CAPTURE_TIMEOUT
        return
    outcome.post_screenshot_b64 = after_b64
    ctx = getattr(node, "ctx", None)
    width = getattr(getattr(ctx, "device", None), "device_width", 1080) or 1080
    height = getattr(getattr(ctx, "device", None), "device_height", 2400) or 2400
    coords = action_item.get("coordinates") or []
    if len(coords) == 2:
        try:
            nx, ny = int(coords[0]), int(coords[1])
            point = (
                max(0, min(width - 1, round(nx * width / 1000))),
                max(0, min(height - 1, round(ny * height / 1000))),
            )
        except (TypeError, ValueError):
            point = (width // 2, height // 2)
    else:
        point = (width // 2, height // 2)
    from artemis.safety.gate import SafetyRequest

    gate = getattr(node, "safety_gate", None)
    if gate is None:
        return
    decision = await gate.verify(
        SafetyRequest(
            action=str(action_item.get("action") or "action"),
            metadata={
                "before_image_b64": pre_screenshot_b64,
                "after_image_b64": after_b64,
                "point_px": point,
            },
        ),
        None,
    )
    action_item["post_verification"] = decision.as_dict()
    if not decision.allowed:
        # A legacy/test capture can be non-image bytes. For the automatic
        # high-value path, record that the probe was unavailable instead of
        # turning a successfully dispatched launch into a false tap failure.
        if decision.incident == "decode_error" and explicit is None:
            action_item["post_verification"]["skipped"] = "evidence_unavailable"
            return
        outcome.success = False
        outcome.error_msg = f"Post-action verification failed: {decision.reason}"
        outcome.error_category = incident_category(decision.incident)


#: How far a frame's mtime may precede the action that claims it (filesystem slack).
SHADOW_FRAME_SLACK_S = 1.0


def _post_frame(state: Any, since: float | None = None) -> tuple[str, float] | None:
    """The executor's own post frame and how old it is, without any switch gate.

    ``since`` is the action's start: the age is negative when the frame predates it, which is
    exactly what the readback needs to refuse (the capture card lags 0.2–2 s).
    """

    path = getattr(state, "latest_screenshot", None)
    if not path:
        return None
    try:
        file = Path(path)
        mtime = file.stat().st_mtime
        return base64.b64encode(file.read_bytes()).decode(), mtime - (since or mtime)
    except (OSError, ValueError, TypeError):
        return None


def _shadow_frame(state: Any, since: float | None = None) -> str | None:
    """The post frame the executor already wrote (``state.latest_screenshot``).

    Provenance matters more than convenience (ADR-021 A6): ``latest_screenshot`` is a
    single slot, so it may still hold the frame from *before* this action, or one a later
    step already replaced. A frame older than the action that is judging it is not
    evidence, and is dropped rather than credited.
    """

    try:
        from artemis.actions.shadow import enabled as shadow_enabled

        if not shadow_enabled():
            return None
    except Exception:  # noqa: BLE001 - a missing switch helper means "off"
        return None
    frame = _post_frame(state, since)
    if frame is None:
        return None
    data, age = frame
    if since is not None and age < -SHADOW_FRAME_SLACK_S:
        logger.debug(f"Shadow: dropping stale post frame ({-age:.1f}s older than the action)")
        return None
    return data


#: The verbs that put text into a field (operator verb and canonical name).
TEXT_INPUT_ACTIONS = frozenset({"focus_and_input_text", "input_text"})


#: The slot frame must belong to this action: not older than its start, and not written so long
#: after it that the next step has already run. Measured 2026-12-02: age 11.7 s, and the frame
#: already showed the search-results page (OCR read "AIFOISHTO Z" off its small header text).
READBACK_SLOT_MAX_AGE_S = 8.0
#: Keystrokes are acknowledged by the firmware before the phone has drawn them: a capture taken
#: the instant the action returns read an empty field (measured 2026-12-02). One settle, same
#: order as the focus settle, before the live capture.
READBACK_SETTLE_S = 1.0
#: The click leaves the absolute pointer on the field, and OCR under that dot reads "AirPors P 02"
#: for "AirPods Pro 2" (measured 2026-12-03, S1 on the rig). Park it in the corner, let the phone
#: redraw the pointer, then read.
POINTER_PARK_SETTLE_S = 0.35
POINTER_PARK_POINT = (995, 995)


async def _park_pointer(session: Any) -> bool:
    """Move the absolute pointer into the corner so it does not sit on the text.

    The session exposes its sinks through ``control_for(absolute=True)``; a bare controller (unit
    tests, simple sessions) is accepted as a fallback. Either way this is a courtesy: a platform
    without an absolute pointer, or a failed move, leaves the readback exactly as it was.
    """

    sink = None
    find = getattr(session, "control_for", None)
    if callable(find):
        try:
            sink = find(absolute=True)
        except Exception:  # noqa: BLE001 - no absolute sink is a normal platform difference
            sink = None
    # Duck-typed lookup: say what a movable sink really returns, so the await below is typed.
    move: Callable[..., Awaitable[object]] | None = getattr(sink, "move_abs", None)
    try:
        if callable(move):
            result = await move(*POINTER_PARK_POINT)
            if not getattr(result, "ok", True):
                return False
        else:
            control = getattr(session, "control", None)
            if isinstance(control, (list, tuple)):
                control = next(
                    (item for item in control if callable(getattr(item, "mouse_move_abs", None))),
                    None,
                )
            legacy = getattr(control, "mouse_move_abs", None)
            if not callable(legacy):
                return False
            await asyncio.to_thread(legacy, *POINTER_PARK_POINT)
        await asyncio.sleep(POINTER_PARK_SETTLE_S)
        return True
    except Exception as error:  # noqa: BLE001 - parking is a courtesy, not a prerequisite
        logger.debug(f"Input readback: could not park the pointer: {error!r}")
        return False


async def _input_readback(
    node: Any,
    state: Any,
    action_item: dict,
    action_name: str,
    started_at: float,
    session: Any = None,
) -> dict[str, Any] | None:
    """Read the field back, from this action's own post frame (R1: record only).

    The frame comes from ``state.latest_screenshot`` only when it is fresh; otherwise one live
    capture is taken through the observation authority, because a frame from the next step is
    the next screen (measured: the results page, whose header renders the query small and blurry
    — OCR read "AIFOISHTO Z"). No extra grounding either way. The verdict is evidence on the
    action record; it never touches ``success``, retries or escalation.
    """

    try:
        from artemis.actions.readback import enabled as readback_enabled
        from artemis.actions.readback import readback as readback_verdict

        if not readback_enabled():
            return None
    except Exception:  # noqa: BLE001 - a missing module means "off"
        return None
    if str(action_name) not in TEXT_INPUT_ACTIONS:
        return None
    frame = _post_frame(state, started_at)
    data: str | None = None
    age: float | None = None
    source = "slot"
    if frame is not None and -SHADOW_FRAME_SLACK_S <= frame[1] <= READBACK_SLOT_MAX_AGE_S:
        data, age = frame
    else:
        await asyncio.sleep(READBACK_SETTLE_S)
        if await _park_pointer(session):
            source = "capture"
        data = await _capture_live_screenshot(_observation_port(node), "readback frame")
        age = 0.0
        source = "capture"
    from artemis.actions.readback import default_reader

    verdict = readback_verdict(
        action_item,
        base64.b64decode(data) if data else None,
        ocr=default_reader(),
        frame_age_s=age,
    )
    payload = verdict.as_dict()
    payload["frame_source"] = source
    if payload["state"] == "unknown":
        # ADR-022 D6: the only thing a VLM is asked about, and only for an observation. Its answer
        # cannot retype, clear or change the verdict — the Operator decides that next turn.
        from artemis.agents.validator.escalation import review_unknown

        escalation = await review_unknown(getattr(node, "ctx", None), payload)
        if escalation:
            payload["escalation"] = escalation
    # Keep the frame the verdict actually read: the record's other frames are the ones the
    # *plan* looked at (the field still held its old text), so without this a wrong verdict
    # cannot be replayed — the replay reads the previous screen and disagrees with the run.
    ctx = getattr(node, "ctx", None)
    data_engine = getattr(ctx, "data_engine", None)
    if data and data_engine is not None:
        try:
            payload["frame"] = data_engine.get_or_create_image(base64.b64decode(data))
        except Exception as error:  # noqa: BLE001 - archiving is evidence, never a failure
            logger.debug(f"Input readback: could not archive its frame: {error!r}")
    if payload["state"] == "unknown":
        logger.info(f"Input readback: unknown ({verdict.reason})")
    else:
        logger.info(
            f"Input readback: {payload['state']} ({verdict.mode}, read '{payload['after_text'][:40]}')"
        )
    return payload


#: ``ARTEMIS_INPUT_BARRIER=1`` keeps input actions out of a burst (ADR-022 D8). A burst member
#: never meets the precondition gate (``if not burst:`` below), so an input that cannot be gated
#: is an input nobody checked. Off by default alongside the other ADR-022 switches.
ENV_INPUT_BARRIER = "ARTEMIS_INPUT_BARRIER"


def input_barrier_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(ENV_INPUT_BARRIER) or "").strip().lower() in {"1", "true", "on", "yes"}


def _action_sequence(actions: list[dict], *, barrier: bool) -> list[tuple[dict, bool]]:
    """The actions paired with whether each one is a burst member (and so skips the gate).

    With the barrier on, an input action always runs alone and gated, and the run of actions
    around it is split into its own segments — the operator planned those coordinates against a
    screen that had neither the text nor the field's focus.
    """

    if not barrier:
        burst = len(actions) > 1
        return [(action, burst) for action in actions]
    sequence: list[tuple[dict, bool]] = []
    run: list[dict] = []
    for action in actions:
        if str(action.get("action")) in TEXT_INPUT_ACTIONS:
            sequence.extend((member, len(run) > 1) for member in run)
            run = []
            sequence.append((action, False))
        else:
            run.append(action)
    sequence.extend((member, len(run) > 1) for member in run)
    return sequence


#: ``ARTEMIS_READBACK_CONTROL=1`` lets an unverified input stop the actions that depend on it
#: (ADR-022 D2). Off by default: the decision is recorded (PR-1) but not applied until the
#: device evidence says it is safe.
ENV_READBACK_CONTROL = "ARTEMIS_READBACK_CONTROL"
#: ``ARTEMIS_READBACK_VERDICT_STATE=1`` lets the readback raise the recorded action state.
ENV_READBACK_VERDICT_STATE = "ARTEMIS_READBACK_VERDICT_STATE"


def readback_control_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(ENV_READBACK_CONTROL) or "").strip().lower() in {"1", "true", "on", "yes"}


def readback_state_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(ENV_READBACK_VERDICT_STATE) or "").strip().lower() in {
        "1",
        "true",
        "on",
        "yes",
    }


def _readback_stop_reason(outcome: "_ActionOutcome") -> str | None:
    """Why the actions after this one must not run, or ``None``.

    The input was dispatched and the field could not be confirmed to hold the payload. Continuing
    means acting on a state nobody verified — and in a burst the remaining actions skip the
    precondition gate entirely (``if not burst:`` above), so nothing else would catch it.
    """

    readback = outcome.readback
    if not readback or not outcome.success:
        return None
    if readback.get("control_decision") != "stop_and_review":
        return None
    return f"readback {readback.get('state')}: {readback.get('reason') or 'field not confirmed'}"


def _build_verification_incident(
    ctx, state: State, outcome: "_ActionOutcome", *, index: int, total: int
) -> dict:
    """The Operator-facing incident for "dispatched, but the field does not hold the payload"."""

    from artemis.agents.validator.categories import ValidationErrorCategory

    readback = outcome.readback or {}
    return open_incident(
        previous=getattr(state, "open_incident", None),
        kind=KIND_VERIFICATION,
        category=ValidationErrorCategory.VERIFICATION_FAILED,
        reason=(
            f"Input dispatched, but the field read back as {readback.get('state')}"
            f" ({readback.get('reason')}). Field held {readback.get('after_text')!r},"
            f" expected {readback.get('payload')!r}."
        ),
        action_item=outcome.action_item,
        action_description=format_action_clean(_model_facing_action(ctx, outcome.action_item)),
        action_index=index,
        burst_size=total,
        step_number=_current_step_number(ctx, state),
        evidence=dict(readback),
    )


#: ``ARTEMIS_RESOLVE_BEFORE_GATE=0`` keeps the 2026-11 behaviour (gate on the model point).
ENV_RESOLVE_BEFORE_GATE = "ARTEMIS_RESOLVE_BEFORE_GATE"


def resolve_before_gate_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return str(source.get(ENV_RESOLVE_BEFORE_GATE) or "").strip().lower() not in {
        "0",
        "false",
        "off",
        "no",
    }


async def _resolve_dispatch_target(node, session, action_item: dict, state: State) -> None:
    """Replaces the model's point with the located one, in place (ADR-021 A1).

    The pre-check used to validate the model's guess while the executor clicked the
    locator's answer, so a refusal said "the red dot is not on the target" about a point
    nobody was going to click. The resolved point, its box and the frame it was measured
    on are kept on the action item: the gate reads the point, the assertion crops the box,
    and the executor skips its own locate while the frame is unchanged.
    """

    if not resolve_before_gate_enabled():
        return
    resolver = getattr(session, "resolve_target", None)
    if resolver is None:
        return
    try:
        resolved = await resolver(action_item, state)
    except Exception as error:  # noqa: BLE001 - a resolver must never break the action
        logger.warning(f"Target resolution failed before the safety net: {error}")
        return
    if not resolved:
        return
    # F2-3: the resolver always answers *why*, so "the locator was unavailable" is a fact
    # in the record instead of a silent fallback to the model's guess. Measured before
    # this: 113 action records in session c9321e6c, none of which said a point was a guess.
    resolve_state = str(resolved.get("state") or "")
    action_item["resolve"] = {
        key: resolved.get(key)
        for key in (
            "state",
            "reason",
            "frame",
            "model_point",
            "target",
            "dispatch_point",
            "box",
            "elapsed_ms",
            "source",
            "detail",
            "expected",
        )
        if resolved.get(key) is not None
    }
    if resolve_state != "resolved":
        if resolved.get("expected", True):
            # Only count it when the platform could have located: an Android tap has no
            # locator, and counting those would bury the real failures.
            degradations.record(
                getattr(node, "ctx", None),
                degradations.RESOLUTION_UNAVAILABLE,
                resolved.get("reason") or "unknown",
            )
        return
    point = resolved.get("target")
    if not (isinstance(point, (list, tuple)) and len(point) == 2):
        return
    action_item["target_resolved"] = resolved
    # Two unit systems live on an action item: ``normalized_coordinates`` (0..1000, what
    # the model speaks and what the locator answers in) and ``coordinates`` (pixels, what
    # the safety net crops and what the wire carries). Writing a grid point into the pixel
    # field is a silent 2400/1000 error — the 2026-11-27 run did exactly that.
    device = getattr(getattr(node, "ctx", None), "device", None)
    width = int(getattr(device, "device_width", 1080) or 1080)
    height = int(getattr(device, "device_height", 2400) or 2400)
    grid = [int(point[0]), int(point[1])]
    pixels = [int(round(grid[0] * width / 1000)), int(round(grid[1] * height / 1000))]
    original_grid = action_item.get("normalized_coordinates")
    if grid != list(original_grid or []):
        if isinstance(original_grid, (list, tuple)) and len(original_grid) == 2:
            action_item.setdefault(
                "model_normalized_coordinates", [int(original_grid[0]), int(original_grid[1])]
            )
        action_item.setdefault("model_coordinates", list(action_item.get("coordinates") or []))
        action_item["normalized_coordinates"] = grid
        action_item["coordinates"] = pixels
    box = resolved.get("box")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        action_item["target_box"] = [int(value) for value in box]


def _refusal_ledger(node) -> Any:
    """The per-node ledger: refusals are counted across steps, not within one."""

    ledger = getattr(node, "_refusal_ledger", None)
    if ledger is None:
        from artemis.agents.validator.refusals import RefusalLedger

        ledger = RefusalLedger()
        node._refusal_ledger = ledger
    return ledger


def _note_refusal(node, action_item: dict) -> None:
    """Counts a refusal and, at the threshold, tells the Operator to stop repeating it."""

    from artemis.agents.validator.refusals import ESCALATE_TWICE, escalate_enabled

    if not escalate_enabled():
        return
    ledger = _refusal_ledger(node)
    count = ledger.note_refusal(action_item)
    action_item["refusal_count"] = count
    if not ledger.should_escalate(count, action_item):
        return
    action_item["escalate"] = True
    action_item["escalate_reason"] = ESCALATE_TWICE
    logger.warning(
        f"Same target refused {count} times ({action_item.get('target_description')!r}):"
        " escalating instead of dispatching it again."
    )


async def _process_action(
    node,
    state: State,
    session,
    action_item: dict,
    action_name,
    pre_screenshot_b64: str,
    *,
    burst: bool,
) -> _ActionOutcome:
    """Runs precondition checks (vetted tier only) and execution for one action item."""
    action_item = dict(action_item)  # Make a copy to avoid mutating original state actions
    # How stale is the screen this action was planned from? Recorded before the
    # safety net so a target that vanished during the window still leaves data (I5).
    observation_clock.note_dispatch_skew(getattr(node, "ctx", None))
    started_at = time.time()
    outcome = _ActionOutcome(action_item=action_item, pre_screenshot_b64=pre_screenshot_b64)
    attempts_log = []

    validation_passed = True
    if not burst:
        # 0. Resolve the described target ONCE, before the safety net, so the point the
        # gate judges is the point that will be clicked (ADR-021 A1).
        await _resolve_dispatch_target(node, session, action_item, state)

        # 1. Pre-execution validation (Safety Net)
        original_coords = list(action_item.get("coordinates") or [])
        (
            validation_passed,
            validation_category,
            validation_error,
        ) = await _run_precondition_gate(
            node, session, action_item, state, pre_screenshot_b64, original_coords
        )
        if not validation_passed:
            outcome.success = False
            outcome.intercepted = True
            outcome.error_msg = f"Pre-execution validation failed: {validation_error}"
            outcome.error_category = validation_category
            attempts_log.append(outcome.error_msg)
            _note_refusal(node, action_item)

    if validation_passed:
        # 2. Local execution: a vetted action gets a short retry loop, a burst
        # member fires exactly once (retries would break the burst's timing).
        if burst:
            max_local_retries = 1
        else:
            max_local_retries = 1 if action_name == "launch_app" else 2
        outcome.success, outcome.error_msg = await _attempt_local_execution(
            node,
            session,
            action_item,
            action_name,
            attempts_log,
            state,
            max_local_retries=max_local_retries,
        )
        if not outcome.success and action_item.get("incident"):
            outcome.error_category = incident_category(action_item["incident"])
        if outcome.success:
            _refusal_ledger(node).note_success(action_item)
            await _verify_after(node, session, outcome, pre_screenshot_b64, action_item)

    if outcome.shadow_after_b64 is None:
        outcome.shadow_after_b64 = _shadow_frame(state, since=started_at)

    outcome.readback = await _input_readback(
        node, state, action_item, action_name, started_at, session
    )

    if not outcome.success:
        degradations.record(
            getattr(node, "ctx", None),
            degradations.ACTION_FAILED,
            f"{action_name}: {outcome.error_msg}",
        )
        logger.info("Action failed, capturing failure screenshot...")
        outcome.post_screenshot_b64 = await _capture_live_screenshot(
            _observation_port(node), "failure screenshot"
        )

    # Enrich the executed action record
    if len(attempts_log) > 1 or not outcome.success:
        action_item["attempts"] = list(attempts_log)

    return outcome


def _absorb_post_screenshot(ctx, state: State, post_screenshot_b64: str) -> str | None:
    """Persists the post-action screenshot and points state at it.

    Returns the stored image name (None when no data engine is attached).
    """
    decoded_bytes = base64.b64decode(post_screenshot_b64)
    logger.info(f"Successfully decoded post_screenshot_b64 ({len(decoded_bytes)} bytes)")
    if not ctx.data_engine:
        return None

    post_image_name = ctx.data_engine.get_or_create_image(decoded_bytes)
    screenshot_path = str(ctx.data_engine.get_image_path(post_image_name))
    state.latest_screenshot = screenshot_path
    logger.info(f"Validator updated state.latest_screenshot to: {screenshot_path}")
    return post_image_name


def _record_action_start(ctx, step_id, action_name, action_item, parent_id, action_trace_id):
    if ctx.data_engine and step_id:
        ctx.data_engine.record_trace(
            type="action",
            name=action_name,
            payload={"action": action_item, "status": "running"},
            status="running",
            parent_trace_id=parent_id,
            step_id=step_id,
            trace_id=action_trace_id,
        )


def _evidence_action_state(item: dict) -> str:
    """Raise the legacy ACK only when the post-action gate observed an effect."""

    state = str(item.get("action_state") or "unknown")
    post = item.get("post_verification") or {}
    if state == "adapter_acknowledged" and post.get("allowed") is True and not post.get("skipped"):
        return "observed_effect"
    return state


def _action_evidence(
    ctx,
    step_id,
    action_name,
    outcome: _ActionOutcome,
    post_image_name,
    action_trace_id,
    duration: float,
) -> dict | None:
    """Correlate one action with its step/trace/frame and attach replay evidence."""

    engine = getattr(ctx, "data_engine", None)
    session_id = getattr(engine, "current_session_id", None)
    if not session_id:
        return None
    item = outcome.action_item
    artifacts = ()
    if post_image_name:
        artifacts = (
            ArtifactRef(
                artifact_id=str(post_image_name),
                kind="screenshot",
                content_type="image/png",
            ),
        )
    ids = DataIds(
        session_id=str(session_id),
        device_id=str(
            getattr(ctx, "canonical_device_id", None)
            or getattr(getattr(ctx, "device", None), "device_id", "")
            or ""
        )
        or None,
        task_id=str(getattr(engine, "current_task_id", "") or "") or None,
        step_id=str(step_id) if step_id else None,
        action_id=str(item.get("action_id") or "") or None,
        frame_id=str(item.get("frame_id") or "") or None,
        trace_id=str(action_trace_id) if action_trace_id else None,
    )
    evidence = ActionEvidence(
        ids=ids,
        profile_id=getattr(ctx, "profile_id", None),
        adapter_id=str(item.get("action_result", {}).get("action") or action_name),
        source="validator",
        target={
            "coordinates": item.get("coordinates"),
            "target_text": item.get("target_text"),
            "target_bounds": item.get("target_bounds"),
            "target_description": item.get("target_description"),
        },
        coordinate_space=str(item.get("coordinate_space") or "agent_point"),
        capability_decision=dict(item.get("capability_decision") or {}),
        dispatch_result=dict(item.get("action_result") or {}),
        device_ack=str(item.get("action_state") or "unknown"),
        action_state=_evidence_action_state(item),
        action_receipt=dict(item.get("action_receipt") or {}),
        goal_verified=False,
        pre_verification=dict(item.get("safety_net_evidence") or {}),
        post_verification=dict(item.get("post_verification") or {}),
        latency_ms=float(duration) * 1000.0,
        incident=item.get("incident"),
        artifacts=artifacts,
    )
    return evidence.as_dict()


def _record_action_telemetry(
    ctx,
    step_id,
    action_name,
    outcome: _ActionOutcome,
    action_trace_id,
    start_time: float,
) -> None:
    """Emit one telemetry span for this action; Data Engine remains the fact owner."""

    getter = getattr(ctx, "get_telemetry_tracer", None)
    if not callable(getter):
        return
    try:
        tracer = getter()
    except (OSError, RuntimeError, ValueError):
        return
    from artemis.telemetry.models import SpanType, TelemetrySpan
    from artemis.telemetry.tracer import TelemetryTracer

    if not isinstance(tracer, TelemetryTracer):
        return
    engine = getattr(ctx, "data_engine", None)
    item = outcome.action_item
    span = TelemetrySpan(
        trace_id=str(getattr(engine, "current_session_id", "") or tracer.trace_id),
        session_id=str(getattr(engine, "current_session_id", "") or "") or None,
        task_id=str(getattr(engine, "current_task_id", "") or "") or None,
        device_id=str(getattr(getattr(ctx, "device", None), "device_id", "") or "") or None,
        step_id=str(step_id) if step_id else None,
        action_id=str(item.get("action_id") or "") or None,
        frame_id=str(item.get("frame_id") or "") or None,
        name=action_name,
        type=SpanType.DEVICE_ACTION,
        start_time=start_time,
        payload={
            "data_trace_id": str(action_trace_id),
            "action_state": item.get("action_state"),
            "incident": item.get("incident"),
        },
    )
    span.finish(
        status="success" if outcome.success else "failed",
        error=outcome.error_msg or None,
    )
    try:
        tracer.record_span(span)
    except (OSError, RuntimeError, ValueError, TypeError):
        return


def _frame_bytes(frame_b64: str | None) -> bytes | None:
    if not frame_b64:
        return None
    try:
        return base64.b64decode(frame_b64)
    except (ValueError, TypeError):
        return None


def _stored_frame(ctx, image_name: str | None) -> bytes | None:
    """The action's own post screenshot, read from the archive instead of re-captured."""

    if not image_name or not getattr(ctx, "data_engine", None):
        return None
    try:
        return ctx.data_engine.get_image_path(image_name).read_bytes()
    except (OSError, AttributeError):
        return None


def _record_action_end(
    ctx,
    step_id,
    action_name,
    outcome: _ActionOutcome,
    post_image_name,
    parent_id,
    action_trace_id,
    start_time: float,
    *,
    burst: bool,
):
    duration = time.time() - start_time
    if ctx.data_engine and step_id:
        relative_time = ctx.data_engine.get_relative_time(time.time())
        payload = {
            "action": outcome.action_item,
            "success": outcome.success,
            "error_msg": outcome.error_msg,
            "post_screenshot": post_image_name,
            "timestamp": time.time(),
            "relative_time": relative_time,
            "burst": burst,
            "action_evidence": _action_evidence(
                ctx,
                step_id,
                action_name,
                outcome,
                post_image_name,
                action_trace_id,
                duration,
            ),
        }
        # ADR-021 A5: what the step promised, recorded next to what happened. Verdicts
        # never touch ``success`` — phase B is what earns the right to act on them.
        if outcome.intercepted:
            # A refused action never reached the device: its "post" frame is whatever the
            # screen did on its own, so an assertion here would fabricate a result
            # (ADR-021 A6). Refusals are their own escalation source in phase B.
            payload["shadow_skipped"] = "precondition_refused"
        else:
            shadow = shadow_verdicts(
                outcome.action_item,
                # The failure screenshot is this action's own; ``shadow_after_b64`` comes
                # from the shared slot and is only trusted after the freshness check.
                before=_frame_bytes(outcome.pre_screenshot_b64),
                after=_frame_bytes(outcome.post_screenshot_b64)
                or _frame_bytes(outcome.shadow_after_b64),
            )
            if shadow is not None:
                payload["assertions_shadow"] = shadow
        if outcome.readback is not None:
            # Input Readback v1 (R1): evidence only — success, retry and escalation untouched.
            payload["readback"] = outcome.readback
        ctx.data_engine.record_trace(
            type="action",
            name=action_name,
            payload=payload,
            status="success" if outcome.success else "failed",
            duration=duration,
            parent_trace_id=parent_id,
            step_id=step_id,
            trace_id=action_trace_id,
        )
    _record_action_telemetry(ctx, step_id, action_name, outcome, action_trace_id, start_time)


def _normalize_point(ctx, point) -> list[int] | None:
    """Pixel [x, y] -> normalized 0-1000 [x, y] using the device dims."""
    try:
        x, y = int(point[0]), int(point[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    width = getattr(getattr(ctx, "device", None), "device_width", None) or 1080
    height = getattr(getattr(ctx, "device", None), "device_height", None) or 2400
    return [
        max(0, min(1000, round(x * 1000 / width))),
        max(0, min(1000, round(y * 1000 / height))),
    ]


def _incident_evidence(ctx, outcome: _ActionOutcome) -> dict:
    """Structured facts the safety net attached to the action item, normalized."""
    raw = outcome.action_item.pop("safety_net_evidence", None) or {}
    evidence: dict = {}
    if raw.get("new_center"):
        normalized = _normalize_point(ctx, raw["new_center"])
        if normalized:
            evidence["new_location"] = normalized
        if raw.get("new_bounds") is not None:
            evidence["new_bounds"] = raw["new_bounds"]
    if raw.get("occupant"):
        evidence["occupant"] = raw["occupant"]
        if raw.get("occupant_bounds") is not None:
            evidence["occupant_bounds"] = raw["occupant_bounds"]
    # A driver that reports its own failure reason (relative pointer platforms) keeps
    # that code as evidence; the category above already mirrors it.
    stem_incident = outcome.action_item.get("incident")
    if stem_incident:
        evidence["driver_incident"] = stem_incident
    # ADR-021 D3: the refusal-to-escalation judgement travels with the incident, so the
    # Operator reads "stop describing it this way" instead of planning the same click.
    if outcome.action_item.get("escalate"):
        evidence["escalate"] = {
            "reason": outcome.action_item.get("escalate_reason"),
            "refusals": outcome.action_item.get("refusal_count"),
            "target_description": outcome.action_item.get("target_description"),
        }
    metrics = outcome.action_item.get("action_metrics")
    if metrics:
        # Pointer position, error, frame age: what telemetry and a bug report need.
        evidence["action_metrics"] = dict(metrics)
    return evidence


def _current_step_number(ctx, state: State) -> int | None:
    step_id = getattr(state, "current_step_id", None)
    if ctx.data_engine and step_id:
        try:
            return ctx.data_engine.get_step_number(UUID(step_id))
        except Exception:
            return None
    return None


def _model_facing_action(ctx, action_item: dict) -> dict:
    """The action item in the Operator's own 0–1000 coordinate space.

    The live item carries the controller's pixels; every phrase rendered for
    a model is normalized first, and the space marker makes that idempotent.
    """
    width = getattr(getattr(ctx, "device", None), "device_width", None) or 1080
    height = getattr(getattr(ctx, "device", None), "device_height", None) or 2400
    return normalize_action_dict(action_item, width, height)


def _build_incident(ctx, state: State, outcome: _ActionOutcome, *, index: int, total: int) -> dict:
    step_number = _current_step_number(ctx, state)
    return open_incident(
        previous=getattr(state, "open_incident", None),
        kind=KIND_SAFETY_NET if outcome.intercepted else KIND_EXEC_ERROR,
        category=outcome.error_category,
        reason=outcome.error_msg,
        action_item=outcome.action_item,
        action_description=format_action_clean(_model_facing_action(ctx, outcome.action_item)),
        action_index=index,
        burst_size=total,
        step_number=step_number,
        evidence=_incident_evidence(ctx, outcome),
    )


async def run_validation_loop(node, state: State) -> dict:
    """Executes all pending Operator decisions and returns the execution report.

    ``node`` is the ValidatorNode facade; every overridable seam is invoked
    through it.
    """
    ctx = node.ctx

    actions, error_msg = node._parse_decisions(state.structured_decisions)
    if error_msg:
        return {}

    execution: list[dict] = []
    sequence = _action_sequence(list(actions), barrier=input_barrier_enabled())
    actions_to_execute = [action for action, _ in sequence]
    total_actions = len(actions_to_execute)
    burst = any(member_burst for _, member_burst in sequence)
    if burst:
        logger.info(
            f"Fast-action burst: {sum(1 for _, b in sequence if b)} of {total_actions} actions"
            " will fire back to back without the safety net."
        )

    session = await node._get_action_service()

    try:
        last_screenshot_b64, last_screenshot_name = await node._get_initial_screenshot(
            session, state
        )
        # Preserve the turn-initial screenshot (what the operator saw when making decisions)
        decision_screenshot_name = last_screenshot_name
    except Exception:
        return {}

    step_id = UUID(state.current_step_id) if state.current_step_id else None

    incident: dict | None = None
    success = False
    index = 0
    abort_reason: str | None = None

    # A burst fires several actions against ONE frame. If an earlier action changes
    # which application is frontmost, the later coordinates belong to a screen that no
    # longer exists -- on 2026-11-19 a bad locator hit raised the full-screen Terminal
    # over Safari and the rest of the burst typed into it (ADR-020). The baseline is
    # read once, at the screen the burst was planned from.
    baseline_app: Any = None
    baseline_segment_started = False

    while sequence:
        action_item, action_burst = sequence[0]
        if action_burst and not baseline_segment_started:
            # A fresh burst segment: its coordinates were planned from this screen.
            baseline_app = foreground_app(ctx)
            baseline_segment_started = True
        elif not action_burst:
            baseline_app = None
            baseline_segment_started = False
        if baseline_app is not None and index > 0:
            current_app = foreground_app(ctx)
            if current_app is not None and not current_app.same_app(baseline_app):
                abort_reason = (
                    f"the foreground application changed"
                    f" ({baseline_app.describe()} -> {current_app.describe()})"
                )
                logger.warning(
                    f"Fast-action burst aborted before action {index + 1}"
                    f"/{total_actions}: {abort_reason}. The remaining actions were not"
                    " sent; re-observe before retrying."
                )
                break

        sequence.pop(0)
        actions_to_execute.pop(0)
        action_name = action_item.get("action")

        logger.info(f"Executing action: {action_name}")

        action_trace_id = uuid.uuid4()
        parent_id = CURRENT_TRACE_ID.get()
        token = CURRENT_TRACE_ID.set(str(action_trace_id))
        start_time = time.time()

        _record_action_start(ctx, step_id, action_name, action_item, parent_id, action_trace_id)

        try:
            outcome = await _process_action(
                node,
                state,
                session,
                action_item,
                action_name,
                last_screenshot_b64,
                burst=action_burst,
            )
            success = outcome.success
            execution.append(outcome.action_item)

            post_image_name = None
            if outcome.post_screenshot_b64:
                post_image_name = _absorb_post_screenshot(ctx, state, outcome.post_screenshot_b64)
                last_screenshot_b64 = outcome.post_screenshot_b64
                if post_image_name:
                    last_screenshot_name = post_image_name

            _record_action_end(
                ctx,
                step_id,
                action_name,
                outcome,
                post_image_name,
                parent_id,
                action_trace_id,
                start_time,
                burst=burst,
            )
        finally:
            CURRENT_TRACE_ID.reset(token)

        stop_reason = _readback_stop_reason(outcome) if readback_control_enabled() else None
        if stop_reason is not None:
            abort_reason = stop_reason
            readback_state = str((outcome.readback or {}).get("state") or "")
            if readback_state == "not_verified":
                incident = _build_verification_incident(
                    ctx, state, outcome, index=index, total=total_actions
                )
                logger.warning(
                    f"Input not verified ({stop_reason}). Opened a verification incident"
                    " (the dispatch itself succeeded) and stopped the dependent actions."
                )
            else:
                logger.warning(
                    f"Input unconfirmed ({stop_reason}). Stopped the dependent actions"
                    " without booking a failure."
                )
            break

        if not success:
            incident = _build_incident(ctx, state, outcome, index=index, total=total_actions)
            logger.warning(
                f"Action failed: {outcome.action_item}. Opened execution incident"
                f" ({incident['kind']}/{incident['category']},"
                f" consecutive={incident['consecutive_failures']}) for the Operator."
            )
            break
        index += 1

    # Append any skipped actions to the execution log
    for skipped, skipped_burst in sequence:
        skipped_copy = dict(skipped)
        if skipped_burst and abort_reason:
            skipped_copy["attempts"] = [f"{BURST_SKIPPED_MARKER}: {abort_reason}"]
        elif abort_reason:
            skipped_copy["attempts"] = [f"Skipped: {abort_reason}"]
        else:
            skipped_copy["attempts"] = [BURST_SKIPPED_MARKER if skipped_burst else "Skipped"]
        execution.append(skipped_copy)

    report = {
        "execution": execution,
        "status": "dispatched" if success else "failed",
        "control_decision": "stop_and_review"
        if abort_reason and abort_reason.startswith("readback")
        else "continue",
        "burst": burst,
        "incident": incident,
        "burst_aborted": abort_reason,
    }

    # Determine if a distinct post-action screenshot was captured
    distinct_post_image_name = (
        last_screenshot_name
        if (last_screenshot_name and last_screenshot_name != decision_screenshot_name)
        else None
    )

    if ctx.data_engine and step_id:
        ctx.data_engine.update_step_execution_result(
            step_id, report, post_image_name=distinct_post_image_name
        )

    # A successful turn closes whatever incident was open (handing the Operator
    # a one-turn CLOSED notice); a failed one keeps and escalates it.
    closed = None
    previous = getattr(state, "open_incident", None)
    if success and isinstance(previous, dict) and previous.get("kind"):
        closed = dict(previous)
        closed["closed_at_step"] = _current_step_number(ctx, state)
    return {
        "last_execution_result": report,
        "open_incident": incident,
        "last_closed_incident": closed,
    }
