# Grounding 评测集（LocateAnything × LLM 坐标）

> 机制说明与使用入口。数据集与报告是**产物**，代码在 `artemis/grounding/` 与 `tools/grounding_dataset.py`。

## 1. 它解决什么问题

2026-11-18 的复盘（`reports/复盘-20261118-携程扫价第二轮失败.html`）发现：每一次"带描述的坐标点击"，模型给的点都会被 `LocateAnything` 的答案替换，而替换**不可见、无边界、无校验**。三次实测错位（415 / 866 / 1152 px），其中一次的目标是**具体菜单名**，不是空白区域。

单靠一次复盘无法判断这是偶发还是系统性，所以把每一次运行变成一条可统计的样本。

## 2. 一条样本是什么

| 字段 | 含义 | 来源 |
|---|---|---|
| `llm_point` | 模型给出的点（归一化 0–1000） | `traces` 表 action 行的 `normalized_coordinates` |
| `locator_point` | LocateAnything 的答案（同坐标系） | 日志行 `LocateAnything … -> [x, y] in N ms` |
| `dispatched_px` | 真正被派发的像素 | action 的 `result.metrics.target_x/target_y` |
| `description` / `description_kind` | 目标描述 / `region` 或 `concrete` | action 行 + 关键词分类 |
| `outcome` | `success`、`incident`、`crop_change` | action 行 |
| `image` | 决策时的截图 | `steps.pre_image_name` → 复制到 `data/grounding/images/` |

样本键 = `session + step + timestamp + description`，所以**重复构建不会重复计数**。

## 3. 分数怎么算

```
score = 100 − 60 × 大位移率(>120px) − 40 × 失败/无效果率
```

- **大位移率**：locator 与模型点距离 > 120px 的比例（2026-11-18 的三次错位是 415–1172px）。
- **失败率**：有 locator 答案的动作里，失败或没有画面变化的比例。
- **不扣分**的项：locator 把点移动了几像素（例如时钟 902→952，修正了模型的估计）——这是功能正常，报告里只作为信息项展示。

分数衡量的是**一致性与后果**，不是绝对准确率：目前没有人工标注的真值。

## 4. 怎么用

```bash
# 把本机 traces/data_engine.db 里尚未收录的运行追加进数据集（幂等）
uv run python tools/grounding_dataset.py build

# 生成 HTML 记分报告（默认 reports/grounding-eval-YYYYMMDD.html）
uv run python tools/grounding_dataset.py report

# 只看数字 / 只看最大位移样本
uv run python tools/grounding_dataset.py stats
uv run python tools/grounding_dataset.py show --limit 10
```

产物位置：`data/grounding/samples.jsonl`（样本）、`data/grounding/images/`（截图副本）。

## 5. 持续沉淀机制

每次 `artemis run` 结束（`artemis/interfaces/cli/commands/run.py`，`run_automation` 之后）：

```
record_latest_run(session_id=…)
  └─ artemis/grounding/dataset.py::build_dataset(只取该 session)
       ├─ 新样本追加到 data/grounding/samples.jsonl
       └─ 截图复制到 data/grounding/images/<sha>.jpg
```

失败只写 debug 日志——**评测记账永远不能让任务失败**（与 `runtime/degradations.py` 同一条规则）。

> 注意：钩子在 CLI 层（`run.py`），不在 `trace_export`——后者只在归档时被调用，不是每次运行都会走到。
历史运行用 `build` 一次性回填即可。

## 6. 已知缺口

- locator 答案只存在于日志行里；日志缺失的会话（大多数旧运行）只有模型点，没有对比。
- 旧记录缺少 `normalized_coordinates`，不进入数据集；目前覆盖 46 条样本 / 15 个有 locator 的动作。
- 没有人工标注真值；`large_shift` 只能说明"两方分歧大"，谁对谁错仍需看图（报告里给了图片路径）。
- 描述分类是关键词启发式（`空白/区域/area/background`），会漏判。
