# ADR-020: 前台应用观测（WindowInspect）与焦点守卫

- **Status:** Accepted
- **Date:** 2026-11-19
- **Owners:** ARTEMIS architecture maintainers（本轮由操作人在会话中批准后登记）
- **Blocks:** 连发（burst）的失效检测；`input_text` 的家族/归属断言；ADR-019 §2.7 的 app 级键门控；后续 App 配方层
- **Related:** [ADR-019](ADR-019-keyboard-vocabulary.md)（键盘词汇与作用域）、[ADR-016](ADR-016-observation-actuation-selection.md)（观测/控制手段选择）、[ADR-010](ADR-010-platform-extensions-semantic-actions.md)（Platform Extension）；复盘 `reports/复盘-20261119-携程机票第三轮取消.html`

## 1. Context and problem

### 1.1 事故机制（2026-11-19 16:47，macOS 机台，已由帧与固件日志复核）

被控桌面上，Terminal 是**全屏窗口**，Safari 是浮在它上面的小窗（Safari 窗口左边缘约 x=455/1672）。

1. 16:47:24，LocateAnything 对 "Safari 地址栏" 返回 `[173, 56]` → 像素 (289, 58)。该点在 Safari 窗口之外、Terminal 的标签栏内。点击 → macOS 把全屏 Terminal 抬到最前 → **Safari 被完全遮住**。
2. 16:47:33，同一连发里的下一个动作在"Terminal 已经上浮"的帧上重新 locate "Safari 地址栏"，又返回 `[495, 49]` → 像素 (828, 52)，仍是 Terminal 的标签栏。点击、`Cmd+A`、29 条键入命令、以及 16:47:42 的回车**全部进入 Terminal**（前台进程是 `uv run artemis run`，所以是 tty 回声与 stdin，不是 shell 执行）。
3. 只有点了 Dock 图标把 Safari 唤回（16:47:50、16:48:19）之后，地址栏点击才真正落到 Safari 上。

### 1.2 为什么现有机制没拦住

- **模型看到了**（step 5/7 的摘要都写着"前台是 Terminal"），但模型的判断发生在**每个回合一次**、且**在动作之前**：`input_text` = 点击 + 键入，焦点在动作内部被自己改掉，提示词看不到那个瞬间。
- **连发跳过了安全网**：日志原文 `Fast-action burst: 3 actions will fire back to back without the safety net`；连发成员的坐标来自**连发之前的帧**。
- **没有可比对的谓词**：动作回执只说"发出去了"（`action_state=adapter_acknowledged`），没有任何组件回答"现在前台还是不是刚才那个应用"。

### 1.3 契约冲突

- 键位/输入落到哪个应用取决于 L5 的前台状态，而 L2 不能自己判断平台（契约 §2）。
- 引入新的观测能力与公共 Port 需要 ADR（契约 §10）。

## 2. Decision

1. **新增契约 `artemis/core/window.py`**：`ForegroundApp`（`app_id` / `name` / `family` / `bounds`）与 `WindowInspectPort.foreground()`。
   - `family` 复用 `artemis.core.keyboard.AppFamily`（ADR-019）；不认识的 bundle 报 `""`（unknown 是事实，不是错误）。
   - `bounds` 是**动作层同一套 0-1000 归一化网格**，不是设备像素：采集帧（1672×1080）与宿主屏幕（1728×1117 pt）尺寸不同，跨空间比较像素就是坐标 bug。`bounds=None` 表示"平台说不出"，调用方必须放过（不得把 unknown 当 outside）。
2. **端口挂在 `PlatformExtension.window_inspect`**，并沿用 ADR-019 的一致性锁：声明 `window.inspect` ⇔ 端口非空。没有端口的目标（Android / iOS / 远程 Mac）→ 守卫**整体休眠**，行为与今天一致。
3. **macOS 实现用 OS API，不用像素**（`artemis/drivers/macos/window_inspect.py`）：`NSWorkspace.frontmostApplication()` 给身份（实测 <50 µs），`CGWindowListCopyWindowInfo` 给该进程 layer-0 窗口的**并集**矩形，换算成 0-1000 网格。
   - 前提是 **host == target**（本轮即如此）。这是**声明的前置条件**，不是通用能力：`CapabilityDeclaration(WINDOW_INSPECT, preconditions=("host==target",))`，远程 Mac 必须 `ARTEMIS_MACOS_FOREGROUND=0` 关掉，否则本地 `NSWorkspace` 描述的是**错误的机器**。
   - 菜单栏 OCR 方案**不做**：在本机自驱动场景里它严格劣于 OS API（会认错：实测把"终端"识别成"终媾"）；等真的出现远程 Mac 目标时再作为同一端口的第二个后端引入。
4. **守卫 A（连发失效检测）**：`run_validation_loop` 在连发开始前读一次基线；在执行第 2 个及以后的动作**之前**再读一次，若前台应用变了 → **中止连发**，剩余动作用 `Skipped (burst aborted): <原因>` 标记，`report["burst_aborted"]` 带上原因，并写下 warning 要求重新观察。
5. **守卫 B（键入前的归属断言）**：`AdbActuator.input_text` 在派发前读前台应用：
   - 目标点在**前台应用窗口并集之外** → 拒绝（`PRECONDITION_FAILED` / `incident=unexpected_focus_change`），**不点击、不键入**；
   - 聚焦点击之后前台应用**变成了别的应用** → 拒绝键入（文字跟随点击，不能跟着走）。
   - 读不到（无端口 / 窗口矩形未知）→ 放过：这是 dormant 路径，不能因为"不知道"就拦住一切。
6. **新增 `ActionCode.PRECONDITION_FAILED`**：这是"动作没派发"，与 `DEVICE_ERROR`（派发了但设备失败）语义不同；`action_server_manifest.json` 同步重生（14 处 enum，纯枚举增量）。

## 3. Alternatives considered

| 方案 | 结论 | 理由 |
|---|---|---|
| 只靠提示词让模型看菜单栏 | 否 | 模型每回合看一次；点击→键入发生在**同一动作内**，提示词没有观测窗口 |
| 让视觉模型在每次键入前确认 | 否 | 每次多一整轮（4–6 s），比事故更贵；且守卫与被守卫者共享同一失效模式 |
| 现在就用菜单栏 OCR | 否（延后） | 本机自驱动时有精确、零成本的 OS API；OCR 只在远程目标成为现实后才划算 |
| 用 `CGWindowList` 只取"主窗口" | 否 | 弹窗/对话框会被判成 outside，制造假拒绝；取同一 pid 的并集 |
| 像素坐标比较窗口矩形 | 否 | 采集帧与屏幕尺寸不同，跨空间比较是坐标 bug |
| 未知时 fail-closed（一律拒绝） | 否 | 会让 Android/iOS/远程目标全线停摆；unknown → 放过，只在**已知**时断言 |
| 只在 `click` 上做归属门 | 否（本轮） | 菜单栏、系统对话框会被误判；先守住"文字落到哪个应用"这一风险最高的动作 |

## 4. Impact

- **Port/DTO**：新增 `artemis/core/window.py`（`ForegroundApp`、`WindowInspectPort`）；`PlatformExtension.window_inspect`；`ActionCode.PRECONDITION_FAILED`。`PlatformExtension` 新增一条"能力声明 ⇔ 端口"的一致性锁。
- **Capability**：`window.inspect` 在 macOS Profile 上声明，带 `host==target` 前置条件；状态按契约 §5.3 只到 `declared`（本机实读已具备，但**未在真机运行里验收**）。
- **Adapter/Profile**：`drivers/macos/window_inspect.py`（新）、`drivers/macos/extension.py`（安装端口 + 声明能力）、`ARTEMIS_MACOS_FOREGROUND` 开关。
- **L2**：`agents/validator/execution_loop.py`（连发基线 + 中止）、`mcp/actuators/adb.py`（input_text 两道断言）。
- **测试**：`tests/unit/core/test_window.py`(5)、`tests/unit/drivers/test_macos_window_inspect.py`(9)、`tests/unit/contracts/test_focus_guards.py`(4)、`tests/unit/agents/test_validator.py`(+2)，以及 `test_port_binding_matrix` 新增 `WindowInspectPort` 行、`action_server_manifest.json` 重生。

## 5. Migration and rollback

- 迁移：macOS Profile 首次启动会在 capability manifest 里带 `window.inspect`（前置条件 `host==target`）；无端口的目标不受影响。
- 回滚：`ARTEMIS_MACOS_FOREGROUND=0` 一行即让两道守卫休眠（等同今日行为）；代码层面删掉 `run_validation_loop` 的基线块与 `input_text` 的两段断言即可回到旧路径，无数据/协议迁移。

## 6. Test evidence (delivered)

1. **守卫 A**：三动作连发，前一动作把前台从 Safari 换成 Terminal → 只在第 1 个动作派发，其余标记 `Skipped (burst aborted): ...`，`press_key` 从未下发。
2. **守卫 A 反向**：前台稳定时连发两个动作照常执行（`burst_aborted is None`）。
3. **守卫 B（归属）**：`input_text(target=(173, 54))` + Safari 窗口 `(272, 37, 963, 833)` → 拒绝，`controller.taps == []`（连点击都没有）。
4. **守卫 B（连续性）**：点击后前台变 Terminal → 拒绝，`controller.typed == []`。
5. **守卫 B 正向**：前台不变 → 正常键入。
6. **dormant**：没有端口时行为与今天逐字一致，`port.reads == 0`。
7. **反向自证**：把两道守卫分别短路 → 3 条测试同时变红（连发 1 条、键入 2 条）；恢复后 31 条通过。
8. 全量：`pytest tests/unit` 4287 passed / 9 skipped；`ruff check` 干净；`pyright` seam ratchet 未增长。

## 7. Residual risks and open items

- **`host==target` 没有自动校验**：目前只靠前置条件声明 + 环境变量。真接远程 Mac 时必须关掉，否则守卫会用错误的机器给出"肯定"的答案——这是本 ADR 最需要真机复核的一条。
- **`bounds` 是并集**：同进程的离屏/隐藏窗口会放大矩形，可能让"outside"判定偏松（放过）而不是偏紧（误拒），方向是安全的。
- **只守 `input_text`**：`click` 的归属门（点在别的应用窗口里）尚未启用——为避免菜单栏/对话框误拒，留待 app 配方层一起设计。
- **没有插入符/回读校验**：键入是否真的落进输入框仍未验证（台账 §16 之外的 §8 I4）。
- **app 级键仍未按前台门控**：`address_bar` 一类键的适用性判断留到 App 配方（ADR-019 §2.7）。
- **真机未验证**：以上全部是 Mock/单元验证；`window.inspect` 尚未在任何真机运行中产出过观测。
