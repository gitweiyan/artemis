# Device Access Architecture — Migration Plan

- **Status:** Proposed execution plan
- **Date:** 2026-11-14
- **Baseline branch:** integration/10101205-all-fixes
- **Architecture:** DEVICE_ACCESS_ARCHITECTURE.md
- **macOS decision:** ADR-012-macos-desktop-vertical-slice.md
- **Remote channel decision:** ADR-014-remote-device-channel.md (Proposed)
- **UI hierarchy decision:** ADR-015-structured-ui-hierarchy.md (Proposed)

## 1. Decision

Do not restart the completed broad L1-L5 migration. The current DeviceSession, Capability Registry, Profile Registry, ActionReceipt and cleanup contracts are a usable base.

Do not start a production macOS Adapter directly against the current flat UIElement contract or assume a same-process Agent. ADR-014 (Remote Device Channel) and ADR-015 (Structured UI Hierarchy) must be accepted before the corresponding public contract work; ADR-012 must be accepted before the production macOS Profile. Complete the focused prerequisites below, then implement the macOS vertical slice. Work can be parallelized, but the public contracts must land before production adapters depend on them.

## 2. Work packages

### DA-0 — Architecture freeze (documentation)

**Deliverables**
- Device Access Architecture (software / external hardware / hybrid).
- Main architecture contract links and enforces the new principle.
- ADR-012 revised to separate Agent Backend from target-local Runtime.

**Acceptance**
- Platform identity is not treated as access mode.
- Agent contract depends on capabilities and normalized evidence only.
- Current implementation gaps are clearly labelled.

### DA-1 — Additive structured UI hierarchy contract (P0 for AX integration)

**Why:** Current UIElement contains only text, bounds and resource ID. It cannot preserve the AX/UI hierarchy shape needed by a remote Agent.

**Contract:** ADR-015-structured-ui-hierarchy.md (Proposed).

**Changes**
- Add immutable UIHierarchySnapshot and UINode DTOs in a platform-neutral L3/core package.
- Add an optional UIHierarchySource protocol implemented by the same ObservationPort object; keep the existing ObservationPort methods unchanged and do not make all devices implement it.
- Carry snapshot/frame/source/surface/window identity, parent-child links, role, label, redacted value, geometry, state flags and allow-listed actions/attributes.
- Keep the existing UIElement and frozen R4 public fields unchanged; provide a compatibility projection where old consumers need it.
- Normalize Android XML and macOS AX into the same DTO. Preserve raw source payload only as a bounded diagnostic artifact when policy permits.

**Tests**
- DTO validation and deterministic serialization/deserialization.
- Deep hierarchy, missing parent, duplicate node ID, truncated tree and empty tree.
- Password/secure field redaction.
- Snapshot-local node IDs and stale-node rejection.
- Android XML fixture → normalized hierarchy.
- macOS AX fixture → same normalized hierarchy contract.
- No PyObjC / Android SDK / platform imports in L3 DTOs.

**Acceptance**
- One shared fixture contract is passed by Android and macOS adapters.
- Existing R4 freeze tests remain green; any public contract evolution is separately versioned.

### DA-2 — Device Channel contract (P0 for remote Agent deployment)

**Why:** Current ObservationPort and ActionDispatchPort are in-process contracts. They do not, by themselves, let a separately deployed Agent Backend operate a target Runtime.

**Contract:** ADR-014-remote-device-channel.md (Proposed).

**Changes**
- Define versioned request/response envelopes for registration, capability update, observe, action dispatch, receipts, cancellation, heartbeat and cleanup.
- Define device identity, runtime identity, Session/trace/command IDs, deadline and observation/frame references.
- Implement an outbound authenticated Runtime connection; keep the Runtime responsible for native handles and resource leases.
- Add a local loopback transport implementation for deterministic tests; remote transport must use authenticated TLS and per-device identity.
- Define disconnect semantics: reject new work, bounded cancellation, release held input, preserve cleanup report and reconnect safely.

**Tests**
- protocol schema compatibility and unknown-version rejection;
- reconnect / duplicate message / out-of-order response;
- deadline expiry and cancellation;
- ambiguous action dispatch is not blindly replayed;
- device identity and unauthorized command rejection;
- channel loss releases held input and preserves cleanup ownership.

**Acceptance**
- A Remote Agent can request observation and dispatch an action without importing or directly opening target-device adapters.
- No AXUIElement, CGEvent, ADB handle or serial handle crosses the channel.

### DA-3 — Independent source/sink Profile composition (P1, before enabling fallback)

**Why:** DeviceSession already supports multiple sources/sinks, but the legacy select_composition() rule still groups app automation and UVC/HID into coarse modes.

**Changes**
- Make Profile Builder compose observation sources, control sinks and transport adapters independently.
- Keep platform family as an adapter-compatibility constraint, not a proxy for access mode.
- Resolve each capability per adapter/endpoint/session with evidence.
- Treat software, external_hardware, hybrid as deployment metadata, not an Agent planning input.
- Define explicit precedence and failure policy for primary/fallback adapters. Never duplicate a non-idempotent action.
- Keep current Android and iOS profile IDs/behavior compatible while adding alternative compositions additively.

**Tests**
- software-only, external-only and hybrid fixtures;
- same platform with more than one supported composition;
- same access topology across more than one platform;
- missing permission / absent endpoint / stale capability;
- deterministic adapter selection and no duplicate dispatch;
- compatibility tests for existing Android/iOS profiles.

**Acceptance**
- No platform-to-access-mode switch is required in Agent/Graph.
- A target's selected composition is explainable from its capabilities and Profile policy.

### DA-4 — macOS Software Runtime vertical slice (P1)

Implement only after DA-1 and the Device Channel contract from DA-2 are stable. DA-3 may proceed in parallel, but the first macOS profile can remain software-only.

**Deliverables**
- target-local macOS Runtime in the logged-in user session;
- window/display enumeration and permission probes;
- window/display screenshot capture;
- AX tree normalization to UIHierarchySnapshot;
- mouse/keyboard dispatch with explicit foreground/process-targeted capability;
- cancellation, held-input release, user-presence interruption and Session cleanup;
- remote Device Channel registration/observe/action flow;
- real Finder smoke and capability evidence.

**Acceptance**
- A remote Agent can inspect a Finder window and operate a disposable UI target.
- AX absence/permission denial is reported as unavailable, not success.
- Actions bind to snapshot/frame/window/transform identity; stale references are rejected.
- Every action has dispatch receipt and post-observation evidence.
- Cancellation/close proves held input release.

### DA-5 — External hardware fallback for additional platforms (P2)

Not a prerequisite for the macOS software slice.

- Add UVC + HID profiles only for devices where video output and HID injection are physically feasible.
- Reuse the same Device Channel and normalized L3 contracts.
- Test UVC identity/port selection, frame geometry, HID capability, pointer calibration and input-release recovery.
- Do not advertise fallback merely because the platform is Android/macOS.

## 3. Suggested PR sequence

| PR | Scope | Gate |
|---|---|---|
| PR-DA-0 | Docs + revised ADR-012 | Architecture review |
| PR-DA-1 | UIHierarchySnapshot / UINode + Android normalizer | Shared contract tests |
| PR-DA-2 | Device Channel schema + loopback + authenticated remote transport | Remote contract tests |
| PR-DA-3 | Independent Profile composition | Android/iOS regression suite |
| PR-MAC-1 | macOS capture/window/permission Runtime | Real capture smoke |
| PR-MAC-2 | macOS AX snapshot adapter | AX contract fixtures + real tree |
| PR-MAC-3 | macOS keyboard/mouse + cancellation | Safe input smoke |
| PR-MAC-4 | remote macOS end-to-end + evidence | Remote Finder smoke |
| PR-DA-4 | optional UVC/HID fallback Profiles | Per-device physical tests |

## 4. Do not do

- Do not rewrite Planner, Operator, Checker or Flash/Pro for macOS.
- Do not move macOS target code into artemis/platform/darwin.py; that remains Host OS PAL.
- Do not replace Android/iOS compatibility facades in this work.
- Do not change the existing UIElement fields in-place.
- Do not introduce a second Agent/Session/Policy implementation by embedding another automation framework.
- Do not make UVC/HID mandatory for macOS or Android.
- Do not activate P9-B until a real non-mobile Profile passes the contract suite and smoke.
