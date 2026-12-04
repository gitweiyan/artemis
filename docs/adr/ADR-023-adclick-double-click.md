# ADR-023: 固件 `adclick` 命令（绝对指针双击）

- **Status:** Accepted（2026-12-04，操作人批准）
- **Date:** 2026-12-04
- **Owners:** ARTEMIS architecture maintainers；iOS 机台操作人
- **Blocks:** 无 Phase（新命令，不改变既有命令语义）；iOS 机台双击实验（`tools/tap_center_stress.py --double`）
- **Related:** [ADR-009](ADR-009-firmware-protocol-handshake.md)（Accepted，`hello` 能力握手）；契约 §6.3（ESP32/TinyUSB 边界）；`docs/ios-rig-playbook.md` §2（输入模型）

## 1. Context and problem

### 1.1 观察事实（2026-12-04，iOS 机台）

`tools/tap_center_stress.py`（`amove 500 400` → 两个 `aclick`，间隔 50–80 ms）做"双击"，
实际效果是把页面下方"个人介绍抽屉"激活——即被目标 App 当成**两次单击**，而不是双击；
操作人用真实鼠标双击同一页面不会激活抽屉。

代码证据链（真实时序）：

- `firmware/esp32-hid/main/hid_mouse_kb.c:12-15`：`ABS_SETTLE_MS 100` + `ABS_CLICK_HOLD_MS 240`
  + `ABS_RELEASE_MS 30`。一次 `aclick` = 静置 100 ms → 按下 → **按住 240 ms** → 松开 → 30 ms ≈ 370 ms；
- `firmware/esp32-hid/main/cmd.c:343-349`：`OK` 在 `handle_line` 返回**之后**才打印；
  主机 `Esp32HidControl._send` 等 `OK` 才发下一条 → 两次点击无法重叠；
- 因此第二击按下 ≈ 第一击按下后 **430–480 ms**（即使 `--gap-min 0 --gap-max 0` 也 ≈ 470 ms），
  人手双击按下到按下约 100–200 ms。间隔超出/压线 iOS 双击判定窗口 → 被判成两个单击。

结论：问题不在脚本的 `--gap`，而在 `aclick` 的固件内时序（240 ms hold 是 Ghosthand 文档值，
为了 iOS 认单次点击）加上 ACK 串行化。**主机侧无论怎么调参都无法做出双击**，必须固件内完成整对动作。

### 1.2 为什么需要 ADR

按 AGENTS.md 规则 10，新增固件命令属于 Firmware 协议变更，必须先有 ADR。
同时 ADR-009 已定义 `hello` 能力清单，新命令应同步声明能力 token。

## 2. Decision drivers

1. **双击识别**：按下→按下间隔须落在 iOS 双击窗口内（人手参考 100–200 ms）。
2. **单击不被吞**：短 hold 是否仍被 iOS 认作一次点击，本机台实测数据只有 240 ms 一点
   （Ghosthand 文档值），短 hold 是**假设**，必须可调参、可实测。
3. **向后兼容**：旧固件没有 `adclick`；新命令不得改变 `amove`/`aclick` 语义；旧 Host 不受影响。
4. **可诊断**：参数越界、abs 未就绪都要显式报错，不静默降级。
5. **可测试**：主机端假串口即可覆盖命令映射与参数校验；固件侧编译 + 机台实测。
6. **最小协议演进**：行协议不变，proto 版本不 bump；能力通过 `hello` 的 features token 声明。

## 3. Considered options

### Option A — 主机端两次 `aclick`（现状，配 `--gap` 调参）

- Benefits: 零固件改动。
- Costs / risks: 每击 ≈370 ms 固件耗时 + ACK 串行化，按下到按下下限 ≈470 ms，物理上做不出双击。**已证伪**。

### Option B — 缩短 `aclick` 的 hold 到 ~100 ms 并保持主机两击

- Benefits: 改动小。
- Costs / risks: 改变现有 `aclick` 行为，可能让单次点击被 iOS 吞掉（240 ms 是实测稳定值）；
  且两次串口往返仍加 ~20–40 ms，主机 `--gap` 的随机性仍存在。为实验牺牲已验证的单击路径，风险不对称。

### Option C — 固件新增 `adclick [hold_ms] [gap_ms]`（推荐）

- Benefits: 整对按下/松开在固件内完成，无主机往返；hold/gap 可在线调参（不改固件就能扫参数）；
  `aclick` 不动，单击路径零风险；旧固件对未知命令回 `ERR unknown command`，失败是显式的。
- Costs / risks: 需要刷固件；短 hold 是否被 iOS 认作点击是未验证假设，靠机台实测收敛。

## 4. Proposed / accepted decision

**已接受（2026-12-04）。新增固件命令 `adclick [hold_ms] [gap_ms]`**，在绝对指针当前已知位置上完成"按下→松开→间隔→按下→松开"：

- 默认 `hold_ms=100`、`gap_ms=100`（按下到按下 ≈200 ms，落在人手双击节奏内）；
- 参数范围：`hold_ms ∈ [20, 1000]`、`gap_ms ∈ [20, 2000]`，只接受 0 个或 2 个参数，越界回 `usage:`；
- 第一击前保留 `ABS_SETTLE_MS`（100 ms，`amove` 后的静置，Ghosthand 实测 0–30 ms 会丢点击）；
- 末次松开后保留 `ABS_RELEASE_MS`（30 ms）；任何一次按下/松开报告失败 → `hid_mouse_release_all()` 并回 `ERR abs mouse not ready`（与 `aclick` 一致，绝不把按钮留在按下态）；
- `hello` 的 features 增加 `abs_dclick` token（ADR-009 的能力清单），proto 仍为 2；
- BCI-only 构建与 `amove`/`aclick` 一样禁用 `adclick`；
- 主机侧：`Esp32HidControl.mouse_double_click_abs(hold_ms=100, gap_ms=100)`（`adclick` 显式带参下发，
  越界抛 `ValueError`）；`Esp32HidAdapter.double_click_abs` 同步新增；`tools/tap_center_stress.py`
  加 `--double`（每周期 `amove` + 一次 `adclick`），默认行为不变。

## 5. Consequences

### Positive

- 双击节奏由固件单次命令内保证，不再被 ACK 串行化和 240 ms hold 抬高；
- hold/gap 在线可调，机台扫参不需要反复刷固件；
- 单次点击路径（`aclick`）完全不变。

### Negative / trade-offs

- 需要刷固件才可用；旧固件上调用 `adclick` 回 `ERR unknown command`，主机端表现为命令失败（诚实，不静默）；
- 短 hold 的点击识别假设未验证：若 iOS 只认 ≥200 ms 的按下，双击窗口将被两段 hold 吃掉，
  本命令的有效性取决于机台实测（见 §8）。

### Follow-up work

- 机台实测通过后：`docs/ios-rig-playbook.md` §2.5 增加 `adclick` 行并沉淀实测参数；
  考虑把 Agent 层双击语义动作接到 `adclick`（当前无双击 Capability，属新能力，需单独 ADR）。
- 若短 hold 被证伪：重新评估 Option B（改 hold 常数）或放弃 HID 双击路径。

## 6. Contract and dependency impact

- Layers / domains: L4 Device Runtime（固件 + `artemis/adapters/` 兼容层）；不触碰 L2/L3。
- Ports / DTOs / Capability IDs: 无既有 Port/DTO 变化；`hello` features 新增 token（纯增量，
  `firmware.py::_HELLO_RE` 的 features 组是自由文本，无需改动）。
- Adapters / Profiles: `artemis/adapters/legacy_control.py::Esp32HidControl`、
  `artemis/adapters/esp32_hid.py::Esp32HidAdapter` 各加一个方法（纯增量）。
- Import/dependency direction: 无变化。
- Compatibility facade / public API: 不删除任何入口；旧固件 + 新 Host 调用 `adclick` 失败是显式 `ERR`。

## 7. Migration plan

1. 本 ADR + 固件 `adclick` + 主机两个访问器 + 单测（本次变更，一个边界）。
2. 刷 iOS 构建到机台，`hello` 应含 `abs_dclick`；`tools/tap_center_stress.py --double` 扫
   hold ∈ {80, 100, 150, 200} × gap ∈ {60, 100, 150}，在已知"双击动作页"上验证：
   双击被识别（抽屉不再被单击激活）+ 单击动作未退化。
3. 实测通过后回填 playbook §2.5 与 ADR 状态（Proposed → Accepted）。

## 8. Verification and evidence

- 主机单测（假串口，无硬件）：`tests/unit/reflex/test_control_esp32.py`、
  `tests/unit/adapters/test_esp32_hid_adapter.py`——命令映射、默认/显式参数、越界拒绝。
- 固件编译：`idf.py -B build-ios build` 通过（编译即协议语法验证，不含行为验证）。
- 机台行为（未做，属验收条件）：smoke 四段门禁后，`tap_center_stress.py --double`
  在目标页面上的双击行为；`usb`/`hello` 回读含 `abs_dclick`。
- 回滚：不刷固件即无影响；已刷则 `git revert` 主机侧 + 回刷上一版固件，`aclick` 单击路径不受影响。
