# ADR-022: 回读驱动动作状态机；`unknown` 的升级契约

- **Status:** Proposed（rev 2，2026-12-03；方案改为"复用 ADR-004 状态机"，等待 owner 批准）
- **Date:** 2026-12-02（初版）· 2026-12-03（rev 2）
- **Owners:** artemis 维护者
- **Blocks:** R2（`not_verified` 时停止本轮）、`unknown` 的 VLM 升级
- **Related:** ADR-004（Action 状态语义）、ADR-008（证据归属）、ADR-021 §D3（升级只作判据）、
  `artemis/actions/readback.py`、`artemis/core/actions.py`、`artemis/agents/validator/execution_loop.py`

## 1. 背景与问题

Input Readback v1 已上线（只记录）：输入动作之后，用本次 grounding 框裁出字段、OCR，给出
`verified` / `not_verified` / `unknown`。2026-12-02 的 7 条真机记录表明这些判定本身可用
（裁剪类问题已修，并冻结成 6 条回归用例），但**判定结果没有任何消费者**：

| 事实 | 证据 |
|---|---|
| 输入动作永远停在 `adapter_acknowledged` | 真机记录里 `action_state: "adapter_acknowledged"`，`agents/validator/action_execution.py:191` |
| `VERIFIED_SUCCESS` / `VERIFIED_FAILURE` 全仓库从未被写入 | `grep` 只命中 `core/actions.py` 的状态定义与 Flash 的 `observed_effect` |
| 回读结论对 Planner / Checker 不可见 | `build_interleaved_events()`（`data_engine/engine.py:171`）只保留 `llm_call`/`tool`/`agent`，`action` 类型被丢弃 |
| Checker 不能替代这次判定 | `run_checkpoint_check`（`checker.py:679`）自述 **no live-screen access**；且默认 `verification_level=final`，只有收尾审一次 |

结论：ADR-004 早就为"动作验证"预留了状态（`ADAPTER_ACKNOWLEDGED → OBSERVED_EFFECT →
VERIFIED_SUCCESS / VERIFIED_FAILURE`），**这个位置一直空着**，我们却在旁边新造升级通道。

## 2. 决策驱动

- **不自造第二套判定通道**：优先让契约里已有的状态真的生效。
- **记录要诚实**：一条打错字的输入不应在 record 里长得像成功。
- **不引入隐式重试**：非幂等注入不得因为"验证失败"被自动重发。
- **可关闭、可复盘**：开关回退；证据（帧、框、payload、判定）落盘可重放。
- **失败面不扩大**：`unknown`（看不清）不得被当作成功或失败。

## 3. 备选方案

### A. 放宽比较规则（`==` → 包含 / 形近字）

记录 2、4 会被救对，但记录 5（拼音未提交）会被判 `verified`，且 replace 失去"清空生效"的唯一判据。
**否决。**

### B. 新建"回读策略层"（incident kind + policy 模块 + 升级契约）

可行，但与既有失败路径重叠：incident、`burst_aborted`、Operator prompt 组件都是现成的，
新增一层只会让两条通道并存。**否决。**

### C. 只做投影，不改行为

结论进 Planner/Checker 的历史，靠它们自然纠正。错输入仍被记为成功、且纠正延迟到
subgoal/下一步，一个 chunk 内的后续动作仍会在错状态上执行。**单独不足，保留为其中一部分。**

### D. 回读推进既有动作状态机（采纳）

## 4. 决策

### 4.1 D1：回读填充 ADR-004 的状态（`ARTEMIS_READBACK_VERDICT_STATE`，默认 0 = shadow）

输入类动作（`input_text` / `focus_and_input_text`）在派发并写入 `adapter_acknowledged` 之后：

| 回读结论 | 动作状态（合法迁移） | `success` |
|---|---|---|
| 读到内容（`verified` 或 `not_verified`） | `ADAPTER_ACKNOWLEDGED → OBSERVED_EFFECT` | 见 D2 |
| `verified` | `OBSERVED_EFFECT → VERIFIED_SUCCESS` | true |
| `not_verified` | `OBSERVED_EFFECT → VERIFIED_FAILURE`（终态） | **false** |
| `unknown`（无框/无帧/看不清/组合态） | `ADAPTER_ACKNOWLEDGED → UNKNOWN` | **不变**（保持派发结果） |

迁移使用 `core/actions.py::transition_allowed` 校验，不新增状态、不新增 DTO。

### 4.2 D2：`not_verified` = 走现有的失败路径（R2 由此免费获得）

`success=False` 时，`execution_loop._process_action` 已有的行为全部适用，**不新增任何机制**：

- `incidents.open_incident(...)`：Operator 下一轮 prompt 里出现 Execution Incident
  （`operator/prompts.py:674` 的 `ExecutionIncidentPromptComponent` 已在渲染）；
- `burst_aborted`：本批剩余动作标记跳过；
- Operator 重新发一条输入 = **新 action（新 `action_id`）**，走同一道 gate。

**硬性约束**：`VERIFIED_FAILURE` 不得触发对同一 `action_id` 的自动重试；`append` 模式（`clear_exist=false`）
在失败后不得自动重发（否则产生重复文本）。

### 4.3 D3：`unknown` 只投影，不判定

- `unknown` 不改变 `success`、不中止 burst。
- 该结论进入 step 摘要（`DataEngine.friendly_step()` 补 `readback` 字段），随渲染进入
  Planner 与 Checker 的历史（一行：`[Readback]: unknown — input still being composed`）。
- 归档帧（`readback.frame`）属于 Checker 允许的"锚定证据"：动作后、带哈希、可离线复查，
  不违反 `run_checkpoint_check` 的"不看实时屏幕"约束，因此 Checker 可以在需要时引用它，
  甚至按同一算法重跑一次回读。

### 4.4 D4：VLM 升级只服务 `unknown`

- 触发：`state == unknown` **且** `ARTEMIS_READBACK_ESCALATION=1`（默认 0）**且** 本动作未升级过
  **且** 本 step 升级次数 < 2。
- 输入：整帧（已归档）+ 字段裁剪（有框则给）+ payload + mode + `reason` + 最近一次动作。
- 输出：`{"observes": str, "next": enum}`，`next ∈ {continue, observe_only, retype, clear_and_retype, abort}`；
  其它值 / 非 JSON / 超时（3 s）→ `observe_only`（等于今天的行为）。
- 权限：**不改** `success`、不改 receipt 状态；`retype` / `clear_and_retype` 是新的动作尝试。
- 记录：`readback.escalation = {model, prompt_version, latency_ms, observes, next, applied, frame}`。

`verified` / `not_verified` 永不升级——它们已经有确定的处置路径（D1/D2）。

## 5. 后果

### 正

- 记录第一次能诚实表达"这条输入验证成了什么"；`adapter_acknowledged` 不再兼任"成功"。
- R2、Operator 反馈、burst 中止全部复用既有代码，新增概念为零。
- `unknown` 保持中性，并第一次对 Planner/Checker 可见；VLM 只在这一档出场，触发面最小。

### 负 / 权衡

- 改变输入类动作的 `success` 语义（这是本 ADR 的核心意图，但属于行为变更）。
- 需要防住"验证失败 → 自动重试 → 重复注入"这条路径（D2 的硬性约束）。
- `unknown` 仍可能需要一次 VLM 调用（2–3 s），且依赖外部服务；接口不可用时降级为 `observe_only`。

### 后续

- 框合法性校验 + 描述模板可以进一步降低 `not_verified` 的假阴性率。
- 若 10 条真机样本显示 `verified` 覆盖率 ≥80%，可把 `ARTEMIS_READBACK_VERDICT_STATE` 默认打开。

## 6. 契约与依赖影响

- **层**：L3 产出判定（`actions/readback.py`）；L2 消费（`agents/validator/execution_loop.py`）。
  Checker/Planner 通过 step 摘要读取。
- **Port/DTO**：不新增。`ActionState` 的既有取值被真正使用；`readback` 块新增 `escalation` 子对象
  （向后兼容的 record 扩展）。
- **Capability**：无新增/删除。
- **坐标**：无新增坐标空间；沿用回读帧与最终框。
- **导入方向**：`actions/` 不依赖 Planner/Graph；升级调用点在 `agents/validator/execution_loop.py`。
- **兼容**：`ARTEMIS_READBACK_VERDICT_STATE=0` 时行为与 2026-12-03 之前完全一致。

## 7. 迁移计划

1. **PR-1（shadow）**：状态推进逻辑写好但开关默认关；只把 `readback` 投影进 step 摘要（D3）。
2. **PR-2**：开启 `ARTEMIS_READBACK_VERDICT_STATE`，`not_verified` 走失败路径（D1/D2）。
3. **PR-3**：`unknown` 的 VLM 升级（D4），先只应用 `continue` / `observe_only`。
4. **PR-4**：应用 `retype` / `clear_and_retype` / `abort`。

非目标：不改比较规则、不改 HID/固件、不新建判定层、不让 Operator 读回读结论。

## 8. 验证与证据

- **单测**：`verified` → `VERIFIED_SUCCESS`；`not_verified` → `VERIFIED_FAILURE` 且 `success=False`、
  开 incident、`burst_aborted` 生效；`unknown` → `UNKNOWN` 且 `success` 不变；
  迁移全部通过 `transition_allowed`；`append` 失败后无自动重发。
- **回归**：`tests/unit/actions/test_readback_cases.py` 6 条用例不变；新增状态映射用例。
- **真机**：iOS 上 1 条含输入的任务，确认 record 里出现 `verified_success` / `verified_failure`，
  且 `not_verified` 时 Operator 下一轮看到 incident。
- **可观测**：`readback.frame` 必须能在 `traces/images/` 找到。

## 9. 回滚

`ARTEMIS_READBACK_VERDICT_STATE=0`（默认）与 `ARTEMIS_READBACK_ESCALATION=0`（默认）即回到
当前行为；旧 record 中的 `readback` 字段不影响读取，无 schema 迁移。

## 10. 安全与安全边界

- 敏感屏幕内容：升级只发送回读帧与字段裁剪（与 Planner 已收到的同一张），不扩大暴露面。
- 非幂等动作：`not_verified` 不触发同 `action_id` 重试；重发一律是新 action，符合
  "非幂等动作不得盲目重试"。
- 取消/中断：升级调用尊重取消信号，超时即降级，不阻塞停止。
- 失败安全：任何升级异常都等价于"没有升级"。

## 11. 决策日志

| 日期 | 状态 | 变更 | 理由 |
|---|---|---|---|
| 2026-12-02 | Proposed | 初版：五值升级契约 | 7 条真机记录显示 not_verified/unknown 混着裁剪与语义两类问题 |
| 2026-12-03 | Proposed | rev 2：改为复用 ADR-004 状态机，R2 由既有失败路径获得；VLM 只服务 `unknown` | `VERIFIED_SUCCESS/FAILURE` 从未被写入，契约预留的位置一直空着；新建判定层会与 incident/burst 通道并存 |
