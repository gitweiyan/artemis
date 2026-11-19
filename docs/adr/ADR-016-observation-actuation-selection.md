# ADR-016: 观测手段与控制手段的独立选择（Access Means / Access Plan）

- **Status:** Accepted
- **Date:** 2026-11-16
- **Owners:** ARTEMIS device-access owner
- **Blocks:** UVC+HID 通用化（macOS/Windows 复用）、Android 多手段可见性
- **Related:** 契约 §0.4（接入拓扑）、§5.2（Profile/Composition）、§5.3（Capability）、§6.1/§6.2（Adapter/Profile）；ADR-001（Capability 状态）、ADR-005（Registry/Builder）、ADR-010（Platform Extension）；基线 [`BASELINE_2026-11-16.md`](../architecture/BASELINE_2026-11-16.md) §6

## 1. Context and problem

### 1.1 现状事实（可核）

观测和控制是两件独立的事，但当前代码把它们压成了一个**命名对**：

- `artemis/devices/composition.py:48-58`：`Composition(kind, perception, control, …)`，`kind` 取 `"app"` / `"uvc-hid"` / `"camera-hid"`——一个标签同时决定两轴。
- `select_composition`（同文件 `:74-130`）是 if/else 配对：有 UI tree → `(app, app)`；否则 UVC → `(uvc, hid)`；否则 camera → `(camera, hid)`。
- `CompositionRequest` 把环境压成两个布尔值 `uvc_available` / `camera_available`（`:44-47`），没有“这个设备有哪些手段、各自需要什么”的表达。
- 运行时**已经**支持 N×M：`CompositePerception`（`perception/composite.py:21`）、`CompositeControlSink`（`control/composite.py:19`，按能力路由 `_for`）。但生产代码里**零构造点**，每个 Session 都是 1×1。

### 1.2 真正的手段矩阵被藏在 L4 客户端里

Android 当下就有 3 种观测 × 2 种控制，但它们的选择发生在运行时、对上层不可见：

| 事实 | 位置 |
|---|---|
| helper / UIAutomator2 运行时回退，带 30s 冷却窗口与 `backend_history` | `artemis/clients/screen_client_factory.py:138-215` |
| `adb exec-out screencap` 截图回退 | `artemis/drivers/android/adb_driver.py:186-200` |
| helper 具备 `tap/send_text/clear_text/press_key` 动作能力 | `artemis/clients/accessibility_client.py:399,406,429` |
| 动作主链却走 `adb shell input`；helper 仅文本路径使用 | `artemis/drivers/android/adb_driver.py:286+`、`artemis/drivers/android/input_ime.py:88` |

### 1.3 声明与事实脱节

- `CapabilityDeclaration.preconditions` 字段存在（`core/capabilities.py:198-209`），**16 处声明 0 处填写**。
- 作用范围（scope）没有字段：由 profile 的平台过滤代替（`devices/registry.py:195/221`）。
- fallback 规则被契约 §5.2 要求，但 `artemis/devices/`、`artemis/core/` 中 **`fallback` 零出现**；它只作为 `FallbackScreenClient` 的内部实现存在。

### 1.4 后果

1. 新平台（macOS/Windows）复用 UVC + HID 必须复制 Profile / Driver / 配置（与契约 §6.2 冲突）。
2. “UVC 观测 + AX 控制”这类真实组合无法表达（契约 §0.4 允许 Hybrid）。
3. helper 换成 UIAutomator2 时，能力视图不变——**声明的手段与实际使用的手段脱节**。

## 2. Decision drivers

- **正交性**：观测与控制必须能独立替换；一个轴的变化不要求另一个轴的变化。
- **可声明**：每个手段必须能声明“能服务谁（scope）、要先满足什么（requires）、提供哪些能力（provides）、代价多少（cost）”。
- **可观测**：本次实际使用的手段必须能在 Capability View 中被看到。
- **零行为回归**：现有 Android/iOS/Reflex/Session 生命周期路径不得改变行为或延迟特征。
- **兼容**：公共名称（`CompositionRequest`/`Composition`/`select_composition`/`CompositionError`）在迁移期保持可用。
- **不扩 vendored 枚举**：`DevicePlatform` 只有 android/ios（`third_party/mobile_use/context.py:49`），按 AGENTS.md §6 在 `artemis` 侧加映射，不改第三方代码。

## 3. Considered options

### Option A — 只把 `ios.uvc_hid` 改名为 `uvc_hid`

- 优点：改动最小，能立刻让 macOS 复用。
- 代价：仍然是一个“对”；Android 的 helper/u2 多手段、Hybrid 组合、fallback 声明都无解。下一轮还要再改一次公共 DTO。

### Option B — 让 Profile 直接枚举组合对（`app`、`uvc_hid`、`ax_uvc_hid`…）

- 优点：改动集中在 registry。
- 代价：组合数随手段数相乘增长；新增一个手段要改所有 Profile；与契约 §6.2 “不得为每个平台复制一套”同一类错误。

### Option C（采纳）— 两轴模型：Means（通道）+ Backend（具体实现）+ AccessPlan（独立选择）

- 优点：手段的 scope/requires/provides/cost 显式化；组合由选择器推导而非枚举；运行时容器（Composite*）已经存在，不需要新造执行链。
- 代价：引入三层命名（channel / backend / device instance），需要一次概念对齐；公共 DTO 变更需要迁移期。

## 4. Decision

**采纳 Option C。**

### 4.1 词汇

| 概念 | 含义 | 例 |
|---|---|---|
| **Axis** | 观测或控制，二者正交 | `observation` / `actuation` |
| **Means**（通道） | 一个轴上的抽象通道，声明 scope/requires/provides/cost | `ui.tree`、`uvc.frame`、`camera.frame`、`absolute.input`、`hid.pointer` |
| **Backend**（实现） | 某通道的具体实现，带更窄的 scope 与更具体的 requires | `android.helper`、`android.uiautomator`、`android.screencap`、`uvc.capture`、`adb.input`、`helper.rpc`、`esp32_hid` |
| **AccessPlan** | 一次选择的结果：一个观测 Means + 一个控制 Means + 兼容性结论 | `uvc.frame × hid.pointer → uvc-hid` |

`scope` 的取值是**目标族集合**（复用 `PlatformFamily`），不是平台名字符串；“只作用于安卓” = `scope={android}`。

### 4.2 规则

1. 观测与控制分别选择；`AccessPlan` 分别携带两个 Means，不再用单一 `kind` 锁死。
2. 候选过滤顺序：`axis` 正确 → `scope` 包含目标族 → `requires` 全部满足（来自探测事实）→ 按 `cost` 与通道优先级排序。
3. `kind`（如 `uvc-hid`）退化为**展示标签**，由两个 token 推导，不再参与选择。
4. 兼容性规则独立于选择：
   - 相对指针 sink 的 `tap_abs` 必须带 pointer precheck；
   - 同一时刻只有一个 sink 持有按下状态/按键；
   - 非幂等动作失败后不得跨 sink 重放（契约 §5.2）。
5. `requires` 是**可探测事实令牌**（`adb.authorized`、`helper.installed`、`uvc.device`、`serial.port`…），不是常量布尔。
6. fallback 由 Means 的主/备顺序 + 切换条件表达，不再藏在客户端内部（后续 PR 迁移 `FallbackScreenClient`）。

### 4.3 手段矩阵（本次审计结果）

观测：

| Means | Backend | scope | requires | provides | 现状 |
|---|---|---|---|---|---|
| `ui.tree` | `android.helper` | android | `adb.authorized`, `helper.installed` | `ui_tree.read`, `frame.capture` | 生产默认（`FallbackScreenClient` 首选） |
| `ui.tree` | `android.uiautomator` | android | `adb.authorized`, `uiautomator2.installed` | `ui_tree.read`, `frame.capture` | 生产回退 |
| `ui.tree` | `android.screencap` | android | `adb.authorized` | `frame.capture` | 生产截图回退 |
| `uvc.frame` | `uvc.capture` | 全平台 | `uvc.device` | `frame.capture`, `capture.health` | iOS 机台生产；macOS 仅脚本旁路 |
| `camera.frame` | `camera.capture` | 全平台 | `camera.device` | `frame.capture` | 已实现 source，无 profile 构建器 |

控制：

| Means | Backend | scope | requires | provides | 现状 |
|---|---|---|---|---|---|
| `absolute.input` | `adb.input` | android | `adb.authorized` | `touch.absolute`, `text.input`, `keyboard.key`, `shell.exec` | 动作主链 |
| `absolute.input` | `helper.rpc` | android | `adb.authorized`, `helper.installed` | `touch.absolute`, `text.input`, `keyboard.key` | 仅文本路径使用（`input_ime.py:88`） |
| `hid.pointer` | `esp32_hid` | 全平台 | `serial.port` | `pointer.relative`, `usb.hid`, `keyboard.key`, `text.input` | iOS 机台生产 |
| `ax.window` | `macos.ax` | macos | `accessibility.granted` | `window.inspect`, `app.launch`, `touch.absolute` | **不存在**（ADR-012 未来项，本 ADR 不实现） |

> 表中“现状”是代码事实；“不存在”的行只登记意图，不得在实现中伪装成可用。

### 4.4 指针模型属于语义声明（2026-11-16 补充）

指针长什么样是**平台约定**，不是设备事实：iOS 默认是 AssistiveTouch 蓝色空心环（可改色、可关闭），macOS/Windows/Linux 是系统箭头（可改大小、反色、主题）。像素里读不出“对面是什么系统”，所以指针模型由**已声明的目标族**推导：

```text
platform_family（由 Profile / 语义声明确认）
   └─ PointerModel（声明）
        ios                  → assistivetouch_ring
        macos/windows/linux  → os_arrow
        无可见指针/绝对指针   → none
```

规则：

1. **声明优先**：`PointerModel` 是 `InteractionPolicy` 的字段，由 Profile 提供；builder 不内置任何平台外观。
2. **三级证据**：`declared`（声明了什么）→ `available`（这一帧真的检测到，`Pointer.method` 记来源）→ `verified`（点击误差 ≤ tolerance，写入 `ActionEvidence.pre_verification`）。检测失败产生 `pointer_missing`，**不得**静默降级为“不需要证据的点击”。
3. **固件能力覆盖**：固件 `caps` 声明绝对指针时（BCI / Absolute Pointer Build Variant），`requires_pointer_precheck` 由能力关掉，不由平台声明决定。
4. **首个 `os_arrow` 检测器交 LocateAnything**：`LocateAnythingDetector(url, prompt="the mouse cursor")` 已实现 `detect(image, near)`，可直接作为 `os_arrow` 的检测器；模板/形状检测器作为延迟优化，不作为前置条件。
5. **空列表陷阱**：`CompositePointerDetector(detectors or [蓝环, 红点])` 把空列表当“用默认”，所以“看不见指针”的策略必须传 `None` 而非 `[]`（`perception/pointer_detection.py:378-379`）。
6. **一个模型可以有多种形态**：macOS 的 `os_arrow` 至少两种——控件上是箭头，文本区上是 I 型光标。`PointerModel.variants` 按顺序声明，每个 `PointerVariant` 带自己的检测器与 `meaning`（`activate` / `text_input`）。光标形态因此也是**对目标面的观测**：看见 I 型光标就说明下面是一个可编辑文本区，点击会落光标而不是激活控件。
7. **绝对坐标优先（macOS 首选路径，2026-11-17 真机验证）**：固件有 `amove`/`aclick`（`firmware/esp32-hid/main/cmd.c:64-65,198-210`）时，一次绝对报告即可把指针放到确定位置，点击不需要“先看见再点”。因此
   - `InteractionPolicy.pointer_check` 声明何时需要视觉检查：`always`（相对指针机台，iOS 现状）/ `when_relative`（有绝对通道就跳过）/ `never`；
   - `requires_pointer_precheck` 由能力推导：`pointer.relative && !pointer.absolute`（`devices/capabilities_compat.py`、`control/hid.py`），不再是无条件常量；
   - 目标定位（LocateAnything）与指针检查**解耦**：传了显式指针检测器也不能顺手关掉目标定位。
8. **检测器分“瞄准”与“分类”两类**：grounding 检测器对任何 prompt 都会给出一个点。真机实测（2026-11-17，macOS 1920×1080）：`the arrow mouse cursor` 命中光标（误差 ≈7 px，5.7 s）；`the text insertion I-beam cursor` 在**没有 I-beam** 的画面上仍返回菜单栏坐标（假阳性）。因此 `PointerVariant.for_aiming=False` 的形态只用于描述目标面（是否文本区），不得进入点击瞄准链。

因此 `devices/uvc_hid.py` 只接受两个正交入参：`UvcHidRig`（crop/frame/screen/gain 等测量值）与 `InteractionPolicy`（sink/pointer/locate/adjuster/extension/home）。`NEUTRAL_POLICY` 是不含任何平台语义的诚实默认。

## 5. Consequences

### Positive

- macOS/Windows 复用变成“给 Means 加 backend + 给 Profile 选 policy”，不是复制 Driver/Profile。
- 能力视图能表达“当前由 `android.helper` 还是 `android.uiautomator` 服务”。
- Hybrid 组合（UVC 观测 + 原生控制）有一次就能表达的位置。

### Negative / trade-offs

- 三层命名增加概念量；需要用 ADR + 基线文档固定，避免又长出同义别名。
- `Composition` 的 `kind` 语义降级为展示标签，读取方需确认不依赖它做决策。
- 迁移期存在两套名字（`Composition` 与 `AccessPlan`），需明确谁是权威。

### Follow-up work

- PR-2：`FallbackScreenClient` 的 backend 选择提升为 Means/Backend 事实（含 preconditions 与 fallback 顺序）。
- PR-3：`CompositionRequest`/`Composition` 退役计划；`AccessPlan` 成为唯一选择结果。
- PR-4：macOS backend（`macos.ax`、`macos.uvc_hid` 组合复用），依赖 ADR-012 验收。

## 6. Contract and dependency impact

- **Layers / domains**：L4（`artemis/devices/`、`artemis/drivers/`）持有声明与选择；L3 只消费 `CapabilityView` / `AccessPlan` 的语义结果。
- **Ports / DTOs**：新增 `AccessMeans` / `Backend` / `AccessFacts` / `AccessPlan`；`Composition*` 保留为兼容投影。不新增 Capability ID（复用既有目录 `core/capabilities.py:110-160`）。
- **Adapters / Profiles**：本次不改 Profile 注册表；Profile 仍按平台选 builder，选择器内部改为两轴。
- **Import/dependency direction**：`devices/access_means.py`、`devices/access_plan.py` 只依赖 `core`（`CapabilityId`、`PlatformFamily`），不导入 drivers/adapters/clients。
- **Compatibility facade**：`CompositionRequest`、`Composition`、`select_composition`、`CompositionError`、`CAPTURE_MODES` 名称与行为不变；`orchestration/selector.py` 的 re-export 继续有效。

## 7. Migration plan

1. **PR-1（已完成）**：新增 `devices/access_means.py`（声明）、`devices/access_plan.py`（选择）；`select_composition` 改为投影；能力视图暴露 Android 实际 backend。行为不变。
2. **PR-3a（已完成）**：新增 `devices/uvc_hid.py`（`UvcHidRig` + `InteractionPolicy` + `PointerModel` + `NEUTRAL_POLICY`）；`devices/ios_uvc.py` 降为 `IOS_POLICY` + 兼容入口；macOS smoke 改用中性策略。iOS 行为不变。
3. **PR-4a（下一步）**：`os_arrow` 检测器交 `LocateAnythingDetector(prompt="the mouse cursor")`，让 macOS/Windows 的 `tap_abs` 真正可用。
4. **PR-3b**：新增 `uvc_hid` 拓扑 Profile（平台无关）；`ios.uvc_hid` 保留为别名。
   - 前置（已完成 2026-11-17）：`DeviceProfile.platform_family: str` → `scope: frozenset[PlatformFamily]`；`platform_family` 保留为只读视图（单值返回该值，多值返回 `ios,macos,…`）。选择语义随之变为 `platform in profile.scope`；未登记的族（如 `cloud`）在构造期报错。ADR-005 顶部已标注 Amended。
   - 新增 `DeviceProfile.any_of_capabilities`（"或"语义）：UVC+HID 组合接受相对或绝对任一指针通道；要求指定其一就会把有效硬件排除。iOS 请求因此同时声明 `pointer.relative` 与 `pointer.absolute`，哪个真的可用由固件探测决定，不在选择期猜。
5. **PR-2**：把 `FallbackScreenClient` 的 backend 选择与冷却窗口提升为可查询的 fallback 事实；`requires` 令牌接真实探测。
6. **PR-4**：macOS backend 与 Profile（依赖 ADR-012）。

非目标：不搬 `tools/`、不改 Controller 主链、不改 Reflex 预算、不删除 `BaseDeviceDriver`。

## 8. Verification and evidence

- **Unit**：`tests/unit/devices/test_access_means.py`（目录完整性、scope/requires/provides 一致性）、`tests/unit/devices/test_access_plan.py`（选择矩阵、错误分类、与旧 `select_composition` 的投影等价）、`tests/unit/perception/test_app_automation_backend.py`（能力视图反映实际 backend）。
- **Contract**：`tests/unit/orchestration/test_selector.py` 原样通过，证明行为未变。
- **回归**：`uv run pytest tests/unit -q` 必须保持 0 failed；`ruff check` 全过；`quality_ratchet` 不上升。
- **Hardware**：本 PR 不改动任何设备 I/O，因此不产生新的真机证据；iOS/Android 真机结论仍以 `TEST_BASELINE.md` 为准。
- **Criteria for `verified`**：`android.helper` / `android.uiautomator` 的 `available` 状态需要真机 smoke 才能升 `verified`；本 PR 只做到 `declared` → `available`（有探测时）。

## 9. Rollback

- 删除 `devices/access_means.py`、`devices/access_plan.py`，把 `select_composition` 还原为原 if/else（git revert 该 PR 即可，无数据迁移、无 schema 变更）。
- `AppAutomationSource.capability_manifest` 的 backend 后缀回退到固定 `app.tree`，不改变任何设备行为。
- 无持久化状态、无 lease/端口占用变化，回滚不产生残留锁。

## 10. Security and safety

- 本 ADR 不改变输入派发、不改变按下状态释放路径；兼容性规则明确禁止跨 sink 重放非幂等动作。
- 手段声明不包含凭据；`requires` 令牌只描述配置/权限/设备在位，不含账号或路径明文。
- 能力状态不得因“代码存在方法”升级为 `available`；`available` 需要探测，`verified` 需要真机证据。

## 11. Decision log

| Date | Status | Change | Rationale |
|---|---|---|---|
| 2026-11-16 | Proposed | 初始提案 | 基线 §6 与 §10 指出组合层把两轴压成一对 |
| 2026-11-16 | Accepted | 采纳 Option C | 使用者批准目标模型并按推荐顺序落地 |
| 2026-11-16 | Accepted | §4.4：指针模型属语义声明；首个 `os_arrow` 检测器交 LocateAnything | 平台外观是约定不是事实；不为每个系统发明检测器 |
| 2026-11-16 | Accepted | 顺序调为 PR-1 → PR-3a → PR-4a → PR-3b → PR-2 | 先解除 macOS 复用阻塞；PR-2 会动行为敏感的 helper 回退 |
| 2026-11-16 | Accepted | §4.4 增补：`os_arrow` 含箭头/I-beam 两形态；macOS 绝对坐标优先，指针检查改为按能力推导 | 光标形态是平台约定且携带 UI 语义；绝对定位可消除“先看见再点”的需求 |
| 2026-11-17 | Accepted | §4.4-8：I-beam 形态只做分类，不做瞄准 | 真机实测 grounding 对缺失形态仍返回坐标（假阳性） |
