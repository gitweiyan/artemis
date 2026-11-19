# ADR-018: 桌面目标的滚动手段（wheel）与 `ScrollModel` 语义声明

- **Status:** Accepted
- **Date:** 2026-11-18
- **Owners:** ARTEMIS architecture maintainers
- **Blocks:** 桌面目标（macOS/Windows/Linux）的滚动能力；`uvc_hid` 平台的 swipe 语义
- **Related:** [ADR-016](ADR-016-observation-actuation-selection.md)（Means × Backend × AccessPlan）、[ADR-004](ADR-004-action-intent-command-receipt.md)（动作状态语义）、[ADR-009](ADR-009-firmware-protocol-handshake.md)（固件协议）；复盘 `reports/复盘-20261118-携程扫价第二轮失败.html` R4/I5

## 1. Context and problem

### 1.1 现状证据（2026-11-18，macOS 机台）

- 模型在携程结果页发出 5 次 `swipe`，Agent 侧全部失败（`target_description` 缺失，已另修）；即便参数正确，物理手势本身也不成立。
- 操作人直接在串口执行 `mswipe 0 -432 550`：**没有滚动，而是选中了页面文字**。`mswipe` 是"按下左键 → 相对移动 → 松开"，在桌面目标上这是**框选/拖拽**语义。
- 桌面滚动的手段是**滚轮**：USB HID 鼠标报告的 Wheel 字节。`firmware/esp32-hid/main/hid_descriptor.c` 的两套 collection（boot mouse 与绝对指针 report ID 2）都已声明 `Usage (Wheel)`，因此**不需要改描述符、不需要重新配对**。
- 现有代码：`UvcHidDriver.swipe()` 无条件走 `_relative_sink().swipe(...)`；`swipe_direction()` 直接 `return False`；host 侧没有 wheel 原语。

### 1.2 契约冲突与归属

- 契约 §2：L2 MUST NOT 出现 `if platform == ...`；平台差异只能由 L4 Composition Root / Profile Builder 决定。
- 契约 §10：引入新的物理执行手段/固件命令需要 ADR。
- 因此"同一句 `swipe` 在手机上拖动、在桌面上滚轮"必须表达为**策略数据**，不能表达为动作层分支。

## 2. Decision

1. **新增语义声明 `ScrollModel`**（`artemis/devices/uvc_hid.py`）：`kind`（`drag` | `wheel`）、`px_per_tick`、`natural`。它属于 `InteractionPolicy`，与 `PointerModel` 同一层——**声明目标族怎么滚动**，而不是测量某台机器。
2. **桌面策略使用 wheel**：`DESKTOP_POLICY.scroll = WHEEL_SCROLL`（`px_per_tick=40`、`natural=True`）；`NEUTRAL_POLICY` / 未声明者保持 `DRAG_SCROLL`（iOS/Android 行为不变）。
3. **策略随 session 发布**：`build_uvc_hid_session` 把 `policy.scroll` 放进 `session.adapter_state["scroll"]`；`UvcHidDriver.swipe()` 读它决定走 wheel 还是 drag。动作层继续只说 `swipe`。
4. **前置条件：先把指针放到手势起点**（`HidControlSink.move_abs` → `amove x y` 归一化 0..1000）。滚轮只作用于**指针下方的窗口**；不先定位就会滚到别的窗口或什么都不动。`UvcHidDriver._place_pointer()` 用 swipe 的起点像素换算归一化坐标，失败只告警不阻断。
5. **换算规则**（`UvcHidDriver._wheel_scroll`）：
   - `ticks = round(|dy| / px_per_tick)`，默认 **80 px/tick**（操作人实测 `wheel 5` ≈ 一屏，故一次 ~400 px 的上滑 ≈ 5 ticks）；`dy == 0` 不发；非零但不足一格时**至少 1 tick**。
   - 方向：自然滚动（macOS 默认）下"向上滑 = 内容上移 = 正 tick"；`natural=False` 取反。
   - 节奏：把 ticks 拆成 ≤12 段，按 `duration_ms` 均匀发送，避免一次大跳变。
6. **固件新增 `wheel <ticks>`**：**一 tick 一个 HID 报告**，间隔 `MOUSE_GAP_MS`(10 ms)，上限 1000；BCI-only 构建里与其它鼠标命令一起禁用。
   - 为什么不是一次发一个大的 Wheel 值：真机实测（2026-11-18）单个报告的幅度几乎被宿主忽略——1 / 10 / 20 都只移动约 4 px；而分开的报告会累加。旧实现把 127 塞进一个报告，于是 128（127+1）触发宿主的滚轮加速，直接跳 2–3 页，127 与 128 之间出现悬崖。
7. **可校准**：`ARTEMIS_MACOS_SCROLL_PX_PER_TICK`（默认 80）、`ARTEMIS_MACOS_SCROLL_NATURAL`（默认 1）。`build_macos_profile` 用这两个值 `replace()` 出本次运行的策略。

## 3. Alternatives considered

| 方案 | 结论 | 理由 |
|---|---|---|
| 用键盘 PageDown/空格滚动 | 否 | 依赖焦点在可滚动容器；会触发页面其它快捷键 |
| 拖滚动条 | 否 | 位置不固定、无 UI 树时无法定位；失败率高 |
| 在 `device_actions` 里按平台分支 | 否 | 违反契约 §2（L2 平台分支） |
| 用绝对指针 collection 的 Wheel 字段 | 暂不选 | 与相对报告等价，但绝对报告带坐标，可能被宿主理解为"移动+滚动"；相对报告语义最干净 |
| 每个目标族写死换算常数 | 否 | 需要按 app/显示器实测；声明 + 环境变量可校准更诚实 |
| 一次报告里塞大 Wheel 值（≤127） | 否 | 真机实测幅度被忽略、且 128 出现 2–3 页悬崖（127+1 触发加速） |

## 4. Impact

- **Port/DTO**：无新增 Port。`InteractionPolicy` 新增字段（带默认值，向后兼容）。
- **Capability**：暂不新增能力 ID；`scroll` 是手势语义，不是能力声明（是否需要 `content.scroll` 由后续 ADR 决定）。
- **Adapter/Profile**：`uvc_hid`（macOS）行为改变；iOS 的 `IOS_POLICY` 不受影响。
- **固件协议**：新增一条命令（同协议版本，向后兼容：旧 host 不发它，新 host 对旧固件会收到 `usage:`/`ERR`，由 host 报失败而不是静默）。
- **测试**：`tests/unit/drivers/test_uvc_hid_scroll.py`（8 条：策略声明、方向、自然翻转、短滑至少一格、分片节奏、触摸目标仍是 drag）、`tests/unit/adapters/test_esp32_hid_adapter.py`（`wheel` 命令）。

## 5. Migration and rollback

- 迁移：目标机需要**重新烧录固件**（`idf.py -p <port> flash`）才有 `wheel` 命令；未烧录时滚动会以 `Error dragging/…wheel unsupported` 失败而不是误选文字。
- 回滚：把 `DESKTOP_POLICY.scroll` 改回 `DRAG_SCROLL`（一行），或设 `ARTEMIS_MACOS_SCROLL_PX_PER_TICK` 无效值之前先关掉——host 侧无需回滚固件（多出的命令不会被调用）。

## 6. Evidence and verification

- 串口实测（人为）：`amove 600 700` → `mswipe 0 -432 550` → **页面文字被选中**，证明 drag 在桌面上是错误手势。
- 串口实测（本 ADR 落地后，真机）：单报告幅度被忽略（1/10/20 ticks 一次发 ≈ 4 px）；改为"一 tick 一报告"后 15 ticks ≈ 294 px（≈20 px/tick），据此把 `px_per_tick` 默认值定为 20。串口耗时随 tick 数线性变化（5→57 ms、10→101 ms、200→2019 ms），证明节奏生效。
- 单元：滚动换算与分派 8 条 + 固件命令映射 1 条。
- **仍未验证**：不同 app 的滚动比例（浏览器 vs 原生列表），以及 macOS 滚轮加速在长串 tick 下的累积效果——开环换算只能近似，最终由动作后的画面变化（`crop_change`/no_op 守卫）兜底。
- 方向已测：本机 macOS"自然滚动"开启，**正 tick = 页面向下（内容上移）**。
