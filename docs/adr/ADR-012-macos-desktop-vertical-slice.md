# ADR-012: macOS Device Runtime Vertical Slice

- **Status:** Proposed (revised 2026-11-14; not yet Accepted)
- **Date:** 2026-11-14
- **Owners:** ARTEMIS architecture maintainers
- **Blocks:** Phase 7 production implementation; P9-B (retirement of Mobile-specific BaseDeviceDriver APIs)
- **Related:** ARCHITECTURE_CONTRACT.md, DEVICE_ACCESS_ARCHITECTURE.md, DEVICE_ACCESS_MIGRATION_PLAN.md, MACOS_PROFILE_DESIGN.md, ADR-003/004/005/010/014/015, tests/fixtures/macos

> This ADR is a proposed implementation decision. It does not authorize P9-B or claim that a production macOS adapter, remote Device Channel, or real-Mac evidence already exists.

---

## 1. Context

The current branch has a stable Android/iOS Device Runtime contract baseline, but macOS remains design-only:

- DeviceSession owns multiple perception sources, control sinks and resource leases.
- CapabilityManifest / CapabilityView distinguish declared, available, verified, unavailable and unknown capabilities.
- Android has a software-oriented ADB/UIAutomator/helper path.
- iOS has an established external UVC + ESP32/TinyUSB HID path.
- artemis/platform/darwin.py is the ARTEMIS Host OS PAL, not a controlled-macOS adapter.
- artemis/drivers/macos does not yet contain a production target adapter.
- UIElement is a flat compatibility projection (text, bounds, resource_id), not a complete AX/UI hierarchy wire contract.
- In-process ObservationPort / ActionDispatchPort contracts do not constitute a remote Agent-to-Runtime protocol.

The product requirement is that the Agent Backend may run on a different machine. The target Mac must therefore host only the platform-facing Runtime component; it must not host or duplicate the Planner/LLM/Agent orchestration.

The architecture also permits an External Hardware Runtime (UVC + HID) when software installation is unavailable. That is a separate access topology and is not required to implement the first macOS software slice.

## 2. Decision drivers

1. **Agent/Runtime separation:** the Agent Backend may be local or remote; the macOS Runtime executes on the target Mac.
2. **No platform branch in Agent:** macOS differences stay in L4 adapters/Profile and transport.
3. **Capability truthfulness:** permission, helper, capture and input capabilities are probed and evidence-backed.
4. **Structured observation:** the AX result must be represented in a versioned, transport-safe DTO, not a native AX object or lossy text-only list.
5. **Safe input:** process-targeted input is preferred when supported; global foreground input is an explicitly declared mode, not a silent fallback.
6. **Evidence:** dispatch ACK, observed UI effect and goal verification remain separate.
7. **Incremental implementation:** preserve Android/iOS behavior, existing compatibility facades and Reflex runtime.

## 3. Considered options

### A — Run the full Agent on the target Mac

Rejected. It couples task orchestration, model access and Agent lifecycle to the target machine. It also fails the remote-backend deployment requirement.

### B — Install a thin macOS Device Runtime on the target Mac

**Recommended.** A signed Companion / user-session Runtime provides local AX, window, capture and input access. It communicates with the Agent Backend through a Device Channel. Only platform I/O and Session/resource ownership live on the target.

### C — External UVC + HID bridge only

Valid as a separate access topology when the Mac exposes a compatible video output and accepts the selected HID device. It cannot provide AX hierarchy and is not a universal fallback. It remains optional and outside the first software vertical slice.

### D — Hybrid local Runtime + external bridge

Supported by the overarching architecture but deferred. It requires explicit per-source/per-sink precedence, capability evidence and duplicate-action prevention.

## 4. Proposed decisions

### D1 — Deployment boundary

- The controlled Mac runs a macOS Device Runtime in the logged-in interactive user session.
- The Agent Backend may run on the same Mac, another workstation or a remote server.
- The Runtime owns OS handles, TCC permission checks, capture processes, input state, DeviceSession, ResourceLease and cleanup.
- The Agent owns planning, task state, validation and goal verification.
- The Runtime initiates an authenticated outbound Device Channel connection where practical; do not require an inbound public listener on the target Mac.
- A LaunchAgent or user-launched Companion is acceptable. A root daemon without the interactive user's GUI/TCC context is not the default execution model.

### D2 — Access topology

The first macos.desktop Profile is Software Runtime. The Profile must not infer this from platform_family=macos; it is selected because the required local adapters and permissions are actually available.

The architecture allows a future macos.external_uvc_hid or hybrid Profile only after physical display-output and HID compatibility are demonstrated. Do not add a fake fallback or advertise UVC/HID when there is no valid endpoint.

### D3 — Capture and window metadata

First implementation proposal:

- Use /usr/sbin/screencapture as a bounded subprocess for the first real window/display capture.
- Apply a finite timeout; verify process result, output existence, PNG/JPEG signature and decoded dimensions. Do not trust exit code alone.
- Prefer a window-scoped capture for the initial Finder smoke. Keep display capture as a separately declared capability/path.
- Isolate capture behind the macOS Observation Adapter so ScreenCaptureKit can replace or complement it later.
- Enumerate windows/displays and capture the window identity/frame at observation time. Window IDs are ephemeral and cannot be treated as durable device IDs.

ScreenCaptureKit is a candidate native backend, not a prerequisite for the first slice. Backend choice must be verified against the supported macOS build and permission behavior.

### D4 — Accessibility Tree

- Use the macOS Accessibility API through a narrow PyObjC adapter.
- The adapter reads the target application's AX hierarchy locally and normalizes it into the additive UIHierarchySnapshot / UINode contract defined by the Device Access Architecture.
- The first tree implementation must preserve parent/child links, role, label, value (redacted), enabled/visible/focused state, bounds and supported actions where available.
- AX references and native objects never cross the Device Channel. A remote action references a snapshot-local node ID or screen target, and the Runtime resolves it locally.
- osascript / System Events may be used as a diagnostic or explicitly limited read-only fallback only. It must not be reported as a complete AX Tree implementation.
- AX unavailable, unsupported elements, stale elements and permission denial are distinct outcomes. No silent success or fabricated tree.
- The existing UIElement contract remains unchanged; a separately tested additive DTO is required before production AX integration.

### D5 — Input and control

- Implement mouse/keyboard as a macOS ControlSink, independent of the observation source.
- Prefer process-targeted Quartz events when the implementation spike proves the required mouse/keyboard semantics on the supported OS versions.
- Do not depend on private WindowServer APIs in the first production slice.
- Global/foreground input is a separate capability and policy mode. It must be explicit, observable and allowed to take focus; it must not silently replace a failed process-targeted event.
- If the application must be activated or the foreground changed, dispatch the activation action and then observe the actual active application/window/focus.
- Text input must verify the focused target. Unicode and multiline behavior must be tested. If pasteboard is used, preserve and restore the user's clipboard and report failures.
- Held keys/buttons must be released on cancel, error, timeout and Session close.

### D6 — Permissions as runtime capabilities

Probe permissions independently and report the dependent capabilities:

| Permission / condition | Dependent capability | Required in first slice |
|---|---|---|
| Screen Recording | display/window frame capture | Yes |
| Accessibility | AX hierarchy and AX metadata | Yes for AX path |
| Post Events / input authorization | native input path, where enforced by the OS | Probe and verify |
| Input Monitoring | observation of physical user input, if used by presence monitor | Optional unless that monitor is selected |
| Automation / Apple Events | app activation/automation through Apple Events | Optional; do not make it a default prerequisite |

Unknown permission state is not available. Permission denial maps to capability_unavailable with user-actionable remediation. Do not try to bypass TCC. Permission changes may require restarting the relevant capture or Runtime process.

### D7 — User presence, cancellation and input safety

- Add a Runtime-side UserPresenceMonitor where the chosen input-observation permission supports it.
- A detected user takeover cancels the active Agent action according to policy.
- Cancellation propagates over the Device Channel and into the local action.
- The Runtime releases all held keys/buttons before confirming cancellation/cleanup.
- If user-presence detection is unavailable, report the capability as unavailable and retain the explicit foreground interaction policy; do not claim takeover detection.

### D8 — Remote Device Channel

The first remote-capable slice uses the shared, versioned Device Channel envelope. At minimum it supports:

- device registration / heartbeat / capability updates;
- Session open / close / cleanup report;
- observe request / screenshot + structured AX snapshot response;
- mouse/keyboard action dispatch and ActionReceipt;
- cancellation and held-input release confirmation;
- trace, observation, frame, window and transform identity.

Security requirements: authenticated device identity, TLS (mutual authentication or equivalent per-device credentials), request deadlines, bounded payloads, artifact references, redaction and explicit retry/idempotency rules.

No raw AX references, CGEvent instances, process handles or local paths may be sent to the Agent. An ambiguous transport result for a non-idempotent click/key is not automatically replayed; the Agent requests a fresh observation and resolves uncertainty.

### D9 — Coordinates and freshness

Use the coordinate model in MACOS_PROFILE_DESIGN.md, preserving at least:

- HOST_LOGICAL, DISPLAY_PIXEL, WINDOW_POINT, WINDOW_PIXEL, AGENT_POINT;
- frame ID, window ID, display ID, window frame, display origin, scale/rotation and transform_id;
- action reference to the source frame/snapshot, window, transform and target point.

Window move/resize, display reconfiguration, rotation/scale change or a newer incompatible snapshot invalidates the old coordinate/node reference. Return a typed stale/coordinate error; never silently clamp or execute against a different window.

### D10 — macOS Profile and adapter structure

    artemis/drivers/macos/
      profile.py
      capabilities.py
      permissions.py
      errors.py
      observation/
        capture.py
        windows.py
        accessibility.py
        hierarchy.py
        geometry.py
      control/
        process_events.py
        keyboard.py
        input_state.py
        pasteboard.py
      runtime/
        companion.py
        presence.py
        cancellation.py
        window_session.py

- Register an additive macos.desktop Profile through the existing Adapter/Profile Registry.
- Reuse DeviceSession, shared Observation/Control contracts, Capability Registry, ResourceLease and Session cleanup.
- Keep target-specific code out of artemis/platform/darwin.py.
- Do not add macOS branches to Planner, Operator, Checker, Flash or Pro.
- Do not embed a second Agent, Session manager or policy engine from another automation framework.

## 5. First acceptance slice

The first end-to-end target is a disposable Finder window and a harmless text/search field. It must not mutate system settings or credentials.

| ID | Acceptance | Evidence |
|---|---|---|
| M1 | Runtime starts in logged-in user session and registers device identity | Runtime log + device registration |
| M2 | Permission matrix reports Screen Recording / Accessibility / input states honestly | capability snapshot |
| M3 | Enumerate display/window/focus metadata | window/display descriptor |
| M4 | Capture a known Finder window with timeout/output validation | frame artifact + geometry |
| M5 | Read Finder AX hierarchy and normalize it | UIHierarchySnapshot fixture + real node sample |
| M6 | Reject stale snapshot/node/window/transform references | typed stale error test |
| M7 | Send a safe pointer action through the selected input mode | ActionReceipt |
| M8 | Send ASCII, CJK, emoji and multiline text into a disposable field | post-observation evidence |
| M9 | User takeover or cancellation stops the action | cancellation trace |
| M10 | Cancel/error/close releases every held key/button | input-state report |
| M11 | Device Channel works with Agent Backend on a different process/machine | remote observe/action trace |
| M12 | Re-observation proves the UI effect; Checker alone verifies the user goal | ObservationEvidence + RunOutcome |

Mock and fixture tests are necessary but do not satisfy the real-Mac acceptance. Record macOS version/build, Runtime/adapter versions, display configuration, permission states, device/session IDs, observation/frame/snapshot IDs, action receipts, post-observations and cleanup report.

## 6. P9-B activation gate

P9-B remains blocked until all of the following are true:

1. The macOS Profile passes the same public Adapter Contract suite as Android/iOS.
2. The real-Mac M1–M12 smoke passes, including remote Device Channel execution.
3. Capability evidence is stored with OS/build, permission and display fingerprint.
4. All remaining BaseDeviceDriver Mobile-specific callers have a migration inventory.
5. A separate PR/ADR explicitly approves each compatibility API removal.

This ADR does not itself authorize removal of BaseDeviceDriver, UnifiedMobileController, legacy MCP helpers or Reflex compatibility paths.

## 7. Non-goals

- Running the Agent/LLM/Planner on the controlled Mac.
- App Store / MDM distribution in the first slice.
- Requiring ScreenCaptureKit before the first capture smoke.
- Requiring AX semantic actions for every control; mouse/keyboard remain the baseline actuation contract.
- Treating System Events output as a guaranteed complete AX Tree.
- Making UVC + HID a mandatory macOS fallback.
- Rewriting Android/iOS drivers or the Agent Core.
- Activating P9-B as part of the macOS adapter PR.

## 8. Rollback

The macOS Profile is additive. Disable/unregister it without affecting Android/iOS. If capture, AX, input permissions or remote transport fail, preserve the existing profiles and keep macOS capability unavailable. No compatibility API is removed and no schema migration is required by this ADR alone.

## 9. Decision log

| Date | Status | Change | Rationale |
|---|---|---|---|
| 2026-11-10 | Proposed | Initial self-host macOS proposal | First macOS vertical slice |
| 2026-11-14 | Proposed | Rewritten around Software / External Hardware / Hybrid access and remote Agent separation | Agent Backend may be remote; AX must use a structured transport-safe contract |
