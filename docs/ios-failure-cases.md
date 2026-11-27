# iOS 机台失败案例集（可复现的"卡住"场景）

> **谁、什么时候读**：遇到"点击没反应 / 画面不动 / 定位不准 / 起跑就崩"时，先在这里找症状，再按 `docs/ios-rig-playbook.md` §5 排障。
>
> 与另外两份文档的分工：`ios-rig-playbook.md` 是**操作规则与排障顺序**；`ios-task-baselines.md` 是**任务基线（跑多快、过没过）**；本文件是**失败案例（症状 → 证据 → 根因 → 现状）**，每条都能用命令复现。

## 索引

| ID | 症状（一眼识别） | 根因 | 状态 |
|---|---|---|---|
| C1 | 连续抓帧"冻结"：几百帧只有 1 个唯一帧 | ffmpeg 默认用重复帧填帧率（`-fps_mode cfr`），不是采集卡 | ✅ 已修（`-fps_mode passthrough`） |
| C2 | 后来的采集全部冻结，`ps` 里多个 ffmpeg 各烧 400%+ CPU | 流对象没 `close()` 时子进程不回收，攥着 `USB Video` | ✅ 已修（`weakref.finalize`） |
| C3 | 起跑即崩：`frame health='black'` | 手机锁屏/息屏，帧全黑；pipeline 当致命错误 | ⏳ 待修（需"唤醒 + 重试一次"） |
| C4 | 固件回 `ERR mouse not ready`，点击全无反应 | 空闲后 HID 鼠标接口未就绪，需要握手/preflight | ✅ 有对策（先跑 `ios-smoke`） |
| C5 | `ios-calibrate` 全部返回 `null` 且 `notes: []`；蓝环检测器报一个蓝色 App 图标 | 指针当时处于唤醒/暂停之间的静止状态（相对 `move` 无效）；工具对「全部位移为零」也不给原因 | ✅ 已澄清：唤醒后测得 gain **2.22/2.73**（加速比 1.23）；`calibration.py` 现会说明原因，并注明「本 rig 走绝对点击，gain 不在点击路径上」 |
| C6 | grounding 找不到指针：`blue circular mouse pointer` 超时或答错 | 描述里写了 `blue`，指示环是灰色；且画面上有蓝色图标可被误配 | ⏳ 待修（prompt 改「灰色圆形指针」，并配 `near` 消歧） |
| C7 | 同一帧里出现**两个**指针环（请求点一个、左边缘一个） | AssistiveTouch 指针残影／动画帧 | ⚠️ 观察中（grounding 可能选错那个） |
| C8 | 设了 `ARTEMIS_LOCATE_URL` 却仍打 7861 | iOS profile 只读 `ARTEMIS_IOS_LOCATE_URL` | ✅ 已修（`83ac833`：统一 + 启动日志） |
| C9 | 输入框已聚焦，`input_text` 报 `no_effect` 并整单中止 | 聚焦点击在已聚焦字段上不产生画面变化，被当成失败 | ⏳ 待修（ADR-019 §7；台账 §16 I1） |
| C10 | 预检说"控件在红点上"，实际点击落在别处 | 预检校验模型点，派发用 locator 点，两个点不同 | ⏳ 待修（ADR-021 §7 D3 邻域） |
| C11 | "框里有一条细竖线"判成光标，主屏也命中 | 判据看"存在"而非"闪烁" | ✅ 已修（`tools/caret_probe.py` 的 `verdict`：翻转 ≥2 次） |
| C12 | 描述"空白处"时 grounding 返回 `None` 或乱点 | 空白是"缺席"，不是物体；缺空间锚点 | ✅ 已缓解（`prompt_rules.py` 三档规则） |

## C1 · 采集"冻结"其实是 ffmpeg 在补帧

- **症状**：`UvcStream` 连抓 60 s，386 帧只有 1 个唯一帧；同一时刻单帧抓取却能看到指针移动。
- **证据**：`nv12/30`（默认 CFR）8 s → 3778 帧 / 1 唯一；加 `-fps_mode passthrough` → 74 帧 / **74 唯一**；`UvcStream` 修复后 10 s → **95 帧 / 95 唯一（9.4 fps）**。
- **根因**：ffmpeg 用最后一帧填满目标帧率，重复帧掩盖了真实变化。
- **复现**：`uv run python tools/caret_probe.py --stability 20 --interval 0.1`（修复前 `unique_frames=1`）。
- **教训**：判断"采集冻结"必须用**两种采集路径交叉验证**（流 vs 单帧），否则会把 ffmpeg 的行为误判成硬件故障——2026-11-24 就据此错判过一次 `caret_in_box` 为 NO-GO。

## C2 · 未关闭的 ffmpeg 会攥住采集卡

- **症状**：任何后续采集都冻结；`ps` 里多个 `ffmpeg ... -i "USB Video"` 各占 400–500% CPU。
- **证据**：2026-11-24 一次探测留下 4 个孤儿（跑了 10–12 分钟，CPU 52–489%）。
- **根因**：`UvcStream` 只有显式 `close()`；对象被丢弃后子进程仍活着并持有设备。
- **修复**：`weakref.finalize` 兜底 reap，`close()` detach（只 kill 一次）；`tests/unit/adapters/test_uvc_stream.py` 钉住。
- **复现**：`python -c "from artemis.adapters.uvc import UvcStream; UvcStream('USB Video')"`
  然后 `del` 不 `close`，旧版本会留下 ffmpeg；新版本会在 GC 时杀掉。

## C3 · 锁屏导致起跑即崩

- **症状**：`RuntimeError: perception observation failed: ... frame health='black'`；同一条命令重试就过。
- **证据**：2026-11-24 两次（12:50、13:10），当时手工抓帧 mean≈0；点击唤醒后恢复正常（mean 246）。
- **根因**：手机息屏 → 帧全黑；pipeline 把它当致命错误，没有"先唤醒再重试"。
- **待修**：`UvcSource` 在 `health=black` 时发送一次点击唤醒后重抓（最多 1 次），仍黑才报 `uvc_no_signal`。

## C4 · `ERR mouse not ready`

- **症状**：串口回 `ERR mouse not ready`，`move/click` 被拒，任务里所有点击像"没反应"。
- **证据**：2026-11-24 空闲约 10 分钟后出现；跑一次 `artemis ios-smoke`（含握手 + preflight）即恢复。
- **对策**：任何真机任务前先跑 smoke；这不是 agent 能自愈的状态。

## C5 · 指针是灰环、相对移动不生效，蓝环检测器锁到蓝色图标

- **症状**：`artemis ios-calibrate` 返回 `{"suggested": null, "notes": []}`；自研环检测对任意目标都返回 **(1,0)**。
- **证据**：`mouse_move_abs(500,300)` 后成像显示指针确实在 **(224,292)**（即请求位置，说明**绝对映射是对的**），但 `BluePointerDetector.detect()` 返回 (1,0)——它锁在画面左上角的蓝色元素上。
- **根因**：本机台的 AssistiveTouch 指针是**灰色环**；检测器的色相区间 `(90,135)` 是给蓝环调的。
- **影响**：`ios-calibrate` 量不出 gain；任何依赖 `pointer_missing/pointer_off_target` 的分支都会失真。
- **同一天的补充测量（16:02 帧）**：指针环停在**左边缘 (≈30,300)**，而 `BluePointerDetector` 报的是 **(278,474) = DeepSeek 蓝色图标**；随后 `home` + 两次 `move(+75,+75)` 后位置**完全不变** → **相对移动没有驱动指针**，而这正是 `calibrate_pointer` 全部为零的原因。
- **诊断缺口（已修）**：`calibrate_pointer` 在「有样本但位移全为零」时返回 `suggested: null, notes: []`——看起来像「没报错」，实际什么都没测到。现在会明确写出 `pointer did not move measurably (N probes)…wake it…`，并加了单测（`tests/unit/drivers/test_ios_calibration.py`）。
- **待查**：① 指针为何不响应相对 `move`（AssistiveTouch 暂停？需要 60 单位唤醒？还是这一版只吃 `amove`）；② 检测器要认灰环，但必须和 AssistiveTouch **菜单按钮**（同为灰色圆圈）区分——`PointerTracker` 已有 `menu_box` 掩码与 `near` 消歧，我试过的朴素 Hough 版本会命中菜单按钮 (369,365)，已回退不入库。

## C6 · 描述里写 "blue" 会答错

同一帧（指针在 (224,292)，左边缘另有一个环）：

| prompt | 回答（帧像素） | 结论 |
|---|---|---|
| `the blue circular mouse pointer` | (224, 885) | ❌ x 对、y 错 |
| `the circular mouse pointer` | (210, 789) | ❌ 都不对 |
| `灰色圆形鼠标指针` | (29, 299) | ✅ 命中**另一个**环（左边缘） |

- **根因**：颜色限定词与实际外观不符；模型只能靠描述缩小候选。
- **待修**：指针检测 prompt 改为不带颜色的"圆形指针"，并配 C7 的消歧（取离预期运动方向最近的那个）。

## C7 · 一帧里有两个指针环

- **证据**：`/tmp/abs_500_300.jpg`（2026-11-24 15:33）：请求点 (224,292) 有一个环，左边缘 (≈35,297) 还有一个。
- **影响**：grounding 会命中任意一个（C6 实验里它选了左边那个）。
- **待观察**：这是残影、还是 AssistiveTouch 的"拖拽指示"？需要连续多帧确认；若稳定存在，grounding 必须加"离请求/运动走廊最近"的消歧。

## C8 · 中性变量对 iOS 无效（已修）

- 现象：设了 `ARTEMIS_LOCATE_URL=http://127.0.0.1:7862`，日志仍打 7861。iOS profile 只读 `ARTEMIS_IOS_LOCATE_URL`。
- 修复：`ios_locate_url` 统一走 `locate_url_from_env`，并新增启动日志 `grounding endpoint: <url> (<identity>) [policy=ios]`。

## C9 / C10 · 输入环节的两个"点对了也不成"

- **C9**：字段已聚焦时，`input_text` 的聚焦点击不产生变化 → `no_effect` → 整单中止（京东实测 2 次，各约 45 s）。
- **C10**：`13:49:57` 模型给 `[300,141]`，预检判这个点（0.97 通过），实际派发 `[243,137]`（locator 改写）——"校验的点"和"点的点"不是同一个。
- 两者都在 ADR-021 的改造范围里（断言 + 回读、单点真相）。

## C11 · caret 判据：存在 ≠ 闪烁

- 主屏同一区域 **24/24 帧**都有 1–4 px 宽的"细长竖线"（Dock 边缘），只判"存在"会 100% 误报。
- 正确判据：**同一框内竖线出现/消失 ≥2 次**（Spotlight 4 s → 3 个周期；主屏 / 信息列表 / 指针移动中 → 0 个周期）。
- 已固化在 `tools/caret_probe.py` 的 `verdict`（`caret` / `static_line` / `none`）。

## C12 · "空白处"没有锚点

- 见 `~/models/GroundingPI/prompt_rules.py`：三档规则（通用 / 桌面 / 手机）、锚点要求、否定式拒绝；实测"浏览器标签栏空白处"改写为"最后一个标签页与新建按钮之间"后，两个 grounding 模型都能命中。

## C13 · 每次 `input_text` 都可能弹「想从 MacBook Pro 粘贴」（2026-11-27 真机）

- P0-jd-2 里第一屏就被系统弹窗挡住：`「京东」想从「xf的 MacBook Pro」粘贴`，
  两个按钮「允许粘贴 / 不允许粘贴」，助手为了关它连发 4 次 `press_key`，最后整轮失败。
- 根因：iOS 侧 `input_text` 走**粘贴板**（Cmd+V 语义），不是逐字符 HID 键入；系统每次
  跨设备粘贴都要授权一次。
- 影响：**输入文字前必须先处理这个弹窗**，否则点搜索框 → 被弹窗吃掉 → 后面全错位。
  这也解释了为什么"把文字送进搜索框"是最贵的环节（微信 2 / 淘宝 5 / 京东 7 次重试）。
- 待办：`input_text` 前检查是否已有粘贴授权（或改用逐字符键入）；把该弹窗登记进
  ADR-021 的 recovery 目录（`safe` 项：点「允许粘贴」）。
