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

"""Soak the absolute pointer: `amove 500 500`, click twice, wait, repeat.

One cycle is exactly the firmware conversation, with no gesture abstraction in between:

    amove 500 500          # absolute pointer to the middle of the screen
    aclick                 # click
    <0.1-0.3 s>
    aclick                 # click again
    <1 s>
    ... repeat

With ``--double`` each cycle is one firmware ``adclick`` (ADR-023) instead: the pair's
press/release/gap runs inside the firmware, so press-to-press is hold+gap (~200 ms)
instead of ~430-480 ms of UART round-trips that iOS reads as two single clicks.
``--hold-ms``/``--gap-ms`` tune that tempo (20..1000 / 20..2000).

It is deliberately dumb — same point, same pair of clicks — so that anything drifting shows up in
the summary (rising ack latency, a dropped line, a `mounted=0` reconnect) instead of hiding inside
a task that only half worked.

    export ARTEMIS_ESP32_PORT=/dev/cu.usbmodemXXXX
    uv run python tools/tap_center_stress.py --dry-run            # plan only, no device
    uv run python tools/tap_center_stress.py --count 20 --yes     # a short rehearsal

!! It clicks whatever is on screen, twice, per cycle. Put the phone on the home screen; a click can
!! open an app, press a button, or buy something, and there is no undo for a few thousand of them.
"""

from __future__ import annotations

import argparse
import os
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_PORT_ENV = "ARTEMIS_ESP32_PORT"
#: Give up after this many failed commands in a row: one bad line is data, five is a dead rig.
MAX_CONSECUTIVE_FAILURES = 5
#: The absolute pointer's frame, as the firmware defines it (`amove <x> <y>`, 0..1000).
POINTER_FRAME = 1000


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _cycle_seconds(args: argparse.Namespace) -> float:
    """Mean wall time of one two-``aclick`` cycle: two clicks, one gap, one wait."""

    return (args.gap_min + args.gap_max) / 2 + args.wait


def _plan(args: argparse.Namespace) -> None:
    if args.double:
        cycle = (f"amove {args.x} {args.y} -> adclick {args.hold_ms} {args.gap_ms} "
                 f"(firmware double-click) -> wait {args.wait:.2f}s")
        per_cycle = args.wait
    else:
        cycle = (f"amove {args.x} {args.y} -> aclick -> "
                 f"{args.gap_min:.2f}-{args.gap_max:.2f}s -> aclick -> wait {args.wait:.2f}s")
        per_cycle = _cycle_seconds(args)
    total = args.count * per_cycle
    print("Plan")
    print(f"  port            {args.port}")
    print(f"  cycle           {cycle}")
    print(f"  cycles          {args.count}  ({args.count * 2} clicks)")
    print(f"  expected time   {total / 60:.1f} min ({total:.0f}s) at the mean gap")
    print(f"  report every    {args.progress_every} cycles")
    if args.double:
        print("  note            --gap-min/--gap-max are ignored in --double mode "
              "(the tempo is the firmware's hold+gap)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--port", default=os.environ.get(DEFAULT_PORT_ENV, ""), help="ESP32 serial port")
    parser.add_argument("--count", type=int, default=10000, help="cycles to run (default 10000)")
    parser.add_argument("--x", type=int, default=500, help="amove x, 0..1000 (default 500)")
    parser.add_argument("--y", type=int, default=400, help="amove y, 0..1000 (default 400)")
    parser.add_argument("--gap-min", type=float, default=0.05, help="shortest gap between the two clicks")
    parser.add_argument("--gap-max", type=float, default=0.08, help="longest gap between the two clicks")
    parser.add_argument(
        "--double",
        action="store_true",
        help="one firmware `adclick` per cycle instead of two `aclick` round-trips (ADR-023)",
    )
    parser.add_argument("--hold-ms", type=int, default=100, help="adclick press hold in ms (20..1000, default 100)")
    parser.add_argument("--gap-ms", type=int, default=100, help="adclick inter-click gap in ms (20..2000, default 100)")
    parser.add_argument("--wait", type=float, default=3, help="pause after the second click")
    parser.add_argument("--progress-every", type=int, default=100, help="report cadence in cycles")
    parser.add_argument("--seed", type=int, default=None, help="seed the gaps for a repeatable run")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, open nothing")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="actually click; without it the script only prints the plan (clicks are not undoable)",
    )
    args = parser.parse_args(argv)

    if args.count <= 0:
        parser.error("--count must be positive")
    if not 0 <= args.gap_min <= args.gap_max:
        parser.error("need 0 <= --gap-min <= --gap-max")
    if args.wait < 0:
        parser.error("--wait must not be negative")
    if not (0 <= args.x <= POINTER_FRAME and 0 <= args.y <= POINTER_FRAME):
        parser.error(f"--x/--y are firmware pointer coordinates, 0..{POINTER_FRAME}")
    if args.double and not (20 <= args.hold_ms <= 1000):
        parser.error("--hold-ms must be 20..1000")
    if args.double and not (20 <= args.gap_ms <= 2000):
        parser.error("--gap-ms must be 20..2000")
    if not args.port:
        parser.error(f"no port: pass --port or set {DEFAULT_PORT_ENV}")

    _plan(args)

    if args.dry_run or not args.yes:
        rng = random.Random(args.seed)
        sample = [rng.uniform(args.gap_min, args.gap_max) for _ in range(5)]
        print("\nFirst click gaps would be: " + ", ".join(f"{value:.3f}s" for value in sample))
        if not args.dry_run:
            print("\nRefusing to click without --yes: thousands of clicks cannot be undone.")
        return 0

    from artemis.adapters.legacy_control import Esp32HidControl

    rng = random.Random(args.seed)
    control = Esp32HidControl(args.port)
    move_latencies: list[float] = []
    click_latencies: list[float] = []
    cycles_done = 0
    clicks_done = 0
    failures = 0
    reconnects = 0
    started = time.monotonic()

    try:
        state = control.preflight()
        print(f"preflight ok: {state}\n", flush=True)
        for index in range(1, args.count + 1):
            gap = rng.uniform(args.gap_min, args.gap_max)
            try:
                move_latencies.append(control.mouse_move_abs(args.x, args.y))
                if args.double:
                    click_latencies.append(
                        control.mouse_double_click_abs(args.hold_ms, args.gap_ms)
                    )
                    clicks_done += 2
                else:
                    click_latencies.append(control.mouse_click_abs())
                    clicks_done += 1
                    time.sleep(gap)
                    click_latencies.append(control.mouse_click_abs())
                    clicks_done += 1
            except Exception as error:  # noqa: BLE001 - a dead rig must be reported, not raised
                failures += 1
                print(f"  cycle {index} failed: {error!r}", flush=True)
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    print(f"aborting after {failures} consecutive failures", flush=True)
                    break
                try:
                    control.close()
                    reconnects += 1
                    state = control.preflight()
                    print(f"  reconnected: {state}", flush=True)
                    failures = 0
                except Exception as reconnect_error:  # noqa: BLE001
                    print(f"  reconnect failed: {reconnect_error!r}", flush=True)
                time.sleep(1.0)
                continue

            failures = 0
            cycles_done += 1
            if index % max(1, args.progress_every) == 0 or index == args.count:
                elapsed = time.monotonic() - started
                rate = cycles_done / elapsed if elapsed else 0.0
                print(
                    f"  {index}/{args.count} cycles  {elapsed / 60:.1f} min"
                    f"  {rate:.2f} cycles/s  last move {move_latencies[-1]:.0f} ms"
                    f"  last click {click_latencies[-1]:.0f} ms",
                    flush=True,
                )
            if args.wait > 0:
                time.sleep(args.wait)
    except KeyboardInterrupt:
        print("\ninterrupted", flush=True)
    finally:
        control.close()

    elapsed = time.monotonic() - started
    print("\nSummary")
    print(f"  cycles           {cycles_done}/{args.count}")
    print(f"  clicks sent      {clicks_done}")
    print(f"  elapsed          {elapsed / 60:.1f} min ({elapsed:.0f}s)")
    if elapsed:
        print(f"  average rate     {cycles_done / elapsed:.2f} cycles/s")
    if move_latencies:
        print(
            f"  amove ack        p50 {statistics.median(move_latencies):.0f} ms"
            f"  p95 {_percentile(move_latencies, 0.95):.0f} ms"
            f"  max {max(move_latencies):.0f} ms"
        )
    if click_latencies:
        print(
            f"  aclick ack       p50 {statistics.median(click_latencies):.0f} ms"
            f"  p95 {_percentile(click_latencies, 0.95):.0f} ms"
            f"  max {max(click_latencies):.0f} ms"
        )
    print(f"  failures         {failures} (consecutive at exit)")
    print(f"  reconnects       {reconnects}")
    return 0 if cycles_done else 1


if __name__ == "__main__":
    raise SystemExit(main())
