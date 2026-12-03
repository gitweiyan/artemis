# ADR-022: 回读的三种事实分离、可信闸门与 `unknown` 的复核路径

- **Status:** **Accepted**（rev 3，2026-12-03 批准；按审计 `docs/SHOWCASE_RESULT_20261203-1.md` 的三条 P0 修订）
- **Date:** 2026-12-02（初版）· 2026-12-03（rev 2 状态机）· 2026-12-03（rev 3 事实分离）
- **Owners:** artemis 维护者
- **Blocks:** R2（`not_verified`/`unknown` 时停止依赖动作）、`unknown` 的复核路径、输入动作与 burst 的隔离
- **Related:** ADR-004（Action 状态语义）、ADR-007（Safety Net 预算）、ADR-008（证据归属）、ADR-021 §D3、
  `artemis/actions/readback.py`、`artemis/core/actions.py`、`artemis/agents/validator/execution_loop.py`、
  审计：`docs/SHOWCASE_RESULT_20261203-1.md`

## 1. 背景与问题

Input Readback v1 已上线（只记录）：输入动作之后，用本次 grounding 框裁出字段、OCR，给出
`verified` / `not_verified` / `unknown`。7 条真机记录显示判定本身可用（裁剪类问题已修，冻结成
6 条回归用例），但**判定结果没有消费者**。

rev 2 曾决定"回读推进 ActionState，`not_verified` 即 `success=false`"。审计（2026-12-03）指出这条会把
**设备派发事实**、**输入结果验证**、**是否继续执行**三件事混为一谈，并给出三条 P0。本 rev 3 接受三条 P0。

审计核对后的代码事实：

| 事实 | 证据 |
|---|---|
| 输入动作永远停在 `adapter_acknowledged` | `action_execution.py:191`；真机记录里 `action_state: "adapter_acknowledged"` |
| `VERIFIED_SUCCESS/FAILURE` 从未被写入 | 全仓库仅 `core/actions.py` 定义与 Flash 的 `observed_effect` |
| `success=false` 会联动污染统计 | `execution_loop.py:592`（`degradations.ACTION_FAILED` + 失败截图 + `status=failed`） |
| burst 成员**不跑前置门** | `execution_loop.py:540` `if not burst:` 才做 resolve + gate；`:951` 日志明示 "without the safety net" |
| 已有验证失败分类，但从未使用 | `categories.py:63` `VERIFICATION_FAILED` |
| 回读对 Planner/Checker 不可见 | `build_interleaved_events()`（`engine.py:171`）只保留 `llm_call`/`tool`/`agent` |
| `transition_allowed()` 运行时不校验 | 仅 `tests/unit/core/test_actions.py` 使用；状态图本身禁止 `ACK → VERIFIED_*` |
| grounding 框只做形状校验 | `readback.py::_box()`；`box_source` 是常量 `grounding_box` |

## 2. 决策驱动

- **三种事实分离**：派发是否被接受 ≠ 输入结果是否被验证 ≠ 后续动作能否继续。
- **停比错成功便宜**：`not_verified`/`unknown` 时停止依赖动作，代价是一轮重规划；把错输入当成功，代价是搜错内容。
- **权威证据才可宣布成功**：只有可信目标区域（UI Tree/AX 等）才能产生 `VERIFIED_SUCCESS/FAILURE`。
- **不新造通道**：复用 incident、`burst_aborted`、`operator_feedback`、`video_analyzer`。
- **可关闭、可复盘**：默认关闭；帧、框、payload、判定、控制决策都进 record。

## 3. 备选方案

| 方案 | 结论 |
|---|---|
| A. 放宽比较规则（`==` → 包含/形近字） | 否决：会把"拼音未提交"判成 verified，replace 失去"清空生效"的判据 |
| B. 新建回读策略层（新 incident kind + policy 模块 + 升级契约） | 否决：与既有失败/反馈通道并存，两套语义 |
| C. 只做投影，不改行为 | 不足：错输入仍记为成功，一个 chunk 内的后续动作继续在未验证状态上执行 |
| D. 回读进入既有证据模型 + 三事实分离（采纳） | 见 §4 |

## 4. 决策

### 4.1 D1：三事实分离，回读不覆盖派发事实

| 事实 | 字段 | 取值 | 谁写 |
|---|---|---|---|
| 派发 | 现有 `success` / `report.status` / `action_receipt` | `success` / `failed`（仅设备侧） | 执行器（不变） |
| 回读 | `readback.state` + `readback.authority` | `verified`/`not_verified`/`unknown`；`ui_tree`/`grounding_box` | `actions/readback.py`（新增 authority） |
| 控制 | `control_decision` | `continue` / `stop_and_review` | Validator 循环（新增） |

**`outcome.success` 永远只表达设备派发结果**，回读不得改写它。`degradations.ACTION_FAILED` 也不会因回读失败而增加。

### 4.2 D2：停下，而不是判失败

- `not_verified` → `control_decision="stop_and_review"`，开 incident，分类用既有 `VERIFICATION_FAILED`
  （不是 `GENERAL`，更不是设备失败）。
- `unknown` → 同样 `stop_and_review`，但**不开 incident**（看不清不是失败），只把
  `[Readback]: unknown — <reason>` 写进 `operator_feedback`。
- 两者都复用既有 `burst_aborted` 结构标记被跳过的动作。
- **禁止**对同一 `action_id` 自动重试；重新输入一律是新 action（新 `action_id`，仍过 gate）。
- 下一轮 Operator 收到的是**完整屏幕**（正常观测），不是 OCR 裁剪图。

### 4.3 D3：Evidence Trust Gate（权威闸门）

| 目标区域来源 | `authority` | 是否可产生 `VERIFIED_SUCCESS/FAILURE` |
|---|---|---|
| UI Tree / AX 可编辑控件边界 | `ui_tree` | 可以 |
| Grounding bbox（仅模型 resolved） | `grounding_box` | **不可以**，最多 `OBSERVED_EFFECT` |
| 无可靠区域 | — | `unknown` |

iOS/UVC 目前没有 UI Tree（`get_ui_elements()` 恒 `[]`），因此 **iOS 上回读恒为 advisory**：
它能停止依赖动作（D2，代价低），但不能宣布动作成功（代价高）。这条不对称是本 ADR 的核心：
**"停"可以用宽松证据，"成功"必须用严格证据。**

（已实测否决的替代信号：框内光标不能当闸门——结果标题和搜索按钮都被 `caret_in_box` 判成 `present`。）

### 4.4 D4：ActionState 最多推进到 `OBSERVED_EFFECT`

- 读到内容（任一结论）→ `ADAPTER_ACKNOWLEDGED → OBSERVED_EFFECT`（合法迁移）。
- `VERIFIED_SUCCESS/FAILURE` 只在 `authority == ui_tree` 时写入，且必须经
  `core/actions.py::transition_allowed()` 校验；今天 iOS 不满足，故不写入。
- 原始 `ActionReceipt` 保留设备确认事实；最终证据状态写在 ActionEvidence 的 `action_state`，
  `device_ack` 仍取原始 Receipt。

### 4.5 D5：投影 + 实时反馈是两件事

- **投影**（供复盘）：`DataEngine.friendly_step()` 为带输入的 step 补 `readback`
  摘要（state/authority/reason/payload/frame/expand_steps），步骤渲染多一行
  `[Readback]: <state> — <reason>`，Planner 与 Checker 由此可见。
- **实时反馈**（供纠错）：`control_decision` 与 incident 走既有 `operator_feedback` /
  `ExecutionIncidentPromptComponent`，在**下一轮**交给 Operator。
- 两者功效不同，不得互相替代；归档帧（`readback.frame`）属于 Checker 允许的锚定证据。

### 4.6 D6：`unknown` 的复核路径——复用 `video_analyzer`，VLM 无执行权

- **默认形态 A（零新调用）**：Validator 只写结论与 `control_decision`；Operator 下一轮若怀疑，
  **自行**调用已有工具 `video_analyzer`（`graph.py:1039` 已绑定，role="operator"）查看"输入之后那几秒"。
- **可选形态 B（结构化证据）**：`ARTEMIS_READBACK_ESCALATION=1` 时由 Validator 调用
  `video_analyzer`（role="diagnoser"），把 `observes`（≤200 字）写进 `readback.escalation`；
  超时 3 s 或失败 → 什么都不写（等价于形态 A）。
- **VLM 不获得任何执行权**：不产生 `retype` / `clear_and_retype` / `abort`，不改 `success`，
  不改 `control_decision`（它只能提供观察文本）。

### 4.7 D7：Append 需要 before/after 增量

`endswith(payload)` 在"字段原本就以 payload 结尾"时会假阳性。因此：

- 有 before 帧（同一框、动作前）时，append 的权威判据是
  `normalize(after) == normalize(before) + normalize(payload)`；
- 拿不到 before、或 before 与 after 不同框 → 只能 advisory（`unknown`），不得 `verified`。

### 4.8 D8：输入动作不得混入普通 burst

burst 成员不跑前置门（§1）。因此输入类动作必须以**非 burst**（gated）方式执行；
实现上允许在输入动作处切开 chunk。这是本 ADR 的实施前置条件，不依赖其他决策。

## 5. 后果

### 正

- 派发统计、失败分类、降级指标不再被"验证失败"污染。
- iOS 今天就能拿到主要收益：未确认的输入不再被后续动作当作前提。
- 记录第一次能表达三种事实，复盘可区分"设备没接受"与"设备接受了但屏幕不对"。
- 没有新增 agent 角色、没有新增决策中心。

### 负 / 权衡

- 输入动作会被切出 burst，单个 chunk 的有效动作数下降（每步可能多一次观测）。
- iOS 上 `VERIFIED_SUCCESS` 覆盖率仍是 0（等 AX/UI Tree 或可信目标语义）。
- 形态 B 需要一次 VLM 调用（2–3 s），且依赖外部服务；默认关闭。

### 实施进度（2026-12-03）

| PR | 状态 | 落点 |
|---|---|---|
| PR-1 投影 + `control_decision` 记录 | ✅ `e0f635a` | `friendly_step()` / `task_tree` / `readback.as_dict()` |
| PR-2 Evidence Trust Gate | ✅ `e767f6d` | `readback._region_untrusted()` + P1/P3 用例 |
| PR-3 `stop_and_review` | ✅ `74e9ccb` | `_readback_stop_reason()` + `KIND_VERIFICATION` |
| PR-4 输入动作与 burst 隔离 | ✅ `de64249` | `_action_sequence()` |
| PR-5 `video_analyzer` 观察（形态 B）+ Operator 指引（形态 A） | ✅ | `agents/validator/escalation.py` + `operator.json` |

**仍未真机验证**：形态 B 依赖会话录像（`video_analyzer` 的 blackboard）；UVC 机台是否产出录像尚未确认，
失败时会安全降级为形态 A。四个开关（`ARTEMIS_READBACK_CONTROL`、`ARTEMIS_INPUT_BARRIER`、
`ARTEMIS_READBACK_VERDICT_STATE`、`ARTEMIS_READBACK_ESCALATION`）默认全关，需真机数据后再开。

### 后续

- 框合法性校验 + 描述模板（独立改进项）以降低 `not_verified` 假阴性。
- macOS AX 可用后，把 `authority=ui_tree` 接上，`VERIFIED_*` 才会真正启用。

## 6. 契约与依赖影响

- **层**：L3 产出判定与 authority；L2（Validator）产出 `control_decision`；Checker/Planner 读投影。
- **Port/DTO**：不新增 Port/DTO。record 扩展：`readback.authority`、`control_decision`、
  可选 `readback.escalation`。`ActionState` 不新增取值。
- **Capability**：无新增/删除。
- **坐标**：无新增；沿用回读帧与最终框。
- **导入方向**：`actions/` 不依赖 Planner/Graph；VLM 调用点在 Validator 循环内，使用既有 `video_analyzer`。
- **兼容**：所有开关默认关闭时，行为与 2026-12-03 之前一致。

## 7. 迁移计划

| PR | 内容 | 验收 |
|---|---|---|
| PR-1 | 投影 + `control_decision` 记录（不改任何行为） | 原派发行为不变；Receipt 与设备 ACK 不失真 |
| PR-2 | Evidence Trust Gate + `authority` 标记 | P1/P2/P3 三类错框不再产生 advisory `verified` |
| PR-3 | `not_verified`/`unknown` → `stop_and_review`（切 burst） | 派发 `success` 不变；后续动作正确 skipped；无自动重试 |
| PR-4 | 输入动作与 burst 隔离（D8） | 输入动作 100% 经过前置门 |
| PR-5 | 形态 B（`video_analyzer` 观察） | 只产出 `observes`；无重输/清空；超时降级 |

非目标：不改比较规则、不改 HID/固件、不让 VLM 执行动作、不改 `ActionReceipt` 语义。

## 8. 验证与证据

- **单测**：`success` 不因回读改变；`not_verified`/`unknown` 都产生 `stop_and_review` 且 `burst_aborted`
  记录正确；`authority=grounding_box` 永不写 `VERIFIED_*`；`transition_allowed` 校验通过；
  append 缺 before 时不得 `verified`。
- **回归**：`tests/unit/actions/test_readback_cases.py` 6 条不变；新增 P1/P2/P3 错框用例
  （期望 `unknown` 或 advisory，不得 authoritative）。
- **真机（开启前必须满足）**：
  - `wrong_field_input_count = 0`（没有一次把 A 字段的内容当成 B 字段的验证结果）；
  - `wrong_field_clear_count = 0`；
  - `duplicate_input_count = 0`；
  - P1/P2/P3 回归样本不再产生错误 `verified`。
  **覆盖率（如 ≥80%）不作为开启依据**——错误成功比漏报严重。
- **可观测**：`readback.frame` 可在 `traces/images/` 找到；`control_decision` 可按 run 汇总。

## 9. 回滚

`ARTEMIS_READBACK_VERDICT_STATE=0`、`ARTEMIS_READBACK_CONTROL=0`、`ARTEMIS_READBACK_ESCALATION=0`（默认全 0）
即回到当前行为；旧 record 无兼容问题，无 schema 迁移。

## 10. 安全与安全边界

- 非幂等：回读失败不重试；append 失败后不自动重发（否则重复文本）。
- 取消：`stop_and_review` 不等同中止 run；用户停止仍然优先。
- 敏感数据：形态 B 只发送回读帧/录像片段（与 Planner 已收到的同类），不新增数据面。
- 失败安全：任何 VLM 异常等价于"没有升级"。

## 11. 决策日志

| 日期 | 状态 | 变更 | 理由 |
|---|---|---|---|
| 2026-12-02 | Proposed | 初版：五值升级契约 | 7 条真机记录显示 not_verified/unknown 混着裁剪与语义两类 |
| 2026-12-03 | Proposed | rev 2：复用 ADR-004 状态机 | `VERIFIED_*` 从未被写入，契约位置空着 |
| 2026-12-03 | Proposed | rev 3：三事实分离 + 权威闸门 + `unknown` 停机 | 审计 P0-1/P0-2/P0-3 全部成立 |
| 2026-12-03 | **Accepted** | rev 3 获批准，按 §7 的 PR-1…PR-5 实施 | owner 确认；PR-1（投影 + `control_decision`）已落地 |

### 审计意见处置（`docs/SHOWCASE_RESULT_20261203-1.md`）

| 审计项 | 处置 | 说明 |
|---|---|---|
| P0-1 `not_verified` 不得改 `success` | **采纳** | §4.1/§4.2：三事实分离；`success` 只表达派发 |
| P0-1 使用既有 `VERIFICATION_FAILED` | **采纳** | §4.2；`categories.py:63` 已有，无需新增分类 |
| P0-1 Receipt 不写最终状态 | **采纳（理由修正）** | 状态图禁止 `ACK → VERIFIED_*`（需经 `OBSERVED_EFFECT`）；且 `transition_allowed()` 目前运行时不校验 |
| P0-2 `unknown` 必须停止依赖动作 | **采纳** | §4.2；依据 `execution_loop.py:540,951`（burst 跳过前置门） |
| P0-2 输入动作不得作为 burst 成员 | **采纳为 D8** | §4.8，独立 PR |
| P0-3 Grounding 框不能作权威证据 | **采纳** | §4.3 Evidence Trust Gate |
| P0-3 替代信号"框内光标" | **未采纳（已实测否决）** | 结果标题/搜索按钮均被判 `present` |
| D3 投影不是实时纠错机制 | **采纳** | §4.5：投影供复盘，`operator_feedback` 供纠错 |
| D4 VLM 不得重输/清空 | **采纳** | §4.6：VLM 只产出 `observes` |
| Append `endswith` 假阳性 | **采纳** | §4.7：需要 before/after 增量，否则 advisory |
| 开启阈值不应用覆盖率 | **采纳** | §8：以 `wrong_field_*`/`duplicate_input_count` 为门槛 |
