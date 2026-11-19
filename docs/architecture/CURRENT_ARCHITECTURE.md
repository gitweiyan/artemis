# ARTEMIS Current Architecture Snapshot — 2026-11-13

- **Branch:** `integration/10101205-all-fixes`
- **Code baseline:** `0ebadf6` (R4 device runtime contract freeze); docs HEAD may be newer
- **Newest baseline:** [`BASELINE_2026-11-16.md`](BASELINE_2026-11-16.md)（代码 `a888827`）——设备接入拓扑、跨包导入边与门禁实测；本页 2026-11-13 之后的变化以它为准
- **Normative contract:** [`ARCHITECTURE_CONTRACT.md`](ARCHITECTURE_CONTRACT.md)
- **Historical execution plan:** [`REFACTOR_EXECUTION_PLAN.md`](REFACTOR_EXECUTION_PLAN.md)
- **Current test baseline:** [`TEST_BASELINE.md`](TEST_BASELINE.md)
- **Historical audit:** [`POST_MIGRATION_ARCHITECTURE_AUDIT.md`](POST_MIGRATION_ARCHITECTURE_AUDIT.md) (pre-R3.6 snapshot)

This page records the **implemented architecture**, not a future target. It supersedes
only the “current implementation” claims in older audits; the architecture contract
remains normative.

## 1. Layer map

```text
L1 Access / Composition
  CLI, MCP, SDK, interfaces/action_bootstrap.py, interfaces/action_messages.py
        |
        v
L2 Agent / Orchestration
  agents/{flash,planner,checker,validator,operator}, graph/
        |
        v
L3 Interaction Intelligence
  perception/observation.py, actions/{service,device_actions},
  core/{action_port,actions,errors,capabilities}, control contracts, safety/
        |
        v
L4 Device Runtime
  devices/session.py, drivers/, adapters/, devices/registry,
  runtime/{resource_lease,session_cleanup}, firmware/esp32-hid/
        |
        v
L5 Target / Host Environment
  Android, iOS/iPadOS, macOS, Windows/Linux, TV, USB/HID/ADB/UVC stacks
```

`artemis/platform/` remains the **Host OS PAL**, not a controlled-device Adapter.

## 2. Current runtime composition

### 2.1 L1 composition

`artemis/interfaces/action_bootstrap.py::attach_action_service`:

1. If no `ctx.observation_port`:
   - `DeviceSession` present → `SessionObservationPort(ctx)`;
   - no Session → construct the explicit Controller, then re-check:
     - if Controller construction created a `DeviceSession` → `SessionObservationPort(ctx)`;
     - otherwise → `ControllerObservationPort(ctx, controller)`.
     The Controller remains alive either way; only the observation authority changes.
2. Build `ActionService(ctx, McpActionPort(McpActionTransport(ctx)), observation_port=...)`.
3. Use `McpActionExecutor` only as the explicit helper port.
4. Register `action_service.close` in the Session cleanup barrier when a Session exists.
5. Publish `ctx.reflex_tool_declarations`.

`AgentBase._init_internal` creates one `SessionCleanupRegistry` per Host Agent,
reuses that same object across `clean()` / `init()`, and passes it to
`ArtemisContext.cleanup_registry`.

### 2.2 Action path

```text
FlashRunner / Validator
  -> ActionService.execute
      -> DeviceActionService for manifest device actions
          -> ActionDispatchPort.dispatch(ActionCommand)
              -> McpActionPort
                  -> McpActionTransport
                      -> ActionSession / actuator / DeviceSession adapter
      -> explicit helper_port for read_note/list_notes/ask_explorer/reflex/history
```

- `ActionService` has only explicit members (`ctx`, `port`, `observation_port`,
  `helper_port`, `_device_service`, `action_tool_names`, `execute`, `close`).
- No `ActionService.__getattr__` / `__setattr__`.
- No `McpActionPort.__getattr__`.
- No `McpActionTransport.controller`; its actuator is private `_actuator`.
- Flash has no `self.controller`; it holds only `ActionService` and ObservationPort.
- `ActionService.execute` does not synthesize a device receipt from tool success.
- `ActionDispatchResult.receipt` is the only device-receipt source.
- Helper success has no ActionReceipt; a helper-provided receipt is a contract error.
- Legacy `session.call` / extension paths are marked legacy and use `action_state=unknown`.

### 2.3 Observation path

```text
Planner / Checker / Graph / Flash / Validator
  -> ctx.observation_port.observe()       # mandatory; L1-injected
       -> SessionObservationPort          # DeviceSession authoritative
       -> ControllerObservationPort       # only when L1 chose no-Session compat
            |
            +-> _observe_from_port()
                  -> port.screen_data()
                  -> DataEngine.get_or_create_image()
                  -> ObserveResult + screenshot bytes
```

- `ObservationPort` declares `screen_data()` and `observe()`.
- Agent/Graph code never calls `get_screen_data(ctx)`; a missing port is an error.
- `get_screen_data()` remains a lower-level compatibility helper outside Agent code.
- A present Session is authoritative; no fallback to Controller on Session failure.
- Planner/Graph no longer persist their own second image artifact.
- `ObservationProcessingError` separates OCR/XML/decode/model failures from device faults.

### 2.4 Session and cleanup

```text
NEW -> READY <-> DEGRADED -> CLOSING -> CLOSED
                         \-> FAILED (terminal business state)

CleanupState:
  NOT_STARTED -> IN_PROGRESS -> COMPLETE
                         \-> RETRYABLE
                         \-> MANUAL_REQUIRED
```

`DeviceSession` owns:
- an immutable `runtime_id` UUID assigned at construction; explicit `session_id` remains separate metadata;
- ordered control/perception participants;
- a `LeaseSet`;
- optional external cleanup owners (Action/MCP);
- `SessionCloseReport` with released/retained/failed/closed participants,
  current `errors`, and `previous_errors`;
- `retry_cleanup()` and manual-required marking.

Close order:

```text
external cleanup owners (Action/MCP)
  -> control adapters
  -> perception adapters
  -> only if every hardware holder is confirmed closed: release leases
  -> report; CLOSED
```

Outer cancellation is deferred: adapter close is shielded and completed before
lease release/re-raise. Failed `safe_unlink()` keeps the Lease owner/`_HELD`
state and is retried; `LeaseSet` removes only successfully released leases.

`SessionCleanupRegistry` is Host Runtime owned and receives incomplete Sessions
from `ArtemisContext.__aexit__` before the Context releases its active reference.
It belongs to the Agent object for its whole lifetime: `clean()` does **not**
discard it, and a later `init()` reuses the same registry. Replacing it would
drop the only owner of a Session whose UVC/Serial handle or ResourceLease is
still held.

`AgentBase._recover_pending_sessions()` runs one bounded `retry_pending()` pass
during `clean()` and before a new task. `_assert_new_run_allowed()` refuses
`run_task()` while any prior Session remains pending; it is checked both before
building the new Context and again after waiting for a queued task. Unrecovered
sessions are marked `MANUAL_REQUIRED`. `clean()` returns a
`SessionCleanupSummary` (`reports`,
`pending`, `manual_required`, `retryable`, `error`, `is_clean`) instead of only
logging that the Agent stopped. `init()` runs the same recovery pass and raises
`PendingCleanupError` when any Session remains pending. The only override is the
explicit `init(..., allow_pending_cleanup=True)` risk acceptance; it is not the
default and does not remove the old Session from the registry.

Context cleanup uses a capture boundary so unexpected ordinary exceptions are
registered before the active reference is released. A cancelled
`retry_cleanup()` always leaves `RETRYABLE`.

### Manual recovery procedure

`MANUAL_REQUIRED` is not automatically retried by `retry_pending()`:

1. Read `registry.get_report(session_id)`.
2. Inspect `retained`, `errors`, and `previous_errors`.
3. Fix the physical/adapter cause (close the process, release the handle, remove
   the stale resource only after confirming its owner).
4. Call `await agent.manual_recover_cleanup(session_id)` (or
   `await registry.manual_recover(session_id)`) once the cause is cleared.
5. If it still fails, the report returns to `MANUAL_REQUIRED`; repeat the
   operator diagnosis. Never delete another process's lock file blindly.
6. Only after the summary is clean may the same Agent call `init()` again.

The Agent-level entry points are `agent.cleanup_summary()`,
`agent.retry_pending_cleanup()`, and `agent.manual_recover_cleanup(session_id)`.

### 2.5 Device fault classification

```text
DeviceDisconnectedError / TRANSPORT_FAILED -> immediate FAILED
DeviceFaultKind.CAPTURE_UNHEALTHY           -> after bounded unhealthy frames
ObservationProcessingError                  -> observation failure, Session stays usable
```

`DeviceSession.snapshot()`:
- `DeviceFault` → `record_fault()` and raise;
- `CaptureError(decode_error)` / OCR / XML / generic processing → processing error;
- black/non-ok frame → capture-unhealthy counter;
- a healthy source still wins over a non-fatal source failure;
- a fatal source fault is not hidden by a healthy source.

Control transport faults are reported by `McpActionTransport` through
`ActionResult.incident=transport_error` and `DeviceSession.record_fault()`.

### 2.6 UVC identity and configuration

```text
CLI --uvc-port-hint
  > ARTEMIS_UVC_PORT_HINT
  > ios.uvc_port_hint in JSONC
  > None
```

- `IosProfileConfig` validates the optional `ios` section; invalid config raises
  `IosConfigError`, never silently degrades.
- `probe_usb_inventory_result()` validates the `SPUSBDataType` JSON envelope:
  - valid empty list → `EMPTY`;
  - valid data → `OK`;
  - malformed/unavailable → `UNAVAILABLE`.
- Resolver checks serial uniqueness over the full Host inventory, then unique
  port path, then an exact `port_hint`; ambiguous candidates fail.
- UVC public errors inherit `ValueError`.
- The current capture card has no serial/topology, so live identity remains
  explicit `CONFIG_HINT`.

### 2.7 Receipt / goal semantics

```text
CREATED / DISPATCHED -> ADAPTER_ACKNOWLEDGED -> OBSERVED_EFFECT
                                              -> VERIFIED_SUCCESS (Checker only)
```

- Adapter ACK is not UI effect.
- `ActionEvidence.action_receipt` defaults to `{}`.
- Flash may promote an action to `observed_effect` only with effect evidence.
- `RunOutcome.goal_verified` is written only by the final Checker path.
- `ActionEvidence.goal_verified` remains false for action records.

### 2.8 UVC + HID topology: one rig, one driver, one profile (2026-11-19)

A capture card and a HID board are a rig, not a platform. The platform is what sits
behind the rig, and it enters only as declared policy.

```text
DeviceProfile uvc_hid  scope={ios, macos}
        |
        +-- request.platform == ios   -> build_ios_profile   -> IOS_POLICY
        +-- request.platform == macos -> build_macos_profile -> MACOS_POLICY
                                                |
                                     _build_uvc_hid_profile (shared assembly)
                                                |
                                   UvcHidDriver  (the rig's whole surface)
                                                |
                             IOSUvcHidDriver = UvcHidDriver + Spotlight launch
```

- **One driver.** Every rig capability lives in `drivers/uvc_hid.py`
  `UvcHidDriver`: the filtered frame and its named incidents, the verified tap,
  `validate_pointer` / `validate_pointer_by_diff`, `pointer_control()` for Reflex,
  the connect ritual and the BACK-is-a-gesture route. `IOSUvcHidDriver`
  (`drivers/ios/ios_uvc_hid_driver.py`) is a subclass that adds only
  `open_app`/`launch_app` (Spotlight, because iOS has no package manager).
- **One assembly order.** `drivers/factory.py::_build_uvc_hid_profile` owns
  config → crop probe → composition → descriptor+fingerprint → lease → capture/control
  → session → capability evidence → driver → context attach. `build_ios_profile` and
  `build_macos_profile` supply only the callables that differ (config, crop probe,
  composition check, screen-size reconciliation, policy, rig numbers, driver).
- **One topology profile.** `uvc_hid` declares `scope={ios, macos}` and dispatches its
  builder on `request.platform`. `ios.uvc_hid` remains a more specific alias: an iOS
  request still selects it first (more required capabilities), which a registry test
  pins.
- **The connect ritual is gated by policy.** `connect()` runs the pointer's own
  preflight/chord/anchor only when `home_screen or anchor_on_connect` is set; a
  windowed desktop (`DESKTOP_POLICY`) asks for neither and pays nothing.
- **Compat entries kept:** `build_ios_uvc_session` (CLI, calibrate, tests),
  `build_ios_profile`, `build_macos_profile`, `IOSUvcHidDriver`, `ios.uvc_hid`.
- **Prompt guidance is Profile data (P3, ADR-010 D7).** `agents/ios_shortcuts.py` is
  gone: the one copy of the iOS keyboard doctrine lives in
  `drivers/ios/extension.py` and arrives as `PromptGuidance` on the session. L2 keeps
  a single renderer, `agents/prompt_assembly.append_platform_guidance(prompt, ctx)`,
  which appends whatever the session installed and nothing when nothing was installed.
  There is no `if platform == "ios"` left in the prompt path.

## 3. Current completion status

| Area | Status | Evidence |
|---|---|---|
| Agent → Controller runtime cut | Complete | no `.controller` access in Agent/Graph; architecture tests |
| ObservationPort injection | Complete | `ctx.observation_port` required; no `get_screen_data` in Agent/Graph |
| ActionReceipt source | Complete | only `ActionDispatchResult`; helper/legacy no ACK |
| LangChain DTO isolation | Complete | `actions/results.py` has no LangChain import; interface adapter |
| Session cleanup state/report/retry | Complete | `CleanupState`, `SessionCloseReport`, retry/manual tests |
| Host cleanup recovery | Complete | bounded `retry_pending` in clean/init/next-task guard, `manual_recover`, manual-required result |
| Host CleanupRegistry | Complete | stable Agent-lifetime registry; Context registration; clean/init refusal, consecutive-task lease conflict, cancel-retention tests |
| Lease failure retention | Complete | `safe_unlink=False` and retry tests |
| UVC inventory/config | Complete for code; real multi-card unavailable | schema/config/CLI/factory tests |
| Device fault classification | Complete | processing/capture/transport tests |
| iOS/Android normal paths | Real-device PASS before latest minor docs | smoke/Flash/Pro, fault-injection report |
| R3.8 real matrix | Partial | AND-02 TCP unavailable; multi-card/hardware unlink via one-card rig limited |
| R4 public contract freeze | Complete for current Android/iOS runtime | `tests/unit/contracts/`; macOS/TV pending |
| macOS / TV | Not started | ADR-012 Proposed; Phase 7/8 deferred |

## 4. Known boundaries

- `McpActionExecutor` remains a legacy L1 helper implementation; it still has an
  internal Controller but is not exposed to Agent code. Retiring it is separate.
- `BaseDeviceDriver` / `UnifiedMobileController` remain compatibility facades for
  some non-Agent paths; they are not the Agent observation contract.
- Validator `_absorb_post_screenshot` still writes an action post screenshot to
  DataEngine; this is action-evidence absorption, not the Agent ObservationPort path.
- `get_screen_data()` remains public for non-Agent/legacy callers; Agent/Graph
  callers are forbidden by architecture tests.
- `tests/unit/architecture/test_observation_injection_identity.py` proves Planner,
  Checker, Graph and ActionService all consume the exact same
  `ctx.observation_port` object instance, not merely four values read separately.
- No real multi-capture-card selection, TCP ADB, or real `safe_unlink` failure has
  been demonstrated on hardware.
