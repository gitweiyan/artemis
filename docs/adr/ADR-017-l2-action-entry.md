# ADR-017: L2 动作执行唯一入口（ActionService）与兼容层规则

- **Status:** Accepted
- **Date:** 2026-11-18
- **Owners:** ARTEMIS architecture maintainers
- **Blocks:** Pro profile 修复（I1）；后续任何 Port/实现替换类迁移
- **Related:** 契约 §2（L2/L3 MUST / MUST NOT）、§10（ADR 触发条件）、§11（目录归属）；[ADR-004](ADR-004-action-intent-command-receipt.md)（动作状态语义）、[ADR-006](ADR-006-driver-controller-retirement.md)（兼容期与退役条件）、[ADR-013](ADR-013-runtime-boundary-observation-cleanup.md)（观测权威）；复盘 `reports/复盘-20261118-macOS-Pro携程乌鲁木齐.html` R1

## 1. Context and problem

### 1.1 现状证据（2026-11-18）

- `artemis/actions/session.py`（HEAD `16f9568`，2026-11-12）把 `get_action_session` 定义成 `get_action_service` 的**模块级别名**，并将返回类型标注为 `ActionSession` Protocol。
- 真实的 `ActionService`（`artemis/actions/service.py`）只有 `execute / close / action_tool_names`，**没有** `call` / `screenshot_b64` / `started` / `observe`。
- `artemis/agents/validator/action_execution.py:138` 调 `session.call(tool_name, wire_args)`（`to_canonical_call` 产出 MCP 工具名 + wire args）；`execution_loop.py:156,185` 调 `session.screenshot_b64()`。
- 结果：**Pro profile 自 `16f9568` 起在所有平台 100% 失败**。真机首次暴露是 2026-11-18 的 macOS 运行（14 步、11 个设备动作全部 `AttributeError`）。

### 1.2 为什么没被发现

- `pyright-core.json` 的 include 只有 13 个文件，两个调用点不在其中 → CI 类型检查 `0 errors`；单独检查这三个文件报 7 个错误。
- `tests/unit/agents/test_validator.py` 的 `FakeActionSession` 实现了 `call/screenshot_b64/started`，等于把旧契约钉在测试里。
- 架构门禁只检查 import 方向（合法 L2→L3），看不见"别名里的类型替换"。
- `16f9568` 之后到 11-18 之间没有任何 Pro 真机运行；而 pro 是默认 profile。
- 运行状态里 50 条 warnings 与 `degradations.total=0` 并存，"健康"是可被误读的。

### 1.3 契约冲突

- 契约第 11 行：**不得通过改名、移动文件或新增兼容包装规避**契约变更。
- §2 L2 MUST NOT：将 MCP 工具词表当作 L2 的动作接口。
- L3 MUST：Action Dispatch Result 与 Observation/Verification Result 分开（截图走 `ObservationPort`，不走动作通道）。

## 2. Decision drivers

- **单一入口**：L2 只有一种方式执行设备动作，替换实现时必须改到调用点。
- **类型可验证**：接缝文件必须在类型检查覆盖范围内，别名不能隐藏类型变化。
- **兼容层可审计**：确实需要过渡时，兼容层是**对象**（有类型、有到期日、有 ADR），不是**名字**。
- **默认 profile 可用**：pro 是默认值，它坏了等于产品坏了。

## 3. Considered options

### Option A — 直接迁移 Validator 到 `ActionService.execute`

- 优点：一处入口，类型完整，彻底消除 MCP 词表；测试改为"真实服务 + 假 Port"。
- 代价：`test_validator.py` 的替身需要重写；receipt/metrics 映射要逐一核对。

### Option B — 保留兼容：显式 `ActionSessionAdapter` 类

- 优点：1 小时止血，Validator 不动。
- 代价：MCP 词表继续留在 L2；观测仍可能走动作通道；必须再排一次迁移。

## 4. Decision

**采纳 Option A。**

1. **L2 唯一的设备动作入口是 `ActionService.execute(name, args, tool_call_id, state, *, index_elements=None)`**，返回 `ToolExecutionResult`。`get_action_session`、`ActionSession` Protocol 与 MCP 工具词表不再是 L2 的接口。
2. **观测一律走 `ObservationPort`**：`screen_data() / observe()`。动作通道不得提供截图。
3. **兼容层规则（强制）**：
   - 需要旧 API 时，写**显式适配器类**（带类型、`# deprecated: <label> (<expires>)`、ADR 引用、移除条件）；
   - **禁止**模块级 `name = other_name` 形式的别名再导出；
   - 违反由 `tests/unit/architecture/test_no_alias_reexport.py` 拦截。
4. **接缝文件必须在类型保护集内**：`artemis/actions/**`、`artemis/agents/validator/**`、`artemis/mcp/action_*.py`、`artemis/devices/**` 纳入 `pyright-core.json`，错误数进 ratchet，只降不升。

## 5. Consequences

### Positive

- Pro 恢复可用；`AttributeError` 这类漂移在 CI 阶段被类型检查与绑定测试拦住。
- `ToolExecutionResult` 携带 `action_receipt` / `action_metrics` / `incident`，证据链更完整。

### Negative / trade-offs

- 测试替身从"假会话"变成"假 Port + 真服务"，初始化成本略高；
- 迁移期需要同步 iOS/Android Pro 各一次真机回归。

### Follow-up work

- G4：`status.json` 增加 `failure_counts`，≥1 时 `capability_degraded=true`；
- G5：`TEST_BASELINE.md` 的真机矩阵与 `preflight` 时效检查（默认 profile 过期告警）。

## 6. Contract and dependency impact

- **Layers**：L2（`agents/validator/`）→ L3（`actions/`）；不发生 L2→L1 依赖。
- **Ports / DTOs**：`ActionSession` Protocol 删除；`ActionService.execute` 成为唯一入口；`ToolExecutionResult` 字段不变。
- **Import/dependency direction**：`agents/validator` 只 import `artemis.actions.service` 与 `artemis.core.*`。
- **Compatibility**：`artemis/actions/session.py` 仅保留 `get_action_service`（或删除模块并改 import）。

## 7. Migration plan

1. **PR-1**：`action_execution.exec_action` 改走 `ActionService.execute`；`execution_loop` 截图改走 `ObservationPort`；删除别名与 Protocol。
2. **PR-2**：`test_validator.py` 替身迁移；新增 `tests/unit/contracts/test_action_binding_contract.py`。
3. **PR-3**：`pyright-core.json` 接缝文件保护集 + `quality_ratchet` 的 `pyright_errors`。
4. **PR-4**：AST 别名规则、Port 绑定矩阵、`failure_counts`、真机矩阵。

## 8. Verification and evidence

- `uv run pytest tests/unit/agents/test_validator.py tests/unit/actions tests/unit/contracts -q`
- `uv run pyright --project pyright-core.json`（含接缝文件）
- 真机：Pro 在 iOS 机台 / Android 真机 / macOS 机台各一条最小任务，会话 id 与截图写入 `TEST_BASELINE.md`。
- 门禁自证：故意把 `service.execute` 写回 `service.call` → pyright 红；故意加回别名 → AST 测试红。

## 9. Rollback

- 代码回滚：恢复 `ActionSession` 兼容适配器（显式类、带到期日），保留绑定测试。
- 数据：无 schema/持久化变更。

## 10. Security and safety

- 迁移不改变动作派发顺序与释放语义；`wait_for_delay` 等非设备动作仍在 Validator 内部完成。
- 截图改走 `ObservationPort` 后，仅读取观测，不额外触发设备 I/O。

## 11. Decision log

| Date | Status | Change | Rationale |
|---|---|---|---|
| 2026-11-18 | Accepted | 初始提案 | 复盘 R1：`16f9568` 的别名让 Validator 留在旧契约上，Pro 全平台失效 |
