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

"""Tap the middle of the phone, over and over, and report what the rig did.

A soak test for the HID click path: one tap every 0.5–0.8 s, for as many taps as you ask (10000 by
default, about 1h48m). It is deliberately dumb — same point, random pacing — so that anything that
drifts shows up as latency growth, dropped acknowledgements or a `mounted=0` reconnect rather than
as a task that half worked.

    export ARTEMIS_ESP32_PORT=/dev/cu.usbmodemXXXX
    uv run python tools/tap_center_stress.py --dry-run          # plan only, no device
    uv run python tools/tap_center_stress.py --count 100 --yes   # a short rehearsal

!! It taps whatever is on screen. Put the phone on the home screen, and keep in mind that a centre
!! tap can open an app, press a button, or buy something. There is no undo for 10000 taps.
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
#: Every iPhone this rig has driven reports 1080x2400 device pixels through UVC.
DEFAULT_SCREEN = (1080, 2400)
#: Give up after this many failures in a row: one bad tap is data, ten is a dead rig.
MAX_CONSECUTIVE_FAILURES = 5


def _parse_screen(text: str) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in text.lower().split("x", 1))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT, e.g. 1080x2400") from exc
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError("screen dimensions must be positive")
    return width, height


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _plan(args: argparse.Namespace, centre: tuple[int, int]) -> None:
    mean_interval = (args.min_interval + args.max_interval) / 2
    total = args.count * mean_interval
    print("Plan")
    print(f"  port            {args.port}")
    print(f"  screen          {args.screen[0]}x{args.screen[1]}  -> centre {centre[0]},{centre[1]}")
    print(f"  taps            {args.count}")
    print(f"  interval        {args.min_interval:.2f}-{args.max_interval:.2f}s (random, per tap)")
    print(f"  expected time   {total / 60:.1f} min ({total:.0f}s) at the mean interval")
    print(f"  report every    {args.progress_every} taps")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", default=os.environ.get(DEFAULT_PORT_ENV, ""), help="ESP32 serial port")
    parser.add_argument("--count", type=int, default=10000, help="number of taps (default 10000)")
    parser.add_argument("--min-interval", type=float, default=0.5, help="shortest gap between taps")
    parser.add_argument("--max-interval", type=float, default=0.8, help="longest gap between taps")
    parser.add_argument("--screen", type=_parse_screen, default=DEFAULT_SCREEN, help="device WxH")
    parser.add_argument("--progress-every", type=int, default=100, help="report cadence in taps")
    parser.add_argument("--seed", type=int, default=None, help="seed the pacing for a repeatable run")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, open nothing")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="actually tap; without it the script only prints the plan (the taps are not undoable)",
    )
    args = parser.parse_args(argv)

    if args.count <= 0:
        parser.error("--count must be positive")
    if not 0 <= args.min_interval <= args.max_interval:
        parser.error("need 0 <= --min-interval <= --max-interval")
    if not args.port:
        parser.error(f"no port: pass --port or set {DEFAULT_PORT_ENV}")

    centre = (args.screen[0] // 2, args.screen[1] // 2)
    _plan(args, centre)

    if args.dry_run or not args.yes:
        rng = random.Random(args.seed)
        sample = [rng.uniform(args.min_interval, args.max_interval) for _ in range(5)]
        print("\nFirst intervals would be: " + ", ".join(f"{value:.3f}s" for value in sample))
        if not args.dry_run:
            print("\nRefusing to tap without --yes: 10000 centre taps cannot be undone.")
        return 0

    from artemis.adapters.legacy_control import Esp32HidControl
    from artemis.core.reflex_contract import Gesture

    rng = random.Random(args.seed)
    control = Esp32HidControl(args.port, screen=args.screen)
    latencies: list[float] = []
    failures = 0
    reconnects = 0
    started = time.monotonic()

    try:
        state = control.preflight()
        print(f"preflight ok: {state}\n", flush=True)
        for index in range(1, args.count + 1):
            interval = rng.uniform(args.min_interval, args.max_interval)
            tap_started = time.monotonic()
            try:
                latency = control.dispatch(Gesture.tap(*centre, description="centre soak"))
            except Exception as error:  # noqa: BLE001 - a dead rig must be reported, not raised
                failures += 1
                print(f"  tap {index} failed: {error!r}", flush=True)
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
            latencies.append(latency)
            if index % max(1, args.progress_every) == 0 or index == args.count:
                elapsed = time.monotonic() - started
                rate = index / elapsed if elapsed else 0.0
                print(
                    f"  {index}/{args.count} taps  {elapsed / 60:.1f} min"
                    f"  {rate:.2f} taps/s  last {latency:.0f} ms",
                    flush=True,
                )
            remaining = interval - (time.monotonic() - tap_started)
            if remaining > 0:
                time.sleep(remaining)
    except KeyboardInterrupt:
        print("\ninterrupted", flush=True)
    finally:
        control.close()

    elapsed = time.monotonic() - started
    print("\nSummary")
    print(f"  taps dispatched  {len(latencies)}")
    print(f"  elapsed          {elapsed / 60:.1f} min ({elapsed:.0f}s)")
    if elapsed:
        print(f"  average rate     {len(latencies) / elapsed:.2f} taps/s")
    if latencies:
        print(
            f"  ack latency      p50 {statistics.median(latencies):.0f} ms"
            f"  p95 {_percentile(latencies, 0.95):.0f} ms"
            f"  max {max(latencies):.0f} ms"
        )
    print(f"  failures         {failures} (consecutive at exit)")
    print(f"  reconnects       {reconnects}")
    return 0 if len(latencies) else 1


if __name__ == "__main__":
    raise SystemExit(main())
