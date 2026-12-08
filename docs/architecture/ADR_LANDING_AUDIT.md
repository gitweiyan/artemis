# ADR 落地现状报告（M0 · 只读盘点）

- 日期：2026-12-08
- 分支：`integration/10101205-all-fixes` @ `90a2184`
- 工作区：`config/artemis.jsonc`、`tools/tap_center_stress.py`、`tests/unit/tools/test_tap_center_stress.py`
  有未提交改动（**用户所有，本轮未触碰**）
- 本轮动作：只读；唯一新增文件是本报告
- 依据文档：`AGENTS.md`、`docs/architecture/ARCHITECTURE_CONTRACT.md`、`docs/architecture/REFACTOR_EXECUTION_PLAN.md`、
  `docs/adr/README.md`、`docs/adr/ADR_TEMPLATE.md`、`docs/adr/ADR-0*.md`、`.github/workflows/ci.yml`、`tests/unit/architecture/`

> 标记约定：**【事实】**= 可直接复核（文件:符号 / 测试名 / 命令输出）；**【推断】**= 由事实推出但未直接验证；
> **【建议】**= 待决策项，不是现状。

---

## 0 · 对任务书本身的审查（`docs/SHOWCASE_RESULT_20261208-1.md`）

结论：**可以按文书执行，无阻塞问题**。有 5 点需要在 M1 前定口径：

| # | 观察 | 影响 | 建议 |
|---|---|---|---|
| C1 | 未指定报告落点 | 报告可能散落 | 已落 `docs/architecture/ADR_LANDING_AUDIT.md`（M0 唯一新增） |
| C2 | 复杂度预算（≤5 MUST / ≤3 方案 / 2–3 页）与现状冲突：23 份里 17 份超预算 | 若 M1 按预算"整改旧 ADR"，等于重写历史决策，与纪律 1 冲突 | M1 只对**新 ADR + 模板**生效；旧 ADR 仅登记（见 §6） |
| C3 | Review Card 不在 `ADR_TEMPLATE.md` 中（【事实】模板无该段） | 新 ADR 无法机械校验 | M1 改模板，旧 ADR 不回填 |
| C4 | "自动检查 ADR 约束是否被破坏"缺量化判据 | 无法验收 | 采用"**每条 MUST 至少一个测试锚点**"，锚点缺失即判 doc-only（见 §5） |
| C5 | 预算要求"不写实施计划/测试用例"，但 `AGENTS.md` §10 要求 ADR 含迁移/测试/安全 | 两边要求打架 | 新 ADR 保留 3 行摘要 + 链接设计文档；§10 措辞在 M1 同步 |

---

## 1 · 分支、HEAD、工作区

【事实】
- `git branch --show-current` → `integration/10101205-all-fixes`
- `git rev-parse --short HEAD` → `90a2184`（`fix(config): strip JSONC comments outside strings only`）
- `git remote -v` → `fork git@github.com:gitweiyan/artemis.git`、`origin git@github.com:google/artemis.git`
- 工作区有 3 个已修改文件（用户改动）+ 若干未跟踪 `docs/SHOWCASE_RESULT_*.md`

【事实】本轮未执行 `git checkout` / `stash` / `commit` / `push`。

---

## 2 · ADR 清单与状态

【事实】`docs/adr/` 共 23 份 ADR；索引表在 `docs/adr/README.md`（含 Phase 阻塞列）。

| 状态 | 数量 | 文件 |
|---|---|---|
| Accepted | **19** | ADR-001…011、013、016…020、022、023 |
| Proposed（整体未批准） | **3** | ADR-012（macOS vertical slice）、ADR-014（remote channel）、ADR-015（structured UI hierarchy） |
| Proposed + 部分批准 | **1** | ADR-021：整体仍 Proposed，D3 / D6 于 2026-11-26 部分批准 |

【事实】`docs/adr/README.md` 的状态语义明确：只有 Accepted 是生效决策；Proposed 不能替代批准（`README.md` §状态语义）。

---

## 3 · 哪些 ADR 有明确 MUST / MUST NOT

【事实】按行内出现 MUST / MUST NOT / 不得 / 禁止 / 必须 的行数统计（含正文与列表，去重前）：

| ADR | MUST 行数 | ADR | MUST 行数 |
|---|---|---|---|
| ADR-003 设备/会话/资源 | 39 | ADR-011 资源租约 | 11 |
| ADR-004 动作状态语义 | 25 | ADR-016 观测/控制选择 | 15 |
| ADR-001 能力与证据 | 23 | ADR-017 L2 动作入口 | 10 |
| ADR-008 证据归属 | 23 | ADR-009 固件协议 | 17 |
| ADR-007 Reflex 预算 | 21 | ADR-019 键盘词汇 | 9 |
| ADR-021 运行时档位 | 21 | ADR-023 adclick | 4 |
| ADR-022 回读三事实 | 17 | ADR-020 前台观测 | 3 |
| ADR-002 坐标空间 | 14 | ADR-018 桌面滚动 | 2 |
| ADR-005 Adapter 注册 | 13 | ADR-006 Driver 退役 | 17（含引用） |

【推断】ADR-014/015（Proposed）的 MUST 多为"将来时"，不计入执行保护统计。

---

## 4 · 哪些约束已有**运行时**保护

【事实】以下约束在**生产代码路径**里有拒绝/校验，不只是测试：

| ADR | 约束 | 运行时证据 |
|---|---|---|
| ADR-009 | 一次只发一条命令、等 ACK | `artemis/adapters/legacy_control.py::_send_with_response`（`_send` 走它）；固件 `cmd.c` 在 `handle_line` 返回后打印 `OK` |
| ADR-011 | 活进程 lease 不被 TTL 抢占；同进程互踩报错 | `artemis/runtime/resource_lease.py`（`ResourceBusyError`、`heartbeat_at` 仅诊断）；`tests/unit/runtime/test_lease_primitives.py` |
| ADR-019 | 键名必须是词汇里的语义名 | `artemis/core/keyboard.py::resolve_press_key`（未知名直接 `ValueError`）；`tests/unit/contracts/test_press_key_vocabulary.py` |
| ADR-020 | 前台归属守卫；`bounds=None` 必须放过 | `artemis/drivers/macos/window_inspect.py`；`tests/unit/drivers/test_macos_window_inspect.py`、`tests/unit/contracts/test_focus_guards.py` |
| ADR-022 | 不可信区域不判（**无条件生效**）、输入不进 burst、未确认输入停止依赖动作 | `actions/readback.py::_region_untrusted`（无开关）；`execution_loop.py::_action_sequence/_readback_stop_reason`（**开关默认关闭**，分类见 §4.1） |
| ADR-023 | adclick 参数范围、旧命令语义不变 | `artemis/adapters/esp32_hid.py::double_click_abs`（越界 `ValueError`）、`firmware/esp32-hid/main/cmd.c` |

【事实】ADR-022 有四个开关，但**不能统一说成"已实现、只是默认关闭"**——它们分属三种状态：

| 开关 | 状态 | 依据 |
|---|---|---|
| `ARTEMIS_READBACK_VERDICT_STATE` | **有辅助函数、无消费者**（死配置） | 定义 `execution_loop.py:497`，读取函数 `readback_state_enabled()` 全仓库无调用 |
| `ARTEMIS_INPUT_BARRIER` | **已接线、默认关闭** | 定义 `:460` → `input_barrier_enabled()` → `_action_sequence(barrier=…)`（`:1103`） |
| `ARTEMIS_READBACK_CONTROL` | **已接线、默认关闭** | 定义 `:495` → `readback_control_enabled()` → `_readback_stop_reason`（`:1204`） |
| `ARTEMIS_READBACK_ESCALATION` | **已接线、默认关闭** | `escalation.py:34` → `escalation_enabled()` → `review_unknown()` ← `_input_readback`（仅 `state==unknown`） |

第五个开关 `ARTEMIS_INPUT_READBACK`（`actions/readback.py:62`）**默认开启**，只记录判定，不改行为。

---

## 5 · 只有测试、没有运行时保护 / 只有文档、没有执行机制

### 5.1 只有测试

| ADR | 约束 | 证据 | 缺口 |
|---|---|---|---|
| ADR-002 | 新代码不得跨层传裸 `(x,y)`；记录必须写 `coordinate_space` | 记录侧有 `execution_loop.py:851` 写 `coordinate_space`；架构测试只查 import 边界 | 跨层裸坐标**没有**测试或运行时检查 |
| ADR-004 | `ACK → VERIFIED_*` 非法；非幂等不自动重试 | `core/actions.py::transition_allowed` **仅** `tests/unit/core/test_actions.py` 调用 | 【事实】运行时**从不调用** `transition_allowed`（`grep -rn "transition_allowed(" artemis` 只命中定义） |
| ADR-006 | 新代码不得 import `drivers.base` / `unified_controller` | `tests/unit/architecture/test_import_boundaries.py` 覆盖层间 import | 没有针对这两个**具体模块**的守卫测试 |
| ADR-017 | L2 只有一个动作入口；L2/L3 分离 | `artemis/actions/service.py::ActionService`（`get_action_service` 6 处调用点）；`tests/unit/architecture/test_action_contract_boundaries.py` | 无"绕过 ActionService 直接调 driver"的守卫 |

### 5.2 只有文档

| ADR | 约束 | 缺口 |
|---|---|---|
| ADR-005 | 模块 import 不得打开硬件、不得读环境 | 无测试；`builtin_registry()` 只靠 reviewer 看 |
| ADR-008 | 敏感屏幕内容不得进普通 Trace Payload | 无检查；`record_trace(payload=...)` 不筛字段 |
| ADR-010 | Extension 之间不得隐式依赖平台名 | 无检查（L2 平台分支也没有守卫测试：`grep "platform ==" tests/unit/architecture` 无命中） |
| ADR-016 | 现有路径"零行为回归" | 只能靠人工评审；无 golden 对比 |
| ADR-021 | Chunk 运行时（抢占、恢复目录） | **未实现**（`grep chunk` 只命中 `memory/chunking.py` 等无关模块） |

### 5.3 ADR-004 执行路径审计（新增于 M0.1）

检查的文件：`artemis/core/actions.py`、`artemis/agents/validator/execution_loop.py`、
`artemis/agents/validator/action_execution.py`、`artemis/actions/service.py`、
`artemis/actions/device_actions.py`、`artemis/mcp/action_port.py`。

| 问题 | 结论 | 证据 |
|---|---|---|
| Q1 `CONDITIONAL` 是否要求"观察证明无效果**且目标仍有效**" | **只实现了一半** | `core/actions.py:221-234`：CONDITIONAL 返回 `observed_no_effect or transport_failure`，**没有"目标仍有效"维度**；ADR-004 表格（`ADR-004:200`）原文要求两者都满足 |
| Q2 Pro 的重试是否由 `can_retry()` 决定 | **否** | `grep -rn "can_retry(" artemis` 仅命中定义；`_attempt_local_execution`（`execution_loop.py:131-173`）用固定 `max_local_retries`，由 `_process_action`（`:716-722`）按 burst / `launch_app` 给 1 或 2 |
| Q3 固定两次重试会不会绕过 Idempotency | **会** | 同上：重试预算与 `Idempotency` 无关；唯一提前退出是 `action_item.get("incident")`（`:167`）。`input_text`（append 语义非幂等）失败后会再派发一次；`launch_app` 恰好被限为 1 次 |
| Q4 上/下层 id、command_id、attempt、retry_of 是否关联 | **断开** | L2 `action_execution.py:124-125` 复用 `action_item["action_id"]` 与 `action_attempt`；L3 `device_actions.py:219-220` **重新生成** `action_id = uuid4().hex` 且 `attempt = 1`，`ActionCommand(command_id=intent_id=action_id)`（`:266-268`）；`McpActionPort.dispatch`（`mcp/action_port.py:27-39`）用 command_id 造 receipt。`retry_of` 全仓库**从不赋值**（仅 `core/actions.py:160` 定义、`:175` 序列化） |
| Q5 Receipt 状态是否符合 ADR-004 | **部分** | `state_from_result`（`core/actions.py:237-244`）只产出 `ADAPTER_ACKNOWLEDGED / REJECTED / UNKNOWN`；`OBSERVED_EFFECT / VERIFIED_SUCCESS / VERIFIED_FAILURE` 无写入点；`evidence_refs` 也无写入点 |
| Q6 测试覆盖了哪些路径 | 纯函数与假端口，**没有端到端身份/重试测试** | `tests/unit/core/test_actions.py`（`can_retry`、`transition_allowed`、receipt `retry_of` 序列化）、`tests/unit/core/test_action_port.py`（`FakeDispatchPort` 断言 receipt 字段）；`tests/unit/agents/test_resolve_before_gate.py` 把 `_exec_action` mock 掉；`grep action_attempt tests/unit` 无命中 |

【已证实问题】Q2/Q3/Q4 是代码事实，不是推断：重试预算不看幂等声明，且上下层身份不连通。
【潜在风险】Q3 的后果是"非幂等动作被自动重发"，但今天 6 条 readback 记录里 `duplicate_input_count=0`，**没有失败注入的真机样本**，因此风险规模待测。
【待验证】Q1 缺的"目标仍有效"维度是否需要补，取决于产品是否接受"仅 no-effect 证据即重试"。

### 5.4 ADR-022 执行路径审计（新增于 M0.1）

检查的文件：`agents/validator/execution_loop.py`、`actions/readback.py`、
`agents/validator/escalation.py`、`agents/flash/runner.py`、`safety/flash.py` 及对应测试。

#### 四个开关（含一个死配置）

| 开关 | 定义 | 读取函数 | 调用位置 | 默认 | 测试 | 死配置 |
|---|---|---|---|---|---|---|
| `ARTEMIS_INPUT_BARRIER` | `execution_loop.py:460` | `input_barrier_enabled()` `:463` | `_action_sequence(barrier=…)` @ `:1103` | 关 | `tests/unit/agents/test_readback_control.py` | 否 |
| `ARTEMIS_READBACK_CONTROL` | `:495` | `readback_control_enabled()` | `run_validation_loop` @ `:1204` | 关 | 同上 | 否 |
| `ARTEMIS_READBACK_VERDICT_STATE` | `:497` | `readback_state_enabled()` | **无调用者** | 关 | **无** | **是** |
| `ARTEMIS_READBACK_ESCALATION` | `escalation.py:34` | `escalation_enabled()` `:72` | `review_unknown()` ← `_input_readback` | 关 | `tests/unit/agents/test_readback_escalation.py` | 否 |
| （附）`ARTEMIS_INPUT_READBACK` | `readback.py:62` | `enabled()` | `_input_readback` 首行 | **开** | 多处 | 否 |

#### 六个核对项

| # | 问题 | 结论 | 证据 |
|---|---|---|---|
| 1 | Pro 输入动作的 Readback 能否阻断依赖动作 | **代码能，默认不阻断** | `_readback_stop_reason` + `break`（`:1204-1220`）；`readback_control_enabled()` 默认 `False`（`:495-500`） |
| 2 | Pro 输入动作默认是否进 burst | **会进** | `_action_sequence(barrier=input_barrier_enabled())`（`:1103`）默认 False → 整批仍是 burst；burst 成员跳过前置门（`_process_action` 中 `if not burst:`，`:697`） |
| 3 | Flash 多工具调用中，前一个失败/未确认是否继续 | **继续** | `for tc in tool_calls:`（`flash/runner.py:1365`）逐个执行；单动作失败只生成 error `ToolMessage` 并继续；`_device_failure()` / `_no_op_abort` 在**整轮**结束后才 `break`（`:1669-1678`） |
| 4 | Flash 是否有等价 Readback | **没有** | `grep -rn readback artemis/agents/flash artemis/safety` 无命中；Flash 用 `_observe_no_op`（像素差分 + NoOpTracker）与 `_require_effect_evidence`（ACK 不算成功，`runner.py:853-880`） |
| 5 | post screenshot 失败时是否复用旧帧 | **Readback 侧不会；执行侧会** | Readback：`_post_frame` 有 −1…+8 s 新鲜度闸门，`_capture_live_screenshot` 失败 → `None` → `unknown`（`:540-575`）；执行侧 `last_screenshot_b64` 会沿用上一张作为下一个动作的 pre（burst 共用一帧，设计如此）。**两者要分开记** |
| 6 | Pro/Flash 差异是否需要独立记录 | **需要** | Pro：前置门 + Readback + control（默认关）+ verification incident；Flash：burst budget + no-op tracker + effect evidence + observation age（`safety/flash.py:116`）。两套机制互不共享 |

【事实】Flash 与 Pro 使用同一个 `ActionService`（`actions/service.py:49`），但安全策略完全在各自的循环里：**不能由"都用 ActionService"推出"安全策略已统一"**。
【推断】因此 ADR-022 的四个约束目前只对 Pro 生效；Flash 的输入动作没有回读证据。

---

## 6 · 与当前代码不一致的 ADR

| ADR | 不一致点 | 证据 | 判定 |
|---|---|---|---|
| ADR-004 | `VERIFIED_SUCCESS` / `VERIFIED_FAILURE` 从未被写入 | 输入动作记录 `action_state=adapter_acknowledged`；ADR-022 §1 已记录同一事实 | 【事实】状态机一半是死代码；ADR-022 正在补 |
| ADR-021 | 整体仍 **Proposed**，D3/D6 按批准范围实现（`escalate_reason`、`caret_visible`）；D1/D2/D4/D5/D7–D9 未批准也未实现 | `validator/refusals.py`、`perception/caret.py`、`docs/adr/ADR-021` 头注释 | 【事实】**不构成不一致**：实现范围与批准范围一致 |
| ADR-022 | Accepted，但四项行为默认关闭 | 见 §4 | 【事实】"已接受 ≠ 已启用" |
| ADR-003/011 | lease 已实现，但 ADR-003 §4 与 ADR-011 的 TTL 语义需复核是否逐条落地 | `resource_lease.py` | 【推断】需逐条比对，本轮未做 |

---

## 7 · CI 已覆盖什么，缺什么

【事实】`.github/workflows/ci.yml` **四个** job：
- `architecture`：`uv run pytest tests/unit/architecture -q`（4 个测试文件：import 边界、别名再导出、动作契约边界、观测注入同一性）
- `tests`（矩阵）：依赖来源检查、`ruff format --check`、`ruff check`、`scripts/quality_ratchet.py`、`scripts/pyright_ratchet.py`、`uv run pytest`
- `frontend`：`npm ci && npm run build && npm test`
- `package`：Build and smoke-test Python packages（`name: Build and smoke-test Python packages`）

【事实】没有 PR 模板、没有 `CODEOWNERS`（`.github/` 下只有 `workflows/`）。

【事实】没有任何测试读取 `docs/adr/`：`grep -rln "docs/adr" tests/ scripts/ .github` 无命中。

【缺口清单】
1. ADR 索引一致性（README 表 vs 文件存在 vs 状态）：无检查。
2. Review Card 存在性/字段完整性：无检查。
3. "每条 MUST 有测试锚点"：无机制。
4. 固件构建（`adclick` 只在源码里，CI 不编译 `firmware/`）。
5. PR 层面守卫（模板勾选项、CODEOWNERS 审批）：不存在。

---

## 8 · ADR 复杂度超预算情况

【事实】预算（任务书 §二）：≤5 MUST、≤3 方案、≤5 驱动、2–3 页。

| 判定 | 数量 | ADR |
|---|---|---|
| 在预算内（≤150 行且 ≤5 MUST） | 6 | 013（88 行）、017（115）、018（68）、019（94）、020（89）、023（122） |
| 超预算 | 17 | 其余全部 |
| 其中明显 XL（>300 行且 MUST ≥20） | 5 | 001（380 行/23）、003（336/39）、004（345/25）、007（328/21）、008（323/23） |

【推断】多数超预算 ADR 是"契约 + 迁移计划"合写体，按新预算属"应拆"，但它们已 Accepted 且被代码引用，拆分成本高、收益低。

【建议】只登记不整改；新 ADR 按预算写；若将来要拆，优先拆 ADR-003（身份/会话/资源三件事）。

---

## 9 · 最小实施方案与分批 PR 建议

【建议】M1 只做三件事，不动任何 Accepted ADR 的决策内容：

| PR | 内容 | 文件 | 验收 |
|---|---|---|---|
| **PR-A** | 模板加 Review Card + 复杂度预算说明 | `docs/adr/ADR_TEMPLATE.md`、`docs/adr/README.md`（新增"新 ADR 必须满足"段） | 新模板字段齐全；旧 ADR 不回填 |
| **PR-B** | ADR 索引与 Review Card 机械检查 | 新增 `tests/unit/architecture/test_adr_governance.py` | ① 每个 `ADR-*.md` 在 README 表里有一行；② 状态字符串合法；③ 新 ADR（编号 ≥ 024）必须有 Review Card 且 `复杂度等级` 非 XL |
| **PR-C** | 新增 `docs/architecture/ADR_ENFORCEMENT_MATRIX.md`：**Requirement ID** 映射（见 §9.1） | 每个 Accepted ADR 的每条独立约束一行；无法自动验证的行必须写原因 + 责任人 |

【建议】M2 才考虑运行时补强，优先两条高价值项：
1. ADR-004：在 `_record_action_end` 调 `transition_allowed` 校验状态迁移（与 ADR-022 的 VERIFIED_* 落地配套）；
2. ADR-021 状态整改：把 D3/D6 已实现的事实写回 ADR（**需架构负责人批准**，本轮不动）。


### 9.1 PR-C 的映射方案（替代原"每个 Accepted ADR 至少一行"）

原方案不足以作为符合性验收：一行 ADR 无法表达"这条约束到底被什么保护"。改为按**Requirement ID** 登记：

| 列 | 含义 | 例 |
|---|---|---|
| `ID` | `ADR-0NN/Rn`：该 ADR 正文中第 n 条**独立**约束 | `ADR-022/R3` |
| 源章节 | ADR 内的锚点（`§4.2`），**不复制正文** | `ADR-022 §4.2` |
| 约束 | 一句话摘要（≤ 40 字） | "输入动作不得作为 burst 成员" |
| 执行代码 | `file:function` / `file:line` | `execution_loop.py::_action_sequence` |
| 验证方式 | `auto-test` / `arch-check` / `runtime-guard` / `manual` / `hardware` | `auto-test` + `runtime-guard` |
| 符合性状态 | `enforced` / `test-only` / `doc-only` / `planned` / `deferred` | `test-only` |
| 备注 | 无法自动验证的原因；`doc-only` 必须填 | "需真机复核 host==target" |
| 责任人 | 谁负责复核 | 架构负责人 |

规则：
1. 一条约束一行，**不合并**（避免"ADR 整体通过"式的模糊结论）。
2. 登记表**只引用** ADR 章节，不复制规则正文——避免出现第二份架构规范。
3. 允许人工/硬件验证，但必须写清复核周期与责任人。
4. 状态为 `doc-only` 的行，M2 优先补保护；不补的必须在表里留原因。

---

## 10 · 未验证事项与检查范围（M0.1 更新）

**已实际检查**
- `docs/adr/` 全部 23 份文件的 Status 行与 MUST 行（脚本统计 + 逐条抽样）
- `core/actions.py`（`Idempotency` / `can_retry` / `transition_allowed` / `ActionCommand` / `ActionReceipt`）
- `agents/validator/execution_loop.py`（`_process_action` / `_attempt_local_execution` / `_action_sequence` / `_readback_stop_reason` / `_input_readback` / `_post_frame`）
- `agents/validator/action_execution.py::exec_action`、`actions/service.py::ActionService.execute`、`actions/device_actions.py::_execute_device_action`、`mcp/action_port.py::McpActionPort.dispatch`
- `actions/readback.py`、`agents/validator/escalation.py`、`agents/flash/runner.py`（工具循环与 no-op/device failure）、`safety/flash.py`
- `.github/workflows/ci.yml`（4 个 job 及其 step）
- `tests/unit/architecture/*`、`tests/unit/core/test_actions.py`、`tests/unit/core/test_action_port.py`、`tests/unit/agents/test_readback_control.py`、`tests/unit/agents/test_readback_escalation.py`

**未检查 / 未验证**
- ADR-003 / ADR-011 的逐条对应关系（只抽查 `ResourceBusyError` 与 TTL 语义）。
- ADR-001 能力状态的写入路径与证据存储（只确认 DTO 与测试文件存在）。
- Flash 的 `_no_op_abort` 阈值（3 次）与 Pro 的对应机制差异未量化。
- 固件侧 `adclick` 只在源码与单测层面确认，**未跑固件构建**（CI 也无此步骤）。
- 前端 job 与 ADR 无关，未展开。
- 重试绕过幂等的**真机影响**：今天没有失败注入样本，`duplicate_input_count=0` 不能证明风险不存在。

## 11 · 回滚

本报告是新增文件，删除即可回滚；未改动任何 ADR、模板、CI 或代码。

---

## 12 · M0.1 审计结论

**结论：可以进入 M1，但有 4 个口径需要架构负责人先定。**

已证实的三件事（代码级，不是推断）：

1. **ADR-004 的重试与身份链条是断的**：重试预算不看 `Idempotency`（`can_retry` 无生产调用者），
   L3 重新生成 `action_id` 且 `attempt` 恒为 1，`retry_of` 从不赋值。任何按 `action_id` 聚合的复盘/统计
   在跨重试时都会看到两个独立动作。
2. **ADR-022 的四个开关状态不同**：`READBACK_VERDICT_STATE` 是**死配置**（有函数无调用者），
   另三个已接线但默认关闭；`ARTEMIS_INPUT_READBACK` 默认开启且只记录。
3. **Pro 与 Flash 的安全机制互不共享**：Flash 没有 Readback，且同一轮里前一个动作失败后仍会继续执行后续动作；
   两者共用 `ActionService` 不等于策略统一。

进入 M1 前需要决策：

| # | 待决事项 | 影响 |
|---|---|---|
| D1 | PR-C 是否按 §9.1 的 Requirement ID 方案执行 | 决定映射表能否作为验收依据 |
| D2 | 17 份超预算的旧 ADR 是否只登记、不整改 | 决定 M1 工作量（整改等于重写历史决策） |
| D3 | ADR-004 的 `transition_allowed` 运行时接入是否纳入 M1 | 属生产代码改动，需要单独授权；不做则 M1 只交付文档与治理测试 |
| D4 | Review Card 只对新 ADR（编号 ≥ 024）生效，旧 ADR 不回填 | 决定 PR-A 的验收范围 |
