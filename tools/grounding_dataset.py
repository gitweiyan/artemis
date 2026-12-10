#!/usr/bin/env python3
"""Grounding evaluation dataset: build, report, inspect.

    python tools/grounding_dataset.py build            # add this machine's runs
    python tools/grounding_dataset.py build --session <id>
    python tools/grounding_dataset.py report           # HTML score card
    python tools/grounding_dataset.py stats            # numbers only

The dataset accumulates: ``build`` is idempotent (samples are keyed by session,
step and timestamp), so running it after every task only appends what is new.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime, timezone, UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from artemis.grounding.dataset import (  # noqa: E402
    DEFAULT_MAX_SHIFT_PX,
    build_dataset,
    load_samples,
    score_samples,
)

DB = ROOT / "traces" / "data_engine.db"
OUT = ROOT / "data" / "grounding"


def _fmt(value: float | int | None, unit: str = "") -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:g}{unit}"
    return f"{value}{unit}"


def cmd_build(args) -> int:
    if not DB.is_file():
        print(f"no database at {DB}")
        return 2
    result = build_dataset(
        DB,
        out_dir=args.out,
        session_ids=args.session or None,
        export_images=not args.no_images,
    )
    print(
        f"added {result['added']} sample(s), skipped {result['skipped']} existing,"
        f" {result['without_locator']} without a locator answer"
    )
    print(f"manifest: {result['manifest']}")
    return 0


def cmd_stats(args) -> int:
    samples = load_samples(args.out)
    if not samples:
        print("dataset is empty: run `build` first")
        return 1
    summary = score_samples(samples, max_shift_px=args.max_shift)
    print(
        json.dumps(
            {k: v for k, v in summary.items() if k != "failures"}, indent=2, ensure_ascii=False
        )
    )
    return 0


def cmd_show(args) -> int:
    samples = load_samples(args.out)
    summary = score_samples(samples, max_shift_px=args.max_shift)
    for item in summary["failures"][: args.limit]:
        print(
            f"{item['distance_px']:>8.1f}px  {item['description_kind']:<8} {item['description'][:46]:<46}"
            f" llm={item['llm_point']} loc={item['locator_point']} ok={item['success']}"
        )
        if item.get("image"):
            print(f"          image: {item['image']}")
    return 0


HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Grounding 评测 · {date}</title>
<style>
body{{margin:0;background:#f7f8fa;color:#1b1f24;font:15px/1.7 -apple-system,"PingFang SC",sans-serif}}
.wrap{{max-width:1080px;margin:0 auto;padding:32px 24px 64px}}
h1{{font-size:24px;margin:0 0 4px}} .sub{{color:#6b7280;font-size:13px}}
section{{background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:22px 26px;margin-top:18px}}
h2{{font-size:18px;margin:0 0 12px;padding-bottom:8px;border-bottom:1px solid #e5e7eb}}
table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{border:1px solid #e5e7eb;padding:7px 10px;text-align:left;vertical-align:top}}
th{{background:#f3f4f6}} .num{{font-variant-numeric:tabular-nums;text-align:right}}
.score{{font-size:44px;font-weight:700;color:{score_color}}}
.bad{{color:#c1121f}} .muted{{color:#6b7280;font-size:12.5px}}
code{{background:#eef2ff;border-radius:4px;padding:1px 5px;font-size:12.5px}}
</style></head><body><div class="wrap">
<h1>Grounding 评测报告</h1>
<div class="sub">生成 {now} · 数据源 <code>{manifest}</code> · {sessions} 个会话 / {samples} 个样本</div>

<section><h2>总分</h2>
<p><span class="score">{score}</span> <span class="muted">/ 100</span></p>
<p class="muted">score = 100 − 60×大位移率(&gt;{max_shift:g}px) − 40×失败率（locator 只有 7px 的小修正是功能正常，不扣分）</p>
<table><tr><th>指标</th><th>值</th><th>含义</th></tr>
<tr><td>locator 覆盖率（信息项）</td><td class="num">{override}</td><td>locator 移动过模型点的比例（&gt;2px）；这是设计行为</td></tr>
<tr><td>大位移率</td><td class="num {large_cls}">{large}</td><td>locator 与模型点距离 &gt; {max_shift:g}px 的比例（真正的缺陷指标）</td></tr>
<tr><td>区域类大位移率</td><td class="num {region_cls}">{region}</td><td>“空白/background”类描述里发生大位移的比例</td></tr>
<tr><td>失败/无效果率</td><td class="num {noeffect_cls}">{noeffect}</td><td>有 locator 答案的动作里失败或没有画面变化的比例</td></tr>
</table></section>

<section><h2>一致性与覆盖</h2>
<table><tr><th>指标</th><th>值</th></tr>
<tr><td>样本 / 会话</td><td>{samples} / {sessions}</td></tr>
<tr><td>有 locator 答案的样本</td><td>{with_locator}</td></tr>
<tr><td>区域类描述（空白/background 等）</td><td>{regions}</td></tr>
<tr><td>距离 p50 / p90 / p99 / max</td><td>{p50} / {p90} / {p99} / {pmax} px</td></tr>
<tr><td>在 {max_shift:g}px 内的比例</td><td>{within}</td></tr>
</table></section>

<section><h2>位移最大的样本</h2><p class="muted">图片路径相对仓库根：<code>data/grounding/images/&lt;sha&gt;.jpg</code></p>
<table><tr><th>距离</th><th>类型</th><th>描述</th><th>模型点</th><th>locator</th><th>结果</th><th>图片</th></tr>
{failures}
</table></section>

<section><h2>如何持续积累</h2>
<p>每次 <code>artemis run</code> 结束（<code>interfaces/cli/commands/run.py</code> 收尾）都会把本次运行的新样本追加到
<code>data/grounding/samples.jsonl</code>，图片复制到 <code>data/grounding/images/</code>。
也可以随时手动 <code>python tools/grounding_dataset.py build</code>（幂等）。</p>
<p class="muted">样本键：session + step + timestamp + description；同一动作重复构建不会重复计数。</p></section>

<section><h2>口径说明 / 缺口</h2>
<ul class="muted">
<li>“真值”目前只有模型点与 locator 点的相互对照，没有人工标注；分数衡量的是<b>一致性与后果</b>，不是绝对准确率。</li>
<li>无效果只在有 <code>crop_change</code> 或 incident 的动作上可判定；其余样本不参与该项。</li>
<li>locator 答案来自日志行 <code>LocateAnything … -&gt; [x, y] in N ms</code>；日志缺失的会话不产生 locator 字段。</li>
</ul></section>
</div></body></html>
"""


def cmd_report(args) -> int:
    samples = load_samples(args.out)
    if not samples:
        print("dataset is empty: run `build` first")
        return 1
    summary = score_samples(samples, max_shift_px=args.max_shift)
    rows = []
    for item in summary["failures"][:25]:
        image = item.get("image") or ""
        # The dataset images live outside `reports/` (and are git-ignored); show the
        # path so a reader can open the exact frame instead of a dead relative link.
        link = f"<code>{Path(image).parent.name}/{Path(image).name[:12]}…</code>" if image else "—"
        rows.append(
            "<tr>"
            f'<td class="num">{item["distance_px"]:.0f}px</td>'
            f"<td>{item['description_kind']}</td>"
            f"<td>{item['description'][:60]}</td>"
            f"<td>{item['llm_point']}</td>"
            f"<td>{item['locator_point']}</td>"
            f"<td>{'ok' if item['success'] else (item.get('incident') or 'failed')}</td>"
            f"<td>{link}</td></tr>"
        )
    dist = summary["distance_px"]
    html = HTML.format(
        date=datetime.now().strftime("%Y-%m-%d"),
        now=datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M %Z"),
        manifest=Path(args.out) / "samples.jsonl",
        sessions=summary["sessions"],
        samples=summary["samples"],
        score=summary["score"],
        score_color="#15803d"
        if summary["score"] >= 70
        else ("#b45309" if summary["score"] >= 40 else "#c1121f"),
        override=f"{summary['override_rate'] * 100:.1f}%",
        large=f"{summary['large_shift_rate'] * 100:.1f}%",
        noeffect=f"{summary['failure_rate'] * 100:.1f}%",
        region=f"{summary['region_large_shift_rate'] * 100:.1f}%",
        large_cls="bad" if summary["large_shift_rate"] > 0.1 else "",
        region_cls="bad" if summary["region_large_shift_rate"] > 0.1 else "",
        noeffect_cls="bad" if summary["failure_rate"] > 0.2 else "",
        with_locator=summary["with_locator"],
        regions=summary["region_descriptions"],
        p50=_fmt(dist["p50"]),
        p90=_fmt(dist["p90"]),
        p99=_fmt(dist["p99"]),
        pmax=_fmt(dist["max"]),
        within=f"{dist['within_max_shift'] * 100:.1f}%",
        max_shift=args.max_shift,
        failures="\n".join(rows) or '<tr><td colspan="7">没有超过阈值的样本</td></tr>',
    )
    out = (
        Path(args.html)
        if args.html
        else ROOT / "reports" / f"grounding-eval-{datetime.now():%Y%m%d}.html"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"wrote {out}")
    print(
        f"score {summary['score']}/100 · samples {summary['samples']}"
        f" · large-shift {summary['large_shift_rate'] * 100:.1f}%"
        f" · region-shift {summary['region_large_shift_rate'] * 100:.1f}%"
        f" · failure {summary['failure_rate'] * 100:.1f}%"
    )
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build", "report", "stats", "show"])
    parser.add_argument("--out", default=str(OUT), help="dataset directory")
    parser.add_argument("--html", default=None, help="report output path")
    parser.add_argument("--session", action="append", help="only this session id (repeatable)")
    parser.add_argument("--no-images", action="store_true", help="do not copy screenshots")
    parser.add_argument("--max-shift", type=float, default=DEFAULT_MAX_SHIFT_PX)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)
    if args.command == "build":
        return cmd_build(args)
    if args.command == "report":
        return cmd_report(args)
    if args.command == "show":
        return cmd_show(args)
    return cmd_stats(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
