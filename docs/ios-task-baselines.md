# iOS 机台任务基线（回归对比用）

> **谁、什么时候读**：要做"和上次比快了/慢了、成了/退了"的判断时。本文件只登记**基线任务、判定口径和已知环境噪声**；机台操作规则仍以 [`ios-rig-playbook.md`](ios-rig-playbook.md) 为唯一事实源。
>
> 基线不是"最好成绩"，是**当前真实水位**：失败的任务也要登记，否则下一轮无法判断是退步还是噪声。

## 0. 每条基线由什么决定

一次 iOS 任务的结果由四层共同决定，对比时必须四层一起看，只看 status 会误判：

| 层 | 变量 | 记录在哪 |
|---|---|---|
| 机台 | 采集是否健康（黑帧/冻结）、指针是否在画、锁屏 | `status.json:warnings`、`frame health=`、smoke 报告 |
| 模型 | LLM provider/模型、**grounding 模型与其端点** | 启动日志 `grounding endpoint: <url> (<identity>) [policy=ios]` |
| 代码 | HEAD + 未提交路径 | `run_identity.json` |
| 任务 | 目标文本、verify 项、产物笔记 | `steps.json`、`notes/*.md`、`check_ledger.jsonl` |

## 1. 每次跑之前的三道门（必须按顺序）

```bash
# 1) 唤醒并确认采集健康：
#    锁屏时帧是全黑；采集卡卡住时多帧完全相同（playbook §4）
ARTEMIS_ESP32_PORT=<port> ARTEMIS_LOCATE_URL=http://127.0.0.1:7862 \
  uv run artemis ios-smoke --no-tap --json | grep -E '"(name|ok|detail)"'
#    期望 snapshot ok；若 detail 含 black/uvc_no_signal → 先点击唤醒；仍黑 → pkill -9 -f "USB Video"

# 2) 带点击的完整门禁（四项全绿才允许跑业务任务）
ARTEMIS_ESP32_PORT=<port> ARTEMIS_LOCATE_URL=http://127.0.0.1:7862 \
  uv run artemis ios-smoke --target <屏幕上真实可见的标签> --json

# 3) 确认这次到底用哪个 grounding 模型（2026-11-24 起有这行日志）
#    grounding endpoint: http://127.0.0.1:7862 (GroundingPI/GroundingPI) [policy=ios]
```

## 2. 基线任务表

| ID | 任务（可直接复跑的 goal 文本） | profile | 最近一次 | 结果 | 步数 / 耗时 | 关键读数 |
|---|---|---|---|---|---|---|
| **B1** | `回到主屏，向左滑动到第 2 页桌面，把该页所有可见 App 的名称列出并写入笔记 app_inventory_page2` | flash | `base-T0-inventory_FAIL_2026-11-24T13-13-00` | ❌ FAIL | 3 / 23.4 s | `NO-OP GUARD: 3 consecutive actions produced no visible change`；HOME 与 swipe 均未改变画面 |
| **B2** | `打开微信，搜索并进入「猫眼电影」小程序，选一部正在热映的电影，记录 1 个今天可购的场次（影院名称 + 开场时间 + 票价）到笔记 movie_ticket，并在最终回答里报告这三个字段` | pro | `base-T2-wechat-movie_PASS_2026-11-24T13-14-00` | ✅ PASS | 16 / 411.3 s | verify 6/6；`failure_counts={action_failed:5}`、`capability_degraded=true`；答案：饥饿游戏：收获日出 / 0090影城萧山宝龙店 / 今天 14:10 / ¥27.9 起 |
| **B3a** | `打开淘宝 App，搜索「AirPods Pro」，在搜索结果里记录 3 个不同的商品（商品名 + 价格，尽量带店铺名）到笔记 taobao_airpods_prices，并在最终回答里报告这 3 条` | pro | `base-B3a-taobao_PASS_2026-11-24T13-38-21` | ⚠️ 完成但 verify 未过 | 31 / 619.9 s | verify 4 项全 inconclusive（笔记里已有 4 个候选价，未按 3 条收口）；`action_failed=7`、`observation_stale=3`（49.8 s）、`capability_degraded=true`；笔记里记录了坐标异常：**归一化 y ≈ 渲染像素 y / 2.41** |
| **B3b** | `打开京东 App，搜索「AirPods Pro」，只看搜索结果第一屏：把 3 个商品的名称与价格记录到笔记 jd_airpods_prices（不要进入商品详情页），并在最终回答里报告这 3 条` | pro | `base-B3b-jd_PASS_2026-11-24T13-48-56` | ✅ PASS | 15 / 333.1 s | verify 5/5；`action_failed=6`、`capability_degraded=true`；搜索框被重试 **7 次**（预检多次拒绝：红点落在搜索历史区） |
| **B3b-shadow** | 同 B3b（加 `ARTEMIS_SHADOW_ASSERTIONS=1`） | pro | `B3b-shadow_PASS_2026-11-25T21-36-54` | ✅ PASS | **14 / 219.7 s** | verify 4/4；`action_failed=5`；13 个动作全部带 `assertions_shadow`（ok 2 / unknown 8 / FAIL 3，0 误报、漏 2）——影子模式**不新增抓帧、不改行为** |
| **B4** | `回到「设置」首页，打开「蓝牙」页面，报告蓝牙开关当前是打开还是关闭` | pro | `gpi-ios-bt_PASS_2026-11-24T12-53-46` | ✅ PASS | 7 / 76.0 s | 答案：蓝牙=打开；1 次 grounding（1.1 s） |

## 3. 对比口径（每轮都要抄这 6 个数）

1. `status`（completed/failed/cancelled）与 `run_outcome.task_status`
2. `tests(passed/failed/inconclusive/unchecked)` —— 功能是否达成
3. `steps` 与 `duration_s` —— 效率
4. `degradations.failure_counts` 与 `capability_degraded` —— 质量（≥3 次动作失败即降级）
5. **grounding 调用次数与延迟**：trace 里 `LocateAnything <url> '<描述>' -> [x,y] in N ms`
6. `grounding endpoint` 行 —— 这次用的到底是哪个模型（GroundingPI / LocateAnything / off）

**跨轮共同瓶颈（2026-11-24，三个 App 一致）**：把文字送进「App 顶部搜索框」这一步反复失败——微信 2 次、淘宝 5 次、京东 7 次，每次都是"点搜索框 → 预检拒绝（红点落在历史词/占位区）→ 换个坐标再说一遍"。这是当前 iOS 上最贵的单一环节（淘宝 620 s 里有约 200 s 花在这里）。候选修法：用键盘路径聚焦（`Tab`/`search` 语义键）而不是指针；或在 `input_text` 前用"框内已有光标"作为判据。

经验值（2026-11-24，GroundingPI on MPS）：单次 grounding **0.9–1.4 s**；B2 的 16 步里 8 次 grounding，`action_failed` 5 次（同一目标重复点击 2 次那类），`capability_degraded=true` 但任务仍达成——说明**降级标记与任务成败是两件事**，对比时要分开看。

## 4. 已知环境噪声（会污染基线，先排除再下结论）

| 现象 | 判据 | 处理 |
|---|---|---|
| 锁屏/黑帧 | `frame health='black'`，mean≈0 | 先点击唤醒；再跑 smoke |
| 采集冻结 | 连续多帧 mean 相同 | `pkill -9 -f "USB Video"` 后重抓 |
| ~~`capture_mode=stream` 给冻结帧~~ **已修复（2026-11-24）** | 根因是 ffmpeg 默认用重复帧填帧率，不是采集卡；`-fps_mode passthrough` 后实测 **9.4 fps / 95 帧 95 唯一** | 现已默认启用；另修了流对象不 `close()` 时泄漏 ffmpeg 子进程的问题（`weakref.finalize`），见 ADR-021 §7.1 |
| 首页横向翻页无效 | 首页 `swipe left` 后画面不变（B1 就是这条） | 换路径：走 Dock/搜索，或先修 iOS 的 `mswipe` 拖拽 |
| 首次点击前指针未就绪 | `screen_changed` + `attempts=0` | 见 playbook §1；连接已前移到首次观测 |
| IPC 预览端口未启动 | `Failed to connect to IPC server on port 64746` ×N | 无害，忽略（会占满 warnings） |

## 5. 复跑命令模板

```bash
export ARTEMIS_ESP32_PORT=/dev/cu.usbmodem5B140947461
export ARTEMIS_LOCATE_URL=http://127.0.0.1:7862        # 中性名，iOS/桌面都认
# GroundingPI 服务（另开终端）：cd ~/models/GroundingPI && .venv/bin/python serve_predict.py
uv run artemis run --platform ios --profile pro --test-name base-B2-wechat-movie "<B2 的 goal 文本>"
```

对比时把新 trace 的 6 个数填进上表新行，并在 `docs/improvement-backlog.md` 里只记**结论**（例如"B2 从 16 步降到 12 步"），不要把整表复制过去。

## 6. 2026-11-24 首轮会话记录（含未入库的临时验证）

| 时间 | 目标 | profile | 结果 | 备注 |
|---|---|---|---|---|
| 12:49 | `ios-smoke --target 设置` | — | ✅ 四阶段 + tap | `'设置' source=icon-above-label conf=0.90`，点击 `screen=(914,683)` 生效 |
| 12:50 | 设置→通用→关于本机 | pro | ❌ 起跑即黑帧 | `frame health='black'`（锁屏），未做唤醒 |
| 12:51 | 同上 | pro | ✅ completed 7 步/110 s | 该轮误用 LocateAnything（`ARTEMIS_LOCATE_URL` 当时对 iOS 无效，见 `83ac833`） |
| 12:53 | 回设置首页→蓝牙 | pro | ✅ completed 7 步/76 s | 首次真正跑在 GroundingPI 上：1 次 grounding 1.1 s，`Tapped at [230,437]` |
| 13:10 | B1 桌面盘点 | flash | ❌ 黑帧 | 同上 |
| 13:13 | B1 桌面盘点 | flash | ❌ NO-OP GUARD | 3 步 23.4 s 停止 |
| 13:14 | B2 微信电影票 | pro | ✅ PASS | 16 步 411.3 s，8 次 grounding（0.95–1.32 s） |
| 13:21 | B3 京东网页比价 | pro | ⏹ 手动中止 | 口径改为"App 内比价"后暂停 |
| 13:38 | B3a 淘宝 App 比价 | pro | ⚠️ completed / verify 未过 | 31 步 620 s；`¥1481.84 / ¥1614.15 / ¥1493.58 / ¥1286.54` |
| 13:48 | B3b 京东 App 比价 | pro | ✅ PASS | 15 步 333 s；`¥1245 / ¥1316.65 / ¥397(二手)` |
