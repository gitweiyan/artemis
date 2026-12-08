# ARTEMIS Architecture Decision Records

本目录是架构决策的唯一登记入口。规范性架构要求见 `docs/architecture/ARCHITECTURE_CONTRACT.md`；迁移顺序见 `docs/architecture/REFACTOR_EXECUTION_PLAN.md`。

## 状态语义

- **Proposed**：提案待审；只能做调研、Mock、原型和测试设计，不能合入改变公共契约的实现。
- **Accepted**：已批准；对应 Phase 可按 ADR 实施。
- **Rejected**：明确不采用；记录理由，避免以后重复讨论。
- **Superseded**：被后续 ADR 取代；保留历史，不回填新决策。

只有 Accepted ADR 是已生效决策。Execution Plan 中的推荐方案不能替代 ADR 的批准。

## 复杂度上限与 Review Card（2026-12-08 起，ADR-024 起强制）

生命周期与状态语义不变（见上节）。从 ADR-024 开始，新 ADR 必须遵守：

1. **一份 ADR 一个核心决策**；出现两个可以独立接受/拒绝的决策就拆。
2. **备选方案 ≤3**（含"维持现状"），**决策驱动因素 ≤5**，**独立且可验证的 MUST / MUST NOT 约束 ≤5**，
   **主要架构边界 1 个**（可含直接耦合模块），**正文 2–3 页**。
3. **Review Card 是新 ADR 的必需部分**，放在正文最前，字段与预算数值以
   [ADR_TEMPLATE.md](ADR_TEMPLATE.md) 为准；两处必须保持一致。复杂度等级按模板的
   `Complexity levels` 判定，评审时间由等级推导（不可分别选择）：

   | 等级 | 判定 | 评审 |
   |---|---|---|
   | `S` | 单一边界、影响范围小，除直接调用方外无跨模块耦合 | 15 分钟 |
   | `M` | 仍是**一个**核心决策，但该边界跨多个直接耦合模块（如 port + 两个 adapter），或回滚涉及多层 | 30 分钟 |
   | `XL` | 超出任一硬性上限（多个核心决策 / >3 备选 / >5 驱动 / >5 约束 / 多个边界） | 不评审，先拆分 |
4. **超出任一上限必须先拆分或缩小范围**；`XL` 不得直接进入 Accepted，也不进入正式评审（唯一有意义的产出是拆分方案）。
5. **旧 Accepted ADR 不追溯整改**：不回填 Review Card、不回填 Requirement ID、不为凑预算拆分、不改原状态。
   已有 Proposed ADR 同样不擅自改写；只有重新提交或实质性修订时才适用新规范。
6. **ADR 正文是决策与约束的唯一来源**。后续的符合性矩阵（如 `ADR_ENFORCEMENT_MATRIX`）只登记
   Requirement ID、源章节、执行锚点与状态，**不得复制规则正文**，避免出现第二份架构规范。
7. 实施计划、完整接口定义与测试用例写进独立文档或代码，ADR 内只留摘要 + 链接。

### Requirement ID（ADR-024 起）

- 格式 `ADR-NNN-Rn`（如 `ADR-024-R1`），在正文 §4 显式出现，每份 ADR ≤5 条。
- ID 不得由章节序号、行号或约束顺序推导；约束移动或改写后 ID 不变；废弃的 ID 不复用，在决策日志里记 withdrawn。
- ADR-024 之前的历史 ADR 不回填 ID。

## 新建与变更规则

1. 新建文件使用 `ADR-NNN-short-title.md`，复制 [ADR_TEMPLATE.md](ADR_TEMPLATE.md)。
2. 一个 ADR 只解决一个相对完整的架构决策；复杂议题拆分并显式记录依赖。
3. Accepted ADR 不直接改写历史决策；改变方向时新建 ADR，并将旧 ADR 标记为 Superseded。
4. ADR 必须列出当前分支代码证据、受影响的 Port/DTO/Capability/Adapter、Phase 阻塞、测试和回滚；
   详细实施计划与测试用例改为摘要 + 链接，不粘贴进 ADR。
5. 更新 ADR 状态时，同步更新执行计划 §8 的 Phase 阻塞表；不要在第三份文档复制完整架构规则。
6. 新建 ADR（编号 ≥ 024）时必须先写 Review Card 并核对复杂度上限；超限先拆分，再进入评审。

## ADR → Phase 阻塞表

| ADR | 决策主题 | 阻塞的 PR / Phase | 当前状态 |
|---|---|---|---|
| ADR-001 | [Capability Model、Evidence、Fingerprint 与 Invalidation](ADR-001-capability-model-evidence-fingerprint.md) | Phase 1 PR-2；Phase 2；Phase 4.2 | **Accepted**（2026-11-09） |
| ADR-002 | [Coordinate Space、Transform 与坐标兼容迁移](ADR-002-coordinate-spaces-transform.md) | Phase 1 PR-4；Phase 3 坐标链路；Phase 7 | **Accepted**（2026-11-10） |
| ADR-003 | [Device/Target/Endpoint Identity、Session 生命周期与资源所有权](ADR-003-device-identity-session-resource-ownership.md) | Phase 1 PR-1/PR-3；Phase 2；Phase 3 | **Accepted**（2026-11-09） |
| ADR-004 | [Action Intent/Command/Receipt/Verification 状态语义](ADR-004-action-intent-command-receipt.md) | Phase 1 PR-4；Phase 3；Phase 5 | **Accepted**（2026-11-10） |
| ADR-005 | [Adapter Registry、Profile Builder、静态注册机制](ADR-005-adapter-registry-profile-builder.md) | Phase 2 | **Accepted**（2026-11-10） |
| ADR-006 | [BaseDeviceDriver / UnifiedMobileController 兼容期与退役条件](ADR-006-driver-controller-retirement.md) | Phase 3；Phase 9-B | **Accepted**（2026-11-10） |
| ADR-007 | [Reflex Runtime、SafetyNet 与高频闭环安全预算](ADR-007-reflex-runtime-safety-budget.md) | Phase 3；Phase 5 | **Accepted**（2026-11-10） |
| ADR-008 | [Data Engine / Telemetry / Runtime Trace 数据权威与 Capability Evidence Artifact 归属](ADR-008-data-engine-evidence-ownership.md) | Phase 1 PR-2；Phase 6 | **Accepted**（2026-11-09） |
| ADR-009 | [ESP32 Host-Firmware Protocol、版本协商、Capability Handshake、ACK 语义](ADR-009-firmware-protocol-handshake.md) | Phase 4.2 | **Accepted**（2026-11-10） |
| ADR-010 | [Platform Extension、语义动作映射、Prompt Guidance、App Lifecycle、Locator 插件](ADR-010-platform-extensions-semantic-actions.md) | Phase 4.3 | **Accepted**（2026-11-10） |
| ADR-011 | [UVC/Serial 等共享 Host Resource Lease、并发与回收策略](ADR-011-host-resource-lease.md) | Phase 1 PR-3；Phase 2 | **Accepted**（2026-11-09） |
| ADR-012 | [macOS Device Runtime Vertical Slice](ADR-012-macos-desktop-vertical-slice.md) | Phase 7 实现；P9-B | **Proposed**（2026-11-14 revised） |
| ADR-013 | [Runtime Boundary, Observation Authority, and Cleanup Retry](ADR-013-runtime-boundary-observation-cleanup.md) | R3.6–R3.7；Session cleanup | **Accepted**（2026-11-13） |
| ADR-014 | [Remote Device Channel](ADR-014-remote-device-channel.md) | PR-DA-2；PR-MAC-4；remote Agent deployment | **Proposed**（2026-11-14） |
| ADR-015 | [Structured UI Hierarchy Contract](ADR-015-structured-ui-hierarchy.md) | PR-DA-1；PR-MAC-2；AX normalization | **Proposed**（2026-11-14） |
| ADR-016 | [观测手段与控制手段的独立选择（Access Means / Access Plan）](ADR-016-observation-actuation-selection.md) | PR-1 已完成；PR-3a 已完成（policy 抽取）；PR-4a `os_arrow` 检测器；PR-3b 已完成（`uvc_hid` 拓扑 Profile 服务 ios+macos，`ios.uvc_hid` 保留别名）；PR-3b-follow-up 已完成（单一 `UvcHidDriver`、单一装配骨架、单一拓扑 Profile）；PR-2 Android 多手段可见性 | **Accepted**（2026-11-16） |
| ADR-017 | [L2 动作执行唯一入口（ActionService）与兼容层规则](ADR-017-l2-action-entry.md) | I1 修复；后续 Port/实现替换类迁移 | **Accepted**（2026-11-18） |
| ADR-018 | [桌面目标滚动手段（wheel）与 ScrollModel](ADR-018-desktop-scroll-means.md) | uvc_hid 桌面滚动；`InteractionPolicy` | **Accepted**（2026-11-18） |
| ADR-019 | [键盘词汇、作用域与线层解析（KeyboardVocabulary）](ADR-019-keyboard-vocabulary.md) | `press_key` 声明/校验/提示词投影；ADR-020（App 配方 + `window.inspect`）的前置 | **Accepted**（2026-11-19） |
| ADR-020 | [前台应用观测（WindowInspect）与焦点守卫](ADR-020-window-inspect-focus-guards.md) | 连发失效检测；`input_text` 归属/连续性断言；app 级键门控的前置 | **Accepted**（2026-11-19） |
| ADR-021 | [运行时四档模型（T0 反射 / T1 快控 / T2 定位传感器 / T3 慢脑）与升级契约](ADR-021-runtime-tiers-and-escalation.md) | Action Chunk 协议（含受控抢占与弹窗恢复目录）；断言原语；按步路由；守卫与预算可见性 | **Proposed**（2026-11-24）；**D3 + D6 部分批准**（2026-11-26） |
| ADR-022 | [回读的三事实分离、可信闸门与 `unknown` 的复核路径](ADR-022-readback-escalation.md) | R2（停止依赖动作）；Evidence Trust Gate；输入动作与 burst 隔离 | **Accepted**（2026-12-03 rev 3，按审计修订） |
| ADR-023 | [固件 `adclick` 命令（绝对指针双击）](ADR-023-adclick-double-click.md) | 无 Phase 阻塞；iOS 机台双击实验（`tap_center_stress.py --double`） | **Accepted**（2026-12-04） |

## 推荐决策顺序

1. ADR-003（身份、Session 和资源所有权）先于 Capability Evidence 与 Lease 实现。
2. ADR-001 与 ADR-008 一起评审，避免能力状态和证据存储各自为政。
3. ADR-002 与 ADR-004 在 Phase 1 PR-4 前完成。
4. ADR-005/006 在迁移 Factory 与 Android 主链前完成。
5. ADR-007 在统一安全入口前完成，但不得把慢速 Agent Safety 强加给 Reflex 高频循环。
6. ADR-009/010 在 Phase 4 对应固件/平台扩展改造前完成。
7. ADR-011 在 UVC/Serial 多进程并发接入前完成。
8. ADR-014 在 Remote Device Channel 与 Remote Proxy 实现前完成；ADR-015 在 UIHierarchySnapshot/UINode 公共 DTO 与 AX 规范化前完成。
9. ADR-012 的 macOS 生产 Profile 仍须先由 owner 接受；ADR-014/015 的 Proposed 状态不能替代验收。

`Planned` 表示尚未创建记录；创建后先进入 Proposed，评审批准后才能改为 Accepted。
