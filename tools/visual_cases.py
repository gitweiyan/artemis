#!/usr/bin/env python3
"""Collect visual problem cases from this repo's traces and render them (AGENTS.md §7).

Two layers on purpose:

* the **renderer** lives with the rule that demands reports
  (`~/.dsh/skills/writing-run-retrospectives/tools/visual_case_report.py`) and knows nothing
  about any project;
* this adapter knows *this* repo: `traces/data_engine.db`, `<run>/steps.json`, and the fact
  that the frame an assertion compared against is the **next step's pre image**.

Usage:
    uv run python tools/visual_cases.py --session c9321e6c --step 5 --out reports/one.html
    uv run python tools/visual_cases.py --session c9321e6c --preset m3 \
        --out reports/视觉问题-20261127-输入框与grounding.html
    uv run python tools/visual_cases.py --session c9321e6c --step 5 --spec-out /tmp/case.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "traces" / "data_engine.db"
RUNS = ROOT / "traces"
RENDERER_DEFAULT = "~/.dsh/skills/writing-run-retrospectives/tools/visual_case_report.py"
ENV_RENDERER = "VISUAL_CASE_RENDERER"


# --- trace access ------------------------------------------------------------------


def load_renderer():
    path = Path(os.path.expanduser(os.environ.get(ENV_RENDERER) or RENDERER_DEFAULT))
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location("visual_case_report", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def run_dir_for(session: str) -> Path:
    prefix = session[:8]
    for status in sorted(RUNS.glob("*/status.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(status.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if str(data.get("session_id") or "").startswith(prefix):
            return status.parent
    raise SystemExit(f"no run directory for session {session} under {RUNS}")


def steps_of(run: Path) -> dict[int, dict]:
    return {int(s["step"]): s for s in json.loads((run / "steps.json").read_text(encoding="utf-8"))}


def actions_of(session: str) -> list[dict]:
    connection = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "select timestamp, payload from traces where session_id like ? and type='action'"
            " order by timestamp",
            (session[:8] + "%",),
        ).fetchall()
    finally:
        connection.close()
    out = []
    for timestamp, raw in rows:
        payload = json.loads(raw)
        action = payload.get("action")
        if isinstance(action, dict) and "success" in payload:
            out.append({"ts": timestamp, "payload": payload, "action": action})
    return out


def action_at_step(run: Path, actions: list[dict], step: int) -> dict | None:
    """The action record that belongs to a step: nearest timestamp after its start."""

    steps = steps_of(run)
    start = steps[step]["timestamp"]
    end = steps.get(step + 1, {}).get("timestamp", start + 60)
    inside = [a for a in actions if start - 1 <= a["ts"] <= end]
    target_bearing = [a for a in inside if a["action"].get("target_description")]
    return (target_bearing or inside or [None])[0]


def frames_for(run: Path, step: int) -> tuple[Path, Path]:
    steps = steps_of(run)
    before = run / steps[step]["pre_image"]
    after_step = steps.get(step + 1) or steps[max(steps)]
    after = run / after_step["pre_image"]
    return before, after


# --- case building ----------------------------------------------------------------


def _shadow(record: dict, kind: str) -> dict | None:
    for verdict in record["payload"].get("assertions_shadow") or []:
        if verdict.get("kind") == kind:
            return verdict
    return None


def _tone(value: bool | None) -> str:
    return {True: "ok", False: "bad"}.get(value, "warn")


def auto_case(session: str, step: int) -> dict:
    run = run_dir_for(session)
    actions = actions_of(session)
    record = action_at_step(run, actions, step)
    if record is None:
        raise SystemExit(f"no action record inside step {step}")
    action = record["action"]
    before, after = frames_for(run, step)
    box = action.get("target_box")
    coords = action.get("normalized_coordinates") or [500, 500]
    band_y = int(coords[1]) if len(coords) >= 2 else 500
    text_verdict = _shadow(record, "text_appeared") or {}
    evidence = text_verdict.get("evidence") or {}
    ok = text_verdict.get("ok")
    kind = "input" if action.get("text") else "click"
    head = (
        f"「{action.get('target_description')}」输入后断言判 {ok}"
        if kind == "input"
        else f"「{action.get('target_description')}」点击后断言判 {ok}"
    )
    return {
        "n": "①",
        "tone": "good" if ok is True and record["payload"].get("success") else "bad",
        "tag": f"{'input' if kind == 'input' else 'click'} · step {step}",
        "head": head,
        "chips": [
            {
                "label": "动作",
                "value": "success" if record["payload"].get("success") else "failed",
                "tone": "ok" if record["payload"].get("success") else "bad",
            },
            {"label": "text_appeared", "value": str(ok), "tone": _tone(ok)},
            {
                "label": "box",
                "value": "有" if box else "无（用横带）",
                "tone": "ok" if box else "bad",
            },
        ],
        "shots": [
            {
                "label": "before · 动作前",
                "path": str(before),
                "tone": "before",
                "annotate": {"crop": [40, max(0, band_y - 30), 690, band_y + 40], "width": 1400},
            },
            {
                "label": "after · 动作后（断言比较的就是它）",
                "path": str(after),
                "tone": "after",
                "annotate": {"crop": [40, max(0, band_y - 30), 690, band_y + 40], "width": 1400},
            },
            {
                "label": "断言实际裁剪的区域（橙框）"
                + ("" if box else "：这是全宽横带，不是输入框"),
                "path": str(after),
                "tone": "before",
                "annotate": {
                    "band_y": band_y,
                    "box": box,
                    "until": max(170, band_y + 90),
                    "dots": [[int(coords[0]), band_y, "#1e5adc", "point"]],
                },
            },
        ],
        "why": (
            f"OCR 读到：<code>{evidence.get('ocr_text', '—')}</code><br>"
            "判据只看这张裁剪；它同时包含工具栏/相邻控件时，结论就与输入框无关。"
        ),
        "ref": f"session {session[:8]} · step {step} · {action.get('action')}",
    }


def preset_m3(session: str) -> dict:
    """The six cases of the 2026-11-27 report, reproducible by command."""

    m3 = run_dir_for(session)
    m1 = run_dir_for("3e9aa155")
    b5, a5 = frames_for(m3, 5)
    b16, a16 = frames_for(m3, 16)
    b30, a30 = frames_for(m3, 30)
    _, a38 = frames_for(m3, 38)
    _, a5b = frames_for(m3, 5)
    b4, _ = frames_for(m1, 4)
    field = [40, 62, 690, 126]
    return {
        "title": "输入框识别 / OCR / grounding · 问题案例",
        "subtitle": (
            f"真实运行帧（未修改）· <code>{session[:8]}</code> = M3，macOS 1920×1080 ·"
            f" <code>3e9aa155</code> = M1 对照 · 2026-11-27"
        ),
        "footer": (
            "单文件自包含（图片内联 base64）· 按全局 <code>AGENTS.md</code> §7 生成 ·"
            " 结论见 <code>docs/improvement-backlog.md</code> §19 与"
            " <code>reports/复盘-20261127-macOS-M3标题抓取.html</code>"
        ),
        "cases": [
            {
                "n": "①",
                "tone": "bad",
                "tag": "断言漏判 · 假阴性",
                "head": "地址栏里确实写进了 <code>https://example.com</code>，断言却说没出现",
                "chips": [
                    {"label": "断言 text_appeared", "value": "False", "tone": "bad"},
                    {"label": "实际动作", "value": "success", "tone": "ok"},
                    {"label": "地址栏内容", "value": "https://example.com", "tone": "ok"},
                ],
                "shots": [
                    {
                        "label": "before · 动作前（内容是拼多多商品页 URL）",
                        "path": str(b5),
                        "tone": "before",
                        "annotate": {"crop": field, "width": 1400},
                    },
                    {
                        "label": "after · 动作后（同一区域已是 example.com）",
                        "path": str(a5),
                        "tone": "after",
                        "annotate": {"crop": field, "width": 1400},
                    },
                    {
                        "label": "断言真正裁剪的横带（橙框）：标签栏 + 书签栏 + 地址栏 + 下拉建议 全在一张图里",
                        "path": str(a5),
                        "tone": "before",
                        "annotate": {
                            "band_y": 90,
                            "until": 170,
                            "dots": [[500, 90, "#1e5adc", "point"]],
                        },
                    },
                ],
                "why": (
                    "裁的是「全屏宽 × y±60 网格」。OCR 把书签栏的 15 个名字和地址栏内容拼成一串，"
                    "严格匹配（full / suffix）必然失败——判据不知道哪一段属于输入框。"
                ),
                "ref": f"session {session[:8]} · step 5 · 输入 #1 · after 帧 = step 6 的 pre",
            },
            {
                "n": "②",
                "tone": "bad",
                "tag": "断言误判 · 假阳性",
                "head": "动作在「聚焦」就失败了，断言却说文字出现了——因为字段里本来就有",
                "chips": [
                    {"label": "focus tap", "value": "no_effect 失败", "tone": "bad"},
                    {"label": "断言 text_appeared", "value": "True（错）", "tone": "bad"},
                ],
                "shots": [
                    {
                        "label": "before · 动作前，字段里已经是这个 URL",
                        "path": str(b16),
                        "tone": "before",
                        "annotate": {"crop": field, "width": 1400},
                    },
                    {
                        "label": "after · 动作后，一字未变",
                        "path": str(a16),
                        "tone": "after",
                        "annotate": {"crop": field, "width": 1400},
                    },
                    {
                        "label": "判据只看 after 帧：<code>_text_appeared(assertion, after, ocr)</code>，没有 before 基线",
                        "path": str(a16),
                        "tone": "before",
                        "annotate": {"band_y": 86, "until": 170},
                    },
                ],
                "why": (
                    "名字叫 appeared，语义其实是 present。只要文本在动作前就存在，"
                    "任何失败的动作都会被判成功——这就是「看起来填了」和「这次填进去了」的区别。"
                ),
                "ref": f"session {session[:8]} · step 17 · 输入 #5",
            },
            {
                "n": "③",
                "tone": "warn",
                "tag": "结论对 · 理由错",
                "head": "判 True，但依据是横带里「出现过」example.com",
                "chips": [
                    {"label": "动作", "value": "success", "tone": "ok"},
                    {"label": "断言 text_appeared", "value": "True（碰巧）", "tone": "warn"},
                ],
                "shots": [
                    {
                        "label": "before",
                        "path": str(b30),
                        "tone": "before",
                        "annotate": {"crop": field, "width": 1400},
                    },
                    {
                        "label": "after",
                        "path": str(a30),
                        "tone": "after",
                        "annotate": {"crop": field, "width": 1400},
                    },
                    {
                        "label": "example.com 在这一条横带里出现在三处：地址栏、下拉建议、页面标题",
                        "path": str(a30),
                        "tone": "before",
                        "annotate": {"band_y": 89, "until": 170},
                    },
                ],
                "why": "这种 True 不可复用：同一判据在下拉建议里命中，就会把失败的动作判成功（见 ②）。",
                "ref": f"session {session[:8]} · step 30 · 输入 #10",
            },
            {
                "n": "④",
                "tone": "bad",
                "tag": "grounding 框错",
                "head": "有了 <code>target_box</code>，却把工具栏 + 下拉框一起圈了进来",
                "chips": [
                    {"label": "框高", "value": "148 网格（地址栏约 20）", "tone": "bad"},
                    {"label": "框内 OCR", "value": "读到页面搜索框里的 URL", "tone": "bad"},
                ],
                "shots": [
                    {
                        "label": "整帧上部：<span style='color:#00aa00'>绿框</span>= grounding 给的框，"
                        "<span style='color:#006eff'>蓝虚线</span>= 地址栏应在的范围",
                        "path": str(a38),
                        "tone": "before",
                        "annotate": {
                            "box": [88, 74, 866, 222],
                            "ideal": [20, 78, 700, 108],
                            "until": 250,
                        },
                    },
                    {
                        "label": "框内裁剪：OCR 取到的第一段与本次键入无关",
                        "path": str(a38),
                        "tone": "after",
                        "annotate": {"crop": [88, 74, 866, 222], "width": 1400},
                    },
                ],
                "why": (
                    "框高 148 网格 ≈ 160 px，地址栏只有 ~32 px。框里同时含<b>地址栏、书签栏、以及 Google "
                    "结果页自己的搜索框</b>（图上那行 <code>http://93.184.216.34//r.jina.ai/…</code> 带「AI 模式」按钮的，"
                    "就是页面里的控件）。断言拿这个框裁剪，等于把三个控件当成一个字段。"
                ),
                "ref": f"session {session[:8]} · step 38 · 输入 #13 · locate 1501 ms",
            },
            {
                "n": "⑤",
                "tone": "bad",
                "tag": "同一描述 · 定位抖动",
                "head": "「Chrome 地址栏」8 次调用给出 5 个高度：89 / 132 / 215 / 216 / 251",
                "chips": [
                    {"label": "正确", "value": "y ≈ 89（绿）", "tone": "ok"},
                    {"label": "多数结果", "value": "132–251（书签栏 / 页面区）", "tone": "bad"},
                ],
                "shots": [
                    {
                        "label": "同一帧叠加历史定位点（绿 = 正确，红 = 偏掉的）",
                        "path": str(a5b),
                        "tone": "before",
                        "annotate": {
                            "band_y": 90,
                            "until": 320,
                            "dots": [
                                [489, 89, "#15803d", "y=89"],
                                [476, 132, "#c81e1e", "y=132"],
                                [475, 215, "#c81e1e", "y=215"],
                                [476, 251, "#c81e1e", "y=251"],
                            ],
                        },
                    },
                ],
                "why": (
                    "描述太泛，带书签栏/侧栏/DevTools 的帧会被解读成不同区域；派发点跟着抖动，"
                    "点击就落进书签栏或页面。"
                ),
                "ref": f"session {session[:8]} · locate 日志 46 次",
            },
            {
                "n": "⑥",
                "tone": "ok",
                "tag": "对照 · 框对了就判得对",
                "head": "同一判据、同一份代码：框准确时，裁剪里只有字段内容",
                "chips": [
                    {"label": "动作", "value": "失败 no_effect", "tone": "bad"},
                    {"label": "断言 text_appeared", "value": "False（正确）", "tone": "ok"},
                ],
                "shots": [
                    {
                        "label": "整帧上部：框只覆盖地址栏",
                        "path": str(b4),
                        "tone": "before",
                        "annotate": {"band_y": 243, "box": [262, 228, 665, 258], "until": 330},
                    },
                    {
                        "label": "框内裁剪：只有 CS5265（字段原值）",
                        "path": str(b4),
                        "tone": "after",
                        "annotate": {"crop": [262, 228, 665, 258], "width": 1400},
                    },
                ],
                "why": "问题不在判据写法，而在「框从哪来」。框准 → 裁剪只含字段 → 判定可信。",
                "ref": "session 3e9aa155 · M1 step 4",
            },
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="visual problem cases for this repo's traces")
    parser.add_argument("--session", required=True, help="session id or prefix")
    parser.add_argument("--step", type=int, help="render one step as a case")
    parser.add_argument(
        "--preset", choices=["m3"], help="a curated, reproducible multi-case report"
    )
    parser.add_argument("--out", help="write the rendered HTML here")
    parser.add_argument("--spec-out", help="write the case spec JSON here (no render)")
    args = parser.parse_args()

    if args.preset == "m3":
        spec = preset_m3(args.session)
    elif args.step is not None:
        spec = {
            "title": "视觉问题案例",
            "subtitle": f"session {args.session[:8]} · step {args.step}",
            "cases": [auto_case(args.session, args.step)],
        }
    else:
        parser.error("--step or --preset is required")

    if args.spec_out:
        Path(args.spec_out).write_text(
            json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"wrote spec {args.spec_out} ({len(spec['cases'])} case(s))")
        return 0
    if not args.out:
        parser.error("--out or --spec-out is required")

    renderer = load_renderer()
    if renderer is None:
        fallback = Path(args.out).with_suffix(".json")
        fallback.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"renderer not found ({os.environ.get(ENV_RENDERER) or RENDERER_DEFAULT});"
            f" wrote the spec to {fallback}",
            file=sys.stderr,
        )
        return 2

    html = renderer.render(spec)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB, {len(spec['cases'])} case(s))")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
