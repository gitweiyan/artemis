"""Type-check the seam files and fail when a known error count grows (ADR-017 / G1).

``pyright-core.json`` protects the modules where L2 talks to L3 (action service, validator,
device runtime). Those files still carry a known backlog of type errors, so raw pyright
cannot be the gate: it would either be removed (the old state) or block every PR. This
script freezes the backlog per file in ``pyright-baseline.json`` and fails only on growth —
the same ratchet pattern ``quality_ratchet.py`` uses for broad excepts.

Usage:
    python scripts/pyright_ratchet.py            # check
    python scripts/pyright_ratchet.py --update   # rewrite the baseline (review the diff!)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "pyright-baseline.json"
PROJECT = ROOT / "pyright-core.json"


def _errors() -> dict[str, int]:
    proc = subprocess.run(
        ["uv", "run", "pyright", "--project", str(PROJECT), "--outputjson"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:], file=sys.stderr)
        raise SystemExit("pyright produced no parseable JSON")
    counts: dict[str, int] = {}
    for item in payload.get("generalDiagnostics", []):
        if item.get("severity") != "error":
            continue
        file = str(item.get("file") or "")
        try:
            key = Path(file).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            key = file
        counts[key] = counts.get(key, 0) + 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--update", action="store_true", help="rewrite the baseline")
    args = parser.parse_args()

    counts = _errors()
    if args.update:
        BASELINE.write_text(
            json.dumps(dict(sorted(counts.items())), indent=2) + "\n", encoding="utf-8"
        )
        print(f"baseline written: {sum(counts.values())} error(s) across {len(counts)} file(s)")
        return 0

    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else {}
    regressions: list[str] = []
    fixed: list[str] = []
    for file, count in sorted(counts.items()):
        allowed = int(baseline.get(file, 0))
        if count > allowed:
            regressions.append(f"{file}: {count} error(s) > baseline {allowed}")
    for file, allowed in sorted(baseline.items()):
        if counts.get(file, 0) < int(allowed):
            fixed.append(f"{file}: {counts.get(file, 0)} < {allowed} (lower the baseline)")

    total = sum(counts.values())
    print(f"pyright (seam files): {total} error(s) across {len(counts)} file(s)")
    for line in regressions:
        print(f"FAIL  {line}")
    for line in fixed:
        print(f"note  {line}")
    if regressions:
        print("RESULT: FAIL - a protected file gained type errors")
        return 1
    print("RESULT: PASS - no protected file gained type errors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
