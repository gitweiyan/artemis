# Device Access Implementation Audit (PR-00)

- **Date:** 2026-11-14
- **Branch:** `integration/10101205-all-fixes`
- **HEAD audited:** `eac6dac` (`docs(architecture): define capability-driven device access and revise macOS ADR`)
- **Baseline:** `eac6daca189a9a1e409332939c4bcc43285b0554`
- **Scope:** actual call chains, implementation status, ADR gates, PR-DA-1/PR-DA-2 file plan, and macOS spike.
- **Code changes in this audit:** none. This is a preflight/audit only.

> The working tree still contains the user's `config/artemis.jsonc` modification and untracked
> `docs/SHOWCASE_RESULT_*.md`, `docs/test*.md` and `docs/device-access-arch-20261114.md`.
> They were not staged, reset, or modified.

## 1. Executive summary

The Android/iOS runtime is substantially implemented and the R4 public contract is frozen.
The new device-access documents and revised ADR-012 are present after the branch update, but
macOS and the Remote Device Channel are still **design-only**.

The audit found four implementation gaps that must be resolved before DA-1/DA-2 code:

1. The normal L1 bootstrap can select `ControllerObservationPort` even though constructing
   that controller creates a `DeviceSession` as a side effect. The Session is then not used
   as the authoritative observation path.
2. `UIHierarchySnapshot`/`UINode` do not exist, and the current `ActionCommand` has no
   `snapshot_id`/`node_id`/`deadline` fields. An AX-tree node cannot be dispatched through
   the existing action contract.
3. The Remote Device Channel and its Proxy-to-Port seam are not defined. The current
   `ObservationPort`/`ActionDispatchPort`/`DeviceSession` contracts are in-process only.
4. Native PyObjC Accessibility is not currently importable (`ApplicationServices` and
   `ScreenCaptureKit` are absent). System Events can read the AX tree, but it is only a
   read-only diagnostic fallback, not the planned narrow PyObjC adapter.

ADR-012 remains **Proposed**. ADR-014 and ADR-015 do not exist yet. Per the plan, no public
contract or production macOS/remote implementation may be added until those decisions are
Accepted.

## 2. Actual call chains

### 2.1 Agent composition and DeviceSession creation

```text
AgentBase.init
  -> _init_internal
       -> resolve device / DeviceContext
       -> AgentBase._run_task
            -> ArtemisContext(device_session=None, cleanup_registry=...)
            -> attach_action_service(context)
                 -> no observation_port, no device_session
                    -> UnifiedMobileController(ctx)
                         -> get_driver(ctx)
                              -> create_driver(ctx)
                                   -> _composition_request(ctx)
                                   -> builtin_registry()
                                   -> select_device_profile()
                                   -> build_android_profile / build_ios_profile
                                        -> ctx.device_session = DeviceSession(...)
                    -> ctx.observation_port = ControllerObservationPort(ctx, controller)
            -> async with context
                 -> graph / Flash / Checker observe through ctx.observation_port
                 -> ActionService uses McpActionPort(McpActionTransport(ctx))
```

Evidence:

- `third_party/mobile_use/sdk/agent.py::AgentBase._init_internal/_run_task`
- `artemis/interfaces/action_bootstrap.py::attach_action_service`
- `artemis/drivers/factory.py::create_driver/build_android_profile/build_ios_profile`
- `artemis/devices/registry.py::builtin_registry`

**Important finding — Session authority is bypassed in the normal no-Session bootstrap.**

`attach_action_service` checks `ctx.device_session` before constructing the controller:

```python
if ctx.observation_port is None:
    if ctx.device_session is not None:
        ctx.observation_port = SessionObservationPort(ctx)
    else:
        ctx.controller = UnifiedMobileController(ctx)  # get_driver() creates ctx.device_session
        ctx.observation_port = ControllerObservationPort(ctx, ctx.controller)
```

Constructing `UnifiedMobileController` calls `get_driver()`, whose profile builder assigns
`ctx.device_session`. But the branch has already passed the `device_session is None` check,
so the resulting port is `ControllerObservationPort`, not `SessionObservationPort`.

A focused in-process reproduction confirmed this ordering: after the fake controller set
`ctx.device_session`, `attach_action_service` still produced `ControllerObservationPort`.

Impact:

- Graph/Flash observation in the normal composition may use the legacy controller path,
  even though a `DeviceSession` exists.
- The Session receives cleanup ownership, but is not necessarily the observation authority.
- A Remote ObservationPort must not be injected through this ambiguous branch.

### 2.2 Android observation

There are two reachable observation paths:

```text
ControllerObservationPort.screen_data()
  -> UnifiedMobileController.get_screen_data()
       -> AndroidAdbDriver.get_screen_data()
            -> AccessibilityClient.get_screen_data() or UIAutomatorClient.get_screen_data()
            -> fallback AdbDevice.screenshot()
            -> parse/filter flat UI elements
```

or:

```text
SessionObservationPort.screen_data()
  -> DeviceSession.snapshot()
       -> AppAutomationSource.snapshot()
            -> AndroidAdbDriver.get_screen_data()
                 -> helper / UIAutomator2 / ADB screenshot
```

Evidence:

- `artemis/perception/observation.py::ControllerObservationPort/SessionObservationPort`
- `artemis/drivers/android/adb_driver.py::get_screen_data`
- `artemis/clients/accessibility_client.py::get_screen_data`
- `third_party/mobile_use/clients/ui_automator_client.py::get_screen_data`
- `artemis/perception/app_automation.py::AppAutomationSource`

The helper path is one `/snapshot?fields=xml` call on Android 11+; UI2 performs an ADB
screenshot plus `dump_hierarchy`. The driver retains a headless 1x1 PNG fallback and
`last_capture_error`; `AppAutomationSource` turns that into `DeviceDisconnectedError`.

Current hierarchy is flat:

```text
Android XML -> parse_ui_hierarchy() -> [ {text, resource_id, class, bounds, center} ]
```

Parent/child links, role/state metadata and AX-equivalent structure are discarded.

### 2.3 Android action

```text
ActionService.execute
  -> DeviceActionService
       -> ActionCommand
       -> McpActionPort.dispatch
            -> McpActionTransport.call
                 -> get_action_session()
                      -> AdbActuator
                           -> UnifiedMobileController
                                -> AndroidAdbDriver.tap/swipe/input_text/press_key
                                     -> DeviceSession.control_for(absolute=True)
                                          -> AppControlSink
                                               -> driver method with _session_dispatch_depth
                                                    -> legacy ADB/helper implementation
```

Evidence:

- `artemis/actions/service.py`
- `artemis/actions/device_actions.py`
- `artemis/mcp/action_port.py`
- `artemis/mcp/action_transport.py`
- `artemis/mcp/actuators/adb.py`
- `artemis/drivers/android/adb_driver.py` (`_session_dispatch_depth`)

This path does pass through a Session control sink, but only after entering the legacy
`UnifiedMobileController -> AdbActuator -> AndroidAdbDriver` facade. It is not a direct
`ActionService -> DeviceSession.control` path. The Android driver has both session-dispatched
and `_legacy` action implementations for re-entrancy.

### 2.4 iOS UVC/HID

Observation:

```text
SessionObservationPort or ControllerObservationPort
  -> IOSUvcHidDriver.get_screen_data / snapshot_frame
       -> DeviceSession.snapshot()
            -> UvcSource.snapshot()
                 -> UvcCapture.grab()
                      -> ffmpeg AVFoundation
```

Action:

```text
ActionService -> McpActionPort -> McpActionTransport
  -> AdbActuator / UnifiedMobileController
       -> IOSUvcHidDriver.tap/swipe/input_text/press_key
            -> DeviceSession.control_for(absolute=False)
                 -> IOSControlSink
                      -> PointerSession / SessionTapController
                           -> Esp32BridgeControl / serial HID
```

Evidence:

- `artemis/drivers/factory.py::build_ios_profile`
- `artemis/devices/ios_uvc.py::build_ios_uvc_session`
- `artemis/perception/uvc.py::UvcSource`
- `artemis/control/ios_hid.py::IOSControlSink`
- `artemis/adapters/esp32_control.py`
- `artemis/drivers/ios/ios_uvc_hid_driver.py`

The same legacy-controller wrapper is still in the path, but the low-level actions reach the
Session's HID sink. `IOSUvcHidDriver` also provides pointer precheck and platform extension
behavior.

### 2.5 Profile registry and DeviceSession

```text
create_driver
  -> _composition_request
       platform "ios"  -> profile_id ios.uvc_hid
       platform "mock" -> profile_id mock.screen
       otherwise       -> android.app
  -> builtin_registry
       profiles: android.app, ios.uvc_hid, mock.screen
  -> select_device_profile
  -> profile.build
       -> build_android_profile / build_ios_profile / build_mock_profile
            -> ctx.device_session = session
            -> return ProfileBuild
  -> create_driver returns ProfileBuild.driver
```

Evidence:

- `artemis/drivers/factory.py::_composition_request`
- `artemis/devices/registry.py::builtin_registry`
- `artemis/devices/registry.py::select_device_profile`

No `macos` platform, profile, builder, or descriptor branch exists. `DevicePlatform` has only
`ANDROID` and `IOS`; `descriptor_from_device_context` accepts Android, iOS and Mock only.
`AgentBase._init_internal` treats every non-iOS platform as ADB-required.

### 2.6 SDK/MCP capability exposure

- `artemis/sdk/agent.py::Agent` is the high-level SDK surface; it creates the context and
  delegates `run_task` to `AgentBase`.
- `artemis/interfaces/action_bootstrap.py` injects `ActionService`, `ObservationPort`, and
  the helper `McpActionExecutor`.
- `McpActionExecutor` remains an active helper/non-device tool path; device actions are
  selected by `ActionService` via `action_tool_names`.
- `artemis/mcp/adb_server.py`, `artemis/tools/mobile/launch_app.py`,
  `artemis/agents/video_analyzer/`, `artemis/controllers/unified_controller.py` and
  `artemis/mcp/actuators/adb.py` still have direct `get_driver()`/`get_controller()`/
  `UnifiedMobileController` usage.
- `BaseDeviceDriver` remains the compatibility facade; it is not removable in this PR.

### 2.7 Compatibility callers that must not be broken

Active/high-signal callers:

- `artemis/controllers/unified_controller.py`
- `artemis/controllers/controller_factory.py`
- `artemis/mcp/actuators/adb.py`
- `artemis/mcp/action_executor.py`
- `artemis/mcp/adb_server.py`
- `artemis/tools/mobile/launch_app.py`
- `artemis/agents/video_analyzer/video_analyzer.py`
- `third_party/mobile_use/utils/app_launch_utils.py`

The complete list of `BaseDeviceDriver` imports includes the tool modules and
`artemis/tools/base.py`; P9-B must inventory these only after the macOS contract/smoke gate.

## 3. Current implementation status matrix

| Area | Status | Evidence / boundary |
|---|---|---|
| L1 Agent composition | Implemented | `AgentBase` + `ArtemisContext` |
| Android observation | Real device path | Helper/UI2 + ADB fallback; flat hierarchy |
| Android action | Real device path through legacy facade | `AdbActuator -> UnifiedMobileController -> driver -> Session sink` |
| iOS observation | Real device path | UVC + `UvcSource` |
| iOS action | Real device path | `IOSControlSink` + ESP32 HID |
| Profile registry | Android/iOS/Mock only | `builtin_registry` |
| `DeviceSession` / Lease / cleanup | Implemented | R3.7 tests and real-device evidence |
| R4 public contract | Frozen for mobile | `tests/unit/contracts` |
| Structured UI hierarchy | **Missing** | `UIElement` is flat text/bounds/resource_id |
| Remote Device Channel | **Missing** | No runtime/device_channel or remote proxy module |
| macOS adapter/profile | **Design-only** | `MACOS_PROFILE_DESIGN.md`; no `artemis/drivers/macos` |
| macOS capture | Host command works | `screencapture` verified; not an ARTEMIS profile |
| macOS AX | Partial dependency risk | PyObjC `ApplicationServices` absent; System Events read-only works |
| macOS input | Unverified | `CGPreflight*` true; actual UI effect NOT RUN |
| Privacy redaction | Plan only | `PRIVACY_REDACTION_RETENTION_PLAN.md`; no implementation |
| `macos` pytest marker | Missing | `pyproject.toml` marker/filter does not include it |

## 4. ADR approval checklist

| ADR | Current state | Required action |
|---|---|---|
| ADR-001…011 | Accepted | Use as-is; no re-approval for this audit |
| ADR-012 | **Proposed**, revised 2026-11-14 | User/owner must accept or request changes before production macOS implementation |
| ADR-013 | File Accepted; **missing from `docs/adr/README.md`** | Add index row; no semantic change |
| ADR-014 | **Does not exist** | Author Remote Device Channel decision: transport, TLS/auth, identity, envelopes, reconnect, cancellation, idempotency, artifact/privacy |
| ADR-015 | **Does not exist** | Author Structured UI Hierarchy decision: DTO, NodeRef/snapshot lifetime, coordinates, redaction, compatibility, ObservationPort method |
| ADR-004 extension | Accepted but no node/deadline fields | Decide whether `ActionCommand` gains `snapshot_id`, `node_id`, `session_id`, `deadline`; otherwise AX nodes cannot drive actions |
| ADR-003 extension | Accepted but no macOS endpoint/identity branch | Define self-host macOS endpoint/resource identity or explicitly use an existing endpoint kind |

The current `docs/adr/README.md` table ends at ADR-012; ADR-013 must be added, and ADR-014/015
must be added only when their records actually exist.

## 5. PR-DA-1 exact file change plan (pending ADR-015)

### New files

| File | Purpose |
|---|---|
| `artemis/perception/hierarchy.py` | Immutable `UIHierarchySnapshot`, `UINode`, optional `UIHierarchySource` protocol, serialization helpers |
| `artemis/drivers/android/hierarchy.py` modification | Add parent/child-preserving Android XML normalizer; keep `parse_ui_hierarchy()` compatibility |
| `tests/fixtures/android/hierarchy.xml` | Multi-level Android XML fixture (text, resource-id, states, bounds) |
| `tests/unit/perception/test_ui_hierarchy_contract.py` | Validation, parent/child, empty/duplicate/missing parent, truncation |
| `tests/unit/perception/test_ui_hierarchy_serialization.py` | Deterministic serialize/deserialize round-trip |
| `tests/unit/drivers/android/test_hierarchy_normalizer.py` | XML → `UIHierarchySnapshot` |
| `tests/unit/architecture/test_hierarchy_import_boundaries.py` | No Android SDK/PyObjC/platform imports in L3 DTO |

### Modified files

| File | Change |
|---|---|
| `artemis/perception/app_automation.py` | Expose optional hierarchy from retained raw XML; preserve `UIElement` projection |
| `artemis/perception/observation.py` | Add optional hierarchy access only after ADR-015 names the method; do not change `screen_data()`/`observe()` signatures |
| `tests/unit/contracts/test_public_contract_freeze.py` | Add a compatibility assertion that existing `UIElement`/`ScreenData` fields are unchanged |
| `docs/architecture/CURRENT_ARCHITECTURE.md` | Add the optional hierarchy path only after implementation |

### Explicitly not in DA-1

- Do not add `snapshot_id`/`node_id` to `ActionCommand` until ADR-004/015 approve the action
  semantics.
- Do not make `PerceptionSource.ui_tree()` mandatory; UVC and camera sources may return
  `None`.
- Do not change frozen `UIElement` fields in place.

## 6. PR-DA-2 exact file change plan (pending ADR-014)

### New files

| File | Purpose |
|---|---|
| `artemis/runtime/device_channel/__init__.py` | Public channel package |
| `artemis/runtime/device_channel/messages.py` | Typed versioned envelopes and payloads |
| `artemis/runtime/device_channel/protocol.py` | Version negotiation, validation, message dispatch |
| `artemis/runtime/device_channel/connection.py` | Loopback and authenticated persistent transport |
| `artemis/runtime/device_channel/client.py` | Runtime-side outbound client |
| `artemis/runtime/device_channel/server.py` | Agent-side connection/session router |
| `artemis/runtime/device_channel/registry.py` | Device/runtime identity registry |
| `artemis/runtime/device_channel/errors.py` | Protocol/auth/disconnect/ambiguous-action errors |
| `artemis/devices/remote/__init__.py` | Remote device package |
| `artemis/devices/remote/observation_proxy.py` | Remote `ObservationPort` adapter |
| `artemis/devices/remote/action_proxy.py` | Remote `ActionDispatchPort` adapter |
| `artemis/devices/remote/session_proxy.py` | Session handle/close/cleanup proxy, not a second local DeviceSession |
| `artemis/devices/remote/capability_proxy.py` | CapabilityView snapshot/proxy |
| `artemis/interfaces/cli/commands/macos_runtime.py` | Local Runtime CLI entry (`artemis macos-runtime`) |
| `tests/unit/runtime/device_channel/test_protocol.py` | Version/schema/unknown message |
| `tests/unit/runtime/device_channel/test_connection.py` | Loopback/client/server lifecycle |
| `tests/unit/runtime/device_channel/test_reconnect.py` | Disconnect/reconnect/cleanup retention |
| `tests/unit/runtime/device_channel/test_idempotency.py` | Duplicate command ID, ambiguous dispatch, no replay |
| `tests/unit/devices/remote/test_observation_proxy.py` | Remote observation/frame identity |
| `tests/unit/devices/remote/test_action_proxy.py` | Remote dispatch/receipt |
| `tests/integration/test_remote_device_channel.py` | Separate-process end-to-end |

### Modified files

| File | Change |
|---|---|
| `artemis/interfaces/action_bootstrap.py` | Inject remote ports explicitly; do not let remote mode pass through the legacy Controller fallback |
| `artemis/context.py` | Add only approved remote proxy/session fields; do not put platform handles on the context |
| `artemis/interfaces/cli/main.py` | Register `macos-runtime` command |
| `pyproject.toml` | Add `macos` pytest marker and exclude it from the default suite; add CLI entry if needed |
| `artemis/core/actions.py` | Only after ADR-004 approval: add approved command correlation/deadline fields if required |
| `docs/adr/README.md` | Add ADR-014/015 and index updates |

### Blocking decisions before these files are written

1. ADR-014 must choose the transport and auth model (WebSocket TLS is a candidate; not yet a
   decision).
2. ADR-014 must define how remote `ActionReceipt` is produced, how cancellation crosses the
   channel, and what happens to a Session when the channel dies.
3. ADR-015 must define the ObservationPort hierarchy method and `NodeRef` stale semantics.
4. The remote proxy must not silently replace the normal L1 `ControllerObservationPort`
   branch; the bootstrap ordering issue in §2.1 must be fixed first.

## 7. macOS technical spike — actual environment results

### Machine

```text
macOS 26.4 (Build 25E246)
arm64
uv Python 3.12.11
```

### Dependency check

| Dependency | Result |
|---|---|
| `Quartz` | available |
| `AppKit` | available |
| `Foundation` | available |
| `objc` | available |
| `ApplicationServices` | **not importable** |
| `ScreenCaptureKit` | **not importable** |

`Quartz` in this environment exposes no `AXIsProcessTrusted`, `AXUIElementCreateApplication`
or `AXUIElementCopyAttributeValue`; those require the missing ApplicationServices framework.

### Permissions

```text
CGPreflightScreenCaptureAccess: True
CGPreflightPostEventAccess:     True
CGPreflightListenEventAccess:   True
```

`System Events` / AppleScript access works in the current process and can read:
window names, frontmost application, window position/size, and `entire contents` of a
Chrome window. This is useful for a diagnostic fallback but is not the planned typed PyObjC
AX adapter.

**Actual CGEvent UI effect: NOT RUN.** Preflight authorization is not proof that a click or
key event reaches the intended application. M7–M10 remain unverified.

### Display / capture

```text
Active displays: 1 (display id 1)
Display bounds:  (0,0) 1728 x 1117 points
Display pixels: 3456 x 2234 (backing scale 2.0)
On-screen windows: 45
```

Direct capture:

```text
/usr/sbin/screencapture -x -t png /tmp/pr00-screen.png
  -> PNG 3456 x 2234 RGBA
```

Window capture:

```text
Chrome window id 1886: 1728 x 994 points at (0,33)
/usr/sbin/screencapture -x -o -l 1886 /tmp/pr00-window.png
  -> PNG 3456 x 1988 RGBA
```

This proves the Retina display/window capture path and the existence of a real window
identity/frame. It does not prove ARTEMIS's macOS Profile; no production adapter exists.

### Environment conclusion

```text
Capture:                 AVAILABLE
Display/window metadata: AVAILABLE
Native AX PyObjC:        BLOCKED (ApplicationServices not installed)
System Events AX:        AVAILABLE as read-only diagnostic fallback
CGEvent authorization:   AVAILABLE by preflight
Real input effect:       NOT RUN
```

## 8. Baseline verification

```text
uv run pytest tests/unit -q
  3947 passed, 9 skipped, 88 warnings, 147.07s

uv run pytest tests/unit/contracts tests/unit/architecture -q
  36 passed

uv run pyright --project pyright-core.json
  0 errors, 0 warnings, 0 informations

uv run ruff check
  All checks passed
```

`uv run ruff format --check .` still reports 28 files requiring formatting; this is existing
workspace debt, not introduced by this audit.

## 9. Gate decision

PR-00 is complete as an audit, but **DA-1/DA-2 implementation is not started**.

Before implementation:

1. Accept or revise ADR-012 (currently Proposed).
2. Create and accept ADR-014 and ADR-015.
3. Fix the L1 observation bootstrap ordering so a Session created during controller
   construction is re-evaluated as the authoritative observation source.
4. Decide whether the first macOS slice is local-only or must include M11 remote E2E; if
   local-only, do not gate MAC-1/2/3 and the local Finder smoke on DA-2.
5. Add native AX dependency (`ApplicationServices`) or explicitly scope the first slice to a
   read-only System Events fallback; do not call the latter a complete AX implementation.
6. Add `macos` marker/filter and the privacy redaction prerequisite before real AX data is
   persisted or transported.

No production code, public DTO, or macOS Profile was changed in this PR-00 audit.
