# 改进项台账（唯一事实源）

两份复盘报告是**历史快照**，不再回改（它们是本地未入库文件：`reports/复盘-20261009-获取电池信息测试.html`、
`reports/复盘-20261009-搜狐视频搜索大鹏.html`，质量门 `~/.dsh/skills/writing-run-retrospectives/tools/verify_report.py`）。
**状态只在本文件更新**：每落地一项就改状态、写证据（commit / tag / 路径）、补缺口；报告里的决策列可能滞后，以本文件为准。

- 项数：搜狐复盘 8 项 + 电池复盘 10 项，去重 2 项（搜狐 I3 ≡ 电池 I3、搜狐 I7 ≡ 电池 I8，两对内容完全相同）= **16 个唯一改进项**
- 现状：已完成 **6** / 部分完成 **5** / 未开始 **5**
- 口径提醒：搜狐 I8 与 电池 I5 **是重叠而非同一项**（电池 I5 只覆盖保活探测缓存，搜狐 I8 另含录屏等待），故两者各自计一项、共享同一段剩余工作；同理 电池 I4 的 I4b/c/d 是它的剩余缺口，不另立条目
- 知识沉淀 6 项：已沉淀 **2** / 待定 **4**
- 状态词：`已完成`（验收通过且已并入整合分支）｜`部分`（列出剩余缺口）｜`未开始`｜`不采纳`｜`已实现·待提交`（代码/测试/复算通过，但仍是未提交的工作区改动；不满足「已并入整合分支」口径，提交后须改成 `已完成` 并补 commit/tag）

## 1. 已完成（6）

| ID | 改进项 | 落地证据 |
|---|---|---|
| 搜狐 I1 | 分支基线纪律 | 364853f（`docs/branch-plan.md`，命名规范 + 基线纪律，后续 533e486 补 fork 工作流 / d250275·c367ace 补标签表）· skill `knowledge/branch-base-regression.md` |
| 搜狐 I2 | **运行开始即声明代码身份**（原方案"make 断言目标 + 关键修复清单"已改形，见 §4） | 6a04113（tag `10101507-run-code-identity`）· `artemis/runtime/run_identity.py` · 真机：flash/pro 会话目录均有 `run_identity.json`（flash 此前为零记录）、严格模式 2 s 拒绝且无设备动作 |
| 搜狐 I3 ≡ 电池 I3 | 静默降级写入运行结论 | 7b2a0e9（tag `10101422-stale-observation-and-degradations`）· `artemis/runtime/degradations.py::build_run_environment` · 真机 verdict `environment.degradations` + `code` |
| 搜狐 I5 | 陈旧观察度量（观察→派发间隔） | 7b2a0e9 · `artemis/runtime/observation_clock.py` · 真机 `observation_skew_s` step1 3.144 s / step2 6.364 s |
| 搜狐 I7 ≡ 电池 I8 | trace 归档可复算 | e5b624b（tag `10101444-trace-archive-export`）· `artemis/runtime/trace_export.py` · 真机归档 = `recording.mp4` + `trace.gif` + `steps.json`（3 行 = DB 3 步）+ `images/`（3 硬链接）+ `notes/`（3 文件），无悬空引用；`trace list` 显示 `📋 Steps`、`trace view` 打出真实动作 |
| 电池 I1 | provider 感知 lens | 72e0c5d（tag `10091400-provider-aware-lenses`）· 66 个用例转绿 |

## 2. 部分完成（5）

| ID | 改进项 | 已完成 | 剩余缺口 |
|---|---|---|---|
| 电池 I4 | adb 探测短超时 / 轻量命令 / "慢≠不存在"（I4a），另含 I4b/c/d | I4a：f7e2844（tag `10091400-helper-probe-deadline`）· `PROBE_TIMEOUT_SECONDS = 6.0` + `pm list packages --show-versioncode` + 探测无答不再触发重装 | **I4b** 固定 30 s 不重试窗口未做；**I4c** 口径未定（`run_outcome.environment` 已有 `backend`/`switches`，但"探测超时"这一事件没有专门计数种类）；**I4d** 一次运行内层级来源切换上限上报未做 |
| 搜狐 I8 | 环境降级缓存 + 录屏条件等待 | 录屏**早已**是条件等待：`artemis/utils/video.py::await_scrcpy_first_frame`（等 `Recording started` 标记、6 s 上限、超时按首帧回落），该函数来自 351ca84，**早于复盘** | ① 报告"固定等待 6 s"的前提需更正（真因：该 ROM 下标记从不打印，于是每次都吃满 6 s 上限）；② 保活能力探测缓存未做（与 电池 I5 同一段工作） |
| 电池 I5 | 保活能力探测一次并缓存（`set-wakelock` / USB stay-awake 不支持即跳过并记录） | 现仅每次会话重试后回落 5 s 心跳（`artemis/runtime/awake_service.py`，无缓存）——本项即 搜狐 I8 的第二半 | 探测结果按设备 + 系统版本缓存；失效条件（换机/升级）需明确 |
| 电池 I9 | 用例模板两个必填字段（前置状态 + 验收口径） | 用例侧：`tests/e2e/test_device_battery_level.py`（tag `10091711-e2e-battery-level-case`，`GOAL`/`PRECONDITION`/`ACCEPTANCE` 三件套） | 产品侧（非测试入口）未强制 |
| 电池 I10 | 运行前状态复位 | 用例侧：同一文件 `_reset_to_home()` 运行前按 HOME | 产品侧未做 |

## 3. 未开始（5）

| ID | 改进项 | 现状证据 | 成本/风险 | 建议 |
|---|---|---|---|---|
| 电池 I7 | 裁决匹配归一化；无裁决不得静默填 `inconclusive` | `artemis/agents/checker/checker.py:462` 仍是 `(kind, item_text)` 精确匹配 | 低 / 低 | **建议下一批**：直接影响每次运行的 passed/inconclusive 口径 |
| 搜狐 I4 | 障碍类目标"已不存在"的判定 + 校验预算绑定目标类型 | 只有分类 `TARGET_DISAPPEARED`（`artemis/agents/validator/categories.py:27`），无判定策略 | 中 / 中 | 建议做，**但语义必须是"取消"**，见 §4 修正 #1 |
| 搜狐 I6 | 空步不入库或显式标 `no_action` | 全仓无 `no_action` | 低 / 中（步号变化需过回放断言） | 建议做 |
| 电池 I2 | 启动前 provider 凭据预检，缺失即快速失败 | 无预检；缺失时白付 helper 安装 + 录屏（10-09 那次 12 s 内崩） | 低 / 低 | 建议做 |
| 电池 I6 | plan ledger gate 与操作器原子化 | `artemis/agents/operator/operator.py:768` 仍退回动作重发 | 中 / 中 | 建议观察 |

### 3.1 新增候选（2026-10-10 观察，待决策）

| ID | 观察 | 证据 | 影响 |
|---|---|---|---|
| N2 | **两条 lens 的角色命名空间错配**：`is_utils=True` 传给了 agent 角色 `summarizer`（4 处调用点），导致视觉步骤摘要与步骤胶囊自 2026-10-09 17:11 起对所有运行失效、且不进结论 | 复盘 `reports/复盘-20261010-字体与显示大小两次运行.html`；18 个会话 / 40 条 trace 命中 `LLMConfigUtils`；已修：见 §7 | 已落地（I1/I2/I4），见 §7 |

| ID | 观察 | 证据 | 影响 |
|---|---|---|---|
| N1 | **裁决证据与设备捕获矛盾**：终检 `passed=3/failed=0`，evidence 写"Final screen shows the Settings Battery page"，而当轮捕获只有 6 个节点（仅状态栏时钟），电池页从未打开；47 s 后重跑同一用例即通过 | 会话 `f9e2eedb`：三次捕获节点数 32（桌面）→ 31（设置主页）→ **6（仅状态栏）**，全程无百分比；对照通过那次 `78488e8f` 为 32 → 31 → **21（电池页 + 83%）**；两次 run_outcome 均为 completed | 结论可信度：裁决不能与设备捕获矛盾，evidence 应可对照当步 UI 树复核；用例判据目前只看最后一次捕获 |

## 4. 修正记录（决策被后续证据或人工判断推翻）

| 日期 | 对象 | 原表述 | 修正后 | 依据 |
|---|---|---|---|---|
| 2026-10-10 | 搜狐 I4（及知识 K3） | "目标已不存在时视为**已完成**而非失败重试" | "目标已不存在 → **取消（moot / 退役）**：不是完成，也不再失败重试" | 计划语法只有四态 `[ ]`/`[/]`/`[x]`/`[!]` 且"任务终止仅当所有顶层里程碑为 `[x]`"（`artemis/utils/plan_grammar.py:42-46,444`）——标 `[x]` 会**伪造完成并喂给终止判定**；仓库已有第三态先例 `retire_check_items`（计入 `retired`、撤回 findings、从不计 passed，`artemis/graph/checkpoints.py:549`）。用户 2026-10-10 决定 |
| 2026-10-10 | 搜狐 I8（前提） | "保活失败 + 录屏固定等待 6.0 s" | 录屏自 351ca84 起即为 **marker 条件等待**（6 s 上限 + 首帧回落）；真因是该 ROM 下标记不到达，故每次吃满上限 | `artemis/utils/video.py::await_scrcpy_first_frame`（`git log -S await_scrcpy_first_frame` → 351ca84，早于复盘） |
| 2026-11-06 | 上一轮口头结论「换机型能否自动适配 = 能」 | 笼统的“能” | **能力层自动、几何/标定层不自动**：screen/gain/detector 阈值都是 per-rig；本次把裁剪改成实测、像素阈值改成帧宽比例，其余仍在缺口 | §12 缺口 1–6 |
| 2026-11-06 | 台账 §10.5 末句：step2 的 `pointer_static` 是“§9 已登记的蓝环假阳性、静止幻影守卫按设计拦下，不新增代码” | 归因于检测器假阳性 | 归因于 `PointerSession.connect()` 在 tap 内按 Cmd+H 换屏；检测到的是主屏图标，不是设置页的蓝环 | 固件日志 `usb → keymod 8 11 → amove 0 0` 三连（22:46:14.870–15.755）+ 主屏帧全帧无指针（见 §11.1） |
| 2026-10-10 | 搜狐 I2（方案改形） | "make 断言目标 + 关键修复在场性清单" | "运行开始记录身份（版本 / 未提交路径 / provider 档位），两种 profile 都写；清单交给测试" | 清单随下一个修复腐烂（报告自身风险列）；且会与 `run_outcome.environment.code` 形成第二事实源。落地 6a04113 |

## 5. 知识沉淀（6）

| ID | 内容 | 目标文件 | 状态 |
|---|---|---|---|
| 搜狐 K1 | 分支基线回归的识别与预防 | `knowledge/branch-base-regression.md` | ✅ 已沉淀 |
| 搜狐 K3 | 陈旧观察竞态：障碍类目标"已消失"如何判定 | `knowledge/stale-target-races.md` | ✅ 已沉淀（2026-10-10，语义为"取消"版） |
| 搜狐 K2 | 运行前代码身份：只留一套机制、清单会腐烂 | `knowledge/assert-code-identity.md` | ⏳ 内容已定（I2 改形版），待写 |
| 电池 K1 | 无凭据环境下的静默降级谱系（启动崩 / transcript 回退 / 视觉摘要失败） | `knowledge/no-google-provider-degradation.md` | ⏳ 待写 |
| 电池 K2 | 运行取证速查（`payload.message` 才是真相；`check_ledger` inconclusive 语义；归档为空时读 DB） | `knowledge/artemis-run-forensics.md` | ⏳ 待写 |
| 电池 K3 | 时间线静默间隔判据（>15 s 或 >3× 中位数即单列成条） | `knowledge/timeline-gap-detection.md` | ⏳ 待写 |

知识目录索引：`~/.dsh/skills/writing-run-retrospectives/knowledge/INDEX.md`

## 6. 数据缺口与口径问题

1. `archive_incomplete`（I7 的降级路径）**只有单测覆盖**，真机未触发过——需要一次"有步骤但无截图"的运行才能观测。
2. I7 的**历史回填未做**（用户决定暂缓）：10-09 那两个归档仍无法自证。
3. 电池 I4c 的计数口径未定：`backend`/`switches` 已在 verdict 里，但"探测超时"是否算一次降级、算哪种，未定。
4. Flash profile **按设计不写 `run_outcome`**（响应式循环），因此它的代码身份只能来自 `run_identity.json`（I2 已覆盖）；凡涉及"结论里的字段"的改进项，都要单独确认 Flash 是否有落点。
5. `reports/` 为本地未入库文件，报告质量门需本地运行；本台账入库，二者引用关系记在 `docs/branch-plan.md` 与本文开头。

## 7. 2026-10-10 复盘（字体与显示大小两次运行）落地记录

来源：`reports/复盘-20261010-字体与显示大小两次运行.html`（本地未入库）。该轮 I1/I2/I4 经用户决定落地，I3/I5/I6/I7 仍待决策。

| 报告项 | 内容 | 状态 | 证据 |
|---|---|---|---|
| 报告 I1 | 修 4 处 `is_utils` 命名空间错配 + 用真实 `LLMConfig` 的单测 + `_resolve_endpoint` 报出命名空间 | ✅ 已完成 | 6791459（tag `10101728-lens-namespace-and-visibility`）· `artemis/services/llm.py`、`artemis/agents/flash/summarizer.py`、`artemis/memory/chunking.py` |
| 报告 I2 | 构造期记录 `lens_unavailable` 降级 + 会话目录落 `run_capabilities.json`（收尾 `finally` 刷新） | ✅ 已完成 | 6791459 · `artemis/runtime/run_capabilities.py`、`artemis/runtime/degradations.py`、`artemis/sdk/agent.py` |
| 报告 I4 | lens 不可用即短路：`job_can_succeed` 钩子 + `StepCapsuleLens.usable` 一次探测缓存 | ✅ 已完成 | 6791459 · `artemis/memory/step_memory.py`、`artemis/memory/chunking.py`、`artemis/agents/flash/summarizer.py` |
| 报告 I3 | 把 WARNING 计数纳入真机验收 | ⏳ 待决策 | — |
| 报告 I5 | 运行前置状态复位（产品侧，与 电池 I10 同一项） | ⏳ 待决策 | — |
| 报告 I6 | 保活探测缓存 + scrcpy 等待策略（与 搜狐 I8 / 电池 I5 合并） | ⏳ 待决策 | — |
| 报告 I7 | Flash 写最小结论文件 | ⏳ 待决策 | — |
| 复盘外发现 | e2e 用例按 mtime 通配归档目录会撞上未 rename 的临时目录 → 改为「必须带 STATUS 标记 + 有界等待」 | ✅ 已完成 | ff2aec0 · `tests/e2e/test_device_battery_level.py` |

真机验收（PEMM00，提交版 `6791459`+`ff2aec0`，`make test-case-battery` 两 profile 全绿，116 s）：
* 摘要恢复：`steps.summary` + `summary_status=ready` / `source=visual_transition`（flash 2/3、pro 5/6；末步无动作属预期）；
* 两会话目录均有 `run_capabilities.json`：`step_summarizer.available = true`；
* `LLMConfigUtils` / `no step-summarizer lens` / `Giving up on Step` 在两次日志中计数均为 0（复盘分析的那两次为 8 / 60 / 16）。

## 8. 2026-11-03 复盘（美团珍珠奶茶询价）落地记录

来源：`reports/复盘-20261103-美团珍珠奶茶询价.html`（本地未入库快照）。状态以本节为准，报告里的决策列保持交付时的“待决策”。

| 报告项 | 内容 | 状态 | 证据 |
|---|---|---|---|
| I1 | 失败分支补齐证据并透出 incident | ✅ 已完成 | 0ec5c07 · `artemis/mcp/actuators/adb.py`（click / long_press / click_sequence 失败分支带 `metrics`）· `third_party/mobile_use/controllers/unified_controller.py`（错误串附 `· incident=<code>`）· `tests/unit/mcp/test_actuators.py`（失败 ActionResult 同时有 incident + metrics，消息含 incident） |
| I2 | 启动验收改成“打开的是不是目标 App” | ⏳ 待决策 | — |
| I3 | 中文应用名自动映射（中文→拼音表） | ⏳ 待决策 | — |
| I4 | 键盘输入后回读校验（`type_text` 后核对搜索框文本） | ⏳ 待决策 | — |
| I5 | 失败点击返回“落点 + 最近可点元素” | ⏳ 待决策 | — |
| I6 | 跑业务任务前强制四段门禁并把证据写进运行目录 | ⏳ 待决策 | — |
| I7 | 比价类目标加结账口径 | ⏳ 待决策 | — |
| I8 | “可复现”成为交付前门禁 | ⏳ 待决策 | — |

说明：I1 之前，失败步的 `action_metrics` 恒为空（`incident` 有、数字没有），模型只看到一句 “Tap failed”；现在两者都在，模型侧消息形如 `Tap failed at (540, 1200) · incident=pointer_not_centered`。

## 9. 2026-11-04 复盘（淘宝闪购珍珠奶茶，失败运行）落地记录

来源：`traces/milk-tea_FAIL_2026-11-04T15-52-33/steps.json`（34 步，16:02 报告失败；数据库 `steps` 表含每步 tool result/metrics）。

### 发现

1. **manage_app 乐观成功**：step 1/15 返回 `Opened 'taobao' through the iOS keyboard launcher.`，屏幕并未变化；step 30 才返回 `no_screen_change`。启动器只按"整帧变化"判定，而 Spotlight 打开/关闭本身就构成变化。
2. **绝对路径被误判不可用**：step 5/6/7 的 tap 全是相对分段（`ballistic,approach,fine...`）；能力探测用第一次观测的误差判定，一次假阳性就让整个会话退回相对路径。
3. **指针检测假阳性**：step 11/18 各 12 段/13 次观测（撞 `max_segments`），两次检测到的"指针"位置完全相同（screen `618.04,486.65`），最终误差 234/379px——蓝环检测器锁在图标上的静态蓝环/FKA 焦点框上。
4. **坐标偏**：step 5 目标 `[79,165]`（归一化）→ 帧 x≈35，而淘宝图标在帧 x≈45–100，点在了图标左侧/指针上。工具已支持目标框，Agent 用了自由坐标。
5. **锁屏后盲跑**：15:56 锁屏，15:58 画面冻结（时钟停在 15:58），16:02 黑帧；`amove` 返回 `ERR abs mouse not ready`，后续 move/swipe 全部无效。

### 落地

| 发现 | 修复 | 证据 |
|---|---|---|
| 2、3 | 绝对路径验证通过后不再依赖指针检测：`_absolute_click` 一步移动 + 点击 + **目标区域变化**验证；探测失败保持"未探测"（不再整会话禁用绝对）；相对路径加静止幻影守卫（连续两次观测位置不变 → `pointer_static`，不再烧 12 段） | `artemis/reflex/mouse.py`；`tests/unit/reflex/test_pointer_session.py`（快路径 `observations=0`、`pointer_static` ≤4 次观测） |
| 1 | 启动器先按 Escape 收掉残留 Spotlight，再要求 ≥2% 像素变化；新增"同屏不算启动"测试 | `artemis/reflex/ios_apps.py`；`tests/unit/reflex/test_ios_apps.py` |
| 4 | 记录为 Agent 坐标问题：Siri 建议行应取图标中心（工具已支持 target 对象）；未改代码 | 本次 trace |
| 5 | 记录为后续项：iOS 运行保活（无副作用按键）与 `suspended/锁屏/黑帧` 快速失败 | 待办 |

说明：第 8 节的 I2（启动验收）由本节的启动器修复覆盖。

## 10. 2026-11-05 复盘（milk-tea-locate，Flash / 49 步 / cancelled）落地记录

来源：`reports/复盘-20261105-milk-tea-locate.html`（本地未入库快照，8 问题 / 4 根因 / 9 改进项，决策列交付时全为「待决策」）；原始轨迹 `traces/milk-tea-locate_FAIL_2026-11-05T15-37-55/`（49 步 / 7m54s / `cancelled`）；`traces/data_engine.db` session `4bcb2cc0-0c67-4a79-8001-3aa24907107e`（739 条 trace，其中 470 条 `type=log`）。状态以本节为准。

**提交状态**：本节 3 项的代码与测试已并入 `1ec5348`（2026-11-05，`feat/new-project`），故按文首口径记 `✅ 已完成`；本台账的登记为随后一笔仅文档提交。`config/artemis.jsonc` 的改动在该运行发生前就存在，与本节无关，未纳入提交。

### 10.1 决策校正（逐帧 + 原始轨迹核对后，含一条用户更正）

| 报告项 / 结论 | 核对结论 | 依据 |
|---|---|---|
| I1「服务点与模型点距离 >300 时记录冲突并保留模型点」 | ❌ **不采纳**：本次 27 次 `target_semantics.locate_anything` 中距离 >300 的 14 次，仅 2 次 `no_effect`（step6 488、step17 452）+ 1 次选错行（step47 536），其余 11 次是正确纠正（搜索按钮 481、筛选 502）。按距离自动回退会把正确纠正退回旧问题 | `traces/data_engine.db`；改形为「记录冲突字段 + 候选 box / 描述唯一性」，见 ④ |
| I3「`press_named_key(BACK)` 直接返回不支持」 | ⚠️ **前提错误，别重复实现**：`artemis/reflex/control.py` 已 raise `ValueError`，`artemis/control/hid.py::press_key` 已转 `incident=unsupported_key`，playbook §1 也已登记。真因是 `AdbActuator.press_key` 丢弃 `go_back()` 的 `bool` 并无条件 `ActionResult.success`——DB 里 4 步结果都是 `Pressed key 'BACK'.` | 见 ① |
| I4「pre/post dhash 相同即 no-op」 | ⚠️ **判据需改形**：整帧 dhash 会漏掉 step17 这类「整帧微变、目标 crop 不变」；现成判据是 `incident=no_effect` + `action_metrics.crop_change`（step6=0.0 / step17=0.009 / step30=0.53 / step45=0.39）。另需 wait/加载白名单（step43 等 3 s 是合法静止）与「帧已变则否决 `crop_change`」（弹层可在别处打开） | 见 ⑤ |
| P4「蓝环是选中标记」/「观察帧去掉蓝环污染」 | ✅ **用户 2026-11-05 更正，硬断言撤回**：蓝环是 AssistiveTouch 鼠标指针，iOS 操作逻辑是先把蓝环移到目标 UI 再点击；`BluePointerDetector` / `check_point` / `travel_verified` 都依赖它，不能从观察链路去掉，也不能禁止描述它 | 真缺口是 `verify_effect` 缺「输入 overlay 不算 UI 变化」的概念：`DEFAULT_MIN_CHANGED_FRACTION=0.01`，而 240×240 crop 里蓝环占 1.03%–1.28%；step6 crop diff 0.0404 → 屏蔽环后 0.0001、step17 0.0074→0.0013。见 ③ |
| 「Flash 不写 `run_outcome`」「scrcpy 失败」当缺陷 | ❌ 不采纳：§6.4 已记 Flash 按设计不写；iOS 无 ADB 导致 scrcpy 失败亦非缺陷 | 不为这两项写代码 |
| 归档自证缺口（复盘外发现） | ✅ 采纳：`Task cancelled` 与两处 LocateAnything 超时（10017 ms / 4003 ms）只存在于 `step_id=None` 的 `type=log` DB 行；归档既无 `status.json` 也无取消原因，`incident` / `action_metrics` 虽在 DB 却未进 `steps.json`。`status.json` 走 `_finalize_tracing`，Flash 同样命中，正是 §6.4 要求「单独确认 Flash 落点」的落点 | 见 ⑥ |

### 10.2 首批落地（3 项）

| 批次项 | 覆盖的报告项 | 内容 | 状态 | 证据（路径 · `1ec5348`） |
|---|---|---|---|---|
| ① `go_back()` 返回值透传 | 11-05 I3 · 11-04 I2 | back/home/enter 分支保留 `bool` 返回值；仅 `back` + `is_ios_device(ctx)` 失败映射 `ActionCode.UNSUPPORTED` / `incident=unsupported_key`，并给出 escape / 左上返回箭头 / home 三条替代路径；HOME/ENTER 与 Android BACK 失败仍是通用 `DEVICE_ERROR`。理由：`IosUvcHidDriver.press_key` 把 `HidControlSink` 的 `ActionResult` 压成 `.ok`，`incident/detail` 已丢，只能在 actuator 边界恢复 | ✅ 已完成 | `artemis/mcp/actuators/adb.py::press_key` · `tests/unit/mcp/test_actuators.py`（+4 例，用真实 `HidControlSink` + 真实 `UnifiedMobileControllerBase`，只 double 固件 `press_named_key`）· TDD RED 3 failed/3 passed → GREEN 25 passed |
| ⑤ Flash 跨步 no-op 守门 | 11-05 I4 · 11-04 I4 | 纯逻辑 `NoOpTracker` 折叠 `status` / `incident` / `crop_change` / pre-post dHash：2 次 warn（换策略提示）、3 次有界中止；`WAIT_ACTIONS` 既不计入也不清除已有停滞；`SAME_SCREEN_MAX_DHASH_DISTANCE=2`。runner 把 `no_op_consecutive` 盖进 step、warn 走临时 tail notice、abort 给 failed 终报 | ✅ 已完成 | 新增 `artemis/agents/flash/no_op.py`、`tests/unit/agents/test_flash_no_op.py`；改 `artemis/agents/flash/runner.py`、`tests/unit/agents/test_flash_runner.py` |
| ⑥ 归档证据链（复盘外发现） | §6 归档自证缺口 | `get_traces_for_session(..., latest_first=True)` 读到 `step_id=None` 日志行并从尾部扫 WARNING；`steps.json` 每行补 `evidence`（`incident` / `action_metrics` / `no_op_consecutive`，兼容 dict 与 Pro 的 list 两种形状）；`write_run_status()` 写 `status.json`（终态 / 取消原因 / 起止 / 时长 / 步数 / WARNING / degradations，全程 best-effort）；`_finalize_tracing` 在 manifest 之后调用（该处在 `finally` 里，`CancelledError` 路径同样走到） | ✅ 已完成 | `artemis/data_engine/storage.py`、`artemis/runtime/trace_export.py`、`third_party/mobile_use/sdk/agent.py`；`tests/unit/data_engine/test_engine.py`（真实 SQL 尾部顺序）、`tests/unit/runtime/test_trace_export.py`、`tests/unit/sdk/test_agent_trace_finalization.py` |

⑥ 先于 ⑤ 落地：⑤ 消费的 `incident` / `action_metrics` 正是 ⑥ 才开始落盘的证据。§9 未枚举 11-04 报告的 I1–I9，故 11-04 I2 / I4 的覆盖关系在此登记（该报告 `reports/复盘-20261104-milk-tea-locate.html` 的决策列仍为「待决策」）。**① 的失败语义随后被 §10.5 取代**：BACK 已升级为可执行手势，不再是 `unsupported_key`；上表保留为 `1ec5348` 当时的历史快照。

### 10.3 验收与真实数据复算

- 定向 6 个测试文件 **96 passed**（含测试改名后的最终版本复跑）；`ruff check` 全过，`ruff format` 只作用于本次改动的文件。`artemis/agents/flash/runner.py:339` 的 format 偏差在 HEAD 里就存在，未顺手改以免混入无关 diff。
- 全量 `uv run pytest tests/unit -q`：**14 failed / 3476 passed / 9 skipped**；14 项与 P0 ① 后基线完全相同（`admin_console/test_model_service` 2、`agents/test_explorer` 9、`agents/test_video_analyzer` 3），无新增回归。
- 仓库质量门 `scripts/quality_ratchet.py` 在**提交前的 HEAD 就已失败**：`broad_exception_handlers 761 > 754`、`type_ignore_comments 20 > 18`（`.quality-baseline.json` 最后更新于 `351ca84` / 2026-09-28）。逐个核对本次 6 个生产文件，两项计数相对 HEAD 增量均为 **0**，故未改基线、未绕过该门禁；如 CI 因它变红，属既有仓库级欠账，与本节三项无关。
- ⑥ 用真实 DB 端到端复算 `write_run_status`：`status=cancelled / steps=49 / duration_s=474 / 6 条 WARNING`，含 `Task cancelled`、两处 LocateAnything 超时、scrcpy 失败、run_identity 未提交路径。此前这些只存在于 DB，归档无法自证。
- ⑤ 的真实效果**如实记录**：4 次 BACK 的 pre/post dHash 距离 = 0/1/0/1，真实画面变化 = 24–32，容差 2 标定正确；**但那 4 次被真实变化隔开，全 49 步最长连续簇只有 2（step 5–6、39–40）⇒ ⑤ 只会 warn 两次，不会中止、救不回 11-05 那次运行**。测试 `test_a_stalled_loop_of_silent_backs_stops_on_the_third_turn` 是假设场景而非回放；原夸大测试名已改。
- 验收中一并修掉：abort 终态说明覆盖已排队的换策略提示；`status.json` 原本按 `ASC LIMIT 500` 只扫最旧日志（15:37 已有 470 条 log，更长运行会丢掉尾部取消 WARNING），改为从尾部读并补 1000 条 log 回归用例。

### 10.4 待决策 / 未落地

| 批次项 / 报告项 | 内容 | 状态 |
|---|---|---|
| ② | LocateAnything 超时/预热统一：`mcp/action_executor.py` 10 s（本次 10017 ms 仍超时）vs `devices/ios_uvc.py` / `perception/uvc.py` / `tools/explorer_tool.py` 默认 4 s；连续 2 次失败触发 60 s cooldown；预热后稳定 830–988 ms | ⏳ 待决策（对应 I2） |
| ③ | 保留蓝环语义的 `verify_effect(..., pointer_point=...)` + `POINTER_RADIUS_PX=20` 膨胀圆掩码，产出 `crop_change_excl_pointer`；配套基线时序对齐（`_absolute_click` 的 `before` 取在 `move_abs()` 之前会混入指针就位）。`append_ios_shortcuts` 固定声明改为「蓝环是鼠标指针、不代表 UI 选中态；选中态只认橙色文字 / `查看(已选N)` 计数 / 勾选框填充」+ 结构化 `pointer_at` | ⏳ 待决策（用户更正后的形态）。影响面：step28/30/45/47 排除环后仍 0.121/0.594/0.548/0.067，判定不翻；只影响 step6/17 这类边界 case，属边界正确性 + 证据可信度，救不回本次任务 |
| ④ | `action_executor.py` 定位冲突字段（`point` vs `model_point`、候选 box、描述唯一性）+ 重复按钮按 OCR 商品名行绑定（step47：服务点 y=500 是蜜桃四季春、模型点 y=648 才是珍珠奶茶，x 都对） | ⏳ 待决策（对应 I1 / I6） |
| I5 / I7 | 任务定义澄清（起送价 / 配送费 / 券后预估哪个算「便宜」、是否允许凑单到起送价、什么算走到支付页、起始页面）；筛选 apply 后校验 chip 与结果是否真变化 | ⏳ 待决策。**§8 I7、11-04 I7、11-05 I5 已三次提出同类项，不要开第四份散文台账**；起送价知识已写在 `skills/ios-taobao/README.md` 但全仓无代码加载，活通道是 `append_ios_shortcuts` |
| I6 | 选规格定位优先点商品名/行（唯一），描述里带商品名 | ⏳ 待决策（与 ④ 合并） |
| I8 / I9 | `manage_app` 后校验前台/页面、任务开始先回首页或清理搜索页（本次继承了上次的「鸡排」状态）；闪购搜索落到盒马店铺列表时先返回首页再搜 | ⏳ 待决策 |
| K1–K3 / D1 | LocateAnything 边界、模型服务冷启动、带选择状态控件校验、定位/重复动作审计工具 | ⏳ 未沉淀 |
| 观察项 | 视觉摘要幻觉（step3 post 明显是 iOS 主屏，摘要写 "Android home screen"）→ 摘要输出不宜直接当状态判据；106 次 LLM 调用 / 854,569 prompt tokens / 80.3% 命中，省时关键是减少步数而非优化抓帧 | 记录，未落地 |

### 10.5 追加（同日）：iOS BACK 从「拒绝键」升级为左边缘右滑手势

用户更正 / 新需求：「back 可以通过鼠标放在左边向右侧滑动来实现，补齐 iOS 这个操作能力」。① 只做到**不撒谎**（把静默失败报成 `unsupported_key`），并未补齐能力；本节把 BACK 做成真动作，并**取代 10.2 ① 的失败语义**。状态：`已实现·已真机验证·待提交`（真机证据见下，代码尚未入库）。

| 落点 | 内容 |
|---|---|
| `artemis/control/hid.py` | 新增 `BACK_SWIPE_END_RATIO=0.75` / `BACK_SWIPE_Y_RATIO=0.5` / `BACK_SWIPE_DURATION_MS=500`；`go_back()` 从物理左边缘 `x=0, y=0.5h` 起手向右拖过 1/3 宽度完成阈值；抽出 `_drag()` 与 `swipe()` 共用按下 / 分段 / 松开；`_place_for_drag(..., y=...)` 让边缘手势绕过「安全锚点」规则（其它拖动仍避边缘）；`frame_size` 未知直接 `incident=swipe_failed` 拒绝盲发 |
| `artemis/drivers/ios/ios_uvc_hid_driver.py` | `press_key("back")` 大小写 / 空白不敏感，绕过 HID 键盘直接派发 `sink.go_back()`；其余按键仍走 `sink.press_key()`；无 `go_back` 的 sink 保留旧回退 |
| `artemis/mcp/actuators/adb.py` | ① 的 `bool` 返回值透传保留；成功文案改为 `Went back with the iOS left-edge swipe gesture.`（不再说 `Pressed key`）；失败改为 `DEVICE_ERROR` + escape / 返回箭头 / home 三条替代路径、`incident=None`（能力已存在，不再是 `UNSUPPORTED`） |
| `artemis/agents/ios_shortcuts.py` · `docs/ios-rig-playbook.md` | 活提示词与 canonical 手册同步：BACK 是左边缘手势、不是键盘命令；新增决策规则 8；playbook §1 / §2 / §2.5 三处修正；`tests/unit/test_ios_rig_playbook.py` 同时钉住代码常量与两个活通道，防止只写散文 |

**验收**：定向 4 文件 RED `12 failed / 69 passed` → GREEN **81 passed**；全量 `uv run pytest tests/unit -q` = **14 failed / 3487 passed / 9 skipped**，14 项与 10.3 基线逐项相同、无新增回归（仍由 `config/artemis.jsonc` 既有改动引起：`provider` 被本地改成 `openai`，而 `test_model_service` 断言 `google`）；`ruff check` 全过，`ruff format --check` 仅 `tests/unit/drivers/test_ios_uvc_hid_driver.py:294` 的 HEAD 既有偏差未顺手改动。质量门两项计数相对 HEAD 增量仍为 0（`_drag` 的两个 `except Exception` 由 `swipe` 中原有两个平移而来）。

**真机证据（2026-11-05 22:46）**：`traces/ios-back-gesture_PASS_2026-11-05T22-46-02`（session `27e9ccc3-5043-4e28-a50a-a3a905bd8c75`，7 步 / `53.379s` / `completed` / 2 WARNING / 0 degradations）。step 6 `action_taken={"action":"press_key","args":{"key":"BACK"}}`，`last_execution_result={"status":"dispatched","result":"Went back with the iOS left-edge swipe gesture."}`；截图「通用」子页 → 「设置」主页，pre/post dHash `696d55f25ac87e78 → 6971747262747265`。固件日志 `amove 0 500` OK → `mswipe 337 0 500` OK（819ms），帧 449×974：`337 = round(449×0.75)`、`500ms` 与 `BACK_SWIPE_END_RATIO` / `BACK_SWIPE_DURATION_MS` 完全对上。全 session `unsupported_key` / `swipe_failed` / `Pressed key 'BACK'` 旧失败标记计数 = 0。**这是未提交工作树上的验证**（run identity WARNING：23 个未提交路径 / revision `23a927a` … exists in no commit），不是已发布 commit 的验证；剩余置信缺口是 1/1 成功、未做 10 次重复。本场顺带反证 ⑤/⑥：step2 `evidence.incident=pointer_static` / `no_op_consecutive=1`；step5 `action_metrics.crop_change=0.2880`；`status.json.warnings` 正是 ⑥ 的 `get_traces_for_session(..., latest_first=True)` 从 `step_id=None` 的 `type=log` 行扫出来的两条。step2 的 `pointer_static` 是 §9 已登记的蓝环检测假阳性（静止幻影守卫按设计拦下、未点击，run 随后自行恢复），不新增代码。

环境备注：根目录 10 个 4 字节、内容为 `blat` 的探针残留（`1vkf_dgm`、`4l2_qjgg`、`63ygnb24`、`cs07j09y`、`em_nw6pk`、`epqcwxa1`、`evofy2cm`、`k6ea2xp9`、`xrw87kg5`、`y4zxwbul`）是 Security Center 间歇性拦截 TEMP 时 Python `tempfile` 写探针产生的，非业务文件，**未清理**（destructive 操作待确认）；未通过改 `TMPDIR` 等方式绕过该限制。

### 10.6 追加（同日）：iOS 平台不再尝试 scrcpy 录屏

来源：10.5 真机轨迹里的两条 WARNING 之一（`scrcpy failed to start … Could not find any ADB device`）。iOS rig 走 UVC + ESP32 HID，本就没有 ADB，`start_video_recording()` 不该为它起 scrcpy 子进程。

| 落点 | 内容 |
|---|---|
| `artemis/controllers/unified_controller.py` | `start_video_recording()` 在 `device_id` 之后先判 `mobile_platform == "ios"`，直接返回 `VideoRecordingResult(success=False, message="iOS is reached over UVC + HID, not ADB; scrcpy recording is unavailable")`；不再进入 mock/ADB 分支，也不会 spawn 子进程 |
| `tests/unit/test_unified_controller_video.py` | 新增 `test_unified_controller_skips_scrcpy_on_ios`：非 mock driver + iOS 平台，断言不 spawn `asyncio.create_subprocess_exec`、返回失败信息、无活动 session |

**验收**：`tests/unit/test_unified_controller_video.py` **23 passed**（新增 1 例）。

## 11. 2026-11-06 轨迹复核（ios-back-gesture step 2 的 tap 失败）落地记录

来源：**没有 HTML 复盘**；原始轨迹 `traces/ios-back-gesture_PASS_2026-11-05T22-46-02/`（7 步 / completed / 2 WARNING）与 `traces/data_engine.db` session `27e9ccc3-5043-4e28-a50a-a3a905bd8c75`。复核对象是 §10.5 真机验证里被一句“不新增代码”带过的 step 2。本节与 §7–§10 一样不在文首 16 项算术内（文首只统计 10-09 两份）。

### 11.1 发现（推翻 §10.5 末句）

| 事实 | 证据 |
|---|---|
| step 2 的 `Tap failed at (190, 2169) · incident=pointer_static` 不是“蓝环检测假阳性”，而是 **harness 自己换了屏幕** | 固件日志 22:46:14.870 `usb` → **14.914 `keymod 8 11`（Cmd+H）** → 15.755 `amove 0 0`，正是 `PointerSession.connect()` 的三连；目标绝对移动 16.634、四次 `move` 17.4–18.4、step 记录 20.103，主屏 post 帧 19.226 —— 换屏发生在报错前约 5 s，且全程没有 `aclick` |
| 主屏上**没有指针被画出来** | 归档帧实测：目标点 (79,880) 与左上角 (0,0) 都没有 AssistiveTouch 蓝环；全帧把 `min_confidence` 放宽到 0.15，检测器仍只返回主屏 DeepSeek 图标 `(0.618, 0.487) confidence 0.745` |
| 四个坐标系混在同一份 metrics | `target_x/y` 设备像素 (190,2169)、`frame_x/y` 帧像素 (79,880)、`pointer_x/y` 千分比 (618.04,486.65)、`error_px` 帧像素 (451.93)；报错文案印的是第一组 |
| 模型的事后解释也错 | step 7 终报写“因『通用』被底部搜索栏遮挡，先上滑列表”；遮挡解释不了屏幕为什么变主屏 |

### 11.2 落地

| 项 | 内容 | 状态 | 证据 |
|---|---|---|---|
| 1 | **连接前移到首次观测之前**：`IOSUvcHidDriver.snapshot_frame() → _prepare_pointer()`（一次性、best-effort、`asyncio.to_thread`，失败只告警不挡帧）；`driver.connect()` 改为调用指针会话自己的 connect 仪式（preflight → Cmd+H → home），不再只手 home | ✅ 已实现 | `artemis/drivers/ios/ios_uvc_hid_driver.py`；`tests/unit/drivers/test_ios_uvc_hid_driver.py::test_the_first_observation_prepares_the_pointer_before_it_reads_the_frame`、`::test_driver_connect_runs_the_pointer_sessions_own_connect`、`::test_a_failed_pointer_prep_still_yields_the_frame` |
| 2 | **tap 内仍发生连接时的守卫**：抓连接前后两帧，变了就报 `screen_changed` 并**不点击**、不发任何 move（`SessionTapController._connect_pointer`，`tap()` 与 `travel_verified()` 共用） | ✅ 已实现 | `artemis/reflex/mouse.py`；`tests/unit/reflex/test_pointer_session.py::test_a_lazy_connect_that_changed_the_screen_refuses_instead_of_clicking`、`::test_a_lazy_connect_that_left_the_screen_alone_still_taps`、`::test_travel_verified_refuses_when_the_lazy_connect_changed_the_screen` |
| 3 | **幻影分类**：首次观测就落在运动走廊之外、之后又不动 → `pointer_missing`（这屏没有指针）；跟了一段才停 → 仍 `pointer_static` | ✅ 已实现 | `reflex/mouse.py::_verified_tap`；`::test_a_static_decoy_off_the_motion_path_is_reported_as_pointer_missing`、`::test_a_pointer_that_tracks_then_freezes_is_still_pointer_static` |
| 4 | `screen_changed` 接入 `incident → Validator category → Operator 提示` 通道（提示明确写“按当前截图重新选目标，别重试同一坐标”） | ✅ 已实现 | `artemis/agents/validator/categories.py`、`validator/action_execution.py`、`operator/prompts.py`、`mcp/action_types.py`；`tests/unit/agents/test_validator.py`、`test_execution_incident_prompt.py`（新增 `screen_changed` 参数化用例） |
| 5 | playbook 同步：§1 两条症状、§2.5 回主屏备注、§4 incidents | ✅ 已实现 | `docs/ios-rig-playbook.md`；`tests/unit/test_ios_rig_playbook.py` **9 passed** |

**验收**：定向 `tests/unit/reflex/test_pointer_session.py` + `tests/unit/drivers/test_ios_uvc_hid_driver.py` = **70 passed**（改动前 63）；全量 `uv run pytest tests/unit -q` = **14 failed / 3497 passed / 9 skipped**，14 项与 §10.3 基线逐项相同（`admin_console` 2、`agents/test_explorer` 9、`agents/test_video_analyzer` 3），无新增回归。

**缺口（未做，不允许当成已验收）**：

1. **无真机验证**：当前机器没有 `/dev/cu.usbmodem*`，`artemis ios-smoke` 四段没跑。以上只是单测 + 归档帧复算，状态记 `已实现` 而非 `已完成`。
2. 真机上“首次观测先 Cmd+H、模型第一屏就是主屏”这条路径未复跑；“连接后屏幕未变 → 正常点击”的真机分支同样未验。
3. `SessionTapController.travel()`（返回 float 的旧 API）仍是懒连接、无 `screen_changed` 守卫；只有 `tap()` / `travel_verified()` 做了。
4. §11.1 的 metrics 四坐标系口径缺陷未修（只登记，未改代码）。

## 12. 2026-11-06 换机适配（自动裁剪 + 阈值按帧宽缩放）落地记录

来源：§11 之后的追问「换机型能不能自动适配」。结论是**能力层自动、标定层不自动**；本节落地其中代价最低的两步（原答案里的第 1、3 步），把“换一台 iPhone 不改代码”变成可成立。

### 12.1 落地

| 项 | 内容 | 状态 | 证据 |
|---|---|---|---|
| 1 | **裁剪自动测量**：未显式设置 `ARTEMIS_UVC_CROP` 时，用一次原生抓帧求手机矩形（黑边裁剪 + 竖屏比例校验），`dataclasses.replace` 换掉 `uvc_crop` 后 `frame_size` 随之重算；显式值永不覆盖；stream 模式不测量（会多开一个一次性 ffmpeg） | ✅ 已实现 | `artemis/perception/frame_bounds.py`（`detect_content_box` / `frame_aspect_mismatch`）、`artemis/drivers/ios/crop.py`（`detect_uvc_crop`，失败只回 reason 不抛）、`artemis/drivers/factory.py`、`artemis/drivers/ios/config.py`（`uvc_crop_explicit`）· `tests/unit/perception/test_frame_bounds.py`、`tests/unit/drivers/test_ios_crop.py`、`tests/unit/drivers/test_ios_runtime_config.py`、`tests/unit/drivers/test_ios_driver_factory.py` |
| 2 | **smoke 新增 `frame_fit` 阶段**：帧宽高比 vs 配置屏幕比例，偏差 >8% 直接红并提示设 `ARTEMIS_UVC_CROP`（本机实测 2.4%，属采集卡机内缩放非等比） | ✅ 已实现 | `artemis/drivers/ios/smoke.py::FRAME_FIT_TOLERANCE` · `tests/unit/drivers/test_ios_smoke.py::test_the_frame_must_fit_the_configured_screen`、`::test_a_crop_that_does_not_frame_the_screen_stops_the_rig` |
| 3 | **像素阈值改比例**：`REFERENCE_FRAME_WIDTH=449` + `frame_scale` / `pointer_radius_px`；点击容差默认 `8px × scale`（显式值不动）、corridor 半径 `24 × scale`、蓝环 `BluePointerDetector.scaled_for(frame_size)`（面积按 scale²）；会话构建处使用缩放后的 detector | ✅ 已实现 | `artemis/reflex/vision.py`、`artemis/reflex/mouse.py::DEFAULT_TAP_TOLERANCE_PX`、`artemis/devices/ios_uvc.py` · `tests/unit/reflex/test_vision_pointer.py`（半径/阈值/3× 环检出）、`tests/unit/reflex/test_pointer_session.py::test_the_click_tolerance_scales_with_the_frame_width` |

playbook 同步：§1 新增“换手机后整体偏移”症状行、§2 记阈值按帧宽缩放、§4 记 `frame_fit`、§7 更新 `ARTEMIS_UVC_CROP` 语义。

**验收**：定向 `tests/unit/reflex` + `tests/unit/perception` + `tests/unit/drivers` = **662 passed**；全量 `uv run pytest tests/unit -q` = **14 failed / 3523 passed / 9 skipped**（14 项为 §10.3 既有基线，本次新增 26 个用例）；`ruff check` 全过、`ruff format` 只作用于改动文件；`scripts/quality_ratchet.py` 计数 **773 / 20**，与 HEAD 相同（基线 754 / 18 是既有欠账，本次增量 0）。

**缺口（未做）**：

1. **无真机验证**：本机没有 `/dev/cu.usbmodem*`，自动裁剪只在合成帧上验过。首次接板要看日志 `UV C crop measured from a frame: (...) (449x974 inside 1920x1080)` 是否与手工常量一致。
2. stream 模式不测量（见上）；要测量必须 `ARTEMIS_IOS_CAPTURE=frame`。
3. 8% 是经验容忍带；本机 2.4% 通过，未在第二台手机/第二张卡上验证。
4. **iOS 屏幕尺寸仍只来自配置**（`ARTEMIS_IOS_SCREEN_SIZE`）：上一轮分析里的“用帧比例交叉验证屏幕尺寸”未做，写错仍会整体偏移且无自检。
5. `MouseController`（bench 旧路径）的 8 px 容差没有跟着缩放。
6. Android 侧的 1080×2400 兜底（`mcp/adb_server.py:181`）未改：helper 首次失败时仍会按猜的尺寸点一次。

## 13. 2026-11-06 复盘（milk-cha 珍珠奶茶闪购，取消）落地记录

来源：`reports/复盘-20261106-milk-cha.html`（44 条时间线 / 9 个问题 / 6 类根因 / 11 个改进项，决策列交付时全为「待决策」）。原始轨迹 `traces/milk-cha_FAIL_2026-11-06T13-55-08/`（58 步 / 518.9 s / `cancelled`）与 `traces/data_engine.db` session `c95e2042-317d-46b6-8f88-e2e6a7c593c0`（871 条 trace、14 条 LocateAnything 指针检测、210 条固件命令）。状态以本节为准。

**一句话**：走到了支付页（¥11.60）后卡在面容 ID 被用户取消；前 4 分钟被「base 模型的 LA 被接成主指针检测器」「每次点类动作的目标被 LA 改写（28/28 次，最大 260/1000）」「`manage_app` 把退回主屏当成打开成功」三件事吃光。

| 报告项 | 内容 | 状态 |
|---|---|---|
| I1 | LA 接入前验模型身份：带已知蓝环的探针图命中才算 pointer 模型，否则该 URL 只做目标定位、**不进指针检测链** | ⏳ 待决策 |
| I2 | 指针检测一致性门：连续两次观测一致才允许点击；LA 与环检测冲突时以环为准并记 `pointer_conflict` | ⏳ 待决策 |
| I3 | 目标重写护栏：距离 >250 千分点或描述不唯一时拒绝改写，记 `locate_rejected` | ⏳ 待决策 |
| I4 | 改写结果对模型可见：`Tapped at [x,y]（目标由定位服务从 [a,b] 调整，Δ…）`，并入 step 摘要 | ⏳ 待决策 |
| I5 | `manage_app` 用前台身份判成功（Spotlight 消失 + 目标 App 可见特征），失败返回 `launch_not_verified` | ⏳ 待决策 |
| I6 | 比价阶段收敛：滑动 3 次必须提交候选，已扫店铺写成结构化候选进上下文 | ⏳ 待决策 |
| I7 | `swipe` 距离可预测：方向键与 drag 二选一，实际滚动量进 metrics（现状「先两次方向键，没动才 drag」） | ⏳ 待决策 |
| I8 | `no_effect` 加加载态白名单：空白/骨架屏先等稳定帧（≤3 s），再判无效点击 | ⏳ 待决策 |
| I9 | 支付/生物识别前置条件：任务声明「需要人在场」，结算前停并请求确认，无人时以 `blocked_on_biometric` 结束 | ⏳ 待决策 |
| I10 | 比价类目标模板（**第四次提出**：§8 I7、11-04 I7、11-05 I5）：写明券后/配送费/起送/凑单与比较键；与既有三条合并为一条 | ⏳ 待决策 |
| I11 | 自动裁剪接受「无字母框」全帧（当前竖屏比例校验会拒绝 1920×1080 全帧），日志区分「没测到」与「测到但不合理」 | ⏳ 待决策 |
| K1–K5 | 沉淀候选（LA 端口=模型身份 / 组合检测器取第一个非空 / 启动器假成功 / 比价收敛 / 支付需人在场） | ⏳ 未沉淀 |

**本场与既有台账的关系**：I11 是 §12 缺口 1 的直接证据（当日新功能首次真机试跑即失败，降级到配置值后无影响）；I10 与 §8 I7、§10.4 I5/I7 是同一项，不得再开新条目；报告里「指针失败=Cmd+H」的假设已被证伪（Cmd+H 在首帧前完成，§11 的修复生效），该假设没有进台账。

### 13.1 追加（同日）：Stage A —— 点击只走绝对路径

来源：§13 复盘之后对「amove/aclick 能不能替掉 move/click」的评估（数据：8 场 iOS 运行里，用过相对 `move` 的 6 场共 7 次 `pointer_*` 事故；零相对 move 的 2 场 0 次）。决定只做 Stage A：**把点击路径与指针检测器解耦**，相对机制保留为兼容/bench 路径，暂不删除。

| 落点 | 内容 |
|---|---|
| `artemis/reflex/mouse.py::SessionTapController.tap` | 绝对能力可用时只走 `_tap_absolutely()`；不可用时才进兼容路径（`_verified_tap` 需 detector，或 `_tap_on_belief` 旧死推）。`_absolute_ready()` 从「探针结果」改成「能力判断」（只问控制层有没有 `mouse_move_abs`/`mouse_click_abs`） |
| 同文件 `_tap_absolutely` | 一次 `amove`+`aclick`+目标 crop 验证；`amove/aclick` 被拒（抛异常）时重试 1 次，仍拒 → `incident=absolute_unavailable`（文案带固件升级与 `artemis ios-smoke` 提示）。`no_effect` 不重试（避免双击） |
| 同文件 `_absolute_click` / `_verified_tap` | 删掉探针簿记（`_absolute_supported` / `_absolute_failures` / `probe_pending` 全部移除）与 `_verified_tap` 内的绝对预移；`_click_and_verify` 只发相对 `click`（绝对点击已不在该路径） |
| `artemis/reflex/pointer_control.py` | **skills 手势也统一到绝对**：tap 走控制器绝对路径；swipe 先用 `move_abs` 落到起点、再用控制层 `swipe_mouse`（固件 `mswipe`）拖，拖完 `session.observe(终点)`；相对 `travel` + 分段 `move` 只剩兼容分支（无 `mouse_move_abs` 的控制层） |
| `docs/ios-rig-playbook.md` §3.2 | 改写为「点击只走绝对路径」，并新增一条未验证交互：skills 相对 `travel` 之后的首次绝对点击可能被 iOS 丢弃（5/5 现象），需真机 10 次实验确认 |

**验收**：`tests/unit/reflex/{test_pointer_session,test_pointer_control,test_mouse_controller,test_motion}.py` = **71 passed**（新增 3 例 + 改写 1 例：`test_a_tap_never_consults_the_pointer_detector`、`test_two_rejected_absolute_reports_are_named_absolute_unavailable`、`test_an_ignored_absolute_move_reports_no_effect_instead_of_falling_back`、`test_a_sink_without_absolute_reports_keeps_the_pointer_loop`）；`tests/unit/{reflex,perception,drivers}` = **665 passed**；全量 `uv run pytest tests/unit -q` = **14 failed / 3526 passed / 9 skipped**（14 项为既有基线）；`ruff check`/`format` 干净；`quality_ratchet` 仍 773 / 20（增量 0）。

**它解决了什么**：§13 的 R1/P1 在**点击路径上**被剪断 —— 检测器再怎么错，也不会让点击被拒或让首次点击耗 25.7 s；这类失败现在表现为一次明确的 `absolute_unavailable`（能力缺失）或 `no_effect`（点了没变化）。

**它没解决什么（仍待决策/待验证）**：

1. **I1/I2 仍待决策**：LA 仍是 base 模型且仍被接在 detector 链首位 —— 它继续影响 `ios-smoke` 的 pointer 阶段、`travel_verified`、以及**目标定位**（P2，28/28 次改写）。Stage A 只让它不再是点击的前置条件。
2. **无真机**：本机没有 `/dev/cu.usbmodem*`，改动只有单测；`absolute_unavailable` 分支也无法在旧固件上验证。
3. **相对→绝对的丢弃风险**（playbook 条目）：skills 的 swipe 已改绝对，所以 skill 手势不再制造相对位移；剩余来源是 `ios-calibrate`（相对探针）与兼容分支。待真机 10 次实验：相对移动后紧接 `amove`+`aclick`，若出现 `no_effect` 就在 `move_abs` 前补 prime 报文。
4. **Stage B 未做**：`_verified_tap` / `MotionCalibration` / 三个检测器 / `PointerTracker` / `MouseController` 仍在（约 600+ 行），删除条件见 §13 评估：10 场真机零 pointer 事故、固件能报绝对能力、AirPlay/camera 组合决策 —— 其中「skills 拖拽改绝对」已完成（见上表 `pointer_control.py` 一行）。

### 13.2 追加（同日）：让 manage_app 优先被调用（提示词 + 工具描述）

背景：§13 之后追问「为什么 manage_app 没被优先采用」。证据：8 场 iOS 运行里 6 场首步就是 `manage_app`；两个例外（11-05 15:18、本场）的思考文里都是同一句「桌面没有淘宝图标 → 先用 Spotlight 搜索」。本场两次调用（step 5 / 35）都是**假成功**（返回 `Opened`、post 帧是主屏），所以模型第二次干脆回去手搓。

| 落点 | 内容 |
|---|---|
| `artemis/agents/flash/flash_runner.md` 规则 4 | 改成**排他**：禁止自己 `Cmd+Space`+输入+Enter、禁止找图标/滑屏；说明 `manage_app` 会清旧查询、收浮层、报屏幕；失败时先读消息与当前屏，再退回屏幕图标或 Siri 建议 |
| `artemis/agents/ios_shortcuts.py` | 能力清单里 `Cmd+Space Spotlight` 标注为「仅 App 内搜索框」；规则 1 改成「launch/reset 只用 manage_app」，ASCII/pinyin 降为脚注 |
| `artemis/mcp/action_specs.py` | operator 与 wire 描述改成**讲收益**（驱动 Spotlight、清旧查询、开首条结果、收浮层、报屏幕）并显式禁止手搓；pinyin/ASCII 作为脚注保留 |
| `tests/fixtures/action_surfaces/*.json` | 三个 pinned schema 同步重新生成（diff 只有 manage_app 的 3 行描述） |

**验收**：定向 `test_prompt_assembly`、`test_ios_shortcuts_prompt`、`test_action_specs`、`test_ios_rig_playbook`、`test_flash_runner` = **71 passed**（新增 3 例：`test_flash_app_launching_forbids_a_hand_rolled_spotlight_launch`、`test_the_spotlight_shortcut_is_annotated_as_in_app_search_only`、`test_manage_app_declaration_sells_the_launch_not_the_keyboard`）。

**缺口**：

1. **判据没改**：`manage_app` 仍按「整帧是否变化」判成功，从 Spotlight 里调用仍会假成功（§13 的 I5 待决策）。提示词只能减少"手搓"，不能纠正"Opened 但没开"。
2. **无真机/无真跑**：收益只能等下一条 iOS 运行的首步动作来验证（期望 `manage_app` 先于 `press_key(SEARCH)`）。
3. **只是提示词层约束**：没有工具层拦截（例如检测到 `press_key(SEARCH)` 后紧跟 `input_text`+`enter` 时给出提示），模型仍可能违背。

### 13.3 追加（同日）：LocateAnything 的 P0（预热 / 退避 / 未校验可见）

背景：15:58 那场（session `99d52e2c`，11 步 / 93 s，用户取消）的失败链——15:59:17 与 15:59:32 两次 `TimeoutError`（1 万毫秒，冷启动）→ 回退模型坐标 → 两次失败触发**固定 60 s 冷却**（到 16:00:32，而 run 16:00:26 就结束了）→ 后 5 次点击全部未经定位校验，模型连点到账号页 / 选择收货地址 / 错误的 tab。事后实测服务：进程存活 19 h，热 1.35 s、冷 3.6 s（14:04 曾测到冷启 25.5 s）。

| 落点 | 内容 |
|---|---|
| `artemis/reflex/locate_anything.py` | 新增 `warm_up()`（自带 ≥30 s 预算、失败只返回 False、**不计入冷却**）与 `warm_up_locate_anything(url)`（每 URL 每进程一次、daemon 线程）；冷却从"固定 60 s"改成"基础 **4 s** × 2^(n-2)，上限 60 s"，成功即清零 |
| `artemis/devices/ios_uvc.py` | 构建 session 时（LA 已配置）就地触发后台预热 |
| `artemis/mcp/action_executor.py` | 目标未被定位校验时，把提示写进**模型看到的文案**：`Target was NOT verified by the locator (…); the coordinates are your own estimate — confirm on screen before the next step.`，并写 `metadata["target_unverified"]` |
| `artemis/agents/flash/runner.py` | step 记录新增 `target_unverified` 字段（归档可查） |

**验收**：`tests/unit/reflex/test_locate_anything.py` **6 passed**（新增 `test_a_warm_up_primes_the_service_with_a_budget_of_its_own`、`test_a_failed_warm_up_is_swallowed_not_counted`、`test_repeated_failures_back_off_instead_of_disabling_the_run`）；`tests/unit/mcp/test_action_executor_locate.py` **4 passed**（新增 `test_a_timed_out_target_is_reported_to_the_model_as_unverified`）；`tests/unit/devices/test_ios_uvc_session.py` **11 passed**（新增预热接线用例）；`tests/unit/{reflex,mcp,devices,agents}` = **1324 passed / 14 failed**（14 项为既有基线）；`ruff check`/`format` 干净；`quality_ratchet` 仍 **773 / 20**（增量 0）。

**缺口**：

1. **无真机**：预热/退避只有单测。下一次 iOS 运行要看两样东西：日志 `LocateAnything warm-up primed <url> in N ms`，以及首个带描述的点击是否还有 `TimeoutError`。
2. **localhost 仍走 macOS 系统代理**：7861 实测返回 `502` 而不是 refused，会给预热/定位加一层延迟并掩盖"服务没起"。客户端直连（`ProxyHandler({})` 或 no-proxy 白名单）未做。
3. **冷启动仍可能吃掉首击**：预热是并行的、不阻塞；点击路径预算仍是 10 s（"首调用 30 s"未做）。当前策略是"首击照点，但标记未校验"。
4. `ask_explorer` 与执行器仍各持一个 detector 实例，冷却状态不共享（15:59:40 explorer 成功、执行器仍在冷却）。

## 14. 2026-11-18 复盘（macOS-Pro携程乌鲁木齐）落地记录

来源：`reports/复盘-20261118-macOS-Pro携程乌鲁木齐.html`（18 条时间线 / 6 个问题 / 6 类根因 / 7 个改进项，决策列交付时全为「待决策」）。原始轨迹 `traces/87c3cf4f-b9d7-47c6-abae-2522e721a89d_FAIL_2026-11-18T11-54-21/`（14 步 / 391.4 s / `failed`）与 `traces/data_engine.db` session `87c3cf4f-b9d7-47c6-abae-2522e721a89d`（873 条事件、58 次 LLM 调用 / 525,128 prompt tokens）。状态以本节为准。

**一句话**：Pro（默认 profile）在 macOS 上跑 14 步、10 个设备动作全失败——根因是 2026-11-12 `16f9568` 把 `get_action_session` 别名成 `get_action_service` 后，Validator 仍在调 `session.call()` / `session.screenshot_b64()`，而单测用 `FakeActionSession` 把旧契约锁住了。

| 报告项 | 内容 | 状态 |
|---|---|---|
| I1 | Validator 改用 `ActionService.execute(...)`，并用真实 `ActionService` 替换替身 | ✅ 已完成：ADR-017；`agents/validator/{action_execution,execution_loop,precondition_*,validator}.py`、`actions/{session,names}.py`；`tests/unit/contracts/test_action_binding_contract.py`(5)；Pro 真机 macOS `8108773c-b3d7-4aae-ba28-cec5548f900c`（`completed`，pixel 校验 SUCCESS）。iOS/Android Pro 回归待机台 |
| I2 | Pro/诊断工具加能力门控：`supports_shell=False` 或 `supports_ui_tree=False` 时 `read_logs/search_logs/get_ui_hierarchy/scrcpy` 直接返回 `unsupported`，不消耗 LLM 轮次 | ⏳ 待决策 |
| I3 | 像素前置校验改用 ObservationPort/session.snapshot；不可用时记 `precheck_unavailable` 并**默认拒绝**，不再静默 bypass | ⏳ 待决策 |
| I4 | 启动前帧健康探测 + 运行中连续黑帧先唤醒再判定，而不是直接 failed | ⏳ 待决策 |
| I5 | Pro 守则：`wait_for_delay` 成功不代表动作通道可用，探测必须用真实设备动作；同一目标同一错误连续 2 次强制换路径 | ⏳ 待决策 |
| I6 | Pro 观测的 OCR 接到 session 的 OCR 引擎，或明确提示「该目标只有截图」 | ⏳ 待决策 |
| I7 | 修 trace 归档 `could not copy note …`（3 个 note 未进归档） | ⏳ 待决策 |
| I8 | 新鲜度预算收敛：`observation_clock.warn_after_seconds()` 也读机台预算（或共享 `ARTEMIS_MAX_OBSERVATION_AGE_S`），启动日志打印实际生效值 | ⏳ 待决策 |
| K1–K3 | 沉淀候选（alias 换实现的检查清单 / 非 ADB 目标的 Pro 工具矩阵 / 通道恢复判别脚本） | ⏳ 未沉淀 |

**与既有台账的关系**：I2 与 §13 的「Pro 侧工具假设」同源，但本节证据是 macOS 目标（`device.shell` 为 None），不重复计为 11-06 那条；I3 是 §13 I8「`no_effect` 加载态白名单」的邻域但不同层（前置校验 bypass），保留为独立项。

### 14.1 追加（同日）：门禁补强 G1–G3（ADR-017 PR-3）

| 报告项 | 内容 | 状态 |
|---|---|---|
| G1 | `pyright-core.json` 接缝文件保护集（13 → 26 文件）+ `scripts/pyright_ratchet.py` 逐文件冻结错误数，CI/`make typecheck` 切换；裸 pyright 不再作为门禁 | ✅ 已完成（基线 20 errors / 7 files；已自证"回退 `call` 即红"） |
| G2 | `tests/unit/contracts/test_port_binding_matrix.py`：每个 Port 必须登记真实实现 + 契约测试 | ✅ 已完成（13 条） |
| G3 | `tests/unit/architecture/test_no_alias_reexport.py`：别名必须带 `# alias:`/`# deprecated: (ADR)` | ✅ 已完成（4 条；已自证"删标记即红"） |
| G4 | `status.json` 的 `failure_counts` 与 `capability_degraded` 联动 | ✅ 已完成（3 个 kind + `failure_counts`；bypass≥1 或 action_failed≥3 置位；测试 +8） |
| G5 | 真机矩阵 + `preflight` 默认 profile 时效检查 | ⏳ 待决策 |

## 15. 2026-11-18 复盘（携程扫价第二轮失败）落地记录

来源：`reports/复盘-20261118-携程扫价第二轮失败.html`（20 条时间线 / 8 个问题 / 6 类根因 / 9 个改进项，决策列交付时除 I1 外全为「待决策」）。原始轨迹 `traces/fb642efb-7ede-45df-8d1b-b7f5c64960e8_FAIL_2026-11-18T16-47-34/`（18 步 / 586.6 s / `cancelled`）与 `traces/data_engine.db` session `fb642efb-7ede-45df-8d1b-b7f5c64960e8`（action 38 / tool 62 / log 641 / llm_call 111 条）。状态以本节为准。

**一句话**：Pro 的动作入口修好后第一次真机跑，swipe 因 `to_canonical_call` 丢弃 `target_description` 100% 失败（与 `026cd6a` 同日引入、被 R1 掩盖），模型连续 5 次同错后改用 `javascript:` 兜底，操作人取消。

| 报告项 | 内容 | 状态 |
|---|---|---|
| I1 | swipe 分支补 `_with_description`；方向 swipe 改走 `direction` 分支（不再被当成坐标 swipe） | ✅ 已完成：`artemis/actions/names.py`、`tests/unit/mcp/test_action_names.py`、`tests/unit/contracts/test_action_parameter_contract.py` |
| I2 | 参数契约矩阵测试（canonical 产物 vs device_actions 必需参数） | ✅ 已完成：`tests/unit/contracts/test_action_parameter_contract.py`（13 个动词 + 1 条反向自证；写出后先红了 2 条：方向 swipe、索引 tap 不适用） |
| I3 | `no_effect` 分级（无变化≠失败），需先写 ADR | ⏳ 待决策 |
| I4 | 新鲜度预算单一来源 | ✅ 已完成：`artemis/runtime/observation_clock.py` 的 `warn_after_seconds()` 回落到 `safety.flash.max_observation_age_s()`；`tests/unit/runtime/test_observation_clock.py`（+4）；真机 `349047e6-f6c1-43b5-afd1-aa80d32401c4`：stale 告警 4 → **0**，`failure_counts {}`、`completed` |
| I5 | 同错 2 次强制换路径（复现 §14 I5） | ⏳ 待决策 |
| I6 | 输入/打开链接的 scheme 白名单（拒绝 `javascript:`/`data:`/`file:`） | ⏳ 待决策 |
| I7 | `compress_history` single-flight（本轮 5 次并发、累计 918 s） | ⏳ 待决策 |
| I8 | 低置信 bypass 也记 `PRECHECK_BYPASSED`（G4 缺口） | ⏳ 待决策 |
| I9 | tap 子步骤计时 | ✅ 已完成（代码+单测）：`artemis/actions/device_actions.py` 的 `_timed()` 三段计时 → `metadata.action_timings` + `[action] timings:` 日志；`tests/unit/actions/test_action_timings.py`(3)。**真机数值未取到**（目标机息屏） |
| I10 | 桌面滚动改走滚轮（`ScrollModel` + 固件 `wheel` 命令 + 驱动分派，ADR-018） | ✅ 已完成：`docs/adr/ADR-018-desktop-scroll-means.md`、`artemis/devices/uvc_hid.py`、`artemis/drivers/uvc_hid.py`、`artemis/control/hid.py`、`firmware/esp32-hid/main/{hid_mouse_kb.c,cmd.c}`、`tests/unit/drivers/test_uvc_hid_scroll.py`；真机已校准：一 tick 一报告；`px_per_tick=80`（`wheel 5` ≈ 一屏）；滚轮前先 `amove` 到手势起点；正 tick = 向下 |
| K1–K2 | 沉淀候选（契约改动双向检查清单 / 桌面动作通道事实） | ⏳ 未沉淀 |

### 15.1 追加：Grounding 评测集（I12）

| 报告项 | 内容 | 状态 |
|---|---|---|
| I12 | 把"模型点 / locator 点 / 实际派发点 / 截图 / 结果"沉淀为可统计的评测集，并持续累积 | ✅ 已完成：`artemis/grounding/dataset.py`（抽取 + 打分）、`tools/grounding_dataset.py`（build/report/stats/show）、`artemis/grounding/capture.py` + `interfaces/cli/commands/run.py` 的收尾钩子、`make grounding`；`tests/unit/grounding/`(10)；首份报告 `reports/grounding-eval-20261119.html`（46 样本 / 15 有 locator，score 68/100，大位移 40%） |

## 16. 2026-11-19 复盘（携程机票第三轮取消）落地记录

来源：`reports/复盘-20261119-携程机票第三轮取消.html`（24 条时间线 / 8 个问题 / 7 类根因 / 10 个改进项，决策列交付时全为「待决策」）。原始轨迹 `traces/d3ff88b4-61db-415c-9cbd-b1bfcec32712_FAIL_2026-11-19T16-45-13/`（14 步 / 357.2 s / `cancelled`，操作人 16:51:10 按 Stop）与 `traces/data_engine.db` session `d3ff88b4-61db-415c-9cbd-b1bfcec32712`（826 条 trace，其中 llm_call 52 次 / 244.5 s / prompt 603,034 tokens）。状态以本节为准。

**一句话**：不是"点不准"，而是"键盘能力有三份互相矛盾的声明 + 点击落点没有窗口归属校验"——`cmd+l` 被 Profile 提示词推荐、被 Operator 的 4 键白名单拒绝，模型被迫走指针；Locate 两次把 Safari 地址栏指到 Terminal（`[173,54]`/`[173,56]`，正确值 `[583,56]`），点击激活 Terminal 后把 URL 与回车送进了运行机自己的 shell；而像素前置校验校验的是模型自报的 `[1671,83]`（屏幕右缘），0.97 置信度为一个距实际派发点 410 px 的点背书。

| 报告项 | 内容 | 状态 |
|---|---|---|
| I1 | 键盘词汇单一来源：`SUPPORTED_PRESS_KEYS` 由 Profile 能力声明 + `KEY_NAMES/KEY_SHORTCUTS` 生成，schema enum 与白名单同源；macOS 声明 `address_bar/new_tab/new_window/refresh/select_all/previous_input_source/next_input_source/escape`；新增 `tests/unit/contracts/test_press_key_vocabulary.py`（提示词/schema/运行期三处一致，反向自证"删一个键即红"） | ✅ 已完成：24f1e38（**ADR-019**，`docs/adr/ADR-019-keyboard-vocabulary.md`，Accepted 2026-11-19）；`artemis/core/keyboard.py`（`KeyBinding`/`KeyboardVocabulary`/`resolve_press_key`/`FALLBACK_VOCABULARY`）、`PlatformExtension.keyboard` + `vocabulary_for()`、`drivers/macos/extension.py` 与 `drivers/ios/extension.py` 各一份词汇、`operator_shell_tool(keys=…)` 按 Profile 投影 enum、两条执行入口统一解析、macOS 提示词改说 `address_bar/new_tab/new_window`；`tests/unit/contracts/test_press_key_vocabulary.py`（34 条）+ `tests/unit/devices/test_platform_extension.py`（+3 条声明一致性）；两把小锁：core 关闭目录 `AppFamily`（`{"browsers"}` 构造即红）、`PlatformExtension` 断言 `keyboard.key` 声明 ⇔ 词汇非空；反向自证：把 `address_bar` 改名 → **7 条同时红**（词汇自洽/解析/schema/提示词/Operator 翻译）。真机未验证（未在真 Mac 上按过 `address_bar`）；ADR-020（`window.inspect` + App 配方 + `PromptSection.requires`）是 I2/I3/I4 的前置 |
| I2 | Locate 提到前置校验之前（precheck 必须吃"即将 amove 的点"），`model_point` 写进 action metadata | ⏳ 待决策 |
| I3 | Grounding 命中加"窗口归属门"：点击后 200 ms 内前台窗口变化或命中点落在非目标窗口包围盒内 → `unexpected_focus_change` 中止后续键入（分两期，先用像素/OCR 粗判） | 🟡 部分：cb99702（ADR-020）落地 `input_text` 的归属断言（目标点在前台应用窗口并集之外即拒绝，连点击都不发）+ 点击后前台变化即拒绝键入；`tests/unit/contracts/test_focus_guards.py`(4)。**未做**：`click` 的归属门（菜单栏/对话框误拒风险，待 app 配方一起设计）；app 级键按前台门控（ADR-019 §2.7） |
| I4 | `input_text` 前置断言（fail-closed）：最近一次点击成功 + locate 描述一致 + 观察帧有焦点光标，缺一即拒绝键入 | 🟡 部分：cb99702（ADR-020）落地"前台应用未变 + 目标点在前台应用窗口内"两条；**未做**：locate 描述一致性校验、插入符/回读校验（§8 I4）；无 `window.inspect` 端口的目标（Android/iOS/远程 Mac）保持 dormant，行为不变 |
| I5 | click outcome 同时给出派发点与模型点（`Tapped at [583,56]（你的点 [999,77] 已被 locator 改写）`），trace metadata 带 `locate_anything.model_point`（现全 trace 0 处） | ⏳ 待决策 |
| I6 | 同错 2 次强制换路径（复现 §14 I5 / §15 I5，仍未落地）：按本轮轨迹会在 16:47:19 截断第二次键入，省约 90 s 与一次 shell 输入 | ⏳ 待决策 |
| I7 | 台账门改为同一轮内"记账 + 重发"（或与动作合并为一次工具调用），阈值从"4 个动作轮"改为按耗时（45 s 未推进） | ⏳ 待决策 |
| I8 | 连发预算跟随观察预算：burst 总时长 ≤ `max_observation_age_s` 的 1/2，超过即拆分并插一次观察；Pro 路径 stale 阈值接到机台预算（macOS 已有 `ARTEMIS_FLASH_MAX_OBSERVATION_AGE_S`，本轮仍是 30 s 默认） | ⏳ 待决策 |
| I9 | 观测层旧账：① `trace_export` 复制 note 仍失败（本轮 3 个 note、`notes=0`，与 §14 I7 同一缺陷）；② IPC 预览端口连不上只记一次并降 debug，同时把"按键被拒 / 台账拦下"纳入 `degradations.failure_counts`（本轮 20 条 warning 里一条都没有） | ⏳ 待决策 |
| I10 | "不可达判定"：登录墙/售完无价格且 0 航班条目、连续两次观察无变化即 `[!]` 并 `report_task_status(blocked)`，不再刷新 | ⏳ 待决策 |
| K1–K4 | 沉淀候选（桌面共享键盘只有一个焦点 / 键盘词汇三处一致性 / 校验点必须等于派发点 / `tools/focus_probe.py`） | ⏳ 未沉淀 |
| I11（复盘后追加） | **连发失效检测**：连发开始前记一次前台应用，之后每个成员派发前重读；变了即中止整串、其余标 `Skipped (burst aborted): <原因>`、report 带 `burst_aborted` | ✅ 已完成：cb99702（ADR-020）· `artemis/agents/validator/execution_loop.py` · `artemis/core/window.py` · `artemis/drivers/macos/window_inspect.py`；`tests/unit/agents/test_validator.py`(+2)、`tests/unit/core/test_window.py`(5)、`tests/unit/drivers/test_macos_window_inspect.py`(9)；反向自证：短路守卫 → 3 条红。**真机未验证**：尚无一次真机运行产出 `window.inspect` 观测 |

**与既有台账的关系**：I6 与 §14 I5、§15 I5 是同一项（"同错 2 次换路径"），第三次提出，本轮证据是 macOS 桌面（3 次键入 URL + 2 次点 Dock），仍未落地；I9① 与 §14 I7 是同一缺陷（归档 note 复制失败），本轮再次复现，`notes=0`；I2 与 §14 I3（像素前置校验改用 ObservationPort、不可用即拒绝）同族但不同层——前者是"校验点选错对象"，后者是"校验数据源缺失"，保留为独立项；I8 是 §14 I8 在连发场景的另一半，二者共享 `observation_clock.warn_after_seconds()` 单一来源。

## 17. 2026-11-20 复盘（携程杭州昆明首次通过）落地记录

来源：`reports/复盘-20261120-携程杭州昆明首次通过.html`（20 条时间线 / 5 个问题 / 4 类根因 / 5 个改进项，决策列交付时全为「待决策」）。原始轨迹 `traces/ef9f7c9a-c13c-49a1-8f8d-ef9e5ac6003a_PASS_2026-11-20T17-44-30/`（14 步 / 270.4 s / `completed`，`goal_verified: true`，check_ledger 6/6）与 `traces/data_engine.db` session `ef9f7c9a-c13c-49a1-8f8d-ef9e5ac6003a`（785 条 trace，llm_call 46 次 / 200.2 s）。状态以本节为准。

**一句话**：ADR-019 的语义键是这轮能过的关键——`press_key("address_bar")`（step 3）与 `new_tab`（step 5）第一次在真机上走通，模型不再需要"找地址栏"，直接绕开了 11-19 把 URL 打进终端的整条路径；新的主要缺陷反过来在另一侧：`address_bar` 已把焦点送到地址栏之后，模型又发 `focus_and_input_text` 去点它，点击因"没有可见变化"判 `no_effect`，`input_text` 连挂两次（约 60 s 代价），最后靠 new_tab 重开才绕过去。

| 报告项 | 内容 | 状态 |
|---|---|---|
| I1 | `no_effect` 分级（第三次提出：§15 I3、§16 邻域）：聚焦点击返回 `no_effect` 但"前台应用未变 + 点仍在目标框 + 动作前已聚焦"→ 判成功并继续输入；落点 `artemis/mcp/actuators/adb.py::input_text` / `ensure_focus_at_coords`，测试加"已聚焦 + no_effect → 仍键入" | ⏳ 待决策 |
| I2 | 守卫可观测：装配时打 `window.inspect: active/dormant(reason)`、写进 `run_capabilities.json`；拒绝时记 degradation（需先登记 §7.2 `foreground_changed`）；`burst_aborted` 要么被 operator 渲染，要么删除 | ⏳ 待决策 |
| I3 | 提示词与默认路径对齐：macOS 段把"`address_bar` 之后直接 `input_text`（无 target）"写成默认，"再点一次地址栏"写成例外；`no_effect` 失败消息补一句"字段可能已聚焦，直接输入即可" | ⏳ 待决策 |
| I4 | 预检 `pixel_target_disappeared` 时自动 re-locate 一次同一描述（记录两次点位），仍失败才判动作失败 | ⏳ 待决策 |
| I5 | 承接 ADR-020 复核的三个守卫缺陷：① `input_text(target=None)` 绕过守卫 B；② 多显示器归一化（除 `screens[0]` + clamp）会出退化矩形；③ `uvc_crop` ≠ 全帧时动作层与 bounds 坐标系不一致。修法：① 用"观察时的前台应用"做基线，无基线 fail-closed；②③ 任一不满足"单显示器 + 整屏采集"即 `bounds=None` | ⏳ 待决策 |
| K1–K3 | 沉淀候选（已聚焦控件上的点击必然 no_effect / 守卫必须能自证在线 / macOS 浏览器先走语义键） | ⏳ 未沉淀 |

**与既有台账的关系**：本轮是 §16（11-19 取消）的对照组——同机台、同类任务、代码前进两个 ADR 后首次通过，因此 §16 的 I3/I4（焦点守卫）在本轮**仍无法判定是否生效**（0 次连发 + 无装配日志），这条观察并入 I2/I5，不重复立新项；I1 与 §15 I3、§16 邻域的 `no_effect` 分级是同一项，第三次提出；I2 与 §16 I9②（warning 信噪比）同源但更具体到守卫的 active/dormant 可见性。

## 18. 2026-11-27 P0 落地与 macOS 首个基线

来源：本轮 P0（ADR-021 A1/D3）实现 + 两次 iOS 真机 + 一次 macOS 真机。记录：
`docs/macos-task-baselines.md`（M1）与 `docs/ios-task-baselines.md`。状态以本节为准。

**一句话**：P0 的两项改动在 macOS 上**首次被真机验证**（框中心派发、预检吃派发点、框内 OCR 断言），
iOS 侧则连续两次被自己的缺陷挡下（动词不匹配 → 解析空转；网格/像素单位混用），修完后**尚未拿到干净的 iOS 证据**；
macOS 暴露的真问题不是坐标而是"**已经聚焦的输入框被判失败**"。

| 项 | 内容 | 状态 |
|---|---|---|
| I1（第四次提出：§15 I3、§16、§17 I1） | **`no_effect` 分级**：聚焦点击返回 `no_effect` 但框内有可信光标（`caret_visible`）→ 判"已聚焦"继续输入。本轮首次拿到消费证据：macOS 淘宝搜索框 tap 判 `no_effect`，同帧 shadow 给出 `caret_visible=true`（3 px / 对比度 85.9）+ `text_appeared=false`（OCR 读到字段原值 `CS5265`），动作两次重试全失败，助手被迫改走地址栏 | ⏳ 待决策（判据已具备，ADR-021 D6 已批准） |
| I2 | **P0 的 iOS 真机验证缺口**：`ARTEMIS_GROUNDING_CENTER` / `ARTEMIS_RESOLVE_BEFORE_GATE` / `ARTEMIS_ESCALATE_ON_REFUSAL` 三个开关默认开启，但 iOS 上还没有一次跑完的运行（第三轮启动时采集为纯黑帧）。按 AGENTS §8，这三项只能算 Mock + macOS 验证 | ⏳ 阻塞于机台（手机息屏/锁屏） |
| I3 | **`input_text` 的粘贴授权弹窗**（iOS，见 `ios-failure-cases.md` C13）：跨设备粘贴每次都要授权，P0-jd-2 因此整轮失败 | ⏳ 待决策 |
| I4 | **退出期 LLM 噪声**（macOS MC3）：任务 `completed`、答案已落盘，收尾仍发 LLM 调用并以 `RuntimeError: generator didn't stop after athrow()` 退出 | ⏳ 待决策 |
| I5 | **基线的起始状态**：M1 复用了上一轮遗留的淘宝搜索页（`CS5265`），跨轮不可比。基线跑之前必须先 `home`/清场 | ⏳ 待决策 |
| K1–K3 | 沉淀候选（自己占屏会让 `screen_changed` 假失败 / 广而告之"grounding 在 macOS 慢 2 倍，因为帧大 4.7 倍" / 框内 OCR 在桌面分辨率下能干净读到字段原文） | ⏳ 未沉淀 |

**与既有台账的关系**：I1 = §17 I1 的第四次提出，本轮新增的是**可判定的证据链**（caret + 框内 OCR 同一帧），
不再是"建议分级"；§16 I9② 的守卫可观测性本轮仍未落地（macOS 上守卫是激活的，但没有任何一次拒绝是因为前台变化）；
I2 是本轮新出现的**验证缺口**，不是设计问题，不应与新能力混排。

## 19. 2026-11-27 复盘（macOS M3 标题抓取）落地记录

来源：`reports/复盘-20261127-macOS-M3标题抓取.html`（15 条时间线 / 6 个问题 / 4 类根因 / 6 个改进项）。
轨迹：session `c9321e6c-5ea9-423f-986a-5ce73ba18810`（`traces/M3-title_PASS_2026-11-27T17-26-05/`，81 步 / 1138.6 s /
`action_failed=12` / LLM 417 次）；对照轮 M1 `traces/M1-taobao_PASS_2026-11-27T16-57-13/`（7 步 / 167.6 s）。
状态以本节为准。

**一句话**：环境里 example.com 根本不可达，而框架既没有"目标不可达"的熔断、也没有"替代证据不算达成"的判据，
于是 81 步把一次网络封锁演成了一次假成功（标题来自 `web.archive.org` 快照，Checker 仍判 3/3 passed）。

| 项 | 内容 | 状态 |
|---|---|---|
| I1 | **`no_effect` 分级**（方案：[`docs/plan-20261130-no-effect-grading.html`](plan-20261130-no-effect-grading.html) 现象·阈值·判定树；链路图：[`docs/plan-20261130-input-text-focus-chain.html`](plan-20261130-input-text-focus-chain.html) `input_text` 聚焦链路 现状 vs 改后）；范围收窄到"聚焦 tap 打在已聚焦目标上"（第五次提出：§15 I3、§16、§17 I1、§18 I1）：点击前先读目标框 caret，有光标则跳过聚焦 tap；无法预读时 `no_effect` + 框内可信光标 → 判 `already_in_state`。**不改变其它 `no_effect` 的语义**。证据（2026-11-27 二次核对）：11 次 `no_effect` 中只有 **4 次**可证伪为误判（同帧 `caret_visible=true`，step 17/24/54/64），另 7 次画面确实未变、判定正确；4 次误判成本约 50 s（本轮 4%） | ⏳ 待决策 |
| I2 | **Pro 的"无进展预算"（按 subgoal 计，不按目标计）**：把 `NoOpTracker` 的判据搬进 `run_validation_loop`，但计数口径为"同一 subgoal 内连续 K 步没有进展事件（新成功动作 + 画面变化 / milestone 打勾）"，K 耗尽即停并要求 blocked。**初版按 `target_description` 计数的方案已否**：本轮重试全在**不同**目标上，按目标计数一次都不会触发 | ⏳ 待决策 |
| I3 | **基线用例的连通性预检**：M 系列开跑前用 `curl -sS -m 5` 确认目标可达；M3 默认站点改为可达站点或 `file://` fixture | ⏳ 待决策 |
| I4 | **目标同一性判据**：goal 含明确主机时，Checker 通过条件必须包含"最终 URL 主机 == 目标主机"；存档/镜像/翻译域必须判 `inconclusive` | ⏳ 待决策 |
| I5 | **阻塞退出条件**：同一 URL 连续 2 次加载失败 + 明确网络错误码 → `report_task_status(blocked)`（与 §16 I10 合并） | ⏳ 待决策 |
| I6 | **宿主 shell 边界**：host==target 时默认禁止 `manage_app(Terminal)` 与向其键入命令（或登记为 ADR-021 `risky` 项，需显式授权）。本轮实际执行了 `curl`/`grep` | ⏳ 待决策 |
| I7 | **断言证据链三件套**（实施方案：[`docs/plan-20261127-evidence-chain-fix.html`](plan-20261127-evidence-chain-fix.html)，含三张流程图与影响评估）（视觉复核新增，见 `reports/视觉问题-20261127-输入框与grounding.html`）：① 无可信框来源（`grounding_box`/`ocr_line`）→ `text_appeared` 返回 `unknown`，禁止全宽横带；② 必须有 before 基线（before 无、after 有才算 appeared）；③ 定位失败写进动作记录 `resolve.state/reason` 并计降级。历史口径：31 条 `text_appeared` 里 22 条 False、其中 **18 条动作其实成功** | **部分完成**（2026-11-30）：③ 已落地 —— `61b50b9`（F2-1 记录派发点/定位证据）、`b3e8813`（F2-2 七条早退带 reason + F2-3 `resolve` 块与 `resolution_unavailable` 降级）；①② 仍待决策 |
| **I8** | **预检红点的坐标空间**（2026-11-30 新发现，已修复）：像素预检拿**设备像素**（iOS 1080×2400）画在**采集帧**（450×974）上，红点被画低 2.46 倍，于是预检以"红点在搜索历史行上"拒绝合法点击。修复：`precondition_pixel.frame_point()` 用 `normalized_coordinates` 按**各帧自身尺寸**换算，原图与实时帧分别算；TDD 4 条测试（`tests/unit/agents/test_precondition_pixel_space.py`），反向自证删换算即红 | ✅ 已完成（`5fbff3a`）· 真机验收 session `4091f5eb`：同场景预检拒绝 **4 → 0**，任务 6 步 / 158.8 s / Checker 4/4 |
| K1–K3 | 沉淀候选（基线前先验可达 / `no_effect` 判别树 / host==target 的 shell 边界） | ⏳ 未沉淀 |

**取证工具（2026-11-27）**：本节的视觉证据由 `uv run python tools/visual_cases.py --session c9321e6c --preset m3 --out reports/视觉问题-20261127-输入框与grounding.html` 生成（渲染层在 skill `writing-run-retrospectives/tools/visual_case_report.py`，本仓库只留采集适配器）。

**与既有台账的关系**：I1 是本项**第五次**提出；本轮初版曾称"11/12 次失败同源"，**交付后二次核对已更正**：真正的结构缺口是 §19 I2（Pro 完全没有 no-op/失败预算，`NoOpTracker` 只接在 Flash），而 I1 只是 4 次、约 50 s 的小项；
I5 与 §16 I10（不可达判定）是同一项；I3/I4/I6 是本轮新出现的三类不同缺陷（环境前置、判据口径、宿主边界），不与既有条目合并；
§16 I9②（守卫可观测性）本轮仍未落地——macOS 上守卫是激活的，但 0 次拒绝源于前台变化。

**2026-11-30 追加（预检坐标空间 + iOS 回归）**

- 现象：iOS 京东搜索页连续 4 次被像素预检拒绝，理由一致为"红点在搜索历史行上，不在搜索框里"；同一帧上按目标算的红点在搜索栏、按设备像素算的红点在历史行（图见 `reports/预检红点画错位置-20261130.html`）。
- 根因：`precondition_pixel.py` 自 2026-09-28 首次导入起就没有帧/设备换算；`execution_loop` 传设备像素，`visualization.crop_and_annotate_target` 按帧尺寸裁剪。11-24 / 11-25 的 B3b 就已经各拒 4 / 5 次，只是当时没有图形证据（基线里那句"红点落在搜索历史区"就是它）。
- 修复与验收：见 I8；真机 session `4091f5eb`（`accept-gate-space_PASS_2026-11-30T17-00-47`）6 步完成，答案"苹果蓝牙耳机 AirPods Pro 3（自营）¥1316.65"，`action_failed=2`（均为 `no_effect`，与预检无关）。

## 20. 2026-12-03 复盘（ADR-022 真机验证）落地记录

报告：`reports/复盘-20261203-ADR022真机验证.html` · 计划：`docs/plan-20261203-adr022-verification.html`

| ID | 状态 | 方案摘要 | 证据 |
|---|---|---|---|
| I1 | 待决策 | 停车做成可观测（`readback.parked`）+ 截图前后各一次 `amove`，真机复跑确认 | — |
| I2 | 待决策 | 扩边上限 2→4 步；框宽 / 帧宽 < 35% 直接 `unknown` | — |
| I3 | 待决策 | 无框时用行投影求文字块范围（先做 `tools/row_projection.py` 实验） | — |
| I4 | 待决策 | 记录线层 `wire_text`，中文 payload 用拼音形式比对；候选提交留给 Phase B | — |
| I5 | 待决策 | burst 覆盖改为设备级脚本：真实 session 跑 `[focus_and_input_text, tap]` | — |
| I6 | 待决策 | 修复后必须有"证据性运行"再宣称生效（报告只引用记录） | — |

本轮已落地（不计入待决策，仅记录）：`f01245d` 停车首次实现（无效）、`d18f808` 改走 `control_for`、
`tools/tap_center_stress.py`（HID 长跑脚本）、`docs/verification-20261203-adr022.html`（验证记录）。

## 21. 2026-12-10 CI 首次触达测试步骤：Windows 宿主缺口

来源：GitHub Actions 运行 `48481219185`（`d09409d`）。`windows-latest` 的 Python Job 第一次跑完测试步骤：6 failed / 4660 passed。逐条错误见 `docs/requirements/20261208-M1-B.1-SUP-01-verification-report.md` §6。

**一句话**：Windows 上宿主运行时有 1 个已证实的缺陷和 2 个未定位的差异，串口控制路径依赖 POSIX。工程负责人 2026-12-10 决定：Windows 暂不作为受支持的宿主平台，CI 的 `python-quality` 矩阵收窄到 `ubuntu-latest`（`6fa601b`，收窄后运行 `48484449312` 四个 Job 全部通过）。以下三项在修复并验证之前，不得声称 Windows 宿主可用。

| 项 | 内容 | 状态 |
|---|---|---|
| W1 | **宿主资源租约的互斥在 Windows 上没有生效**：`tests/unit/runtime/test_resource_lease_processes.py::test_two_processes_cannot_hold_the_same_resource` 里，第二个进程拿到了第一个进程已持有的 `uvc:…/capture` 租约。涉及 ADR-011 的保证；根因未定位 | 未开始 |
| W2 | **串口控制路径依赖 `fcntl`**：`artemis/adapters/serial.py:34` 与 `artemis/adapters/legacy_control.py:192` 延迟导入 `fcntl`，Windows 没有这个模块；`tests/unit/reflex/test_control_ack.py` 的 3 个用例另报 `Bad file descriptor`，测试替身依赖 POSIX 文件描述符 | 未开始 |
| W3 | **就绪探测缓存的行为与平台相关**：`tests/unit/core/test_diagnostics.py::test_readiness_engine_reuses_cache_until_forced` 在 Windows 上探测只被调用 1 次（期望 2 次）；根因未定位 | 未开始 |

**与既有记录的关系**：SUP-01 的 QD-07 修的是一处测试里硬编码的 Windows 路径，不涉及以上三项。本节不改变 ADR-011 的契约，只登记它在 Windows 上尚未成立。
