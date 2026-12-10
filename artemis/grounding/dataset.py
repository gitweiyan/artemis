"""Build the grounding evaluation dataset from recorded runs (ADR-018 follow-up).

One sample = one described coordinate action, with

* ``llm_point``   — the point the acting model stated (normalized 0..1000),
* ``locator_point`` — what ``LocateAnything`` answered for the same description,
* ``dispatched_px`` — where the click was actually sent,
* ``outcome``      — the recorded result (success / incident / crop_change),
* ``image``        — the screenshot the decision was made on.

The locator's answer survives only in its log line (``LocateAnything <url> '<desc>'
-> [x, y] in N ms``), which is why the join is by session + description + proximity.
The point of the dataset is not "who is right" but to make every future disagreement
countable: agreement distance, override rate, and no-effect correlation.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

SAMPLE_SCHEMA_VERSION = 1

#: A description that names a region rather than an object. Grounding has no answer
#: for these ("what is at 'the blank area'?"), which is where the measured failures
#: came from.
_REGION_WORDS = ("空白", "區域", "区域", "area", "blank", "empty", "anywhere", "背景")
#: A locator answer further than this from the model's point is a substitution the
#: system currently applies without a bound.
DEFAULT_MAX_SHIFT_PX = 120.0

_LOCATE_RE = re.compile(
    r"LocateAnything\s+\S+\s+'(?P<desc>.*?)'\s+->\s+\[(?P<x>-?\d+),\s*(?P<y>-?\d+)\]\s+in\s+(?P<ms>[\d.]+)\s*ms"
)


@dataclass
class GroundingSample:
    sample_id: str
    session_id: str
    step_id: str | None
    timestamp: float
    platform: str | None
    action: str
    description: str
    description_kind: str
    llm_point: tuple[int, int]
    locator_point: tuple[int, int] | None
    locator_latency_ms: float | None
    dispatched_px: tuple[int, int] | None
    grid: tuple[int, int] | None
    success: bool
    incident: str | None
    crop_change: float | None
    image: str | None
    distance_px: float | None
    substituted: bool
    schema: int = SAMPLE_SCHEMA_VERSION

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def classify_description(description: str) -> str:
    """``region`` for a non-object target, else ``concrete``."""

    lowered = (description or "").lower()
    return "region" if any(word in lowered for word in _REGION_WORDS) else "concrete"


def distance_px(a: tuple[int, int], b: tuple[int, int], grid: tuple[int, int]) -> float:
    """Euclidean distance of two normalized points, in the frame's pixels."""

    dx = (a[0] - b[0]) * grid[0] / 1000.0
    dy = (a[1] - b[1]) * grid[1] / 1000.0
    return round((dx * dx + dy * dy) ** 0.5, 1)


def _grid_of(coords: list[int] | None, normalized: list[int] | None) -> tuple[int, int] | None:
    """Recover the pixel grid from a (pixel, normalized) pair of the same point."""

    if not coords or not normalized or len(coords) < 2 or len(normalized) < 2:
        return None
    if not normalized[0] or not normalized[1]:
        return None
    width = round(coords[0] * 1000.0 / normalized[0])
    height = round(coords[1] * 1000.0 / normalized[1])
    if 10 <= width <= 20000 and 10 <= height <= 20000:
        return int(width), int(height)
    return None


def _sample_id(session_id: str, step_id: str | None, timestamp: float, description: str) -> str:
    raw = f"{session_id}|{step_id}|{timestamp:.3f}|{description}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _payload(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _locator_answers(
    rows: Iterable[tuple[float, str]],
) -> list[tuple[float, str, tuple[int, int], float]]:
    """Every ``LocateAnything`` answer in one session, oldest first."""

    answers: list[tuple[float, str, tuple[int, int], float]] = []
    for timestamp, payload in rows:
        message = str(_payload(payload).get("message") or "")
        match = _LOCATE_RE.search(message)
        if not match:
            continue
        answers.append(
            (
                float(timestamp),
                match.group("desc"),
                (int(match.group("x")), int(match.group("y"))),
                float(match.group("ms")),
            )
        )
    answers.sort(key=lambda item: item[0])
    return answers


def _nearest_answer(
    answers: list[tuple[float, str, tuple[int, int], float]],
    description: str,
    timestamp: float,
    *,
    window_s: float = 60.0,
    used: set[int],
) -> tuple[int, tuple[int, int], float] | None:
    """The locator answer for this description belonging to this action.

    The action row is stamped when the action is *recorded*; the locator call comes
    after it (measured 5.6-6.3 s, then ~2 s of dispatch). So the answer is searched
    in ``[timestamp - 2 s, timestamp + window]``, nearest first — a future-dated
    answer is the causal one, not a coincidence.
    """

    best: tuple[float, int, tuple[int, int], float] | None = None
    for index, (when, desc, point, ms) in enumerate(answers):
        if index in used or desc != description:
            continue
        delta = when - timestamp
        if delta < -2.0 or delta > window_s:
            continue
        if best is None or delta < best[0]:
            best = (delta, index, point, ms)
    if best is None:
        return None
    return best[1], best[2], best[3]


def _image_path(images_dir: Path, name: str | None) -> Path | None:
    if not name:
        return None
    candidate = images_dir / f"{name}.jpg"
    return candidate if candidate.is_file() else None


def build_dataset(
    db_path: str | Path,
    *,
    out_dir: str | Path = "data/grounding",
    export_images: bool = True,
    session_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Extract samples from ``data_engine.db``; idempotent by ``sample_id``.

    Returns ``{"samples": [...], "added": n, "skipped": n, "without_locator": n}``.
    """

    db_path = Path(db_path)
    out_dir = Path(out_dir)
    images_out = out_dir / "images"
    images_out.mkdir(parents=True, exist_ok=True)
    manifest = out_dir / "samples.jsonl"

    existing: set[str] = set()
    if manifest.is_file():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            try:
                existing.add(str(json.loads(line)["sample_id"]))
            except (ValueError, KeyError, TypeError):
                continue

    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        where = ""
        params: list[Any] = []
        if session_ids:
            ids = list(session_ids)
            where = f"and session_id in ({','.join('?' * len(ids))})"
            params = ids
        sessions = {
            row["session_id"]: row
            for row in con.execute(f"select * from sessions where 1=1 {where}", params)
        }
        steps = {}
        for row in con.execute(f"select * from steps where 1=1 {where}", params):
            steps[(row["session_id"], row["step_id"])] = row

        samples: list[GroundingSample] = []
        added = skipped = without_locator = 0
        for session_id, row in sessions.items():
            logs = list(
                con.execute(
                    "select timestamp, payload from traces where session_id=? and type='log'"
                    " order by timestamp",
                    (session_id,),
                )
            )
            answers = _locator_answers([(r[0], r[1]) for r in logs])
            used: set[int] = set()
            device_info = _payload(row["device_info"])
            platform = str(device_info.get("mobile_platform") or "") or None
            actions = list(
                con.execute(
                    "select step_id, timestamp, payload from traces where session_id=?"
                    " and type='action' order by timestamp",
                    (session_id,),
                )
            )
            for action_row in actions:
                payload = _payload(action_row["payload"])
                action = payload.get("action") or {}
                description = str(action.get("target_description") or "").strip()
                normalized = action.get("normalized_coordinates")
                if not description or not (isinstance(normalized, list) and len(normalized) >= 2):
                    continue
                llm_point = (int(normalized[0]), int(normalized[1]))
                grid = _grid_of(action.get("coordinates"), normalized) or (1730, 1080)
                result = payload.get("result") or {}
                metrics = (result.get("metrics") if isinstance(result, dict) else None) or {}
                dispatched = None
                if isinstance(metrics.get("target_x"), (int, float)) and isinstance(
                    metrics.get("target_y"), (int, float)
                ):
                    dispatched = (int(metrics["target_x"]), int(metrics["target_y"]))
                crop = metrics.get("crop_change")
                timestamp = float(action_row["timestamp"] or 0.0)

                answer = _nearest_answer(answers, description, timestamp, used=used)
                locator_point = latency = None
                if answer is not None:
                    index, locator_point, latency = answer
                    used.add(index)

                step = steps.get((session_id, action_row["step_id"]))
                image_name = (
                    str(step["pre_image_name"]) if step and step["pre_image_name"] else None
                )
                image_rel = None
                source_image = _image_path(db_path.parent / "images", image_name)
                if source_image is not None:
                    if export_images:
                        target = images_out / source_image.name
                        if not target.exists():
                            shutil.copyfile(source_image, target)
                        image_rel = str(target)
                    else:
                        image_rel = str(source_image)

                sample = GroundingSample(
                    sample_id=_sample_id(session_id, action_row["step_id"], timestamp, description),
                    session_id=session_id,
                    step_id=action_row["step_id"],
                    timestamp=timestamp,
                    platform=platform,
                    action=str(action.get("action") or "tap"),
                    description=description,
                    description_kind=classify_description(description),
                    llm_point=llm_point,
                    locator_point=locator_point,
                    locator_latency_ms=latency,
                    dispatched_px=dispatched,
                    grid=grid,
                    success=bool(payload.get("success", False)),
                    incident=str(result.get("incident"))
                    if isinstance(result, dict) and result.get("incident")
                    else None,
                    crop_change=float(crop) if isinstance(crop, (int, float)) else None,
                    image=image_rel,
                    distance_px=distance_px(llm_point, locator_point, grid)
                    if locator_point
                    else None,
                    substituted=bool(
                        dispatched is not None
                        and distance_px(
                            llm_point,
                            (
                                round(dispatched[0] * 1000.0 / max(1, grid[0])),
                                round(dispatched[1] * 1000.0 / max(1, grid[1])),
                            ),
                            grid,
                        )
                        > 2.0
                    ),
                )
                if sample.sample_id in existing:
                    skipped += 1
                    continue
                if locator_point is None:
                    without_locator += 1
                samples.append(sample)
                existing.add(sample.sample_id)
                added += 1
    finally:
        con.close()

    if samples:
        with manifest.open("a", encoding="utf-8") as handle:
            for sample in samples:
                handle.write(json.dumps(sample.to_json(), ensure_ascii=False) + "\n")
    # JSON round-trip: callers must see the same shapes the manifest holds (tuples
    # would otherwise leak through `asdict` and disagree with `load_samples`).
    return {
        "samples": [json.loads(json.dumps(s.to_json(), ensure_ascii=False)) for s in samples],
        "added": added,
        "skipped": skipped,
        "without_locator": without_locator,
        "manifest": str(manifest),
    }


def load_samples(out_dir: str | Path = "data/grounding") -> list[dict[str, Any]]:
    manifest = Path(out_dir) / "samples.jsonl"
    if not manifest.is_file():
        return []
    samples = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        try:
            samples.append(json.loads(line))
        except ValueError:
            continue
    return samples


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def score_samples(
    samples: list[dict[str, Any]], *, max_shift_px: float = DEFAULT_MAX_SHIFT_PX
) -> dict[str, Any]:
    """Agreement, large shifts and outcome, plus a 0-100 score.

    The score rewards *bounded* substitution, not "never substitute":

        score = 100 - 60 * large_shift_rate - 40 * failure_rate

    ``large_shift_rate`` is the share of locator answers further than
    ``max_shift_px`` from the model's point (the 2026-11-18 failures were 400-1170 px),
    ``failure_rate`` the share of located actions that failed or produced no screen
    change. ``override_rate`` is reported for information only: a locator that moves a
    point by 7 px is the feature working, not a defect.
    """

    located = [s for s in samples if s.get("locator_point")]
    distances = [float(s["distance_px"]) for s in located if s.get("distance_px") is not None]
    moved = [s for s in located if (s.get("distance_px") or 0.0) > 2.0]
    large = [s for s in located if (s.get("distance_px") or 0.0) > max_shift_px]
    failed = [
        s
        for s in located
        if (not s.get("success")) or s.get("incident") in ("no_effect", "no_screen_change")
    ]
    regions = [s for s in located if s.get("description_kind") == "region"]
    region_large = [s for s in regions if (s.get("distance_px") or 0.0) > max_shift_px]

    def rate(part: int, whole: int) -> float:
        return round(part / whole, 4) if whole else 0.0

    large_rate = rate(len(large), len(located))
    failure_rate = rate(len(failed), len(located))
    score = round(max(0.0, 100.0 - 60.0 * large_rate - 40.0 * failure_rate), 1)
    return {
        "samples": len(samples),
        "sessions": len({s.get("session_id") for s in samples}),
        "with_locator": len(located),
        "region_descriptions": len(regions),
        "distance_px": {
            "p50": _percentile(distances, 0.50),
            "p90": _percentile(distances, 0.90),
            "p99": _percentile(distances, 0.99),
            "max": max(distances) if distances else 0.0,
            "within_max_shift": rate(
                sum(1 for value in distances if value <= max_shift_px), len(distances)
            ),
        },
        #: Informational: the locator moved the model's point at all (> 2 px).
        "override_rate": rate(len(moved), len(located)),
        "large_shift_rate": large_rate,
        "region_large_shift_rate": rate(len(region_large), len(regions)),
        "failure_rate": failure_rate,
        "score": score,
        "max_shift_px": max_shift_px,
        "failures": sorted(
            (s for s in located if (s.get("distance_px") or 0.0) > max_shift_px),
            key=lambda s: -(s.get("distance_px") or 0.0),
        ),
    }
