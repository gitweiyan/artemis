# ADR-019: 键盘词汇、作用域与线层解析（KeyboardVocabulary）

- **Status:** Accepted
- **Date:** 2026-11-19
- **Owners:** ARTEMIS architecture maintainers（本轮由操作人在会话中批准后登记）
- **Blocks:** `press_key` 的模型声明与运行期校验；平台级快捷键（`Cmd+L` 等）的可用性；后续 App 配方层（ADR-020）与 `window.inspect`
- **Related:** [ADR-010](ADR-010-platform-extensions-semantic-actions.md)（Platform Extension / Prompt Guidance）、[ADR-016](ADR-016-observation-actuation-selection.md)（Means × Backend）、[ADR-017](ADR-017-l2-action-entry.md)（L2 动作唯一入口）；复盘 `reports/复盘-20261119-携程机票第三轮取消.html` R1/I1

## 1. Context and problem

### 1.1 现状证据（2026-11-19 16:45–16:51，macOS 机台）

同一个"能按哪些键"的事实在四处独立维护，且**在两个方向上互相矛盾**：

| 层 | 位置 | 声明 | 实际 |
|---|---|---|---|
| 模型声明 | `artemis/actions/specs.py:571-596` | 14 个大写键（含 `ESCAPE`/`SEARCH`/`TAB`） | 只是文本，运行期不认 |
| L2 运行期 | `artemis/agents/operator/operator.py:77,1360-1375` | `ENTER/BACK/HOME/APP_SWITCH` | 唯一真正拦人的地方 |
| L3 线层 | `artemis/mcp/actuators/adb.py:305-334` | back/home/enter 特判，其余透传 | 第四张小表 |
| L4 控制层 | `artemis/adapters/legacy_control.py:650-679,701-718` | `KEY_NAMES`(~20) + `KEY_SHORTCUTS`(5) + 通用 `mod+key` | 能力最全，无人查询 |

运行结果：模型按 Profile 提示词执行 `press_key("cmd+l")`（`artemis/drivers/macos/extension.py` 的 `_MACOS_PROMPT_SECTION` 规则 2），被 Operator 拒绝（`data_engine.db:traces#28261`），16:49:51 的 `ESCAPE` 同样被拒（`#28787`）；模型因此改走指针，Locate 把地址栏指到 Terminal，URL 与回车被送进运行机自己的 shell。两次拒绝各白烧一整轮 LLM，最快的路径被永久掐掉。

同一缺陷在 iOS 方向上也存在：Operator 允许 `BACK`，而 iOS 控制层对 `back` 直接 `raise ValueError`（`legacy_control.py:722`），`ESCAPE` 反而能用——两层的方向正好相反。

### 1.2 作用域问题（本轮设计讨论的结论）

快捷键不属于同一类东西：

- **系统级**：`Cmd+Space`（Spotlight）、`Cmd+Tab`、`Cmd+Q`、`Escape`——与前台应用无关；
- **app 级**：`Cmd+L`（地址栏）、`Cmd+T`、`Cmd+R`——只在浏览器成立，在 Finder 里是"前往文件夹"，在 Terminal 里是清屏；
- **文本域级**：`Tab`/`Enter`/方向键/退格——含义随焦点是否在输入框而变。

扁平字典无法表达"什么时候可用"，因此也无法让声明、校验、提示词三者一致。

### 1.3 契约冲突

- 契约 §2：L2 MUST NOT 出现 `if platform == ...`；平台差异只能由 L4 Composition Root / Profile 决定。键位映射正是平台差异本身（macOS `Cmd+L` / Windows `Ctrl+L` / iOS 无 Back）。
- 契约 §10：改变公共 Port/DTO 或引入/删除 Capability 必须先有 ADR（本文）。

## 2. Decision

1. **新增 L4 端口 `KeyboardVocabulary`**（契约 `artemis/core/keyboard.py`），由 `PlatformExtension.keyboard` 携带（`artemis/core/platform_extension.py`）。它是"这个 Profile 能按哪些键、各自作用域与线层写法"的**唯一声明**。
2. **每个键是一个 `KeyBinding`**：`key`（agent 方言，小写语义名）、`chord`（线层要执行的东西，如 `cmd+l`；`None` 表示键名本身就是线层名）、`scope`（`system` / `app` / `field`）、`app_families`（`scope=app` 必填，且值必须是关闭枚举 `AppFamily` 的成员）、`route`（`keyboard` / `navigation`）、`destructive`（`close`/`quit` 类）。
   - `AppFamily`（`browser` / `finder` / `terminal` / `settings`）是 **core 的关闭目录**：每个成员都能对上一个机台上真实观察到的窗口（browser=本轮目标，terminal=本轮被 locator 误中的窗口，finder/settings=机台既有表面）。自由字符串会让 `{"browsers"}` 这种拼写错误静默关掉一个绑定，正是本 ADR 要消除的病。新增成员是契约变更，不是 Profile 自由决定。
3. **能力声明与词汇同进同退**：`PlatformExtension` 断言 `keyboard.key` 已声明 ⇔ `keyboard` 非空。两者分头写就会出现“能力视图说没有键盘、Profile 却列了键”或反之；无 extension 的目标仍得到保守的四键回落。
3. **agent 方言是语义名，不是 chord**。`address_bar`、`new_tab`、`refresh`、`select_all`、`home`、`search`、`app_switch`、`close`、`back` 等由 L4 映射到各平台 chord。模型不再需要知道 macOS 的 `Cmd+L`。
4. **线层解析只发生一次**，在 L2 动作入口（`artemis/actions/device_actions.py` 与 `artemis/mcp/action_executor.py` 的 `press_key` 分支）：`resolve_press_key(key, vocabulary)` 把语义名换成线层名，未知键以 `UnsupportedKey` 失败并回列可接受集合。Operator 的翻译步骤用**同一词汇**做早期校验、抛**同一条** `UnsupportedKey` 消息，但记录的仍是语义名（`KEYCODE_ADDRESS_BAR`），因此两条入口的拒绝理由一致、解析点只有一处。
5. **模型声明由词汇投影**：`operator_shell_tool("press_key", keys=vocabulary.keys)`；未声明词汇的目标回落 `FALLBACK_VOCABULARY`（`enter/back/home/app_switch`），**Android 行为不变**。
6. **提示词不得手写键名**：`press_key(key="…")` 里出现的每个名字必须是该 Profile 词汇里的 `key`（由契约测试机械校验）。macOS 提示词的 `cmd+l`/`cmd+t` 改为 `address_bar`/`new_tab`。
7. **`scope=app` 的适用性**：本轮只做**声明与投影**；运行时按 `app_families` 门控需要前台应用观测（`CapabilityId.WINDOW_INSPECT` 的 macOS 实现，见 ADR-020）。在观测落地前，app 级键**允许发送但必须携带"未验证"标记**，并沿用"下一步必须观察"的既有纪律。
8. **未知应用策略（本轮定调，ADR-020 细化）**：前台不可识别时 app 级键**允许但标记未验证**，不做 fail-closed——否则"先启动浏览器"这类正常流程会卡死；`input_text` 的前置断言仍走 fail-closed。

## 3. Alternatives considered

| 方案 | 结论 | 理由 |
|---|---|---|
| 只把 Operator 白名单扩成 14 键（改一行） | 否 | 只修一个方向；schema 仍可教平台没有的键，iOS `BACK` 依旧矛盾 |
| 保留 chord 作为 agent 方言（`cmd+l` 直接给模型） | 否 | 每个平台都要重新教模型一套 chord；模型必须知道平台细节，等于把平台分支搬进 L2 |
| 三处各自读同一份常量（模块级 dict） | 否 | 常量在 L2，平台差异就成了 L2 数据；新平台要改 L2 |
| 用 Capability 声明代替词汇（`KEYBOARD_KEY` + 参数） | 否 | capability 表达"有没有"，不表达"哪些键、什么作用域"；扩 `CapabilityDeclaration` 会让能力模型承载配置 |
| 词汇放在 `artemis/adapters/legacy_control.py` | 否 | 那是 L4 适配器实现，不是契约；且一个词汇要被 schema/提示词投影，必须有跨层契约 |
| 直接把 `cmd+l` 加进 `KEY_SHORTCUTS` 让线层支持就够 | 否 | 线层早已支持（通用 `mod+key`），缺的是声明与投影，不是能力 |

## 4. Impact

- **Port/DTO**：新增 `artemis/core/keyboard.py`（`AppFamily`/`APP_FAMILIES`/`KeyBinding`/`KeyboardVocabulary`/`resolve_press_key`/`FALLBACK_VOCABULARY`）；`PlatformExtension` 新增 `keyboard` 字段（默认 `None`，向后兼容）+ 一条一致性断言。
- **Capability**：不新增能力 ID（键盘能力仍是 `keyboard.key`，词汇描述其粒度）。
- **Adapter/Profile**：macOS / iOS 各声明一份词汇；Android 不声明（回落 4 键），行为不变。
- **动作语义**：`press_key` 接受的名字从"平台相关字符串"变为"Profile 词汇里的语义名"；线层仍是字符串，`KEYCODE_*`/数字在未声明词汇的目标上继续透传（`raw_keys=True`）。
- **提示词**：macOS 段落里 `cmd+l`/`cmd+t` 改名；iOS 段落的键都在词汇内，暂不改文本。
- **测试**：`tests/unit/contracts/test_press_key_vocabulary.py`（新）；`tests/unit/agents/test_operator.py`（错误消息来源改为词汇）。
- **不受影响**：Flash 的静态 `tool_declaration("press_key")` 仍用 `ACTION_SPECS` 的 14 键（本 ADR 不动静态规格；Operator 是唯一按 Profile 装配工具面的路径）。

## 5. Migration and rollback

- 迁移顺序：词汇契约与两个平台声明 → 三处投影（schema / 运行期 / 提示词）→ 契约测试 → 后续 PR 做 `window.inspect` 与 app 配方（ADR-020）。
- 回滚：`PlatformExtension.keyboard` 置 `None` 即回到 `FALLBACK_VOCABULARY`（4 键，与今日 Android 完全一致）；`operator_shell_tool` 的 `keys` 参数缺省时行为不变，因此可以逐个调用点回退，无需整体回滚。

## 6. Test evidence (planned)

1. **词汇自洽**：每个 `scope=app` 的绑定必须有 `app_families`；`system`/`field` 不得携带；key 全局唯一。
2. **三处一致**：对每个平台的词汇，`resolve_press_key` 接受全部 `keys`；Operator 的 `press_key` shell enum 恰等于这些 keys；macOS 提示词中出现的每个 `press_key(key="…")` 都在词汇内。
3. **反向自证**：从词汇里删掉 `address_bar`，上述三条同时变红（而非只有一处）。
4. **控制层可执行**：对每个 `route=keyboard` 的绑定，用假 bridge 调 `press_named_key(chord or key)` 不抛错（`back` 走 `route=navigation`，由导航端口处理）。
5. **Android 不变**：无词汇时 `back/home/enter/app_switch` 通过、`address_bar` 拒绝、`KEYCODE_*` 透传。
6. **目录关闭**：拼错的 app family（`{"browsers"}`）在构造 `KeyBinding` 时就报错；`AppFamily` 成员与普通字符串等价。
7. **声明同进同退**：声明 `keyboard.key` 但不给词汇、或给了词汇但不声明能力，`PlatformExtension` 构造即失败。

## 7. Security and safety

- **破坏性键**：`close`/`quit` 标记 `destructive=True`，提示词与确认策略可据此区分；本 ADR 不改变现有 `Cmd+Q` 行为。
- **app 级键的安全含义**：`address_bar` 一类键把"用键盘而不是找图标"变成默认路径，减少了指针误点；但它的适用性依赖前台应用，观测落地前必须保留"未验证"标记，避免出现"提示词说能做、实际在别的 app 里做"的静默错误。
- **不做 fail-closed 的代价**：前台不可识别时 app 键仍会发送，最坏情况是在错误应用里触发一个无害的本地快捷键；本轮事故的伤害来自 `input_text` 而不是 `press_key`，因此 `input_text` 的门保持 fail-closed。
