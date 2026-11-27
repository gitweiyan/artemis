# ADR-021: 运行时四档模型（T0 反射 / T1 快控 / T2 定位传感器 / T3 慢脑）与升级契约

- **Status:** **Proposed，D3 + D6 已部分批准（2026-11-26）**——只解锁“拒绝即升级的判据”与 `caret_visible` 单帧语义两项；D1/D2/D4/D5/D7/D8/D9 仍未批准，Chunk 运行时、`ObservationPort.deltas`、抢占、recovery 目录不得开始实现
- **Date:** 2026-11-24
- **Owners:** ARTEMIS architecture maintainers
- **Blocks:** Action Chunk 协议；可判定断言原语；按步路由（快/慢）；守卫与预算的实时可见性
- **Related:** [ADR-004](ADR-004-action-intent-command-receipt.md)（动作状态语义）、[ADR-013](ADR-013-runtime-boundary-observation-cleanup.md)（ObservationPort 唯一观测权威）、[ADR-016](ADR-016-observation-actuation-selection.md)（Means × AccessPlan）、[ADR-017](ADR-017-l2-action-entry.md)（ActionService 唯一入口）、[ADR-019](ADR-019-keyboard-vocabulary.md)/[ADR-020](ADR-020-window-inspect-focus-guards.md)（键盘词汇、焦点守卫）；`AGENTS.md` §4（Reflex 边界）；基线 [`docs/ios-task-baselines.md`](../ios-task-baselines.md)

## 1. Context and problem

### 1.1 实测证据（2026-11-24，iOS 真机，GroundingPI 定位）

| 运行 | 总耗时 | LLM 调用 | 单次中位 | LLM 合计 | locate | dispatch | observe |
|---|---|---|---|---|---|---|---|
| B2 微信电影票（PASS） | 411 s | **81** | 2.8 s | **403 s** | 9.2 s | 25.4 s | 11.4 s |
| B3b 京东比价（PASS） | 333 s | **67** | 2.9 s | **298 s** | 12.0 s | 31.6 s | 10.1 s |

- **耗时不在感知，在轮次**：observe 占 2.8–3.0%，而"每次动作 = 3–5 次 LLM 往返"占 90% 以上。
- **B3b 的输入环节 173 s**：12 个带坐标动作，6 次失败（4 次像素预检拒绝 + 2 次 `no_effect`），每次失败 ≈ 一次 5 s 的 VLM 判断 + 一整轮模型重试。
- **没有"断言"这个概念**：动作只声明"做什么"，不声明"做完应该是什么样"；失败与否由像素变化率（1% 阈值）和 VLM 判官的散文式推理决定，因此**同一目标可以连续重试 6 次**而系统没有升级条件。
- **守卫与预算不可见**：ADR-020 的两层守卫在 iOS 上 dormant（无 `window.inspect`），运行记录里看不出来；`degradations` 要累计 3 次动作失败才置位。
- **grounding 是传感器而非决策者**：GroundingPI 定位 1.1 s（20 次样本 0.9–1.4 s），但在"空白处"这类需要判断的目标上 3 帧错 2 帧；bbox 能力存在（`<129><92><313><112>`）而链路丢弃。

### 1.2 问题归因：缺的不是模型，是三条线间契约

| 契约 | 今天的缺失 | 直接后果 |
|---|---|---|
| 观测 → 决策 | 只有"帧 + age"（`observation_skew`），**没有"变了什么"**（`grep epoch/changes_since` 零命中） | 模型每步都重新看图重新想 → 67–81 轮 |
| 决策 → 动作 | 动作只有 `(verb, target)`，没有前置/后置断言 | `no_effect` 只能猜；判官只能用 5 s 的自然语言兜底 |
| 动作 → 管控 | 拒绝/失败写进 warnings，缺少类型化结果与断言结论 | 静默降级，`capability_degraded` 滞后 |

### 1.3 与既有决策的关系（本文不重开任何已决事项）

- 动作状态语义仍归 ADR-004；本文只要求**每步结果携带断言结论**，不新增状态机。
- 观测权威仍归 ADR-013；本文要求 ObservationPort **增加"变化"输出**，不新建第二个观测真相。
- 高频闭环仍归 `reflex/`（AGENTS.md §4）；本文把 T0 明确指派给它，**不新建执行通道**。
- 键盘词汇、焦点守卫仍归 ADR-019/020；本文把它们的拒绝归入统一升级条件。

## 2. Decision

### 2.1 四档 + 一监控（按"决策所需信息"而非"模型大小"分层）

| 档 | 时间尺度 | 谁来做 | 输入 → 输出 | 仓库落点 |
|---|---|---|---|---|
| **T0 反射/执行** | 每帧 10–100 ms | 确定性控制 | 原语 + 参数 → 设备 I/O；保证按键释放、至多一次、deadline | `reflex/`（既有，不得并入 LLM 循环） |
| **T1 快控** | 100 ms–1 s | **确定性策略 + 断言**（不是模型） | chunk 的下一步 + 六种断言判定 | **新增** `artemis/actions/chunk_runner.py`（L2） |
| **T2 定位传感器** | 0.9–2 s | grounding 模型 | 描述 + 帧 → box（+ 置信/失败原因） | `perception/locate_anything.py`、GPI 服务 |
| **T3 慢脑** | 5–20 s | LLM | 状态 + 变化 + 历史 → **新的 chunk** | `graph/`、`agents/{planner,operator}` |
| **M 监控** | 常驻 | 横向 | 每档耗时/调用数/守卫状态/incident；触发升级或熔断 | `telemetry/`、`runtime/degradations.py` |

**"快脑"不是第二个模型。** 屏幕操控没有可微动力学，毫秒级只能来自"已知状态 + 已排好的动作"。新增一个小 VLM 仍然要付一轮往返（今天的中位 2.8 s），对轮次问题没有帮助；只有当存在**经测量稳定失败、且确定性信号判不了**的步骤类别时，才允许按 §7 D4 的流程引入。

### 2.2 三条线间契约（本文的核心，可独立于分层单独实施）

**C1 观测 → 决策**

```
ObservedState = {
  snapshot: FrameRef,            # 复用 ADR-013 的 FrameRef
  deltas:   [Delta],             # 自上一决策以来发生的类型化变化
  freshness_ms: int,             # 快照年龄（替代"只有 skew 告警"）
}
Delta.kind ∈ {region_changed, text_appeared, text_gone, caret_moved,
              foreground_changed, overlay_appeared, keyboard_changed}
```

**C2 决策 → 动作**

```
ActionChunk = { id, intent, steps: [Step], expires_ms, preemptions: int }
Step        = { id, op, object, pre: [Assertion], post: [Assertion], timeout_ms,
                priority, source ∈ plan|monitor|slow_brain, stale: bool }
Assertion   ∈ 封闭集，六种原语：
  region_changed(box, min_frac) | text_appeared(text, box) | text_gone(box)
  caret_visible(box)            | foreground_is(app_family) | overlay_absent(box)
```

规则：**除 `wait_for_delay` 外，没有 `post` 的 step 不被接受**（没有后置断言的步骤等于"做完不知道对不对"，正是今天的 6 次重试的成因）。

**C3 动作 → 监控**

```
StepOutcome = { step_id, status: ok|refused|failed|no_effect|skipped,
                code: ActionCode, assertions: [{kind, ok, evidence}],
                timings_ms: {locate, dispatch, settle, read_back},
                incident: canonical | null, deltas_observed: [Delta] }
```

要求：`assertions` 必须逐条落盘（trace），否则管控档无法区分"动作成功"与"目标达成"。

### 2.3 升级阶梯（可靠性来自"什么时候交还控制权"，不是模型多强）

| 条件（T1 → T3） | 阈值 | 今天的对应失败 |
|---|---|---|
| 后置断言连续不成立 | 2 次 | B3b 输入框 6 次重试（无断言、无升级） |
| 出现非预期 delta（弹窗/前台变化） | 立即 | 11-19 事故（连发在失效画面上执行） |
| T2 两次返回的框非法/不一致 | 2 次 | 京东预检 4 次拒绝的根因之一 |
| 同一状态摘要重复 | 3 次 | Flash 已有 no-op guard；Pro 没有 |
| 动作被前置条件拒绝 | 立即（不重试） | ADR-020 `PRECONDITION_FAILED` 现在无升级语义 |
| chunk 超时或 LLM 调用超预算 | 按 chunk 配置 | 无（B3b 67 次调用无上限） |
| 同一 chunk 内插队次数超限 | > 2 次（§2.4） | 插队泛滥 = 计划本身错了 |
| 插队消耗的步骤超过计划步骤数一半 | > 50% | 主任务被临时高优动作饿死 |

升级产物：`EscalationReport = {trigger, evidence: [StepOutcome], state_digest}`，作为 T3 的输入之一。

### 2.4 动作链的受控抢占（chunk 是优先级队列，不是可变列表）

chunk 的职责是**保护一组动作的不变量**（至多一次、按键释放、顺序、后置断言）。因此“后续发现的高优动作插到队首”必须走同一套 pre/post/abort 机制，而不是绕过它。

**两种抢占，语义不同：**

| 类型 | 语义 | 典型触发 | 对剩余步骤 |
|---|---|---|---|
| **A. 中断替换** | 当前 chunk 作废，插入一个带自己 `post` 的高优小 chunk | 弹窗遮挡、前台应用变化、断言连败 | **全部丢弃**，回 T3 重规划 |
| **B. 前插** | 当前步骤已完成且 `post` 已判定，高优动作排到下一个之前，其余保留 | “先关 Cookie 条再继续滚动” | 其余步骤置 `stale=true`，**必须用新画面重判 `pre`** 才能继续；重判不过则丢弃 |

B 类**必须重新校验**：11-19 事故的本质就是“画面已变、剩余步骤照旧执行”；允许前插却不重校验，等于把这个漏洞开放给抢占机制。

**谁能插**（权限收口，防止“临时起意”变成优先级）：

| 来源 | 可否 | 附加要求 |
|---|---|---|
| M 监控 | ✅ | 确定性触发：`overlay_appeared` / `foreground_changed` / 断言连败 |
| T3 慢脑 | ✅ | 必须带 `state_digest` + 触发证据，等价于一次重规划 |
| T1 快控 | ❌ | 快档只执行列表；让它插队等于让它规划 |
| T2 定位传感器 | ❌ | 传感器无决策权（§2.1） |

每次插入必须记 `chunk_events: [{op: insert, reason, source, at_step, evidence}]`，否则事后无法解释“执行顺序为何与计划不同”。

**四个禁止插队的时刻**（这是“动作链保护”的实质）：

1. 原语执行中（按下未释放）→ 必须先 `release_all()`；
2. 不可逆动作进行中（提交订单／发送消息／支付）→ 只允许等它完成或显式取消；
3. 后置断言未判完 → 否则该步骤的成功与否永远没有结论；
4. 不可逆动作**之后**的那一步之前 → 必须先校验不可逆动作的结果。

**触发源必须是 C1 的 `deltas`**：抢占是 `overlay_appeared` / `foreground_changed` 的消费者。没有变化通道的抢占只能靠模型临时判断，而那正是 11-19 出错的位置。

### 2.4.1 已知弹窗的恢复目录（recovery catalog）

弹窗在本机台上是**高频事件**：2026-11-24 两轮真机各遇一次（iOS「不允许粘贴」、小程序「协议与政策 → 同意并继续」），携程两轮遇「账号密码登录」「使用您当前位置」。每次都交给 T3 重规划，代价是 LLM 中位 2.9 s + 一次观察；而"点『不允许』/『同意并继续』/关 Cookie 条"本质是固定动作。

**三档策略（默认偏保守：目录未命中就升级）**

| 情形 | 处理者 | 判据 | 上限 | 验证 |
|---|---|---|---|---|
| 目录内且 `safe` | M/T1 确定性恢复 | OCR 关键词 + 按钮文案 + 平台**同时**命中 | 1 次 | `overlay_absent(box)` |
| 目录内但 `risky`（同意协议／登录／支付／订阅入口） | T3，且需任务计划明确授权 | 同上 + 授权 | 1 次 | `overlay_absent` + 后续 `post` |
| 目录外 | T3 重新规划 | — | — | 新 chunk 的 `post` |
| 同一弹窗第 2 次出现 | 升级 | 同一 OCR 文本重复 | — | 不再尝试 |

**目录项必须同时满足四条**

1. **可识别**：OCR 关键词 + 按钮文案 + 平台三者命中；不接受"画面中间有个白框"这类形态判断。
2. **可验证**：点击后必须用 `overlay_absent(box)` 确认消失，不以动作返回 `success` 为准（`no_effect` 的教训）。
3. **有界**：同一弹窗第 2 次出现即升级，不重试；每次 recovery 计入 `preemptions`（§2.4 的 ≤2）。
4. **有风险标注**：`safe` / `risky` 两级。"点掉它"是通配权限，**不能与"同意条款"共用同一个动作**——`risky` 项只允许在任务计划明确授权时执行。

**两个时刻的形态不同**

- **派发前出现**：待执行步骤的 `pre` 含 `overlay_absent(box)` → `pre` 判失败 → 不派发 → 把"关闭该弹窗"作为**前插**（§2.4 B 类）排到当前步之前；关完当前步保留但置 `stale`，用新画面重判 `pre` 才继续。
- **键入中／后出现**：出现非预期 delta → **立即熔断**当前 chunk；先用回读判断已键入内容是否落地（落地则清空后重来，未落地直接重来），再按上一条处理弹窗。

**为什么不给"自主点掉一切弹窗"的权限**：误点未知弹窗的按钮可能不可逆（同意协议、登录、支付、订阅）。"认不出来就交给 LLM"是唯一安全的默认值。

### 2.5 落地形态（避免"第三份平行架构"）

- 四档是**运行时职责视图**，不是目录分层；所有代码仍落在既有 L1–L5 中（T1 在 L2、T2 在 L3、T0 在 reflex、M 横向）。
- 不新增执行通道：T1 只**编排**既有 `ActionService`（ADR-017）。
- 不新增观测真相：C1 由 `ObservationPort` 扩展输出，不新建状态池。

### 2.6 A 阶段影子回放的首批数据（2026-11-24，`tools/shadow_replay.py`）

断言在**不改行为**的前提下回放两轮真机归档（JD `9cfa86a9`、微信 `50bab8ef`），每步取"动作前帧 vs 动作后截图"评估：

| 归档 | 带断言的动作 | 断言判失败 | 记录里失败 | 命中 | 误报 |
|---|---|---|---|---|---|
| B3b 京东 | 14 | 9 | 6 | **6/6** | 3 |
| B2 微信 | 14 | 4 | 5 | **3/5** | 1 |

命中率合计 **9/11（82%）**，高于 A 阶段 ≥70% 的门槛。误报 4 条，逐条归因如下——**每一条都指向一个具体设计决定**：

| 误报/漏判 | 现象 | 结论 |
|---|---|---|
| `region_changed(0.01)` 太严 | JD 点空输入框只让**光标出现**（<1% 像素变化）→ 判 FAIL，实际 ok | 小框（<200×200 px）的阈值要下调（~0.002），或把"有变化但极小"判 `unknown` 而不是失败 |
| **框来自模型点，不是控件矩形** | JD/微信各有 1 次 `text_appeared` 判 FAIL，但文字确实输进去了（文字落在框外） | `text_appeared` 的裁剪必须是 **grounding bbox**（`-fps_mode` 之后已具备条件），点+固定 160px 不够 |
| 预检拒绝对断言不可见 | 微信两次"点热映"被预检拦下（根本没派发），断言却判 ok（画面因别的原因变了） | 拒绝要走**自己的升级条件**（§2.3 "动作被前置条件拒绝 → 立即升级"），断言不负责覆盖它 |
| swipe 的成对帧没取到 | 首步 swipe 判 FAIL（before/after 是同一帧） | 回放要按"执行记录里的 `post_image_name`"配对，工具侧修（不影响真机设计） |

### 2.6.1 A6 · 阈值定档（依据 §2.6 的实测，2026-11-24）

| 参数 | 旧值 | **定档值** | 依据 |
|---|---|---|---|
| `region_changed` 判定"变了" | 0.01 | **0.02** | 真实反应实测 0.29–0.99；0.02 落在全部真实变化之下 |
| `region_changed` 判定"没变" | 0（无此档） | **< 0.002** | 光标/焦点环约 0.0022：既不能算变，也不能算没变 |
| `region_changed` 中间带 | 无 | **[0.002, 0.02) → `unknown`（`weak_change=True`）** | 升级只在 `ok is False` 时触发；中间带既不升级也不放过 |
| `text_appeared` 的裁剪 | 目标点 ±80 归一化单位 | **全宽带 `(0, y±60, 1000)`** | 文字会出现在该行的任意位置；点不是字段矩形 |
| 预检拒绝 | — | **不走断言**，走 §2.3 的"拒绝即升级" | 拒绝发生在派发前，画面变化可能来自别处 |

重跑结果：京东 断言判失败 9 → **7**、无法判定 0 → **2**（两条光标级别的点击变成 `unknown`，不再误升级）；微信 4 条失败里仍有 3 条来自 `text_appeared`——**这一条要靠 bbox 才能根治**，全宽带只解决了一部分。

**A5 修复后的真机复核（2026-11-25 21:59，`B3b-shadow4`）**：9 步 / 154.4 s / verify 4/4，影子判定 **8 ok / 2 FAIL / 0 unknown**。
- `unknown` 从 8 降到 **0**：根因不是阈值，而是**取不到 post 帧**——成功动作的帧只在失败时才被保存。现在影子层直接读执行器已经写盘的 `state.latest_screenshot`（零额外抓帧），并单独用 `shadow_after_b64` 存放，避免写入 `post_screenshot_b64` 触发归档、改变运行。
- **`caret_visible` 在真机成立**：两次输入前分别读到 1 px / 2 px 的竖线（对比度 25 与 114）——**单帧即可判定"可输入"**，不需要等闪烁（操作人 2026-11-25 的结论，已作为原语落地）。
- 剩下的 1 条误报是 `text_appeared` 在 **Spotlight 启动器**上把建议行读成字段（要的是 `jingdong`，读到的是候选行）——仍是"裁剪框 ≠ 字段矩形"，**只有 bbox 能根治**。
- 另修一条真问题：OCR 会吞空格（`AirPodsPro` vs `AirPods Pro`），断言比较现在统一**去空格小写**，否则每个多词 payload 都会被判"没落地"。

**A5 真机影子运行（2026-11-25 21:36，`ARTEMIS_SHADOW_ASSERTIONS=1`）**：B3b 同 goal，**14 步 / 219.7 s / verify 4/4 通过**，13 个动作全部带上 `assertions_shadow`。判定分布：`ok` 2、`unknown` 8、`FAIL` 3；3 条 FAIL 全部对应真实失败（0 误报），但**漏掉 2 次失败**（一次被判 ok、一次 unknown），且 **`unknown` 占了 8/13** —— 说明中间带 `[0.002, 0.02)` 在实际画面上太宽：真实点击常只带来 0.3–1.5% 变化。B 阶段前提是把它收窄到 `[0.002, 0.01)`，并把 `unknown` 主要留给"缺帧/OCR 不可用"。

因此 A 阶段给 B 阶段的输入是三条：**① 阈值按框大小分档（已定档）；② 断言裁剪必须用 bbox（部分缓解，根治待 bbox）；③ 拒绝与断言是两条互不替代的升级来源**。



## 3. Alternatives considered

| 方案 | 结论 | 理由 |
|---|---|---|
| 直接上"云/端双系统"（云端 Planner + 端侧 Executor 进程分离） | 否 | 本仓库的"端侧"就是 runner 本身，"云端"只是 LLM API；进程分离不减少轮次，只增加序列化与部署复杂度 |
| 引入小 VLM 当"快脑" | 暂否 | 每次仍付一轮（中位 2.8 s）；无证据表明存在"确定性信号判不了"的稳定失败类别 |
| chunk 做成可自由插队的可变列表 | 否 | 插队若不经 pre/post 与边界规则，就等于把“画面已变仍继续执行”的漏洞（11-19）开放给优先级机制；本 ADR 用受控抢占（§2.4）替代 |
| 只做异步观测（ObservationFeed） | 否（作为 P2） | observe 仅占 3%，单独做拿不到主要收益；但它是 C1 的前置 |
| 只做动作分块、不做断言 | 否 | 会复现 11-19：块内多步在失效画面上连续执行 |
| 用自然语言 verify（现 checker）替代断言 | 否 | 无法在 150 ms 内判定，且不可机检；checker 保留为任务级验收，不是步级断言 |

## 4. Impact

- **Port/DTO（新增）**：`ActionChunk` / `Step` / `Assertion`（封闭集）/ `StepOutcome` / `Delta`（core 契约）；`ObservationPort` 增加 `deltas` 输出（向后兼容：默认空列表）。
- **Capability**：不新增能力 ID；`caret_visible` 与 `foreground_is` 分别依赖 `TEXT_INPUT` 与 `WINDOW_INSPECT`（后者在 iOS 仍 `unknown`）。
- **Adapter/Profile**：T2 需要 grounding 返回 box（GPI 支持，链路需保留）；`caret_visible` 在框内做列向剖面（纯 PIL，无需 cv2）。
- **L2**：`chunk_runner.py` 新增（含优先级队列与抢占边界判定）；`chunk_events` 写入 trace；`validator/execution_loop.py` 的 burst 语义并入 chunk 语义（ADR-020 守卫 A 成为"非预期 delta → 熔断"的一个实例）。
- **测试**：断言原语契约测试、chunk 执行器单测、升级条件单测（离线可跑）、真机基线对比。

## 5. Migration and rollback

三阶段，逐段可回滚（开关 `ARTEMIS_CHUNK_FLOW=off|shadow|on`）：

1. **shadow（不改行为）**：T3 仍逐步决策，T1 计算断言与升级候选并**只记录不执行**。用 B2/B3b 回放与真机跑一轮，得到"今天这 6 次失败会被哪条升级条件截断"的真实数据，用来定阈值。
2. **on（单步 chunk）**：chunk 长度先固定为 1（只启用断言与升级，不改变决策频率）→ 验证断言正确率。
3. **多步 chunk**：长度 3–6，启用 T1 自主执行与熔断；`ARTEMIS_CHUNK_MAX_STEPS` 控制。

回滚：开关置 `off` 即回到今天的逐步执行；DTO 为新增，旧路径不读它们。

## 6. Test evidence (planned)

1. 断言原语：六种各自的正/负例（合成图与合成 OCR 文本）。
2. `chunk_runner`：断言通过→继续；断言失败 2 次→升级；非预期 delta→立即熔断；chunk 超时→升级；`PRECONDITION_FAILED`→不重试直接升级。
2b. 抢占：中断替换丢弃剩余步骤；前插后剩余步骤 `stale` 且必须重判 `pre`（重判失败则丢弃）；按下的键未释放时拒绝插队；插队超 2 次升级；插队步数过半升级。
2c. 弹窗恢复：`safe` 项命中→点击→`overlay_absent` 通过→继续；同一弹窗第 2 次出现→升级；`risky` 项未授权→升级；目录未命中→升级；恢复动作计入 `preemptions`。
3. shadow 回放：用 B3b/B2 的 trace 离线复算"每步若带断言，会触发哪条升级"，输出统计表。
4. 真机：B3b 同 goal 复跑，对比 `LLM 调用数`、`输入环节耗时`、`action_failed`、`capability_degraded`。

## 7. Residual risks / 待批准项

**部分批准记录（2026-11-26）**：批准范围严格限定为 D3（升级作为编排判据，不进 receipt 状态机）与
D6（`caret_visible` 单帧即正向证据）。其余项保持 Proposed；实现这两项时不得顺带引入 chunk DTO、
`deltas`、抢占或 recovery 目录。

| # | 事项 | 说明 |
|---|---|---|
| D1 | **ActionChunk / Assertion 进入公共 DTO** | 需要本 ADR 转为 Accepted |
| D2 | **ObservationPort 增加 `deltas`** | ADR-013 的接口扩展；默认空列表保持兼容 |
| D3 | **升级条件成为动作语义的一部分** | **Accepted（2026-11-26，最小范围）**：升级只作为**编排层判据**（refusal/断言 verdict → 是否继续派发），写入 action record 的 `escalate` / `escalate_reason`；**不改** ActionReceipt 状态机，**不改** `ActionCode`。落点：`artemis/agents/validator/execution_loop.py`；开关 `ARTEMIS_ESCALATE_ON_REFUSAL` |
| D4 | **小 VLM 快脑的准入门槛** | 建议写成"必须有一类步骤在 shadow 数据里 ≥30% 稳定失败且确定性信号判不了"，否则不加 |
| D5 | **六种断言是否够** | 首批实现 `region_changed` / `text_appeared` / `caret_visible` / `foreground_is`；`overlay_absent` 已实现但未接入规则 |
| D6 | **`caret_visible` → Accepted（单帧，2026-11-25 定案，2026-11-26 批准）** | 采集层已修（9.4 fps、95/95 唯一帧）；Spotlight 搜索框 **3 次闪烁/4 s**（宽 2–3 px，空框与有内容各测一次）。**误报抽样**：主屏 / 信息列表（静止 + 指针移动）各 4 s 均判 `static_line`、0 翻转。判据固定为“**翻转 ≥2 次/2 s**”。**未完成**：跨 App 第二个字段——绝对指针校准偏约 25 px（瞄准「设置」打开了「信息」），需先跑 `ios-calibrate` 或改用 `manage_app` 启动 App |
| D7 | **抢占策略三参数**（暂定值，批准时可改）：① 每 chunk 最多插队 **2** 次；② 插队不打断“已完成但断言未判完”的步骤；③ 不可逆动作之后那一步之前不插队 | 三者共同决定抢占是否会引入新的不确定性 |
| D8 | **抢占触发源依赖 C1** | `deltas` 未落地前，抢占只允许由 T3（重规划）发起；M 侧的确定性触发延后启用 |
| D9 | **recovery 目录的归属与风险审批** | 建议：目录项入库需一条 `docs/` 记录 + 契约测试；`risky` 项（同意协议／登录／支付）逐条人工批准，且在任务计划里显式授权才可用 |

### 7.1 D6 实测记录（2026-11-24，iPhone 真机，`tools/caret_probe.py`）

| 测试 | 读法 | 结果 |
|---|---|---|
| `UvcStream` 连抓 60 s | 10 Hz 目标 | **6.4 fps / 386 帧只有 1 个唯一帧**（freeze_ratio 0.997，最长连续相同 386），CPU 30.7% |
| `UvcStream` + 每 ~1 s 移动指针 9 次 | 12 s / 116 帧 | **9.6 fps 读取，唯一帧 1** —— 指针移动没有反映到流里 |
| `mouse_home` 后每 ~0.3 s 移动一次 | 10 s / 209 帧 | 唯一帧 **1**（≈0.1 唯一帧/秒） |
| 单帧抓取（`UvcCapture`）对照 | 移动前后各一张 | **画面确实变了**（`266ad5e8` → `7db9f28d`），说明屏幕与 HID 正常 |
| 直接跑 `ffmpeg` 到 image2 | 4 s | 3533 帧同一内容 + 7 帧不同 —— 流能反映变化，但**重复输出同一帧** |

**根因**：这张采集卡的常驻 AVFoundation 会话给出**冻结帧**（rig playbook 早已记录该现象），不是我们解析层的问题（`grab_latest` 会排空缓冲并取最新帧）。默认 `capture_mode=frame` 不受影响；任何走 `stream` 模式的路径在本机台上都会拿到冻结画面。

**根因修正（同日复测）**：冻结不是采集卡的会话问题，而是 **ffmpeg 默认用重复帧填充目标帧率**（`-fps_mode cfr`）。同一张卡加 `-fps_mode passthrough` 后，10 s 内 **95 帧 / 95 个唯一帧（9.4 fps）**，画面每次变化都被交付。另外发现 4 个未 `close()` 的 ffmpeg 子进程各占 ~460% CPU 并持着设备（已用 `weakref.finalize` 兜底）。

**结论（修正后）**：

1. **采集层阻塞已解决**：`UvcStream` 现在带 `-fps_mode passthrough`，且流对象被丢弃时会 reap 子进程；单测 `tests/unit/adapters/test_uvc_stream.py` 钉住这两点。
2. **`deltas` 的实时性不再被采集层挡住**：9.4 fps 足以支撑"帧间比较 + 变化事件"（caret 的 0.5 Hz 闪烁在 9.4 fps 下每周期有 ~18 帧覆盖）。
3. 光标检出（实验用 `tools/caret_probe.py` 统计闪烁周期）的可行性回到**待复测**：采集修好之后要重跑 §7.1 的检出率/误报实验，通过才能进首批断言。
5. **caret 检测（采集修复后复测，2026-11-24）**：Spotlight 搜索框 4 s / 24 帧 → **3 个闪烁周期**，caret 宽 2 px；输入 `abc` 后同样 3 个周期、宽 3 px。主屏（无输入框）同一区域 24/24 帧都有"细线"，但**翻转次数为 0** → 判据必须是"翻转 ≥2 次/2 s"，不能是"存在一条细线"。
5b. **跨 App 复测（同日，绝对点击定位字段）**：微信搜索框 4 s / 27 帧 → **3 个周期**（宽 1 px）；京东搜索框那次点击落在了"搜索发现"建议行上（打开了内嵌页面），该页 **无聚焦输入框 → `verdict=none`（0 翻转）**，即没有误报。至此光标检出在 **2 个 App 的字段上成立**（Spotlight、微信），在 **3 个无字段界面（主屏、信息列表、京东内嵌页）上一次都没误报**（这批数据后来支撑了单帧 `caret_visible` 的定案）。
6. **语义定案（2026-11-25，操作人结论）**：`caret_visible(box)` = **单帧**在框内看到可信的竖线（1–4 px 宽、竖跨 ≥55% 高度、与框均值差 ≥25 灰度）即为"可输入"的正向证据；**看不到返回 `unknown`，不是"没有焦点"**（光标会闪，单帧可能落在灭相）。代码与单测以这一条为准。
   - 早期设想的 `caret_in_box`（时间窗内闪烁 ≥2 次）**不实现**：它把一次 40 ms 的读取变成 100 ms 的等待，而"看到光标"本身已经回答了问题；需要更严格的焦点确认时，用"连续两次 `caret_visible` 均为 true"即可，无需新增原语。
   - 真机证据：Spotlight 与微信输入框各 3 个周期、宽 1–3 px；主屏/信息列表/京东内嵌页 0 误报（§7.1 第 5b 条）。
7. **误报抽样（4 s 窗口）**：主屏（无输入框）`static_line` 0 翻转；信息列表（文字密集）`static_line` 0 翻转；同一列表在**指针持续移动**时仍 `static_line` 0 翻转。当前 2 个非输入界面 0 误报，样本仍小；动画类界面（加载指示/视频）待测。
8. **A6 阻塞**：跨 App 字段未测完——用固件绝对指针点「设置」图标（归一化 826,256）实际打开了「信息」，偏差约 25 px（更早一次点「搜索」胶囊也偏）。路线：① 先 `artemis ios-calibrate` 重标定；② 或不再手工点图标，改用 agent 的 `manage_app` 启动 App，再用 smoke 的 tap 路径聚焦字段。

4. 教训：**首轮 NO-GO 是测量伪影**（同一屏幕上 one-shot 能看到变化、stream 只给 1 个唯一帧，我据此判了采集层冻结，实际是 ffmpeg 在补帧）。以后这类"看起来冻结"的判断，必须先用两种采集路径交叉验证再下结论。

未验证项：iOS 上 10 Hz 连续抓帧的长期稳定性（初步 15.8 fps、内容与单帧一致）；box 质量样本目前仅 1 个；grounding 在"同类控件二选一"上的准确率未知。
