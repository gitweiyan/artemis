# P2 UVC+HID Profile/Builder/Driver 收敛 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 一个 `uvc_hid` 拓扑只保留一份 Driver 实现（`UvcHidDriver`）、一个装配骨架（`build_uvc_hid_profile`）、一个拓扑 Profile（`uvc_hid`，scope 随真实证据扩展），iOS 与 macOS 的差异全部由 `InteractionPolicy`/`PlatformExtension`/rig config 表达；`IOSUvcHidDriver`、`build_ios_profile`、`ios.uvc_hid` 保留为行为不变的兼容入口。

**Architecture:** 三阶段收敛。先把两个 Driver 中"实为通用 rig 能力、只是恰好只有 iOS 在用"的方法（指针验证、reflex 指针控制、连接仪式、BACK 手势路由、宽捕获语义）吸收进 `UvcHidDriver`，`IOSUvcHidDriver` 退化为只保留 iOS 特有行为的薄子类；再把 `build_ios_profile`/`build_macos_profile` 的重复装配（crop 测量、descriptor+fingerprint、LeaseSet、capture/control 构建、capability evidence、attach、日志）抽成共享骨架；最后把 registry 的 `uvc_hid` profile scope 扩展为 `{IOS, MACOS}`，`ios.uvc_hid` 保留为兼容别名 profile。全部行为等价，以单元测试全绿 + iOS 真机 smoke 为验收。

**Tech Stack:** Python 3.12, pytest, uv, typer；不引入新依赖。

**Spec:** [`docs/adr/ADR-016-observation-actuation-selection.md`](../../adr/ADR-016-observation-actuation-selection.md)（§4、PR-3b：`uvc_hid` 拓扑 Profile 平台无关、`ios.uvc_hid` 保留别名——已 Accepted）；[`docs/architecture/ARCHITECTURE_CONTRACT.md`](../ARCHITECTURE_CONTRACT.md) §0.4（接入拓扑非平台属性）、§2 L4（平台分支只允许在 Composition Root / Profile Builder）、§5.2/§6.1/§6.2；[`AGENTS.md`](../../../AGENTS.md) §2/§6（小步修改、Facade/兼容入口保留至调用方清零、不改 vendored 代码）。

## Global Constraints

- 不改变任何公共 Port/DTO/Capability/坐标空间/Action 状态语义；`BaseDeviceDriver` 接口只增不减（新增方法），不改方法签名。
- `IOSUvcHidDriver`、`build_ios_uvc_session`、`build_ios_profile`、`build_macos_profile`、`ios.uvc_hid`、`ios_adapters` 等既有公开名字在 P2 全部保留可用；调用方清零后才允许删除。
- 平台分支只允许出现在 L4 Composition Root / Profile Builder（factory.py、registry.py）与平台 policy 模块（`drivers/ios/`、`drivers/macos/`）。
- 不改 `third_party/mobile_use/` vendored 代码。
- 非幂等动作不盲目重试；按下状态释放语义不变。
- 每个 task 独立提交；纯搬迁与行为改变分开。
- 真实验收：iOS 机台跑 `ARTEMIS_ESP32_PORT=<port> artemis ios-smoke --target <看得见的目标>` 全阶段通过才算 P2 通过；Mock 全绿只是必要条件（AGENTS.md §8）。

## Review Focus

1. **iOS 真机行为等价**：收敛后 iOS 路径的 connect 仪式、首个快照前的指针预连、tap 的 `screen_changed` 拒绝、BACK 手势、Spotlight 启动必须与现在完全一致——由 rig-smoke + 现网 Agent 回归验证，Mock 测不到。
2. **快照异常语义**：`UvcHidDriver.snapshot_frame` 目前"意外异常必须冒泡"，iOS 版"一律转 incident"。收敛后采用 iOS 的宽捕获语义（把 capture 故障转 incident 而非崩 run）；macOS 侧没有测试锁定窄语义，但要确认无调用方依赖异常冒泡。
3. **macOS 零变化**：`connect` 加入指针仪式必须用 policy 门控（`home_screen or anchor_on_connect` 为假时跳过），否则 macOS（`DESKTOP_POLICY` 两者皆假）会多出一次 preflight，改变现有行为。
4. **registry 选择确定性**：scope 扩展后 iOS 同时命中 `ios.uvc_hid` 与 `uvc_hid` 两个 profile，必须保证仍选 `ios.uvc_hid`（现有排序 `-len(required_capabilities)` 已保证：2 > 1，测试锁定）。
5. **MCP/工具链行为**：`mcp/actuators/adb.py` 与 `tools/mobile/launch_app.py` 依赖 `driver.open_app`（Spotlight 验证启动 + AppLaunchResult），该方法必须留在 `IOSUvcHidDriver` 子类；`tools/reflex_tool.py` 依赖 `pointer_control`，收敛后必须仍可调用。

---

## 现状事实（本计划的依据，均为已核实代码位置）

| 事实 | 位置 |
|---|---|
| 两个 Driver 大量重叠：snapshot/tap/swipe/input/erase/disconnect/`_relative_sink` 几乎同构 | `artemis/drivers/uvc_hid.py`（335 行）vs `artemis/drivers/ios/ios_uvc_hid_driver.py`（381 行） |
| iOS Driver 独有、但实为通用 rig 能力：`PointerValidation`、`validate_pointer`、`validate_pointer_by_diff`、`pointer_control`、`_session_detector`、`_prepare_pointer`、连接仪式、BACK→`go_back` 路由 | `ios_uvc_hid_driver.py:24-40, 123-141, 207-282, 291-316` |
| iOS Driver 独有、且属平台策略：`open_app`（IOSAppLauncher，被 MCP 依赖）、`supports_app_launch=True`、`platform="ios"` 默认 | `ios_uvc_hid_driver.py:333-349`；调用方 `artemis/mcp/actuators/adb.py:392`、`artemis/tools/mobile/launch_app.py:84` |
| iOS extension 已带 `app_lifecycle`（通用 `launch_app` 通道已存在） | `artemis/drivers/ios/extension.py:100-190` |
| 两个 builder 重复：crop 测量、descriptor+fingerprint、LeaseSet、capture/control、capability evidence、attach、日志骨架 | `artemis/drivers/factory.py:97-260`（ios）vs `:263-403`（macos） |
| iOS builder 仍走旧布尔组合选择 `CompositionRequest(platform="ios", uvc_available=True)`；macOS builder 无此步骤 | `factory.py:143-155` |
| 两个 profile 声明同一 adapter 三元组，scope 各限一平台 | `artemis/devices/registry.py:343-367` |
| 会话构建已统一：`build_uvc_hid_session` 接受 `InteractionPolicy`，`IOS_POLICY`/`MACOS_POLICY` 已就位；macOS 会话也含 `session.pointer` | `artemis/devices/uvc_hid.py:358-447`；`ios_uvc.py`、`drivers/macos/policy.py` |
| 测试基线：`test_uvc_hid_driver.py`（202 行）、`test_ios_uvc_hid_driver.py`（454 行）、`test_ios_driver_factory.py`（311 行）、`test_macos_profile.py`（219 行）、`test_registry.py` | `tests/unit/drivers/`、`tests/unit/devices/` |

---

### Task 1: `UvcHidDriver` 吸收通用 rig 能力（Driver 收敛第一步）

**Files:**
- Modify: `artemis/drivers/uvc_hid.py`（新增方法、`__all__` 增加 `PointerValidation`）
- Modify: `artemis/drivers/ios/ios_uvc_hid_driver.py`（删除被吸收的重复实现，改为继承；本 task 先做纯搬迁，不改行为）
- Test: `tests/unit/drivers/test_uvc_hid_driver.py`（新增），`tests/unit/drivers/test_ios_uvc_hid_driver.py`（保持全绿）

**Interfaces:**
- Produces（供 Task 2/3 使用）:
  - `UvcHidDriver.PointerValidation`（frozen dataclass：`ok, incident, error_px, pointer`）
  - `UvcHidDriver.validate_pointer(target, *, tolerance_px=8.0) -> PointerValidation`
  - `UvcHidDriver.validate_pointer_by_diff(target, *, tolerance_px=8.0) -> PointerValidation`
  - `UvcHidDriver.pointer_control()`（返回 `artemis.adapters.pointer_control.PointerControl`）
  - `UvcHidDriver.connect()` 加入 policy 门控的指针仪式；`UvcHidDriver.snapshot_frame()` 加入 `_prepare_pointer` 与宽捕获
  - `UvcHidDriver.press_key(key)` 增加 BACK→`sink.go_back` 路由
  - `UvcHidDriver.__init__(session, *, device_id="uvc-hid", platform="uvc-hid", detector=None)`：`detector` 默认改为 `_session_detector(session) or CompositePointerDetector()`（与 iOS 现行为一致）

- [ ] **Step 1: 写失败测试**（`tests/unit/drivers/test_uvc_hid_driver.py` 追加，仿现有 `_session` fixture 风格）

```python
def test_pointer_validation_uses_the_safety_rule():
    # fake session: snapshot 返回一帧 + detector 返回 frame 内的点
    # validate_pointer(target, tolerance_px=...) 的 verdict 与 check_in_box 一致

def test_validate_pointer_by_diff_falls_back_to_missing_when_no_tracker():
    # 无 tracker 的 session -> PointerValidation(False, "pointer_missing", None, None)

def test_pointer_control_builds_a_reflex_control():
    # _relative_sink 来自 session.control_for；返回 PointerControl 实例

def test_connect_runs_the_ritual_only_when_the_policy_asks():
    # pointer.home_screen=False, anchor_on_connect=False -> connect() 不调 pointer.connect()
    # home_screen=True -> connect() 调 ritual 且 probe_capabilities 仍被调用

def test_snapshot_frame_prepares_an_unconnected_pointer():
    # pointer.connected=False 且 policy 需要 -> snapshot 前触发 ritual

def test_snapshot_frame_turns_unexpected_capture_failures_into_incidents():
    # session.snapshot 抛 RuntimeError -> UnhealthyFrame(incident_for_error(...))
    # （若 test_uvc_hid_driver.py 现有用例锁定"必须冒泡"，则该用例为本任务的行为变更证据，需在 PR 说明中标注）

def test_press_key_routes_back_to_the_sink_gesture():
    # sink.go_back 存在时 press_key("back") 调 go_back 而非键盘
    # sink.go_back 不存在时仍走 press_key 原路径
```

- [ ] **Step 2: 运行确认失败** — `uv run pytest tests/unit/drivers/test_uvc_hid_driver.py -q`，新用例 FAIL（AttributeError/行为不符），旧用例全绿。
- [ ] **Step 3: 实现** — 把 `ios_uvc_hid_driver.py` 中的 `PointerValidation`、`_session_detector`、`_prepare_pointer`、`validate_pointer`、`validate_pointer_by_diff`、`pointer_control`、ritual connect、`press_key` BACK 路由逐段迁入 `uvc_hid.py`；`connect` 仪式与 `_prepare_pointer` 加 policy 门控：`getattr(pointer, "home_screen", False) or getattr(pointer, "anchor_on_connect", False)` 为真才执行 ritual。`snapshot_frame` 的 `except Exception` 宽捕获按 Review Focus 2 收敛为统一语义。`IOSUvcHidDriver` 改为 `class IOSUvcHidDriver(UvcHidDriver)`，删除已迁走的方法。
- [ ] **Step 4: 运行确认通过** — `uv run pytest tests/unit/drivers/test_uvc_hid_driver.py tests/unit/drivers/test_ios_uvc_hid_driver.py tests/unit/reflex tests/unit/mcp -q` 全绿。
- [ ] **Step 5: Commit** — `git commit -m "refactor(drivers): absorb generic rig utilities into UvcHidDriver"`

---

### Task 2: `IOSUvcHidDriver` 收敛为薄子类

**Files:**
- Modify: `artemis/drivers/ios/ios_uvc_hid_driver.py`
- Test: `tests/unit/drivers/test_ios_uvc_hid_driver.py`（现有 454 行必须全绿，作为行为等价证据）

**Interfaces:**
- Consumes: Task 1 产出的 `UvcHidDriver` 全部方法与 `PointerValidation`。
- Produces: `IOSUvcHidDriver(UvcHidDriver)` 只保留——
  - `capabilities = CapabilitySet(supports_relative_pointer=True, requires_pointer_precheck=True, supports_text_input=True, supports_app_launch=True)`（类级声明）
  - `__init__(session, *, device_id="ios-uvc-hid", detector=None)`（默认 `platform="ios"` 透传父类）
  - `open_app(app_name) -> AppLaunchResult`（IOSAppLauncher，原样保留）
  - `launch_app(package_name) -> bool`（委托 `open_app`，原样保留）
  - 其余方法（snapshot/tap/swipe/input/erase/press_key/validate_*/pointer_control/connect/disconnect/get_screen_data）全部删除，继承父类。

- [ ] **Step 1: 写失败测试** — 在 `test_ios_uvc_hid_driver.py` 追加一个结构断言：`IOSUvcHidDriver` 继承 `UvcHidDriver`，且 `IOSUvcHidDriver.__dict__` 中只剩 `capabilities`、`__init__`、`open_app`、`launch_app` 与模块级 `PointerValidation`（防止收敛后旧方法悄悄回流）。
- [ ] **Step 2: 运行确认失败** — 该断言 FAIL（当前子类尚未继承）。
- [ ] **Step 3: 实现** — 按 Interfaces 执行删减；`get_screen_data` 的平台字段通过 `platform="ios"` 传给父类构造器保持 `ScreenData.platform == "ios"`。
- [ ] **Step 4: 运行确认通过** — `uv run pytest tests/unit/drivers/test_ios_uvc_hid_driver.py tests/unit/drivers/test_uvc_hid_driver.py -q` 全绿（454+202 行为证据）。
- [ ] **Step 5: Commit** — `git commit -m "refactor(drivers): shrink IOSUvcHidDriver to the iOS-only surface"`

---

### Task 3: builder 装配骨架收敛

**Files:**
- Modify: `artemis/drivers/factory.py:97-260, 263-403`
- Test: `tests/unit/drivers/test_ios_driver_factory.py`、`tests/unit/drivers/test_macos_profile.py`（全绿为等价证据）；新增 `tests/unit/drivers/test_uvc_hid_profile_builder.py`

**Interfaces:**
- Produces:
  ```python
  # artemis/drivers/factory.py（模块私有）
  @dataclass(frozen=True)
  class _RigSpec:
      profile_id: str
      config_factory: Callable[[], Any]            # IosRuntimeConfig.from_env / MacosRuntimeConfig.from_env
      crop_detector: Callable[[Any], tuple[Any, str] | tuple[None, None]]
          # (device, size, ...) -> (measured_crop|None, why|None)；ios 用 drivers/ios/crop.detect_uvc_crop，
          # macos 用 adapters/crop.detect_uvc_crop + DESKTOP_ASPECT_RANGE
      policy_builder: Callable[[Any], InteractionPolicy]   # ios -> IOS_POLICY；macos -> replace(MACOS_POLICY, scroll=...)
      descriptor_builder: Callable[..., DeviceDescriptor]  # ios -> descriptor_from_device_context(...)；
                                                            # macos -> build_macos_descriptor(...)
      driver_factory: Callable[[Any], BaseDeviceDriver]    # ios -> IOSUvcHidDriver(session)；macos -> UvcHidDriver(...)
      composition_check: Callable[[Any], None] | None      # ios -> select_composition + kind 校验；macos -> None
      env_hooks: Callable[[], None] | None                 # macos -> flash 预算 setdefault；ios -> None

  def _build_uvc_hid_profile(runtime, request, registry, *, spec: _RigSpec) -> ProfileBuild:
      # 共享骨架：config 读取 -> crop 测量（探测函数由 spec 提供）-> composition_check ->
      # descriptor + fingerprint -> LeaseSet -> capture/control 构建（UvcStream/UvcCapture 按
      # config.capture_mode；Esp32BridgeControl）-> build_uvc_hid_session(rig=UvcHidRig(...),
      # policy=spec.policy_builder(config)) -> capability evidence -> driver_factory ->
      # ctx.device_session/_attach_descriptor/日志 -> ProfileBuild
  ```
- 行为要求：iOS 分支改用 `build_uvc_hid_session` + `IOS_POLICY`（不再走 `build_ios_uvc_session`；后者保留为 CLI/tests 兼容入口）；macOS 分支的 flash 预算 `setdefault`、screen_size 与 frame 的不一致告警原样保留在 `env_hooks`/descriptor 逻辑中。

- [ ] **Step 1: 写失败测试** — `tests/unit/drivers/test_uvc_hid_profile_builder.py`：用两个 fake spec（不触硬件，mock `UvcCapture`/`Esp32BridgeControl`/`build_uvc_hid_session`）各跑一次 `_build_uvc_hid_profile`，断言骨架调用顺序与 `ProfileBuild` 字段（profile_id/session/driver/adapters/leases）正确；骨架不存在 → 收集失败。
- [ ] **Step 2: 运行确认失败** — FAIL（`_build_uvc_hid_profile` 未定义）。
- [ ] **Step 3: 实现** — 先原样复制现有两个 builder 的公共序列到骨架，再让 `build_ios_profile`/`build_macos_profile` 变成只构造各自 `_RigSpec` 并调骨架的薄包装；本步纯搬迁，不引入行为差异。
- [ ] **Step 4: 运行确认通过** — `uv run pytest tests/unit/drivers/test_ios_driver_factory.py tests/unit/drivers/test_macos_profile.py tests/unit/drivers/test_uvc_hid_profile_builder.py -q` 全绿。
- [ ] **Step 5: Commit** — `git commit -m "refactor(factory): one uvc_hid assembly skeleton, two thin wrappers"`

---

### Task 4: registry Profile 收敛

**Files:**
- Modify: `artemis/devices/registry.py:343-367`
- Test: `tests/unit/devices/test_registry.py`

**Interfaces:**
- `uvc_hid` profile：`scope=frozenset({PlatformFamily.IOS, PlatformFamily.MACOS})`，`build` lambda 按 `request.platform` 分派到 `build_ios_profile` / `build_macos_profile`（L4 允许的平台分支）。
- `ios.uvc_hid` profile 保留：`scope={PlatformFamily.IOS}`、原 build lambda、原 adapter_ids（兼容别名，AGENTS.md §6 的 Facade 原则）。
- 选择确定性：现有 `candidates.sort(key=(-len(required_capabilities), profile_id))` 保证 iOS 同时命中两个 profile 时仍选 `ios.uvc_hid`（2 > 1）；`test_registry.py:56` 锁定此行为。

- [ ] **Step 1: 写失败测试** — `test_registry.py` 追加：
  - `uvc_hid` profile 的 scope 同时含 IOS 与 MACOS；
  - 一个 iOS 请求（capabilities 只含 `FRAME_CAPTURE`）经 `select_device_profile` 仍返回 `ios.uvc_hid`；
  - 一个 macOS 请求返回 `uvc_hid`；
  - 直接以 `profile_id="uvc_hid"` 显式请求 + iOS 平台时，build lambda 能分派（mock `build_ios_profile`）。
- [ ] **Step 2: 运行确认失败** — 新增断言 FAIL（scope 当前只有 MACOS）。
- [ ] **Step 3: 实现** — 按 Interfaces 修改 registry；分派逻辑读 `request.platform`（与 `_composition_request` 的解析方式一致，取 `mobile_platform` 小写）。
- [ ] **Step 4: 运行确认通过** — `uv run pytest tests/unit/devices/test_registry.py tests/unit/architecture/test_import_boundaries.py -q` 全绿。
- [ ] **Step 5: Commit** — `git commit -m "feat(registry): widen the uvc_hid topology profile to ios+macos"`

---

### Task 5: 文档、全量回归与真机验收

**Files:**
- Modify: `docs/adr/README.md`（ADR-016 PR-3b 标记完成）、`docs/architecture/CURRENT_ARCHITECTURE.md`（驱动/builder 现状快照）、`docs/architecture/PHASE9_CLEANUP_AUDIT.md`（若引用 `IOSUvcHidDriver`/builder 的条目，同步状态）
- 不改：`docs/MACOS_UVC_HID_IMPLEMENTATION_PLAN.md` 等未跟踪 WIP 文档（用户所有）

- [ ] **Step 1: 全量回归** — `uv run pytest tests/unit -q`（当前基线 4185 passed, 9 skipped，不得低于此数且不得新增跳过）与 `uv run ruff check`。
- [ ] **Step 2: 架构门禁** — `uv run pytest tests/unit/architecture -q` 显式确认 import boundaries 通过。
- [ ] **Step 3: 文档同步** — 按 Files 更新三处文档状态（事实必须与代码锚点一致）。
- [ ] **Step 4: iOS 真机验收（硬门槛）** — 按 `docs/ios-rig-playbook.md` 预检后运行 `ARTEMIS_ESP32_PORT=<port> artemis ios-smoke --target <看得见的目标>`，要求全部阶段通过；再用现网 Agent 跑一个打开 App + 点击的短任务作行为回归。报告必须区分"真机通过"与"Mock 通过"。
- [ ] **Step 5: macOS 回归（如机台可用）** — 用 macOS rig 跑一次现有 macOS smoke/任务，确认 Task 1 的 connect 门控未改变 macOS 行为。
- [ ] **Step 6: Commit** — `git commit -m "docs: mark ADR-016 PR-3b complete and refresh the architecture snapshot"`

---

## Out of Scope（明确不做，防止蔓延）

- 固件 hello mode 串 `"ios"` 中性化 → P4（需 ADR，触及 ADR-009 协议）。
- L2 Agent 层 `ios_shortcuts` 平台分支下沉 → P3。
- `drivers/ios/` 下通用工具（crop/calibration/smoke/uvc_identity）目录搬迁 → 后续独立 PR（Facade shim 先行）。
- `DeviceSession` 字段、Capability 状态机、坐标/时间语义的任何改动。
- vendored `third_party/mobile_use/` 任何改动。
