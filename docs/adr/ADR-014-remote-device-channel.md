# ADR-014: Remote Device Channel

- **Status:** Proposed
- **Date:** 2026-11-14
- **Owners:** ARTEMIS architecture maintainers
- **Blocks:** PR-DA-2 (Device Channel), PR-MAC-4 (remote macOS E2E), remote Agent deployment
- **Related:** `DEVICE_ACCESS_ARCHITECTURE.md`, `DEVICE_ACCESS_MIGRATION_PLAN.md`, ADR-003, ADR-004, ADR-013, ADR-015; `artemis/perception/observation.py`, `artemis/core/action_port.py`, `artemis/devices/session.py`

> **Status note:** this is a Proposed decision. It does not authorize a production
> Device Channel, a remote macOS Profile, or any change to the current in-process
> Observation/Action contracts. The user/architecture owner must accept it before
> PR-DA-2 implementation.

## 1. Context and problem

ARTEMIS currently assumes that the Agent Backend and the Device Runtime are in the
same Python process:

```text
Agent / Graph
  -> ArtemisContext
  -> ObservationPort / ActionDispatchPort
  -> DeviceSession
  -> target adapters
```

The audit confirmed:

- `ObservationPort` is defined in `artemis/perception/observation.py` and has only
  `screen_data()` and `observe()`.
- `ActionDispatchPort.dispatch()` consumes an in-process `ActionCommand` and returns
  an in-process `ActionDispatchResult` (`artemis/core/action_port.py`).
- `DeviceSession` owns local adapters, leases and cleanup (`artemis/devices/session.py`).
- There is no `artemis/runtime/device_channel` or `artemis/devices/remote` package.
- `websockets`, FastAPI and HTTPX are already project dependencies, but no remote
  Agent-to-Runtime protocol exists.

The product requirement is a remote Agent Backend:

```text
Remote Agent Backend
  -> Remote Observation / Action ports
  -> authenticated Device Channel
  -> target-local Device Runtime
  -> DeviceSession / adapters / leases
```

A local HTTP call, shared SQLite database or a copied DeviceSession in the backend is
not a valid substitute. The Runtime must own device handles and permissions; the
backend must not import target adapters or open USB/Serial/ADB handles.

## 2. Decision drivers

1. **Single ownership of device resources.** DeviceSession, LeaseSet, native handles,
   permission checks and cleanup remain in the target-local Runtime.
2. **No platform objects on the wire.** AXUIElement, CGEvent, ADB handles, serial
   handles, window handles and local filesystem paths never cross the channel.
3. **Observable facts remain distinct.** Transport ACK, command dispatch, Adapter ACK,
   observed effect and goal verification are separate states.
4. **Non-idempotent safety.** An ambiguous disconnect must not replay a click, key or
   text action automatically.
5. **Compatibility.** The existing in-process Android/iOS paths remain functional;
   remote mode is additive.
6. **Operability.** Bounded messages, deadlines, cancellation, reconnect and cleanup
   reports are part of the protocol, not ad-hoc caller behavior.
7. **Testability.** A loopback transport must exercise the same typed protocol as the
   real transport.

## 3. Considered options

### Option A — gRPC with generated stubs

- Benefits: typed streaming, deadlines and mature tooling.
- Costs/risks: introduces a second RPC ecosystem alongside the existing WebSocket
  stack; generated artifacts, versioning and Runtime packaging increase scope. The
  repository already depends on `websockets` and FastAPI.

### Option B — Persistent WebSocket over TLS with typed JSON envelopes and bounded
binary artifact frames (recommended)

- Benefits: one long-lived outbound connection from the Runtime; request/response
  correlation, cancellation and heartbeat are natural; existing dependency; can use a
  loopback WebSocket for deterministic tests.
- Costs/risks: message schema/versioning, backpressure and artifact transfer must be
  implemented carefully; WebSocket delivery ACK is not an action receipt.

### Option C — HTTP request/response polling

- Benefits: simple server-side deployment.
- Costs/risks: poor cancellation/latency semantics; requires inbound access or a
  separate long-poll mechanism; stateful Session correlation becomes awkward.

**Decision: Option B.** Use a versioned WebSocket protocol over TLS; loopback uses the
same protocol with an explicitly test-only transport. Do not add gRPC or a second
parallel RPC stack.

## 4. Proposed decision

### D1 — Roles and ownership

```text
Agent Backend                          Target-local Device Runtime
  Planner/Graph/Task/Checker             DeviceSession
  RemoteObservationPort                  local Observation source
  RemoteActionDispatchPort               local Control sink
  RemoteSessionHandle                    ResourceLease + cleanup
  Device Channel server                  Device Channel client
```

- The Agent Backend may be on the same machine or a different machine.
- The Runtime runs in the logged-in user session when GUI permissions are required.
- The Runtime initiates the outbound connection; no inbound public listener is
  required on the target.
- The Runtime creates and owns the real `DeviceSession`. The backend gets only
  proxies/handles and never creates a second local DeviceSession for the same target.
- The backend may own Data Engine/telemetry/evidence persistence. The Runtime returns
  raw evidence and artifact references; it does not run Planner or LLM code.

### D2 — Transport

- Protocol version: `1` initially.
- Transport: persistent WebSocket over TLS.
- Control messages: UTF-8 JSON text frames.
- Large payloads (screenshots, hierarchy snapshots, evidence artifacts): binary frames
  or an artifact channel referenced by `ArtifactRef`; never embed unbounded Base64
  images in JSON action messages.
- Local tests use a loopback WebSocket/in-memory transport that implements the same
  message models and ordering semantics. A loopback shortcut must not create a second
  behavior model.
- Production requires certificate validation. `verify=False`, plaintext remote
  transport and trust-on-first-use are not acceptable production defaults.

### D3 — Envelope

Every message has a typed envelope:

```python
@dataclass(frozen=True)
class ChannelEnvelope:
    protocol_version: str
    message_type: str
    device_id: str
    runtime_id: str
    session_id: str | None
    trace_id: str | None
    request_id: str | None
    command_id: str | None
    deadline_unix_ms: int | None
    payload: Mapping[str, object]
```

Rules:

- `request_id` correlates request/response; `command_id` correlates one action attempt.
- `deadline_unix_ms` is an absolute wall-clock deadline; the receiver also enforces a
  local bounded timeout. Missing/invalid deadlines are rejected for actions.
- `session_id` is required for observation, action, cancellation and cleanup messages.
- Unknown protocol versions, unknown message types and invalid payload sizes are
  rejected before routing.
- Models live in `artemis/runtime/device_channel/messages.py`; serialization is
  versioned and deterministic. Do not use unstructured dictionaries as the public wire
  contract.

### D4 — Message families

| Message | Direction | Purpose |
|---|---|---|
| `device.register` | Runtime → Backend | Register runtime/device identity and capability snapshot |
| `device.heartbeat` | Runtime → Backend | Liveness and capability revision |
| `capability.update` | Runtime → Backend | Capability state/remediation change |
| `session.open` | Backend → Runtime | Open/claim a runtime-owned DeviceSession |
| `session.opened` | Runtime → Backend | Session ID and initial capability/evidence |
| `session.close` | Backend → Runtime | Request business close and cleanup |
| `session.cleanup_report` | Runtime → Backend | `SessionCloseReport`/pending/manual-required state |
| `observation.request` | Backend → Runtime | Request frame and optional hierarchy |
| `observation.response` | Runtime → Backend | Observation metadata + artifact refs |
| `action.dispatch` | Backend → Runtime | Dispatch one `ActionCommand` |
| `action.receipt` | Runtime → Backend | Runtime-produced `ActionReceipt` |
| `action.cancel` | Backend → Runtime | Cancel an in-flight action |
| `input.released` | Runtime → Backend | Confirmation that held keys/buttons were released |
| `runtime.fault` | Runtime → Backend | Transport/device/permission fault |
| `session.reconcile` | Runtime → Backend | State after reconnect |
| `error` | Either | Typed protocol/authorization/execution error |

`observation.response` carries at least `frame_id`, `captured_at`, source/surface/window
identity, geometry/transform identity, health and artifact references. `action.dispatch`
carries the command ID, adapter ID, target/observation identity, idempotency class and
deadline. The exact payload models are implementation work for PR-DA-2.

### D5 — Identity, authentication and authorization

- `runtime_id` is a stable install/instance identity; `device_id` identifies the
  logical target. Neither is trusted merely because it appears in a payload.
- Production uses mutual TLS, or per-runtime credentials bound to a TLS client
  certificate. A bearer token over a validated TLS connection is an acceptable minimum
  only if the token is device-scoped, revocable and never logged.
- The backend registry maps authorized `(runtime_id, device_id)` pairs. A Runtime may
  open only Sessions for targets it owns.
- Authentication failure, unauthorized device scope and protocol version mismatch are
  rejected before any Session/action is created.
- Credentials, private keys, screen contents and user input are never logged in normal
  traces.

### D6 — Session and cleanup semantics

- Runtime owns `DeviceSession`, `LeaseSet` and adapter cleanup (ADR-003/ADR-013).
- Channel disconnect **does not** mean `DeviceSession.close()`. The Runtime keeps the
  Session and its cleanup responsibility while reconnecting.
- On channel loss the Runtime stops accepting new actions, cancels in-flight work
  according to policy, releases held input, and preserves the cleanup report.
- `session.close` requests business close; the actual report is returned by
  `session.cleanup_report`. A transport ACK is not a cleanup-success fact.
- On reconnect, `session.reconcile` reports the authoritative Session and cleanup
  state. A backend that lost the channel must not assume an old action succeeded.
- If cleanup is incomplete, the Runtime retains the Session/registry owner; backend
  exposes the pending/manual-required state to the operator.

### D7 — Action semantics and idempotency

- Every action has a unique `command_id`, `attempt`, `session_id`, source
  observation/frame identity and deadline.
- Runtime deduplicates `(session_id, command_id)` for a bounded TTL. A duplicate
  command returns the same receipt or an explicit `already_seen` result; it never
  silently executes twice.
- WebSocket delivery ACK is only transport delivery. `ActionReceipt` is produced by
  the Runtime from the actual dispatch/adapter result.
- `ActionState` follows ADR-004:
  `dispatched -> adapter_acknowledged -> observed_effect -> verified_success/failure`;
  `unknown` is valid when evidence is insufficient.
- On an ambiguous disconnect, the proxy records `unknown`, does not retry a
  non-idempotent action, and requests a fresh observation/state reconciliation.
- Cancellation is bounded and acknowledged with `input.released` when the Runtime
  confirms held-input release. A cancelled action is not retried automatically.
- The proxy must not fabricate a Receipt from a channel ACK, HTTP status or an
  `ActionDispatchResult.ok` alone.

### D8 — Remote proxy contracts

The backend-facing seam is explicit:

```python
class RemoteObservationPort(ObservationPort):
    # screen_data()/observe() are implemented over observation.request/response.
    # If supported, the same object implements ADR-015 UIHierarchySource.
    ...


class RemoteActionDispatchPort(ActionDispatchPort):
    async def dispatch(command: ActionCommand) -> ActionDispatchResult:
        # Returns the Runtime-produced receipt and result.
        ...


class RemoteSessionHandle:
    session_id: str

    async def close() -> SessionCloseReport: ...
    def cleanup_summary() -> SessionCleanupSummary: ...
```

Rules:

- `RemoteObservationPort` and `RemoteActionDispatchPort` do not import
  `artemis.drivers.*`, PyObjC, ADB or target adapters.
- The backend does not set `ctx.device_session` to a fake local Session. L1 remote
  composition injects the remote ports and a remote session handle explicitly.
- `ActionService` receives `RemoteActionDispatchPort`; it does not use
  `McpActionTransport`/`AdbActuator` in remote mode.
- The existing `ObservationPort` method signatures remain unchanged. ADR-015 defines
  the optional hierarchy protocol.
- `RemoteSessionHandle.close()` is a request, not proof that remote hardware cleanup
  completed; cleanup is reported separately.

### D9 — Failure, cancellation and reconnect

Typed errors are required for:

```text
protocol_version_mismatch
authentication_failed
device_not_authorized
session_not_found
stale_observation / stale_snapshot / stale_node
deadline_exceeded
channel_disconnected
ambiguous_action_result
capability_unavailable
cleanup_pending
```

- **Disconnect:** reject new actions; cancel in-flight work within a bounded deadline;
  release held input; preserve cleanup ownership; mark in-flight actions `unknown` or
  `cancelled` based on evidence, never silently successful.
- **Reconnect:** authenticate, reconcile runtime/device/session IDs, exchange
  capability revisions and cleanup state, then accept new work.
- **Backpressure:** bounded queues; no unbounded image/tree buffering.
- **Duplicate/out-of-order messages:** `request_id` and `command_id` correlation;
  invalid or conflicting duplicates are rejected or returned as already-seen.

### D10 — Artifacts and privacy

- The channel carries `ArtifactRef`/bounded binary frames, not raw AX objects or local
  paths.
- Screenshot and hierarchy artifacts obey the Privacy/Redaction/Retention policy.
- The backend must not persist a second copy of an image if the existing
  `ObservationPort.observe()` already owns persistence (ADR-013).
- Sensitive values and password/secure fields are redacted before transport; raw AX
  attribute maps are not uploaded by default.
- Message sizes, frame dimensions and tree node counts are capped; oversized payloads
  are rejected with a typed error.

## 5. Consequences

### Positive

- The backend can run remotely without changing Planner/Operator/Checker.
- Device handles and cleanup ownership remain local.
- Local Android/iOS paths remain unchanged.
- The protocol has explicit cancellation, idempotency and cleanup semantics.

### Negative / trade-offs

- Adds a real distributed-systems boundary: auth, versioning, reconnect, backpressure
  and artifact transfer.
- Requires a Runtime process/CLI and a backend connection registry.
- Remote tests require a loopback transport plus at least one separate-process test.
- The remote path is larger than the first local macOS slice; it should not block the
  local capture/input spike.

### Follow-up work

1. PR-DA-2a: typed message models, loopback connection, protocol validation.
2. PR-DA-2b: remote Observation/Action/Session proxies and L1 injection.
3. PR-DA-2c: authenticated WebSocket/TLS transport and reconnect.
4. PR-MAC-4: remote macOS E2E and real Finder observation/action.
5. Privacy/Retention implementation before AX/screenshot transport in normal traces.

## 6. Contract and dependency impact

- **Layers/domains:** L1 backend gateway; L4 runtime/channel client. No L2/L3 platform
  branch.
- **Ports/DTOs:** new channel DTOs; `RemoteObservationPort` (implements existing
  `ObservationPort`), `RemoteActionDispatchPort` (implements existing
  `ActionDispatchPort`), `RemoteSessionHandle`. Existing in-process Ports remain.
- **Capability IDs:** existing ADR-001 catalog only; no new capability strings.
- **Adapters/Profiles:** Runtime owns the selected Profile; backend does not select
  target adapters.
- **Import direction:** `artemis/devices/remote` may import the existing Ports and
  channel DTOs, but not `artemis.drivers.*` or PyObjC/ADB.
- **Compatibility:** local mode continues to use `SessionObservationPort`/
  `ControllerObservationPort` and `ActionService`; a later L1 remote composition must
  fix the current Session/Controller selection order before remote injection.
- **Action DTO:** no `ActionCommand` node/action semantics are introduced by this ADR;
  see ADR-015. A command-level deadline is represented by the envelope; if a future
  implementation needs it inside `ActionCommand`, that is a separate ADR-004 addendum.

## 7. Migration plan

| Step | Content | Behavior |
|---|---|---|
| PR-DA-2a | Typed envelopes, versioning, loopback transport, protocol tests | none for local runs |
| PR-DA-2b | Remote Observation/Action/Session proxies and explicit L1 injection | only when remote mode is constructed |
| PR-DA-2c | Authenticated WebSocket/TLS client/server, reconnect, backpressure | remote deployments only |
| PR-MAC-4 | Runtime registration + remote Finder observe/action | additive macOS remote path |
| Later | Remote cancellation/input-release real-device evidence | required before claiming verified |

Non-goals:

- no gRPC migration;
- no raw native handles over the channel;
- no Planner/LLM inside the Runtime;
- no automatic replay of non-idempotent actions;
- no replacement of Android/iOS compatibility paths;
- no claim that a transport ACK is an observed UI effect.

## 8. Verification and evidence

### Unit / contract

- `tests/unit/runtime/device_channel/test_protocol.py`: envelope validation,
  protocol-version rejection, unknown message rejection, size/deadline validation.
- `tests/unit/runtime/device_channel/test_connection.py`: loopback registration,
  request/response correlation, backpressure.
- `tests/unit/runtime/device_channel/test_reconnect.py`: disconnect retains Session and
  cleanup report; reconnect reconciliation.
- `tests/unit/runtime/device_channel/test_idempotency.py`: duplicate `command_id`,
  ambiguous action, no replay.
- `tests/unit/devices/remote/test_observation_proxy.py`: frame/freshness/artifact
  identity, no local adapter import.
- `tests/unit/devices/remote/test_action_proxy.py`: runtime receipt, ACK is not
  success, timeout/cancel.
- `tests/integration/test_remote_device_channel.py`: separate process/loopback
  observe → action → observe → cleanup.

### Hardware / integration

- A Runtime and backend in separate processes on the same Mac.
- Then a second machine over TLS with per-runtime credentials.
- Verify Session cleanup after channel loss and held-input release.

Capabilities remain `declared`/`available`/`unknown` until the relevant real-device
smoke passes. Loopback success is not a real-device capability.

## 9. Rollback

- Disable remote composition and return to the existing in-process Android/iOS paths.
- Do not delete `BaseDeviceDriver`, `UnifiedMobileController` or local Profiles.
- Keep the channel protocol implementation behind an explicit Runtime/Profile mode.
- If a remote Session is still pending, preserve its cleanup registry and operator
  recovery path; never silently discard it while rolling back.
- No database schema change is required for the first implementation.

## 10. Security and safety

- TLS certificate validation is mandatory for remote transport; no insecure fallback.
- Runtime identities and device scopes are authenticated and authorized independently.
- Credentials, tokens and screen contents never enter ordinary logs/traces.
- Payload limits and deadlines are mandatory; malformed/oversized messages are
  rejected.
- A transport ACK never proves UI effect, and a UI effect never proves task success.
- Cancellation, deadline expiry, disconnect and Session close must release held input
  and preserve cleanup reports.
- Non-idempotent actions are not auto-retried after ambiguous transport results.

## 11. Decision log

| Date | Status | Change | Rationale |
|---|---|---|---|
| 2026-11-14 | Proposed | Initial Remote Device Channel proposal | Separate Agent Backend from target-local Device Runtime without transferring resource ownership |
