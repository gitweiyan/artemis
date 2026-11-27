# macOS 真机任务基线

同一台机器上跑出来的可复现任务记录。**每个数字都来自一次真实运行**，没有一处是估算。
iOS 的对应文档是 [`ios-task-baselines.md`](ios-task-baselines.md)，机台细节见
[`ios-rig-playbook.md`](ios-rig-playbook.md)（UVC + ESP32 那套硬件两台目标共用）。

## 1. 机台

```text
Mac（host == target，本机）
   |  HDMI / USB-C 输出（镜像）
   v
UVC 采集卡 "USB Video"（1920x1080 帧，桌面 1728x1117 逻辑被左右黑边信箱化）
   ^
   |  USB
ESP32-S3 HID（"HID Keyboard Mouse"，插在本机 USB 上）
```

- 采集帧 **1920x1080**，内容矩形由 `detect_uvc_crop` 现场测量（`DESKTOP_ASPECT_RANGE`）；
- 屏幕尺寸默认等于测量后的帧尺寸，`ARTEMIS_MACOS_SCREEN_SIZE` 可覆盖；
- 指针 gain 恒为 `(1.0, 1.0)`：本机走绝对 `amove`，没有相对累积；
- host == target，所以 ADR-020 的前台观测（`NSWorkspace`）与两道焦点守卫**是激活的**
  ——这是 macOS 与 iOS 最重要的能力差异。

运行环境：

```bash
export ARTEMIS_ESP32_PORT=/dev/cu.usbmodem5B140947461
export ARTEMIS_LOCATE_URL=http://127.0.0.1:7862          # GroundingPI
export ARTEMIS_SHADOW_ASSERTIONS=1                       # 断言影子（不改行为）

uv run artemis run --platform macos --profile pro --test-name "M1-taobao" \
  "在浏览器中打开淘宝（taobao.com），搜索「AirPods Pro」，读取搜索结果第一屏第一个商品的价格，并在最终回答里报告"
```

## 2. 基线用例

| ID | goal | profile | trace | 结果 | 步数 / 墙钟 | 备注 |
|---|---|---|---|---|---|---|
| **M1** | `在浏览器中打开淘宝（taobao.com），搜索「AirPods Pro」，读取搜索结果第一屏第一个商品的价格，并在最终回答里报告` | pro | `M1-taobao_PASS_2026-11-27T16-57-13` | ✅ PASS | **7 / 167.6 s** | 答案：**天猫 Apple/苹果 AirPods Pro 3（Apple Store 官方旗舰店）¥1899**；`action_failed=2`；LLM 57 次；grounding 3 次（1.42–1.92 s） |

### M1 的执行路径（真正发生了什么）

| 步 | 动作 | 结果 |
|---|---|---|
| 1 | 无动作（观察） | 前台是**终端**（本机正在跑 artemis），Dock 里能认出 Chrome |
| 2 | `tap` Dock 里的 Chrome 图标 | ❌ `screen_changed`：终端里 `Elapsed` 计数在动，画面在点击瞬间变了 |
| 3 | `manage_app(launch, Chrome)` | ✅ 走 Spotlight，Chrome 到前台（**ADR-019 的 macOS 启动路径有效**）|
| 4 | `input_text` 淘宝顶部搜索框 | ❌ `no_effect`：聚焦用的 tap 判"画面没变"，但**光标已在该框内**（见 §4 MC2）|
| 5 | `press_key(address_bar)` → `input_text` URL → `enter`（连发 3 个） | ✅ `Cmd+L` 语义键有效（**ADR-019 键盘词汇在 macOS 上端到端成立**），直达 `s.taobao.com/search?q=AirPods+Pro` |
| 6 | `press_key(enter)` | ✅ 提交地址栏（第一次 Enter 只展开了建议列表）|
| 7 | `explore` + `save_note` + 结论 | ✅ 无登录浮层、无滑块验证、无 Cookie 弹窗 |

**P0 的两项改动在 macOS 上都被验证到了**（这是本轮唯一的跨平台证据）：

- `target_resolved` 生效：模型给 `[454,227]`，grounding 给框 `[262,228,665,258]`，
  派发点 = **框中心 `[464,243]`**，原先的猜测留档为 `model_normalized_coordinates`；
- 预检前解析后，执行器自身 `locate=0 ms`（不再二次 grounding）；连发（burst）路径
  仍按设计在派发时定位（`locate=1422 ms`）；
- `assertions_shadow` 的框内 OCR 读到 `"CS5265"`（就是该框的真实内容），
  `caret_visible` 命中（宽 3 px、对比度 85.9）——**框裁剪 + 严格匹配在 macOS 上是对的**。

## 3. 对比口径（每轮都抄这 6 个数）

1. `status` 与最终答案
2. 步数与墙钟（`status.json` 的 `duration_s`）
3. `action_failed` 次数与每次的 incident
4. LLM 调用数（`type='llm_call'` 的 trace 数）
5. grounding 调用数与延迟（`LocateAnything <url> '<desc>' -> [x,y] in N ms`）
6. shadow 断言统计（`ok` / `unknown` / `FAIL`）

M1 的读数：**7 步 / 167.6 s / action_failed=2 / LLM 57 / grounding 3（1.42–1.92 s）/
shadow 9 条（ok 6、FAIL 2、unknown 1）**。

> grounding 在 macOS 上比 iOS 慢约 2 倍（1.9 s vs 0.9–1.0 s）：帧是 1920x1080，
> 像素量是 iOS 采集帧（449x974）的 4.7 倍，而 GroundingPI 的开销随图像 token 增长。

## 4. macOS 专属故障（与 iOS 的 C 系列分开编号）

### MC1 · 自己占屏导致 `screen_changed`

- 终端窗口在前台、`Elapsed` 计数每秒刷新 → 点击瞬间画面变化 → 驱动拒绝（`screen_changed`）。
- 结论：**跑 macOS 任务时不要在目标桌面里留会动的窗口**（终端、播放器、时钟秒针）。
  这条不是 bug，是这套机台的物理属性；写进 checklist 比改代码更合适。

### MC2 · 已经聚焦的输入框，焦点 tap 被判 `no_effect`

- 淘宝搜索框本来就带焦点（光标可见），`input_text` 的聚焦 tap 画面无变化 →
  驱动报 `no_effect` → 整个 `focus_and_input_text` 失败（重试 2 次，都是同一原因）。
- 同一帧的 shadow 断言同时给出：`caret_visible=true`（3 px，比值 85.9）、
  `text_appeared=false`（OCR 读到 `CS5265`，即字段内容未变）。
- **这是 ADR-021 D6（caret_visible 单帧即正向证据）的第一个真实消费场景**：
  一次"无变化"的聚焦 tap，如果框内有可信光标，应当按**已聚焦**接受，而不是判失败。
  当前代码还没有这个判断——列入改进项。

### MC3 · 任务完成后进程以 `RuntimeError: generator didn't stop after athrow()` 退出

- `status.json` 是 `completed`，最终答案与笔记都已落盘，trace 也已生成；
- 崩溃发生在收尾的后台 LLM 调用（`httpcore` 连接池）中，属于**退出期噪声**，
  不影响任务结果，但会让命令行返回非零。
- 待查：收尾阶段不该再有 LLM 调用；至少应把这类异常降级为 warning。

## 5. 待建立的用例（下一批）

| ID | goal | 目的 |
|---|---|---|
| M2 | `打开访达，新建一个文件夹 demo_m2` | 纯点击 + 键盘，验证 `cmd+shift+n` 类 app 级键与守卫 B |
| M3 | `在 Chrome 里打开 example.com，把页面标题读进笔记` | 最短正例：地址栏直达，不需要 grounding |
| M4 | `把 Chrome 窗口拖到屏幕右侧` | 拖拽/滚轮（`wheel` 滚动模型）与 `screen_changed` 判据 |
| M5 | 同 M1，但开 `ARTEMIS_CHUNK_FLOW`（未实现） | 后续 chunk 对比 |

## 6. 已知限制

1. **起始状态不干净**：M1 开始时 Chrome 停在上一轮遗留的淘宝搜索页（`CS5265`），
   助手直接复用了那个页面。基线应固定"从桌面开始"，否则跨轮不可比。
2. **本机即目标**：agent 的截图里会包含你自己的窗口与聊天内容，注意隐私与干扰（MC1）。
3. 没有 Android 的 `probe_device`/XML：checks 只能靠截图与笔记（M1 的 Checker 明确记录了这点）。
