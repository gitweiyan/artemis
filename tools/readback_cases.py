#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Keep the readback's device regression set: collect from a run, or check it.

The unit test (`tests/unit/actions/test_readback_cases.py`) freezes what the readback decided on
real crops. This tool is how those cases get in and how they are re-checked without pytest:

    uv run python tools/readback_cases.py --check
    uv run python tools/readback_cases.py --collect --db traces/data_engine.db

``--collect`` takes every action record that archived its readback frame (``readback.frame``),
copies the frame into ``tests/fixtures/readback/`` and adds a case whose expectation is the
verdict the run recorded. A run that already disagreed with itself is not what this fixes — the
point is that a *later* rule change cannot silently move that verdict.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "readback"
CASES_FILE = FIXTURES / "cases.json"


def load_cases() -> dict:
    return json.loads(CASES_FILE.read_text(encoding="utf-8"))


def _verdict(case: dict):
    from artemis.actions.readback import default_reader, readback

    reader = default_reader()
    if reader is None:
        raise SystemExit("no OCR engine on this machine: cannot check the cases")
    item = {
        "action": "focus_and_input_text",
        "text": case["payload"],
        "target_box": case["box"],
        "clear_before_input": case["mode"] == "replace",
    }
    if case.get("model_point"):
        item["model_normalized_coordinates"] = case["model_point"]
    return readback(item, (FIXTURES / case["frame"]).read_bytes(), ocr=reader)


def check() -> int:
    cases = load_cases()["cases"]
    width = max(len(case["id"]) for case in cases)
    failures = 0
    for case in cases:
        verdict = _verdict(case)
        ok = (
            verdict.state == case["expected_state"]
            and verdict.after_text == case["expected_after_text"]
            and verdict.expand_steps == case["expected_expand_steps"]
        )
        mark = "PASS" if ok else "FAIL"
        print(
            f"[{mark}] {case['id']:<{width}}  expected={case['expected_state']:13}"
            f" after={case['expected_after_text']!r:16} steps={case['expected_expand_steps']}"
            f"  got={verdict.state:13} after={verdict.after_text!r:16} steps={verdict.expand_steps}"
        )
        failures += 0 if ok else 1
    print(f"\n{len(cases) - failures}/{len(cases)} cases hold")
    return 0 if failures == 0 else 1


def collect(db_path: Path) -> int:
    from artemis.actions.readback import default_reader, readback

    reader = default_reader()
    if reader is None:
        raise SystemExit("no OCR engine on this machine: cannot verify what is collected")
    data = load_cases()
    known = {(case["payload"], tuple(case["box"]), case["frame"]) for case in data["cases"]}
    added = 0
    connection = sqlite3.connect(db_path)
    rows = connection.execute(
        "select payload from traces where type='action' order by timestamp"
    ).fetchall()
    for (raw,) in rows:
        record = json.loads(raw)
        block = record.get("readback") or {}
        frame_name, box, payload = block.get("frame"), block.get("box"), block.get("payload")
        if not (frame_name and box and payload):
            continue
        source = db_path.parent / "images" / f"{frame_name}.jpg"
        if not source.exists():
            continue
        case_id = f"run_{block.get('state', 'unknown')}_{len(data['cases']) + 1}"
        target = FIXTURES / f"{case_id}.jpg"
        if not target.exists():
            target.write_bytes(source.read_bytes())
        key = (payload, tuple(box), target.name)
        if key in known:
            continue
        verdict = readback(
            {
                "action": "focus_and_input_text",
                "text": payload,
                "target_box": box,
                "clear_before_input": block.get("mode") == "replace",
            },
            target.read_bytes(),
            ocr=reader,
        )
        data["cases"].append(
            {
                "id": case_id,
                "frame": target.name,
                "payload": payload,
                "box": box,
                "mode": block.get("mode", "replace"),
                "expected_state": verdict.state,
                "expected_after_text": verdict.after_text,
                "expected_expand_steps": verdict.expand_steps,
                "note": f"collected from a run: recorded {block.get('state')}, reason {block.get('reason')!r}",
                "source": f"traces/images/{frame_name}.jpg",
            }
        )
        known.add(key)
        added += 1
    CASES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"collected {added} case(s) into {CASES_FILE.relative_to(ROOT)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="re-run every case and compare")
    parser.add_argument("--collect", action="store_true", help="add cases from a run's records")
    parser.add_argument("--db", default=str(ROOT / "traces" / "data_engine.db"))
    args = parser.parse_args(argv)
    if args.check == args.collect:
        parser.error("pass exactly one of --check or --collect")
    return check() if args.check else collect(Path(args.db))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
