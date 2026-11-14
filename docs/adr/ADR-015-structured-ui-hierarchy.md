# ADR-015: Structured UI Hierarchy Contract

- **Status:** Proposed
- **Date:** 2026-11-14
- **Owners:** ARTEMIS architecture maintainers
- **Blocks:** PR-DA-1 (UIHierarchySnapshot/UINode), AX integration in PR-MAC-2
- **Related:** ADR-002 (coordinate spaces), ADR-004 (action/verification), ADR-013 (ObservationPort authority), ADR-014 (remote transport); `artemis/perception/base.py`, `artemis/perception/observation.py`, `artemis/drivers/android/hierarchy.py`, `tests/fixtures/macos/ax_tree.json`

> **Status note:** this is a Proposed decision. It does not authorize a production
> `UIHierarchySnapshot` implementation or a change to the frozen `UIElement`/
> `ScreenData` fields. The user/architecture owner must accept it before PR-DA-1.

## 1. Context and problem

The current UI-observation contract is intentionally small:

```python
# artemis/perception/base.py
@dataclass(frozen=True)
class UIElement:
    text: str
    bounds: tuple[int, int, int, int] | None = None
    resource_id: str = ""
```

`AppAutomationSource.ui_tree()` returns a flat list of these elements, and
`ScreenData` (`artemis/perception/observation.py`) carries base64, a flat `elements`
list, dimensions and evidence. Android XML is flattened by
`parse_ui_hierarchy()` in `artemis/drivers/android/hierarchy.py`.

The audit found:

- parent/child links, role, state flags, supported actions and bounded attributes are
  lost;
- macOS AX cannot be represented without inventing a second platform-specific shape;
- the frozen `UIElement`/`ScreenData` fields cannot be extended in place;
- remote transport needs a transport-safe snapshot with snapshot/frame/window identity;
- there is no contract for stale snapshot/node references.

The macOS design and the Device Access architecture require a structured, additive
hierarchy contract for Android XML and macOS AX, without making every
`PerceptionSource` implement a full tree.

## 2. Decision drivers

1. **Preserve compatibility:** do not change `UIElement` or `ScreenData` fields.
2. **One cross-platform shape:** Android XML and macOS AX normalize into the same DTO.
3. **No native handles:** AXUIElement, window handles, XML parser objects and PyObjC
   objects never enter the DTO or cross the Device Channel.
4. **Freshness:** node identity is snapshot-local; stale references are rejected.
5. **Bounded traversal:** max nodes/depth/time, cycle/duplicate detection, explicit
   truncation/empty/error distinction.
6. **Privacy:** secure/password values are redacted before persistence/transport.
7. **Optional capability:** UVC/camera sources and older sources need not implement it.
8. **No second observation entry:** use the same `ObservationPort` object and the
   existing L1 composition; do not add a parallel `ctx.hierarchy_port`.

## 3. Considered options

### Option A — Extend `UIElement` with AX fields

- Benefits: few new types.
- Costs/risks: breaks the frozen R4 contract and every existing consumer; flat list
  cannot represent parent/child or truncation; platform-specific fields leak into L3.

### Option B — Keep UIElement unchanged and add a separate structured snapshot
(recommended)

- Benefits: backward compatible; preserves the existing element projection; supports
  AX/Android normalization and remote serialization.
- Costs/risks: two representations coexist; consumers must opt into the new snapshot.

### Option C — Send raw Android XML / AX tree over the channel

- Benefits: no normalization work.
- Costs/risks: platform-specific parsers and native semantics cross L3/L4; security,
  privacy and size are uncontrolled; remote Agent becomes platform-aware.

**Decision: Option B.** Add an immutable, versioned snapshot contract and keep
`UIElement` as the compatibility projection.

## 4. Proposed decision

### D1 — DTO location and shape

Create `artemis/perception/hierarchy.py` (L3, platform-neutral).

```python
from artemis.core.coordinates import CoordinateSpace


@dataclass(frozen=True)
class UIHierarchySnapshot:
    schema_version: str
    snapshot_id: str
    observation_id: str
    source_id: str
    captured_at: float

    frame_id: str | None
    transform_id: str | None
    surface_id: str | None
    window_id: str | None

    coordinate_space: CoordinateSpace
    bounds: tuple[int, int, int, int] | None
    nodes: tuple[UINode, ...]

    is_complete: bool
    is_truncated: bool
    truncation_reason: str | None = None


@dataclass(frozen=True)
class UINode:
    node_id: str
    parent_id: str | None
    child_ids: tuple[str, ...]

    role: str
    label: str | None
    value: str | None

    bounds: tuple[float, float, float, float] | None
    coordinate_space: CoordinateSpace

    enabled: bool | None
    visible: bool | None
    focused: bool | None
    selected: bool | None
    expanded: bool | None

    actions: tuple[str, ...]
    attributes: Mapping[str, str]
```

Rules:

- `CoordinateSpace` comes from `artemis/core/coordinates.py`; do **not** create a
  second coordinate enum. Use `DISPLAY_POINT`, `WINDOW_POINT` or another existing space
  appropriate to the source.
- `bounds` is in the declared space. Do not mix display points and Retina pixels in
  one node.
- `attributes` is an immutable `Mapping` (freeze it with `MappingProxyType` or an
  equivalent immutable copy); it is an allow-listed diagnostic map, not the raw AX/XML
  attribute set.
- `value` is already redacted; it must never contain a secure-field value.
- `nodes` is ordered parent-before-child. The snapshot is immutable after creation.
- `is_complete=False` when traversal is truncated, timed out or a source is known to be
  partial. An empty successful tree is not the same as a failed observation.

### D2 — Optional source protocol and observation entry

Keep the existing two-method `ObservationPort` contract unchanged:

```python
class ObservationPort(Protocol):
    async def screen_data(self) -> ScreenData: ...
    async def observe(...) -> tuple[ObserveResult, bytes | None]: ...
```

Add a separate optional protocol:

```python
@runtime_checkable
class UIHierarchySource(Protocol):
    async def ui_hierarchy(self) -> UIHierarchySnapshot | None: ...
```

The **same object** injected as `ctx.observation_port` must implement both protocols
when hierarchy is available. `SessionObservationPort` and the future
`RemoteObservationPort` implement `UIHierarchySource`; UVC/camera/legacy controller
ports may not. There is no `ctx.hierarchy_port` and no second L1 observation entry.

This preserves the frozen `ObservationPort` shape and allows callers to use a typed
capability check:

```python
if isinstance(ctx.observation_port, UIHierarchySource):
    snapshot = await ctx.observation_port.ui_hierarchy()
```

A source that cannot provide hierarchy returns `None` or an explicit unavailable
result; it must not fabricate an empty complete snapshot.

### D3 — Node identity and stale references

- `snapshot_id` is unique per observation/snapshot.
- `node_id` is unique only within that snapshot; it is not an AXUIElement, Java node,
  window handle or durable device identity.
- Node IDs are bound to `frame_id`/`transform_id`/`surface_id`/`window_id`.
- A node reference is represented by:

```python
@dataclass(frozen=True)
class NodeRef:
    snapshot_id: str
    node_id: str
```

- A stale/invalid `NodeRef` must produce a typed `stale_node`/`stale_snapshot` result
  and must never be silently mapped to a nearby node or coordinate.
- Runtime/local resolvers may cache snapshot metadata for a bounded Session-level TTL
  and maximum entry count. Never cache native AX objects indefinitely.
- `UIHierarchySnapshot.node(node_id)` is a local lookup helper; it must not cross the
  Device Channel as an object.
- **v1 action scope:** node IDs are grounding/evidence identities. Existing coordinate
  actions (`PointRef`/`BoxRef`) remain the only action target contract in v1. Adding
  `NodeRef` to `ActionIntent`/`ActionCommand` or adding a `ControlSink` node method
  requires a separate ADR-004 amendment. A future node action may resolve NodeRef to a
  box only inside the Runtime and must still reject stale references.

This deliberately closes the current contract gap without making an unverified
semantic-action contract part of the first slice.

### D4 — Android normalizer

Add a parent/child-preserving normalizer in `artemis/drivers/android/hierarchy.py`
while retaining the existing `parse_ui_hierarchy()` and its flat `UIElement` output.

Mapping:

```text
Android XML attribute       UINode field
-------------------------------------------
class                       role
text / content-desc         label
resource-id                 attributes["resource-id"]
bounds                      bounds (converted to the declared space)
clickable                    actions ("click" when true)
enabled / selected /
focused / checked            enabled/selected/focused where present
password                    redaction signal; value must be None
```

Rules:

- Preserve parent/child order from the XML tree; do not flatten.
- Do not invent unsupported state or actions.
- `resource-id` and other raw attributes are allow-listed; keep only attributes needed
  by grounding/verification.
- `AppAutomationSource` continues to return the existing flat `ui_tree()` projection;
  it optionally exposes `ui_hierarchy()` using the retained raw XML.

### D5 — macOS AX normalizer

The macOS implementation will live under `artemis/drivers/macos/observation/`, but the
normalized result must use this ADR's DTO unchanged.

- AX application/window root -> snapshot root.
- `AXRole`/`AXSubrole` -> role.
- `AXTitle`/`AXDescription`/`AXLabel` -> label.
- `AXValue` -> value only after secure-field/privacy redaction.
- `AXPosition`/`AXSize` -> bounds in the declared coordinate space.
- `AXEnabled`/`AXFocused`/`AXSelected`/`AXExpanded` -> state flags when available.
- Supported AX actions -> `actions`; do not claim actions that the adapter cannot
  execute.
- `AXUIElement`/PID/window handles stay inside the Runtime and never enter `UINode`.
- If AX is unavailable, the source returns `None`/unavailable with remediation; it
  must not substitute a window title or a fabricated one-node tree.

`osascript`/System Events may be a diagnostic or explicitly limited read-only fallback;
it must not be reported as a complete AX implementation.

### D6 — Traversal, limits and errors

Each normalizer must support:

- maximum node count;
- maximum depth;
- wall-clock timeout;
- cycle detection in parent/child links;
- duplicate `node_id` rejection;
- missing/unknown `parent_id` rejection;
- empty tree vs source failure distinction;
- truncation metadata (`is_truncated`, `truncation_reason`).

No timeout/truncation may set `is_complete=True`. The normalizer must return a typed
error (`UIHierarchyUnavailable`, `UIHierarchyTruncated`, `StaleUINode`) rather than a
partial tree that looks complete.

### D7 — Privacy and redaction

- Password, PIN, OTP, secure text and explicitly sensitive fields must have
  `value=None` (or an approved mask); never upload the raw value.
- `attributes` is allow-listed; raw AX/XML attribute maps are not transported by
  default.
- Sensitive values must not appear in logs, test fixtures, snapshots or traces.
- Raw XML/AX persistence follows the Privacy/Redaction/Retention policy; if that
  policy is not implemented, the first slice uses metadata-only/redacted snapshots.
- Screenshots remain artifact references; hierarchy is not a substitute for the
  existing screenshot evidence.

### D8 — Serialization and compatibility

- Add a versioned serializer/deserializer with deterministic ordering.
- Serialize only the DTO fields; never serialize native handles or arbitrary objects.
- `schema_version` is mandatory; unknown versions are rejected.
- Existing `UIElement`, `ScreenData`, `ObservationEvidence` and R4 field order remain
  unchanged.
- `UIHierarchySource` is optional; existing `PerceptionSource` implementations remain
  valid without a hierarchy method.
- No L3 DTO may import PyObjC, Android SDK, ADB, UVC or a platform driver.

## 5. Consequences

### Positive

- Android XML and macOS AX have one cross-platform, transport-safe shape.
- Existing flat consumers keep working while new consumers opt into hierarchy.
- Stale snapshot/node references have explicit semantics.
- Remote transport can carry a bounded hierarchy without native objects.
- Privacy/truncation/empty-tree behavior is explicit rather than inferred.

### Negative / trade-offs

- Two UI representations coexist (`UIElement` and `UINode`).
- Normalizers must be maintained for each platform.
- Node IDs are not durable; callers cannot cache them across snapshots.
- Direct node actions are deliberately deferred; the first slice uses coordinates.
- A full AX tree can be large and requires caps/backpressure.

### Follow-up work

1. PR-DA-1a: DTO, validation, serialization and Android normalizer.
2. PR-DA-1b: optional `SessionObservationPort`/`AppAutomationSource` integration.
3. PR-MAC-2: macOS AX normalizer and fixtures.
4. Separate ADR-004 addendum before any direct node-action API.
5. Privacy redaction tests before real AX data is persisted or transported.

## 6. Contract and dependency impact

- **Layers/domains:** L3 perception DTO/normalizer; L4 platform sources; L1 existing
  ObservationPort injection.
- **Ports/DTOs:** new `UIHierarchySnapshot`, `UINode`, `NodeRef`, optional
  `UIHierarchySource`; no change to `UIElement`/`ScreenData` fields or existing
  `ObservationPort` methods.
- **Capability IDs:** use existing `CapabilityId.UI_TREE_READ`; no new capability
  string.
- **Adapters/Profiles:** Android normalizer; macOS AX later; UVC/camera may return
  `None`.
- **Import direction:** `artemis/perception/hierarchy.py` imports only core
  coordinates/dataclasses; platform normalizers import the DTO, never the reverse.
- **Compatibility facade:** `UIElement` remains the legacy projection; existing
  callers do not need changes.

## 7. Migration plan

| Step | Content | Behavior |
|---|---|---|
| PR-DA-1a | DTO, validation, serializer, Android XML normalizer, tests | additive; no Agent behavior change |
| PR-DA-1b | `UIHierarchySource` implementation on Session/Android source, optional L1 exposure | additive; old callers keep flat list |
| PR-MAC-2 | macOS AX normalizer and fixture tests | additive; no node actions yet |
| Future | ADR-004 node-target amendment and Runtime node resolver | separate approval |

Non-goals:

- no in-place change to `UIElement`/`ScreenData`;
- no mandatory hierarchy for every source;
- no raw AX/XML transport;
- no node action semantics in v1;
- no platform-specific parser in L3;
- no claim that a truncated tree is complete.

## 8. Verification and evidence

### Unit / contract

- `tests/unit/perception/test_ui_hierarchy_contract.py`: field validation, coordinate
  spaces, parent/child, duplicate/missing parent, cycle, empty tree, truncation.
- `tests/unit/perception/test_ui_hierarchy_serialization.py`: deterministic
  serialize/deserialize, unknown schema version, immutable attributes.
- `tests/unit/drivers/android/test_hierarchy_normalizer.py`: Android XML fixture with
  nested nodes, states, bounds and secure fields.
- `tests/unit/architecture/test_hierarchy_import_boundaries.py`: no platform imports
  in L3 DTO.
- `tests/unit/contracts/test_public_contract_freeze.py`: existing `UIElement`/
  `ScreenData` fields remain unchanged.
- `tests/fixtures/android/hierarchy.xml`: nested Android fixture.
- `tests/fixtures/macos/ax_tree.json`: existing fixture extended with state/actions and
  secure-value cases.

### Integration / hardware

- Android real XML -> snapshot in a real session (no fabricated tree).
- macOS Finder AX -> snapshot on a real Mac.
- Permission/AX unavailable -> explicit unavailable, not empty complete.
- Remote transport of a snapshot uses artifact/bounded encoding, not native objects.

No fixture or Mock result may be marked `verified`; only a real source observation with
evidence may support capability verification.

## 9. Rollback

- Remove the optional `UIHierarchySource` implementation and normalizer; keep
  `UIElement`/`ScreenData` unchanged.
- Disable AX/hierarchy consumption without affecting screenshot/action paths.
- Do not delete Android XML parser compatibility or existing fixtures.
- No database/schema migration is required for the additive DTO.
- If remote hierarchy has already been persisted, preserve artifact references and
  mark unavailable rather than deleting evidence silently.

## 10. Security and safety

- Never serialize native AX/XML parser objects or process handles.
- Redact secure values before persistence and transport.
- Enforce node/depth/time/size caps and reject oversized snapshots.
- Treat stale nodes/frames as stale; never clamp to a nearby target.
- A UI tree is observation evidence, not proof of action effect or goal completion.
- Platform permission denial is `capability_unavailable`, not an empty successful tree.
- Do not use node identity to bypass the normal action/verification state machine.

## 11. Decision log

| Date | Status | Change | Rationale |
|---|---|---|---|
| 2026-11-14 | Proposed | Initial structured UI hierarchy contract | Android XML and macOS AX need one additive, transport-safe representation without changing frozen UIElement/ScreenData |
