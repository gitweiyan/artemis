#!/usr/bin/env python3
"""Replay one archived run through the shadow assertions (ADR-021 phase A).

For every recorded device action it asks the question the step never answered: *did what
the step promised actually happen?* Nothing is executed and nothing changes behaviour —
the point is to count, from real runs, how often a failed step would have been caught by
an assertion (and how often a successful one would have been wrongly flagged).

    python tools/shadow_replay.py --session 9cfa86a9 --table
    python tools/shadow_replay.py --session 9cfa86a9 --json

Pairs are built from the archive: the *before* frame is the step the action was planned
from (``steps.json``, nearest earlier timestamp) and the *after* frame is the action's own
recorded post screenshot.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from artemis.actions.assertions import (  # noqa: E402
    AssertionResult,
    evaluate,
    infer_assertions,
)

#: Actions whose verdict the Validator already knows; used to judge the assertions.
FAILED_STATES = {"failed", "error"}


@dataclass
class Row:
    step: int | None
    action: str
    target: list[int] | None
    text: str
    results: list[AssertionResult]
    recorded: str
    incident: str | None
    before: str | None
    after: str | None


def _load_steps(run_dir: Path) -> list[dict]:
    try:
        return json.loads((run_dir / "steps.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _nearest_before(steps: list[dict], timestamp: float) -> dict | None:
    best = None
    for step in steps:
        if float(step.get("timestamp") or 0) <= timestamp:
            best = step
    return best


def _actions(db: Path, session: str) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = list(
            con.execute(
                "select timestamp, name, payload from traces"
                " where session_id like ? and type='action' order by timestamp",
                (f"{session}%",),
            )
        )
    finally:
        con.close()
    out = []
    posts: list[tuple[float, str]] = []
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except ValueError:
            continue
        result = payload.get("result")
        if isinstance(result, str) and result.startswith("{"):
            try:
                result = json.loads(result)
            except ValueError:
                result = None
        if isinstance(result, dict) and result.get("post_image_name"):
            # The execution half of the pair owns the post screenshot; the step record
            # only carries ``post_screenshot: None``.
            posts.append((float(row["timestamp"]), str(result["post_image_name"])))
        item = payload.get("action")
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "timestamp": float(row["timestamp"]),
                "name": str(row["name"]),
                "item": item,
                "result": result if isinstance(result, dict) else None,
                "status": str(payload.get("status") or ""),
                "error": payload.get("error_msg") or "",
                "try": payload.get("attempts"),
            }
        )
    for action in out:
        nearest = None
        for timestamp, name in posts:
            if abs(timestamp - action["timestamp"]) <= 5.0:
                nearest = name
                break
        action["post_image_name"] = nearest
    return out


def _ocr_factory():
    try:
        from artemis.perception.ocr_engine import default_ocr_engine
    except Exception:  # noqa: BLE001 - no engine means text assertions answer unknown
        return None
    try:
        engine = default_ocr_engine()
    except Exception:  # noqa: BLE001
        return None
    if engine is None:
        return None

    def read(image: bytes) -> str:
        from io import BytesIO

        from PIL import Image

        size = Image.open(BytesIO(image)).size
        boxes = engine.recognize(image, width=size[0], height=size[1])
        return " ".join(getattr(box, "text", "") for box in boxes)

    return read


def replay(session: str, *, db: Path, run_dir: Path) -> dict:
    steps = _load_steps(run_dir)
    images = run_dir / "images"
    ocr = _ocr_factory()
    rows: list[Row] = []
    for action in _actions(db, session):
        item = action["item"]
        assertions = infer_assertions(item)
        if not assertions:
            continue
        before_step = _nearest_before(steps, action["timestamp"])
        before = None
        if before_step and before_step.get("pre_image"):
            before = str(images / Path(before_step["pre_image"]).name)
        after = None
        if action.get("post_image_name"):
            # Post screenshots live in the shared image store as well as the run dir:
            # the archive copies the step frames, not every action's post image.
            name = f"{action['post_image_name']}.jpg"
            for root in (images, ROOT / "traces" / "images"):
                candidate = root / name
                if candidate.is_file():
                    after = str(candidate)
                    break
        if after is None or not Path(after).is_file():
            later = [s for s in steps if float(s.get("timestamp") or 0) > action["timestamp"]]
            if later and later[0].get("pre_image"):
                after = str(images / Path(later[0]["pre_image"]).name)
        before_bytes = Path(before).read_bytes() if before and Path(before).is_file() else None
        after_bytes = Path(after).read_bytes() if after and Path(after).is_file() else None
        results = [
            evaluate(assertion, before=before_bytes, after=after_bytes, ocr=ocr)
            for assertion in assertions
        ]
        rows.append(
            Row(
                step=before_step.get("step") if before_step else None,
                action=action["name"],
                target=item.get("normalized_coordinates"),
                text=str(item.get("text") or "")[:24],
                results=results,
                recorded="failed" if (item.get("success") is False or action["error"]) else "ok",
                incident=(action["error"] or "")[:60] or None,
                before=Path(before).name if before else None,
                after=Path(after).name if after else None,
            )
        )
    failed = [r for r in rows if any(x.ok is False for x in r.results)]
    return {
        "session": session,
        "run_dir": str(run_dir),
        "actions_with_assertions": len(rows),
        "assertion_failed": len(failed),
        "assertion_unknown": sum(1 for r in rows if any(x.ok is None for x in r.results)),
        "recorded_failure": sum(1 for r in rows if r.recorded in FAILED_STATES or r.incident),
        "would_escalate": [
            {
                "step": r.step,
                "action": r.action,
                "target": r.target,
                "verdicts": [
                    {"kind": x.kind, "ok": x.ok, "evidence": x.evidence} for x in r.results
                ],
                "recorded": r.recorded,
            }
            for r in failed
        ],
        "rows": [
            {
                "step": r.step,
                "action": r.action,
                "target": r.target,
                "verdicts": [
                    f"{x.kind}={'ok' if x.ok else ('FAIL' if x.ok is False else 'unknown')}"
                    for x in r.results
                ],
                "recorded": r.recorded,
            }
            for r in rows
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", required=True)
    parser.add_argument("--db", default=str(ROOT / "traces" / "data_engine.db"))
    parser.add_argument("--run-dir", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    run_dir = Path(args.run_dir) if args.run_dir else _discover(args.session)
    if run_dir is None:
        print(f"no run directory for session {args.session}", file=sys.stderr)
        return 2
    report = replay(args.session, db=Path(args.db), run_dir=run_dir)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    print(f"{report['session']}  {Path(report['run_dir']).name}")
    print(
        f"动作 {report['actions_with_assertions']} 条 | 断言判失败 {report['assertion_failed']}"
        f" | 无法判定 {report['assertion_unknown']} | 记录里失败 {report['recorded_failure']}"
    )
    for row in report["rows"]:
        print(
            f"  step {str(row['step']):>3} {row['action']:<18} {str(row['target']):<14}"
            f" {' '.join(row['verdicts']):<28} recorded={row['recorded']}"
        )
    return 0


def _discover(session: str) -> Path | None:
    """The archived run directory for ``session``: match by prefix or by status.json."""

    for path in sorted((ROOT / "traces").glob(f"*{session}*")):
        if path.is_dir() and (path / "steps.json").exists():
            return path
    for status in sorted((ROOT / "traces").glob("*/status.json")):
        try:
            payload = json.loads(status.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            str(payload.get("session_id") or "").startswith(session)
            and (status.parent / "steps.json").exists()
        ):
            return status.parent
    return None


if __name__ == "__main__":
    raise SystemExit(main())
