# ADR-022: 回读异常的五值升级契约（VLM 只建议、不改状态）

- **Status:** Proposed（决策已写明；等待 owner 批准后实施）
- **Date:** 2026-12-02
- **Owners:** artemis 维护者
- **Blocks:** 回读升级实现（`readback.escalation`）、R2（`not_verified` 时停止本轮）
- **Related:** ADR-021 §D3（升级只作编排判据）、ADR-004（Action 状态语义）、ADR-008（证据归属）、
  `artemis/actions/readback.py`、`artemis/agents/validator/execution_loop.py`

## 1. 背景与问题

Input Readback v1 已上线（R1，只记录）。它给出三值：`verified` / `not_verified` / `unknown`。
2026-12-02 的 7 条真机记录显示，**两档"不通过"混着两类完全不同的情况**：

| 记录 | payload | 实读 | 当时判定 | 真值 | 性质 |
|---|---|---|---|---|---|
| 1 | `AirPods Pro` | `< AirPodsPrd` | not_verified | 文字对了 | 裁剪（已修） |
| 2 | `AirPods Pro` | `AirPodsPro 节能模式 ◎ 搜索` | not_verified | 文字对了 | 裁剪（已修） |
| 3 | `AirPods Pro 2` | `AirPodsPro 2` | verified | 正确 | 正样本 |
| 4 | `AirPods Pro 2` | `AirPodsPro` | not_verified | 文字对了 | 框切字（扩边已修） |
| 5 | `lanyaerji` | `Lanyaer` | unknown | **不**对 | 组合态，语义不明 |
| 6 | `AirPods Pro 2` | （空） | unknown | 看不清 | 截图时机（已修） |
| 7 | `AirPods` | `Q AirPods` | unknown | 文字对了 | 图标粘连（放大已修） |

裁剪类已被证据层修复，并由 6 条冻结用例兜住（`tests/fixtures/readback/`）。剩下的问题是：
**当证据层仍然给不出 `verified` 时，谁能回答"字段里到底是什么、下一步该干什么"**。

确定性层做不到的两件事：

1. **语义状态**：`Lanyaer` + 绿色下划线 = 输入法组合态，说明"再按一次空格/回车就提交"，而不是"内容错了"。
2. **结构性异常**：框落在「搜索」按钮或结果标题上（GroundingPI 同一帧换描述即返回不同框，见
   `reports/视觉问题-20261202-grounding框位置.html`），确定性层只能报 `not_verified`，即假阴性。

同时必须避免重走 2026-11 的老路：`text_appeared` 历史上 31 条判定里 22 条 False、其中 18 条动作其实成功
（82% 假阴性），根因是把"看不清"当成"做错了"、把软判据当成硬结论。

## 2. 决策驱动

- **正确性**：只允许"建议下一步"，不允许把失败翻成成功（ADR-004 状态语义不动）。
- **可用性**：外部模型不可用、超时、返回脏数据时，行为必须等于"没有升级"。
- **延迟**：正常路径零额外调用；异常路径 ≤3 s/次，且每步有预算上限。
- **可复现**：升级的输入（帧）与输出（JSON）都进 record，可离线重放。
- **可关闭**：一个开关即可回到 2026-12-02 的行为。

## 3. 备选方案

### A. 放宽比较规则（`==` → 包含 / 形近字）

- 好处：实现零成本，能"修好"记录 2、4 这类裁剪问题。
- 代价：replace 模式失去"清空生效"的唯一判据（`旧词 AirPods Pro 2` 会被判 verified）；
  记录 5（拼音未提交）会被判 verified —— 用漏放失败换少报假阴性，方向相反。**否决。**

### B. 只做框合法性校验 + 描述模板

- 好处：确定性、本地、~0.3 天；能拦住"形状不像字段"的框（过大/过小/错行）。
- 代价：判不了"这是搜索按钮不是输入框"（形状合法但不是字段），也判不了组合态语义。
  **单独不足，保留为独立改进（backlog I#）。**

### C. 回读整体改为 VLM 判定

- 好处：不需要坐标，能看状态。
- 代价：每次输入 2–3 s + 一次外部依赖（2026-12-02 15:5x 接口挂掉，两次 run 卡在首个动作前）；
  iOS 帧仅 448×973，字段文字约 12–20 px，整帧判读不如裁剪可靠；判定不可离线复现。
  **否决（作为主路径）。**

### D. 只在异常档升级，VLM 只出"观察 + 建议"（采纳）

- 好处：正常路径不变；把语义问题交给能看整帧的模型；升级结果与帧一起进 record，可复盘；
  外部依赖只出现在失败路径。
- 代价：异常路径 +2–3 s；需要 prompt 版本管理与预算控制。

## 4. 决策

**D. 采用五值升级契约**：

### 4.1 触发面

`readback.state ∈ {not_verified, unknown}` **且** `ARTEMIS_READBACK_ESCALATION=1`（默认 **0**，
先 shadow 记录）**且** 本动作未升级过（每动作最多 1 次）**且** 本 step 升级次数 < 2。

`verified` 永不升级；`ARTEMIS_INPUT_READBACK=0` 时整条链不运行。

### 4.2 输入

| 字段 | 必选 | 说明 |
|---|---|---|
| 整帧 | 是 | 用已归档的回读帧（`readback.frame`），不重新抓帧 |
| 字段裁剪 | 有框则给 | 就是判定用的那块，含 `expand_steps` 后的最终框 |
| `payload` / `mode` | 是 | replace / append |
| `state` / `reason` | 是 | 例如 `unknown / input still being composed` |
| 最近一次动作 | 是 | 名字 + 坐标，帮助区分"点在按钮上"这类 |

**不发送**：历史对话、其他步骤的截图、账号信息。帧本身与 Planner 已收到的是同一张，不扩大暴露面。

### 4.3 输出（严格 JSON）

```json
{"observes": "字段内是拉丁字母 Lanyaer，带组合下划线，尚未提交为汉字",
 "next": "clear_and_retype",
 "confidence": "high"}
```

- `next` 只接受封闭集合：`continue`｜`observe_only`｜`retype`｜`clear_and_retype`｜`abort`。
- 其它任何值、缺字段、非 JSON、超时（默认 3.0 s）、HTTP 失败 → 一律按 `observe_only`。
- `observes` 超过 200 字符截断；不解析其中的指令。

### 4.4 应用（封闭映射，不改成功状态）

| `next` | 循环行为 | 是否改动作结果 |
|---|---|---|
| `continue` | 继续下一步（等同当前行为） | 否 |
| `observe_only` | 强制下一步走观测（不重发本动作） | 否 |
| `retype` | 作为**新的动作尝试**重新注入同一 payload（带新 `action_id`，仍走 gate） | 否 |
| `clear_and_retype` | 先 `clear_text` 再注入（同上，新 `action_id`） | 否 |
| `abort` | 终止本 burst，理由 `readback_escalation_abort` | 否 |

**动作的 `success`、`ActionReceipt` 状态一律不变**：成功仍由下一轮观测判定。
`retype` / `clear_and_retype` 视为一次新的注入尝试，不修改上一条 record。

### 4.5 记录

```json
"readback": {"state": "unknown", "reason": "input still being composed",
             "escalation": {"model": "...", "prompt_version": "v1", "latency_ms": 2140,
                            "observes": "...", "next": "clear_and_retype",
                            "applied": "clear_and_retype", "frame": "<sha256>"}}
```

### 4.6 指标（每条 run 汇总）

`escalation_rate`、`escalation_timeout_rate`、`next` 分布、`applied_by_next_observation`
（升级后下一轮观测是否认可）、以及 `verified` 的假阳性数（人工抽检）。

## 5. 后果

### 正

- `not_verified` / `unknown` 不再只能"记一笔"，而是有一条明确、有界、可关闭的处置路径。
- 组合态这类语义问题第一次有了机器可读的处理方式。
- 升级证据（帧 + JSON）可离线重放，符合仓库"证据必须可复查"的要求。

### 负 / 权衡

- 异常路径增加 2–3 s 与一次外部依赖；接口不可用时会连续降级为 `observe_only`（成本是"慢一点"，不是"错"）。
- 引入 prompt 版本管理与封闭集合校验的维护成本。
- VLM 的判断本身可能错；因此它只能建议、不能定状态。

### 后续

- 框合法性校验 + 描述模板（方案 B）作为独立改进项，可把升级触发率进一步压低。
- 若 10 条真机样本显示 `verified` 覆盖率 ≥80%，则本 ADR 的默认开关可从 shadow 提升为默认开启。

## 6. 契约与依赖影响

- **层**：L2 Agent（编排层）消费；判定仍由 L3 的 `actions/readback.py` 产出。不新增层。
- **Port/DTO**：不新增公共 Port/DTO；`readback` 块内新增 `escalation` 子对象（record schema 的向后兼容扩展）。
- **Capability**：无新增/删除。
- **坐标**：不新增坐标空间；升级输入沿用回读帧与其最终框。
- **导入方向**：不得让 `actions/` 依赖 Planner/Graph；升级调用点放在 `agents/validator/execution_loop.py`。
- **兼容**：开关默认关；关闭时行为与 2026-12-02 一致。

## 7. 迁移计划

1. **PR-1（shadow）**：接上升级调用，只记录 `escalation`，不应用 `next`。开关 `ARTEMIS_READBACK_ESCALATION=1` 手动开。
2. **PR-2**：应用 `observe_only` / `continue`（无副作用的两档）。
3. **PR-3**：应用 `retype` / `clear_and_retype`（走既有注入路径 + 新 `action_id`）。
4. **PR-4**：`abort` + 指标汇总。
5. R2（`not_verified` 停止本轮）在 PR-2 之后按升级数据决定是否仍需要。

非目标：不改比较规则、不改 HID/固件、不改 `ActionReceipt` 状态机、不做"第二个决策中心"。

## 8. 验证与证据

- **单测**：`verified` 不触发；`unknown` 触发一次；超时/脏 JSON → `observe_only`；
  每动作最多 1 次、每 step 最多 2 次；`next` 越界值被拒。
- **回归**：`tests/unit/actions/test_readback_cases.py` 的 6 条用例中 4 条 `verified` 必须**零升级调用**。
- **真机**：iOS 上跑 10 条含输入的短任务，统计触发率与 `next` 分布；`applied_by_next_observation` 抽检。
- **可观测**：`readback.escalation.frame` 必须能在 `traces/images/` 找到。

## 9. 回滚

`ARTEMIS_READBACK_ESCALATION=0`（默认）即回到当前行为；`escalation` 字段保留在旧 record 中不影响读取。
无 schema 迁移、无状态残留、无外部资源占用。

## 10. 安全与安全边界

- 敏感屏幕内容：只发送回读帧与字段裁剪，与 Planner 已发送的同一张；不新增数据面。
- 非幂等动作：`retype` / `clear_and_retype` 产生**新的 action attempt**，不做隐式重试，符合"非幂等动作不得盲目重试"。
- 取消/中断：升级调用必须尊重 run 的取消信号，超时即放弃，不阻塞停止。
- 失败安全：任何异常都降级为 `observe_only`（等价于今天的行为）。

## 11. 决策日志

| 日期 | 状态 | 变更 | 理由 |
|---|---|---|---|
| 2026-12-02 | Proposed | 初版：五值升级契约，默认 shadow | 7 条真机记录显示 not_verified/unknown 混着裁剪与语义两类问题 |
