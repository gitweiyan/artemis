# ARTEMIS Device Access Architecture

- **Status:** Normative architecture; implementation is incremental
- **Date:** 2026-11-14
- **Authority:** Elaborates the access-topology rules in ARCHITECTURE_CONTRACT.md.
- **Scope:** Android, iOS/iPadOS, macOS, and future desktop / embedded HCI targets.

## 1. Core principle

**Device access is capability-driven, not platform-driven.**

The Agent Backend must not assume that a platform always uses one fixed control path. A target may be reached through a device-local software component, an external hardware bridge, or a combination of both. Platform identity describes the target OS; access topology describes how ARTEMIS reaches it. These are separate dimensions.

The Agent reasons over normalized observations, actions, and verified capabilities. It does not know whether a screenshot came from ScreenCaptureKit or UVC, or whether a click was delivered by Accessibility, ADB, native input, or HID.

## 2. Three access topologies

### 2.1 Software Runtime

A software component or authorized device service runs in the target's user/device environment and exposes native observation and actuation capabilities.

Examples:

- Android: device-side UIAutomator / Accessibility Helper or another authorized service, reached through a host-side connector such as ADB.
- macOS: a signed Companion / Runtime process in the logged-in GUI user session, using macOS Accessibility, window and input APIs.
- Future Windows/Linux targets: a corresponding user-session service.

Software Runtime does not require the Agent, Planner, LLM, or task orchestration to run on the target. Only the platform-facing Runtime needs to be local. A host-side connector may still own the physical transport.

### 2.2 External Hardware Runtime

No ARTEMIS software component is required on the target. An external bridge observes and controls the target through hardware interfaces.

Typical composition:

- Observation: HDMI / DisplayPort / native video output → capture hardware → UVC frames.
- Actuation: USB HID / Bluetooth HID / serial bridge → mouse, keyboard, touch or remote input.

For the current iOS path, the supported baseline is UVC capture plus ESP32/TinyUSB HID. The bridge may be an embedded SoC or a host computer; the Agent must not depend on which one is used.

This topology is conditional on physical compatibility. UVC/HID is not a universal fallback for every device: video output, USB role, power, capture-card selection, HID compatibility and coordinate calibration must be verified.

### 2.3 Hybrid Runtime

Software and external hardware adapters may coexist for one logical target.

Examples include:

- AX/UI hierarchy from a local service plus an external HID input endpoint.
- Native screenshot/UI metadata plus UVC as an independently monitored capture source.
- Native control as the primary path with HID as an explicitly selected fallback.

Hybrid does not mean "try every adapter until one returns success." The Profile must define precedence, capability evidence, failure policy, duplicate-input prevention and resource ownership. A fallback must not silently replay a non-idempotent action.

## 3. Separate four architectural concerns

    Remote Agent Backend
      Planner / Graph / Validator / Task lifecycle
                 |
                 | versioned, authenticated Device Channel
                 v
    Device Access Runtime
      DeviceSession / Profile / Capability Resolver
           |                         |
           | Observation Sources     | Control Sinks
           v                         v
      Screenshot / AX / UI Tree    Native API / ADB / HID
           \                         /
            +------ Target Device --+

The Device Access Runtime is the trusted device-facing execution boundary. It runs either beside the target (Software Runtime) or beside the external hardware bridge (External Hardware Runtime). It owns local handles, permissions, resource leases, cancellation and held-input release.

The Agent Backend may run on the same machine, another workstation, or a remote server. It must not import platform drivers or hold OS-native handles.

The Device Channel is a transport boundary, not a second Agent. It forwards versioned requests and evidence; it does not plan tasks or independently decide that a user goal succeeded.

## 4. Compose observation and control independently

Observation and actuation are orthogonal adapter dimensions. Do not model them as one indivisible "app mode" versus "UVC mode".

### Observation sources

Examples:

- frame.capture: native screenshot, ScreenCaptureKit, Android screenshot, UVC.
- ui_tree.read: Android UI hierarchy, macOS AX tree, or another structured UI source.
- ocr.read: OCR derived from a frame.
- window.inspect: window/display/focus metadata.

A session may own one or more sources. Every produced frame/tree must identify its source and observation identity. The UI tree must be serialized into a transport-safe DTO; native objects such as AXUIElement, Java accessibility nodes, window handles or process objects MUST NOT cross the Device Channel.

### Control sinks

Examples:

- semantic UI action where a platform exposes a safe API;
- native absolute/relative pointer and keyboard input;
- ADB input;
- USB/Bluetooth HID;
- serial or vendor bridge.

A session may own multiple sinks, but a command is dispatched through one selected sink unless an explicit composite operation is defined. The selected sink, capability evidence, frame/transform reference and dispatch result must be recorded.

### Normalized Agent contract

The Agent consumes:

- ObservationEvidence and frame artifacts;
- optional structured UI hierarchy;
- CapabilityView;
- normalized ActionCommand / ActionReceipt;
- post-action observation and effect evidence.

The Agent MUST NOT branch on platform == android/macos/ios to select a transport or driver. L4 Profile / Resolver owns that choice.

## 5. Capability negotiation rules

1. Platform identity and access topology are not capability substitutes.
2. Each Adapter declares only the capabilities it can provide. Runtime probes determine available; real smoke/integration evidence may promote a capability to verified.
3. Missing permission, missing helper, unavailable UVC signal, or unavailable HID endpoint must be represented explicitly. Never infer capability from platform name or adapter import success.
4. The Agent plans against the resolved CapabilityView, not against a hard-coded platform-to-mode table.
5. Profile selection may use platform family to constrain adapter compatibility, but the chosen observation/control composition must be determined from declared and resolved capabilities.
6. A capability disappearing during a Session degrades/fails the relevant path and produces an Incident; it must not silently change action semantics.

The descriptive topology labels are software, external_hardware, and hybrid. They are diagnostic/deployment metadata only; the Agent must not use them instead of capabilities.

## 6. Remote Device Channel requirements

A remote Agent deployment requires an explicit Device Channel. A local Python call or a shared database is not a substitute for the remote protocol.

The protocol envelope must carry, at minimum:

- protocol version and message type;
- authenticated device_id and runtime identity;
- session_id, trace_id, command/observation IDs;
- deadline / cancellation identity;
- capability snapshot or capability revision;
- source IDs and artifact references for observations;
- action command, dispatch receipt and post-action evidence references.

Required message families:

- device registration / heartbeat / capability update;
- session open / close / cleanup report;
- observe request / observation response;
- action dispatch / action receipt;
- cancellation / input-release confirmation;
- runtime health / fault notification.

Security and delivery rules:

- The Runtime initiates an authenticated outbound connection where practical; the Agent does not need an inbound listener on the target.
- Use TLS and a verifiable device identity. Production deployments should use mutual authentication or an equivalent per-device credential scheme.
- Do not transmit raw OS object handles or reusable AX objects.
- Commands are bounded by deadlines and scoped to a Session and observation/frame identity.
- Retry semantics are explicit. Non-idempotent input actions are not automatically replayed after an ambiguous transport failure.
- On channel loss, the Runtime stops accepting new actions, cancels in-flight work according to policy, releases held input, and reports cleanup when connectivity returns.
- Screenshot/tree artifacts follow the privacy redaction and retention policy.

The concrete wire protocol and deployment gateway are implementation work; this document defines the architectural boundary, not a claim that the channel is already implemented.

## 7. Structured UI hierarchy contract

The existing UIElement(text, bounds, resource_id) is a compatibility projection, not a complete cross-platform accessibility-tree contract. Do not overload it with platform-specific AX objects or silently change its frozen fields.

The next additive contract should define:

- UIHierarchySnapshot: snapshot ID, observation ID, source ID, frame ID, surface/window identity, capture time, completeness/truncation metadata and ordered nodes.
- UINode: snapshot-local node ID, parent/child relation, role, label, optional value, bounds/coordinate space, enabled/visible/focused state, supported semantic actions and allow-listed attributes.
- Privacy policy: password/secure fields and sensitive values are redacted before persistence or transmission.
- Freshness: node IDs are valid only within their snapshot unless a driver explicitly proves stronger stability. An action referring to an old snapshot/node is rejected as stale.
- Serialization: versioned JSON or an equivalent transport-safe representation. Platform-native handles stay inside the Runtime.

Android XML and macOS AX are source formats. They are normalized into this contract; the Agent should not need platform-specific XML parsers or native AX semantics.

This is an additive contract evolution. Existing UIElement, ScreenData, and frozen R4 public DTOs remain compatible until a separately reviewed contract change.

## 8. Platform mapping (deployment examples, not hard-coded rules)

| Target | Preferred topology today | Observation | Actuation |
|---|---|---|---|
| Android | Software Runtime | screenshot + UI hierarchy/helper | ADB / device input service |
| macOS | Software Runtime | window/display screenshot + AX hierarchy | native keyboard/mouse; optional safe AX actions |
| iOS/iPadOS | External Hardware Runtime | UVC frame | ESP32/TinyUSB HID |
| Android/macOS without a usable local component | External Hardware, only when physically compatible | UVC frame | HID |
| Any platform with multiple valid paths | Hybrid | capability-selected sources | capability-selected sinks |

This table describes current intended integration, not guaranteed support on every device or OS build.

## 9. Current implementation boundary (2026-11-14)

- DeviceSession already holds multiple perception sources and control sinks and owns their lifecycle/leases.
- CapabilityManifest / CapabilityView already provide declared/available/verified/unavailable/unknown semantics.
- Android has a software-oriented ADB/UIAutomator/helper path.
- iOS has a real UVC + ESP32 HID path.
- macOS target adapters and a remote Agent-to-Runtime Device Channel are not implemented.
- UIElement is currently a lossy flat projection and is not sufficient as the long-term AX/UI hierarchy wire contract.
- select_composition() still contains a legacy app-versus-UVC-HID composition rule; it must not become the normative model for future multi-source/multi-sink Profiles.

No status above should be upgraded based on this document alone. Tests and real-device evidence remain authoritative.

## 10. Non-goals

- No Agent/Planner copy on each target platform.
- No assumption that every device can expose AX/UI hierarchy.
- No assumption that every device can use UVC/HID.
- No raw platform object crossing the Device Channel.
- No automatic replay of uncertain mouse/keyboard actions.
- No claim that a dispatched action proves an observed effect or completed goal.
