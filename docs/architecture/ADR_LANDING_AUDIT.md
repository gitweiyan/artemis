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
| Accepted | 20 | ADR-001…011、013、016…020、022、023 |
| Proposed | 3 | ADR-012（macOS vertical slice）、ADR-014（remote channel）、ADR-015（structured UI hierarchy） |
| 部分批准 | 1 | ADR-021（D3 + D6 已批准，其余 Proposed） |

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
| ADR-022 | 不可信区域不判、输入不进 burst、未确认输入停止依赖动作 | `actions/readback.py::_region_untrusted`、`execution_loop.py::_action_sequence/_readback_stop_reason`（**均在默认关闭的开关后**） |
| ADR-023 | adclick 参数范围、旧命令语义不变 | `artemis/adapters/esp32_hid.py::double_click_abs`（越界 `ValueError`）、`firmware/esp32-hid/main/cmd.c` |

【事实】ADR-022 的四个开关（`ARTEMIS_READBACK_VERDICT_STATE` / `ARTEMIS_INPUT_BARRIER` / `ARTEMIS_READBACK_CONTROL` / `ARTEMIS_READBACK_ESCALATION`）
默认全关（`execution_loop.py:457-500`、`escalation.py`），因此那三条约束**已实现但默认未生效**。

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

---

## 6 · 与当前代码不一致的 ADR

| ADR | 不一致点 | 证据 | 判定 |
|---|---|---|---|
| ADR-004 | `VERIFIED_SUCCESS` / `VERIFIED_FAILURE` 从未被写入 | 输入动作记录 `action_state=adapter_acknowledged`；ADR-022 §1 已记录同一事实 | 【事实】状态机一半是死代码；ADR-022 正在补 |
| ADR-021 | 状态仍 Proposed，但 D3/D6 已实现（`escalate_reason`、`caret_visible`） | `validator/refusals.py`、`perception/caret.py` | 【事实】状态标签滞后于实现 |
| ADR-022 | Accepted，但四项行为默认关闭 | 见 §4 | 【事实】"已接受 ≠ 已启用" |
| ADR-003/011 | lease 已实现，但 ADR-003 §4 与 ADR-011 的 TTL 语义需复核是否逐条落地 | `resource_lease.py` | 【推断】需逐条比对，本轮未做 |

---

## 7 · CI 已覆盖什么，缺什么

【事实】`.github/workflows/ci.yml` 三个 job：
- `architecture`：`uv run pytest tests/unit/architecture -q`（4 个测试文件：import 边界、别名再导出、动作契约边界、观测注入同一性）
- `tests`（矩阵）：依赖来源检查、`ruff format --check`、`ruff check`、`scripts/quality_ratchet.py`、`scripts/pyright_ratchet.py`、`uv run pytest`
- `frontend`：`npm ci && npm run build && npm test`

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
| **PR-C** | MUST → 测试锚点登记表 | 新增 `docs/architecture/ADR_ENFORCEMENT_MATRIX.md`（表格：ADR / MUST / 锚点类型 / 证据） | 每个 Accepted ADR 至少 1 行；`doc-only` 行必须写明"为什么无法自动检查" |

【建议】M2 才考虑运行时补强，优先两条高价值项：
1. ADR-004：在 `_record_action_end` 调 `transition_allowed` 校验状态迁移（与 ADR-022 的 VERIFIED_* 落地配套）；
2. ADR-021 状态整改：把 D3/D6 已实现的事实写回 ADR（**需架构负责人批准**，本轮不动）。

---

## 10 · 未验证事项

- ADR-003 / ADR-011 的逐条对应关系未核（只抽查了 `ResourceBusyError` 与 TTL 语义）。
- 各 ADR 的"测试锚点"未逐条建立（本轮只做抽样，PR-C 才系统化）。
- 固件侧 `adclick` 只在源码与单测层面确认，**未跑固件构建**（CI 也无此步骤）。
- 前端 job 与 ADR 无关，未展开。

## 11 · 回滚

本报告是新增文件，删除即可回滚；未改动任何 ADR、模板、CI 或代码。
