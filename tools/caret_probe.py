#!/usr/bin/env python3
"""ADR-021 §7 D6 probe: can a blinking caret be detected on the live UVC feed?

Three questions, three subcommands (no agent, no LLM, no package changes):

  --stability 60        can UvcStream sustain ~10 Hz, and does the content move?
  --record DIR 3        save a ~10 Hz frame sequence of a focused text field
  --detect DIR BOX      report caret blink cycles in that sequence
  --selftest            synthetic frames: the detector must find a 2 px line that toggles

A caret is a *narrow, tall, polarity-neutral* feature: 1–4 columns whose mean
deviates from the crop mean, plus a contiguous run of deviating pixels covering most
of the field height. Polarity-neutral matters: a dark caret on white and a light
caret on dark are the same feature.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageStat


# --- detector ------------------------------------------------------------------------


def _crop(frame: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    return frame.convert("L").crop(box)


def caret_columns(
    crop: Image.Image,
    *,
    max_width: int = 4,
    min_run_fraction: float = 0.55,
    min_contrast: float = 25.0,
) -> list[tuple[int, int, float]]:
    """Column runs that look like a caret: [(x_start, x_end, contrast), ...]."""

    width, height = crop.size
    if width < 3 or height < 8:
        return []
    pixels = crop.load()
    column_mean: list[float] = []
    for x in range(width):
        total = 0
        for y in range(height):
            total += pixels[x, y]
        column_mean.append(total / height)
    baseline = sum(column_mean) / width
    runs: list[tuple[int, int, float]] = []
    x = 0
    while x < width:
        if abs(column_mean[x] - baseline) < min_contrast:
            x += 1
            continue
        start, polarity = x, column_mean[x] > baseline
        while (
            x < width
            and abs(column_mean[x] - baseline) >= min_contrast
            and (column_mean[x] > baseline) == polarity
        ):
            x += 1
        end = x - 1
        if end - start + 1 > max_width:
            continue
        # a caret must run tall: most pixels in the run deviate from the baseline
        tall = 0
        for y in range(height):
            for cx in range(start, end + 1):
                if abs(pixels[cx, y] - baseline) >= min_contrast:
                    tall += 1
                    break
        if tall / height >= min_run_fraction:
            runs.append((start, end, round(abs(column_mean[start] - baseline), 1)))
    return runs


def detect_sequence(frames: list[Path], box: tuple[int, int, int, int]) -> dict:
    """Per-frame caret presence + blink statistics."""

    presence: list[bool] = []
    widths: list[int] = []
    for path in frames:
        with Image.open(path) as image:
            runs = caret_columns(_crop(image, box))
        presence.append(bool(runs))
        widths.extend(end - start + 1 for start, end, _ in runs)
    transitions = sum(1 for a, b in zip(presence, presence[1:]) if a != b)
    # Presence alone is not a caret: the home screen's Dock edge reports a thin tall line
    # in every frame (24/24 present, 0 transitions, measured 2026-11-24). A caret *blinks*.
    if transitions >= 2:
        verdict = "caret"
    elif presence and all(presence):
        verdict = "static_line"
    else:
        verdict = "none"
    return {
        "frames": len(presence),
        "present_frames": sum(presence),
        "present_ratio": round(sum(presence) / max(1, len(presence)), 3),
        "transitions": transitions,
        "cycles": transitions // 2,
        "caret_widths": sorted(set(widths)),
        "verdict": verdict,
        "presence": ["1" if item else "0" for item in presence],
    }


# --- capture -------------------------------------------------------------------------


def _stream():
    from artemis.adapters.uvc import UvcStream
    from artemis.drivers.ios.config import IosRuntimeConfig

    config = IosRuntimeConfig.from_env()
    return UvcStream(config.uvc_device, size=config.uvc_size, crop=config.uvc_crop)


def stability(seconds: float, interval: float) -> int:
    stream = _stream()
    started = time.monotonic()
    cpu0 = resource.getrusage(resource.RUSAGE_SELF).ru_utime
    hashes: list[str] = []
    frames = 0
    while time.monotonic() - started < seconds:
        frame = stream.grab_latest()
        hashes.append(hashlib.sha1(frame.image).hexdigest()[:10])
        frames += 1
        time.sleep(interval)
    elapsed = time.monotonic() - started
    cpu = resource.getrusage(resource.RUSAGE_SELF).ru_utime - cpu0
    unique = len(set(hashes))
    longest_run = run = 1
    for a, b in zip(hashes, hashes[1:]):
        run = run + 1 if a == b else 1
        longest_run = max(longest_run, run)
    report = {
        "seconds": round(elapsed, 1),
        "frames": frames,
        "fps": round(frames / elapsed, 1),
        "unique_frames": unique,
        "freeze_ratio": round(1 - unique / max(1, frames), 3),
        "longest_identical_run": longest_run,
        "cpu_seconds": round(cpu, 2),
        "cpu_pct": round(100 * cpu / elapsed, 1),
    }
    print(json.dumps(report, ensure_ascii=False))
    return 0


def record(out_dir: str, seconds: float, interval: float, box: str | None) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    stream = _stream()
    crop_box = tuple(int(v) for v in box.split(",")) if box else None
    started = time.monotonic()
    hashes: list[str] = []
    index = 0
    while time.monotonic() - started < seconds:
        frame = stream.grab_latest()
        image = Image.open(__import__("io").BytesIO(frame.image))
        if crop_box:
            image = image.crop(crop_box)
        image.save(out / f"{index:03d}.png")
        hashes.append(hashlib.sha1(frame.image).hexdigest()[:8])
        index += 1
        time.sleep(interval)
    print(
        json.dumps(
            {"dir": str(out), "frames": index, "unique": len(set(hashes))}, ensure_ascii=False
        )
    )
    return 0


def selftest() -> int:
    """A 2 px line that toggles must produce cycles; a flat crop must not."""

    failures: list[str] = []
    size = (60, 40)
    box = (0, 0, size[0], size[1])
    paths: list[Path] = []
    tmp = Path("/tmp/caret_selftest")
    tmp.mkdir(exist_ok=True)
    for index in range(6):
        image = Image.new("L", size, 240)
        if index % 2 == 0:  # caret on in even frames
            for y in range(8, 34):
                for x in (20, 21):
                    image.putpixel((x, y), 20)
        path = tmp / f"{index:03d}.png"
        image.save(path)
        paths.append(path)
    result = detect_sequence(paths, box)
    if result["cycles"] < 2:
        failures.append(f"blink not detected: {result}")
    flat_dir = Path("/tmp/caret_selftest_flat")
    flat_dir.mkdir(exist_ok=True)
    flat_paths = []
    for index in range(6):
        image = Image.new("L", size, 240)
        image.putpixel((30, 20), 235)
        path = flat_dir / f"{index:03d}.png"
        image.save(path)
        flat_paths.append(path)
    flat = detect_sequence(flat_paths, box)
    if flat["present_frames"] > 0:
        failures.append(f"false positive on a flat crop: {flat}")
    if failures:
        print("FAILED: " + " | ".join(failures))
        return 1
    print(f"selftest OK (cycles={result['cycles']}, widths={result['caret_widths']}, flat=0)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stability", type=float, default=0.0, metavar="SECONDS")
    parser.add_argument("--record", type=str, default="", metavar="DIR")
    parser.add_argument("--detect", type=str, default="", metavar="DIR")
    parser.add_argument("--box", type=str, default="", metavar="X1,Y1,X2,Y2")
    parser.add_argument("--seconds", type=float, default=3.0)
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.stability:
        return stability(args.stability, args.interval)
    if args.record:
        return record(args.record, args.seconds, args.interval, args.box or None)
    if args.detect:
        if not args.box:
            parser.error("--detect needs --box")
        box = tuple(int(v) for v in args.box.split(","))
        frames = sorted(Path(args.detect).glob("*.png"))
        print(json.dumps(detect_sequence(frames, box), ensure_ascii=False))
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
