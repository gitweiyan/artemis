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

``--organic`` adds a human-shaped layer for soaks against apps that screen out automation,
without touching the default measurement baseline:

* tap coordinates get a gaussian spread around the target (``--spread``, default ±30/1000,
  σ = spread/3, clipped to the box) instead of one exact pixel;
* inter-click gaps become log-normal (median = the configured gap mean) instead of uniform;
* an occasional long pause (``--pause-prob``, default 3% of cycles, 5-30 s) breaks the
  metronome.

    export ARTEMIS_ESP32_PORT=/dev/cu.usbmodemXXXX
    uv run python tools/tap_center_stress.py --dry-run            # plan only, no device
    uv run python tools/tap_center_stress.py --count 20 --yes     # a short rehearsal
    uv run python tools/tap_center_stress.py --organic --seed 42 --count 500 --yes

!! It clicks whatever is on screen, twice, per cycle. Put the phone on the home screen; a click can
!! open an app, press a button, or buy something, and there is no undo for a few thousand of them.
"""

from __future__ import annotations

import argparse
import math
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

#: --organic defaults. Spread is the clip box around the target, in pointer units; the
#: gaussian σ is spread/3, so ~99.7% of taps land inside the box.
ORGANIC_SPREAD = 30.0
ORGANIC_PAUSE_PROB = 0.03
LONG_PAUSE_MIN_S = 5.0
LONG_PAUSE_MAX_S = 30.0
#: Shape of the log-normal gap: median = the configured gap mean, so the mean tempo
#: stays where --gap-min/--gap-max put it, but the spread and tail are human-shaped.
GAP_LOG_SIGMA = 0.6
GAP_FLOOR_S = 0.01
GAP_CEILING_S = 2.0


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _jitter_point(x: int, y: int, spread: float, rng: random.Random) -> tuple[int, int]:
    """One human-shaped tap point: gaussian around the target, clipped to the spread box.

    Apps that screen for automation look at coordinate entropy, not motion: a thumb does not
    hit the same pixel twice, but it also does not wander — the spread is the contact patch.
    ``spread <= 0`` returns the exact point, so the default soak is untouched.
    """

    if spread <= 0:
        return x, y
    sigma = spread / 3.0

    def one(center: int) -> int:
        value = rng.gauss(center, sigma)
        return int(round(min(center + spread, max(center - spread, value))))

    return (
        min(POINTER_FRAME, max(0, one(x))),
        min(POINTER_FRAME, max(0, one(y))),
    )


def _human_gap(median: float, rng: random.Random) -> float:
    """One inter-click gap from a log-normal centred on ``median``.

    Human tap intervals are right-skewed: mostly quick, occasionally slow. A uniform gap
    with hard bounds is a machine fingerprint; this keeps the configured tempo but gives
    the distribution a tail. Bounded so a bad draw can never stall the soak.
    """

    centre = max(median, GAP_FLOOR_S)
    value = rng.lognormvariate(math.log(centre), GAP_LOG_SIGMA)
    return min(GAP_CEILING_S, max(GAP_FLOOR_S, value))


def _long_pause(rng: random.Random, probability: float) -> float:
    """Seconds of "looked away from the phone", or ``0.0``. A metronome is a fingerprint."""

    if probability <= 0 or rng.random() >= probability:
        return 0.0
    return rng.uniform(LONG_PAUSE_MIN_S, LONG_PAUSE_MAX_S)


def _cycle_seconds(args: argparse.Namespace) -> float:
    """Mean wall time of one two-``aclick`` cycle: two clicks, one gap, one wait."""

    if getattr(args, "organic", False):
        # Log-normal mean = median · e^(σ²/2); plus the expected long pause.
        pause = getattr(args, "pause_prob", 0.0) or 0.0
        mean_gap = (args.gap_min + args.gap_max) / 2 * math.exp(GAP_LOG_SIGMA**2 / 2)
        return mean_gap + args.wait + pause * (LONG_PAUSE_MIN_S + LONG_PAUSE_MAX_S) / 2
    return (args.gap_min + args.gap_max) / 2 + args.wait


def _plan(args: argparse.Namespace) -> None:
    spread = getattr(args, "spread", 0.0) or 0.0
    organic = getattr(args, "organic", False)
    point = f"{args.x}±{spread:.0f} {args.y}±{spread:.0f}" if spread > 0 else f"{args.x} {args.y}"
    gap_desc = (
        f"log-normal around {(args.gap_min + args.gap_max) / 2:.3f}s"
        if organic
        else f"{args.gap_min:.2f}-{args.gap_max:.2f}s"
    )
    if args.double:
        cycle = (
            f"amove {point} -> adclick {args.hold_ms} {args.gap_ms} "
            f"(firmware double-click) -> wait {args.wait:.2f}s"
        )
        per_cycle = args.wait
    else:
        cycle = f"amove {point} -> aclick -> {gap_desc} -> aclick -> wait {args.wait:.2f}s"
        per_cycle = _cycle_seconds(args)
    total = args.count * per_cycle
    print("Plan")
    print(f"  port            {args.port}")
    print(f"  cycle           {cycle}")
    print(f"  cycles          {args.count}  ({args.count * 2} clicks)")
    print(f"  expected time   {total / 60:.1f} min ({total:.0f}s) at the mean gap")
    print(f"  report every    {args.progress_every} cycles")
    if args.double:
        print(
            "  note            --gap-min/--gap-max are ignored in --double mode "
            "(the tempo is the firmware's hold+gap)"
        )
    if organic:
        pause_prob = getattr(args, "pause_prob", 0.0) or 0.0
        print(
            f"  organic         coordinate spread ±{spread:.0f} (σ={spread / 3:.0f}), "
            f"log-normal gaps, {pause_prob:.0%} of cycles pause "
            f"{LONG_PAUSE_MIN_S:.0f}-{LONG_PAUSE_MAX_S:.0f}s"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--port", default=os.environ.get(DEFAULT_PORT_ENV, ""), help="ESP32 serial port"
    )
    parser.add_argument("--count", type=int, default=10000, help="cycles to run (default 10000)")
    parser.add_argument("--x", type=int, default=500, help="amove x, 0..1000 (default 500)")
    parser.add_argument("--y", type=int, default=400, help="amove y, 0..1000 (default 400)")
    parser.add_argument(
        "--gap-min", type=float, default=0.05, help="shortest gap between the two clicks"
    )
    parser.add_argument(
        "--gap-max", type=float, default=0.08, help="longest gap between the two clicks"
    )
    parser.add_argument(
        "--double",
        action="store_true",
        help="one firmware `adclick` per cycle instead of two `aclick` round-trips (ADR-023)",
    )
    parser.add_argument(
        "--hold-ms", type=int, default=100, help="adclick press hold in ms (20..1000, default 100)"
    )
    parser.add_argument(
        "--gap-ms",
        type=int,
        default=100,
        help="adclick inter-click gap in ms (20..2000, default 100)",
    )
    parser.add_argument("--wait", type=float, default=3, help="pause after the second click")
    parser.add_argument("--progress-every", type=int, default=100, help="report cadence in cycles")
    parser.add_argument("--seed", type=int, default=None, help="seed the gaps for a repeatable run")
    parser.add_argument(
        "--organic",
        action="store_true",
        help="human-shaped taps: coordinate spread + log-normal gaps + occasional long pauses",
    )
    parser.add_argument(
        "--spread",
        type=float,
        default=None,
        help=f"coordinate spread around the target, 0..{POINTER_FRAME} pointer units "
        f"(default {ORGANIC_SPREAD:.0f} with --organic, 0 otherwise)",
    )
    parser.add_argument(
        "--pause-prob",
        type=float,
        default=None,
        help=f"probability that a cycle ends in a {LONG_PAUSE_MIN_S:.0f}-{LONG_PAUSE_MAX_S:.0f}s pause "
        f"(default {ORGANIC_PAUSE_PROB:.0%} with --organic, 0 otherwise)",
    )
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
    if args.spread is not None and not 0 <= args.spread <= POINTER_FRAME:
        parser.error(f"--spread must be 0..{POINTER_FRAME} pointer units")
    if args.pause_prob is not None and not 0 <= args.pause_prob <= 1:
        parser.error("--pause-prob must be 0..1")
    if not args.port:
        parser.error(f"no port: pass --port or set {DEFAULT_PORT_ENV}")

    # --organic bundles the defaults; an explicit flag wins over the bundle.
    if args.spread is None:
        args.spread = ORGANIC_SPREAD if args.organic else 0.0
    if args.pause_prob is None:
        args.pause_prob = ORGANIC_PAUSE_PROB if args.organic else 0.0

    _plan(args)

    if args.dry_run or not args.yes:
        rng = random.Random(args.seed)
        median = (args.gap_min + args.gap_max) / 2
        if args.organic:
            sample = [_human_gap(median, rng) for _ in range(5)]
            print(
                "\nFirst click gaps would be (log-normal): "
                + ", ".join(f"{value:.3f}s" for value in sample)
            )
        else:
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
        pauses_taken = 0
        for index in range(1, args.count + 1):
            median = (args.gap_min + args.gap_max) / 2
            gap = (
                _human_gap(median, rng) if args.organic else rng.uniform(args.gap_min, args.gap_max)
            )
            tap_x, tap_y = _jitter_point(args.x, args.y, args.spread, rng)
            try:
                move_latencies.append(control.mouse_move_abs(tap_x, tap_y))
                if args.double:
                    click_latencies.append(
                        control.mouse_double_click_abs(args.hold_ms, args.gap_ms)
                    )
                    clicks_done += 2
                    if args.organic:
                        time.sleep(gap)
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
            pause = _long_pause(rng, args.pause_prob)
            if pause:
                pauses_taken += 1
                time.sleep(pause)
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
    if args.organic:
        print(
            f"  organic          spread ±{args.spread:.0f}, log-normal gaps, "
            f"{pauses_taken} long pauses taken"
        )
    return 0 if cycles_done else 1


if __name__ == "__main__":
    raise SystemExit(main())
