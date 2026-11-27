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

"""Shadow assertions: what a step promised should happen (ADR-021 §2.2, phase A).

A step today says only "do this"; nothing says "and afterwards the screen should look
like that", so a failed step is indistinguishable from a successful one until a model
looks at the next frame — which is why the 2026-11-24 JD run retried the same search
box six times (four precheck refusals, two `no_effect` focus clicks).

This module is the **shadow** implementation: it evaluates four assertion primitives so
their verdicts can be recorded next to real outcomes and the escalation thresholds can
be calibrated from data. Nothing here blocks an action, and nothing here is a public
DTO yet (``ActionChunk``/``Assertion`` enter the contract only when ADR-021 is accepted).

Primitives and what they answer:

* ``region_changed``   -- did the target's rectangle change at all (the step did something);
* ``text_appeared``    -- does the typed text now appear inside the field (the keystrokes landed);
* ``overlay_absent``   -- is the target still uncovered (a modal did not take over);
* ``foreground_is``    -- is the expected app frontmost (only where a window port exists).

A verdict is three-valued: ``True`` / ``False`` / ``None`` (``None`` = this platform or
this frame cannot answer; never treated as a failure).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Callable, Iterable, Sequence

from PIL import Image, ImageChops, ImageStat

__all__ = [
    "ASSERTION_RULES",
    "Assertion",
    "AssertionResult",
    "AssertionRule",
    "Box",
    "evaluate",
    "evaluate_all",
    "infer_assertions",
]

#: Normalized 0..1000 rectangle: (left, top, right, bottom).
Box = tuple[int, int, int, int]

KINDS = ("region_changed", "text_appeared", "overlay_absent", "foreground_is", "caret_visible")

#: How a payload may appear in a field. ``contains`` is absent on purpose.
MATCH_MODES = ("full", "suffix")
#: OCR noise after the payload ("AirPodsProx" for "AirPods Pro", the clear button read as
#: a letter). Anything longer is a different word, not noise.
OCR_TAIL_TOLERANCE = 2

#: A pixel differs when its grey level moves by more than this (JPEG noise floor).
DIFF_THRESHOLD = 15
#: Default share of pixels that must change for ``region_changed`` to pass.
#: Measured 2026-11-24 over two real runs: genuine screen reactions were 0.29–0.99,
#: while a caret appearing and a swipe that did not scroll were 0.0022 and 0.0224. 0.02
#: therefore sits below every real change and above the caret-only ones.
DEFAULT_MIN_CHANGED = 0.02
#: A change this small cannot be called either way. Escalating on it would flag a caret;
#: passing it would hide a dead click. The verdict is ``None`` (unknown), not a failure.
WEAK_CHANGE_FLOOR = 0.002
#: An overlay is "a big flat block that was not there before" (share of the box).
DEFAULT_OVERLAY_SHARE = 0.35
#: Colours within this many grey levels count as the same flat colour.
DEFAULT_FLAT_TOLERANCE = 6
#: A caret column must stand this far from the field's mean grey level (measured 2026-11-24:
#: the assistive/typing caret reads 40+ levels away on every UI this rig has seen).
DEFAULT_CARET_CONTRAST = 25


@dataclass(frozen=True)
class Assertion:
    """One claim about the screen after a step, in the agent's 0..1000 grid."""

    kind: str
    box: Box | None = None
    text: str = ""
    #: How ``text`` must appear in the field: ``full`` (the field holds exactly the
    #: payload — a cleared field) or ``suffix`` (the field ends with it — an append).
    #: There is deliberately no "contains": a substring hit is what lets
    #: ``AirPods Pro Max`` pass for ``AirPods Pro`` (ADR-021 A4).
    match: str = "suffix"
    min_changed: float = DEFAULT_MIN_CHANGED
    app_family: str = ""
    timeout_ms: int = 0

    def __post_init__(self) -> None:
        kind = str(self.kind or "").strip().lower()
        if kind not in KINDS:
            raise ValueError(f"unknown assertion kind {self.kind!r}; use one of {KINDS}")
        object.__setattr__(self, "kind", kind)
        if self.box is not None:
            try:
                left, top, right, bottom = (int(value) for value in self.box)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"box must be four integers, got {self.box!r}") from exc
            if right <= left or bottom <= top:
                raise ValueError(f"box must have positive area, got {self.box!r}")
            object.__setattr__(self, "box", (left, top, right, bottom))
        if kind in ("region_changed", "text_appeared", "overlay_absent", "caret_visible") and self.box is None:
            raise ValueError(f"{kind} needs a box")
        if self.match not in MATCH_MODES:
            raise ValueError(f"unknown match mode {self.match!r}; use one of {MATCH_MODES}")


@dataclass(frozen=True)
class AssertionResult:
    """Three-valued verdict plus the evidence behind it."""

    kind: str
    ok: bool | None
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def failed(self) -> bool:
        return self.ok is False


def _squash(value: str) -> str:
    """Lower-case and drop whitespace, so OCR's spacing cannot decide the verdict."""

    return "".join(str(value or "").split()).lower()


def _crop(frame: bytes, box: Box) -> Image.Image | None:
    try:
        image = Image.open(BytesIO(frame)).convert("L")
    except (OSError, ValueError):
        return None
    width, height = image.size
    left = int(box[0] / 1000 * width)
    top = int(box[1] / 1000 * height)
    right = int(box[2] / 1000 * width)
    bottom = int(box[3] / 1000 * height)
    if right <= left or bottom <= top:
        return None
    return image.crop((left, top, right, bottom))


def _changed_share(before: Image.Image, after: Image.Image) -> float:
    if before.size != after.size:
        return 1.0
    diff = ImageChops.difference(before, after)
    changed = sum(1 for value in diff.getdata() if value > DIFF_THRESHOLD)
    return changed / max(1, before.width * before.height)


def _flattest_share(image: Image.Image, tolerance: int = DEFAULT_FLAT_TOLERANCE) -> float:
    """Share of pixels within ``tolerance`` of the image's median grey level."""

    values = list(image.getdata())
    if not values:
        return 0.0
    values.sort()
    median = values[len(values) // 2]
    near = sum(1 for value in values if abs(value - median) <= tolerance)
    return near / len(values)


def _region_changed(assertion: Assertion, before: bytes | None, after: bytes | None) -> AssertionResult:
    if before is None or after is None:
        return AssertionResult(assertion.kind, None, {"reason": "no before/after frame"})
    a, b = _crop(before, assertion.box), _crop(after, assertion.box)
    if a is None or b is None:
        return AssertionResult(assertion.kind, None, {"reason": "box outside the frame"})
    share = _changed_share(a, b)
    if share >= assertion.min_changed:
        verdict: bool | None = True
    elif share >= WEAK_CHANGE_FLOOR:
        # A caret, a focus ring, a one-pixel scroll: real but not a conclusion.
        verdict = None
    else:
        verdict = False
    return AssertionResult(
        assertion.kind,
        verdict,
        {
            "changed_share": round(share, 4),
            "min_changed": assertion.min_changed,
            "weak_change": verdict is None,
        },
    )


def _text_appeared(
    assertion: Assertion,
    after: bytes | None,
    ocr: Callable[[bytes], str] | None,
) -> AssertionResult:
    if after is None:
        return AssertionResult(assertion.kind, None, {"reason": "no after frame"})
    if ocr is None:
        return AssertionResult(assertion.kind, None, {"reason": "no OCR available"})
    crop = _crop(after, assertion.box)
    if crop is None:
        return AssertionResult(assertion.kind, None, {"reason": "box outside the frame"})
    buffer = BytesIO()
    crop.save(buffer, "PNG")
    text = str(ocr(buffer.getvalue()) or "")
    wanted = _squash(assertion.text)
    # OCR splits and drops spaces freely ("AirPodsProx" for "AirPods Pro"): compare on a
    # space-free, lower-cased form or every multi-word payload reads as "did not land"
    # (measured 2026-11-25 on the JD field).
    squashed = _squash(text)

    def _tail_is_noise(tail: str) -> bool:
        """Whether what follows the payload is chrome/OCR noise rather than a longer word.

        ``AirPods Pro Max`` must not pass for ``AirPods Pro`` (the following ASCII word is
        "max", three letters), while UI chrome after the field ("已输入") or a single
        mis-read glyph ("AirPodsProx") must not fail it.
        """

        prefix = ""
        for character in tail:
            if character.isascii() and character.isalnum():
                prefix += character
            else:
                break
        return len(prefix) <= OCR_TAIL_TOLERANCE

    if not wanted:
        found = False
    elif assertion.match == "full":
        found = squashed == wanted or (
            squashed.startswith(wanted) and _tail_is_noise(squashed[len(wanted):])
        )
    else:
        # Append mode: the field may hold a prefix, but never a longer word
        # ("AirPods Pro Max" must not pass for "AirPods Pro"; an OCR artefact may).
        index = squashed.rfind(wanted)
        found = index >= 0 and _tail_is_noise(squashed[index + len(wanted):])
    return AssertionResult(
        assertion.kind,
        found,
        {"ocr_text": text[:120], "wanted": wanted[:60], "match": assertion.match},
    )


def _overlay_absent(assertion: Assertion, before: bytes | None, after: bytes | None) -> AssertionResult:
    """A modal is "a large flat block that was not in the box before".

    Deliberately crude: a permission sheet, a login wall, and a cookie banner all read as
    one flat colour over most of the target rectangle. Text-heavy changes (the field now
    shows a query) stay below the flatness threshold.
    """

    if before is None or after is None:
        return AssertionResult(assertion.kind, None, {"reason": "no before/after frame"})
    a, b = _crop(before, assertion.box), _crop(after, assertion.box)
    if a is None or b is None:
        return AssertionResult(assertion.kind, None, {"reason": "box outside the frame"})
    flat_before, flat_after = _flattest_share(a), _flattest_share(b)
    covered = flat_after >= DEFAULT_OVERLAY_SHARE and flat_after > flat_before + 0.15
    return AssertionResult(
        assertion.kind,
        not covered,
        {"flat_before": round(flat_before, 3), "flat_after": round(flat_after, 3)},
    )


def _caret_visible(assertion: Assertion, before: bytes | None) -> AssertionResult:
    """A thin, tall, polarity-neutral line inside the field means "this takes text".

    One frame is enough: the caret blinks, so a single sample can miss the *dark* phase,
    but "I can see a caret" is already a positive answer — using two frames only turns a
    cheap read into a 100 ms wait. The mirror case (nothing visible) is answered
    ``None`` rather than ``False``, because an off-phase blink is not "not focused".
    """

    if before is None:
        return AssertionResult(assertion.kind, None, {"reason": "no frame"})
    crop = _crop(before, assertion.box)
    if crop is None:
        return AssertionResult(assertion.kind, None, {"reason": "box outside the frame"})
    pixels = crop.load()
    width, height = crop.size
    if width < 3 or height < 8:
        return AssertionResult(assertion.kind, None, {"reason": "box too small"})
    columns = []
    for x in range(width):
        total = 0
        for y in range(height):
            total += pixels[x, y]
        columns.append(total / height)
    baseline = sum(columns) / width
    best = None
    x = 0
    while x < width:
        if abs(columns[x] - baseline) < DEFAULT_CARET_CONTRAST:
            x += 1
            continue
        start, brighter = x, columns[x] > baseline
        while (
            x < width
            and abs(columns[x] - baseline) >= DEFAULT_CARET_CONTRAST
            and (columns[x] > baseline) == brighter
        ):
            x += 1
        end = x - 1
        if end - start + 1 > 4:
            continue
        tall = 0
        for y in range(height):
            for cx in range(start, end + 1):
                if abs(pixels[cx, y] - baseline) >= DEFAULT_CARET_CONTRAST:
                    tall += 1
                    break
        if tall / height >= 0.55:
            contrast = abs(columns[start] - baseline)
            best = (end - start + 1, round(contrast, 1)) if best is None else max(best, (end - start + 1, round(contrast, 1)))
    if best is None:
        return AssertionResult(assertion.kind, None, {"caret_width_px": 0, "reason": "no line (caret may be in its dark phase)"})
    return AssertionResult(assertion.kind, True, {"caret_width_px": best[0], "contrast": best[1]})


def _foreground_is(assertion: Assertion, foreground: Any) -> AssertionResult:
    family = getattr(foreground, "family", None)
    if foreground is None or not family:
        return AssertionResult(
            assertion.kind,
            None,
            {"reason": "no foreground port on this target", "wanted": assertion.app_family},
        )
    wanted = str(assertion.app_family or "").strip().lower()
    return AssertionResult(
        assertion.kind,
        bool(wanted) and str(family).strip().lower() == wanted,
        {"family": str(family), "wanted": wanted},
    )


def evaluate(
    assertion: Assertion,
    *,
    before: bytes | None = None,
    after: bytes | None = None,
    ocr: Callable[[bytes], str] | None = None,
    foreground: Any = None,
) -> AssertionResult:
    """Evaluate one assertion. Never raises for missing data: it answers ``None``."""

    if assertion.kind == "region_changed":
        return _region_changed(assertion, before, after)
    if assertion.kind == "text_appeared":
        return _text_appeared(assertion, after, ocr)
    if assertion.kind == "overlay_absent":
        return _overlay_absent(assertion, before, after)
    if assertion.kind == "caret_visible":
        return _caret_visible(assertion, before)
    return _foreground_is(assertion, foreground)


def evaluate_all(assertions: Iterable[Assertion], **kwargs: Any) -> list[AssertionResult]:
    return [evaluate(assertion, **kwargs) for assertion in assertions]


# --- A2: which assertion does a step owe? --------------------------------------------


@dataclass(frozen=True)
class AssertionRule:
    """What a given action promises, without a declarative chunk.

    Phase A infers the claim from the action itself: a click owes "the target rectangle
    changed", a typed field owes "the text is now in it". ``needs`` names the inputs the
    rule reads from the action record (``target`` / ``text`` / ``window_box``).
    """

    action: str
    post: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    note: str = ""


#: Action -> the post-assertion it owes. ``tap`` is the Operator verb, ``click`` the
#: canonical one; both appear in recorded actions.
ASSERTION_RULES: dict[str, AssertionRule] = {
    "click": AssertionRule("click", ("region_changed",), ("target",)),
    "tap": AssertionRule("tap", ("region_changed",), ("target",)),
    "long_press": AssertionRule("long_press", ("region_changed",), ("target",)),
    "long_press_on": AssertionRule("long_press_on", ("region_changed",), ("target",)),
    # Typing owes two claims: the field took focus (a caret is visible) and the payload
    # arrived. The caret half is a *single frame* read (2026-11-24: one frame is enough —
    # seeing a caret is already a positive answer).
    "input_text": AssertionRule("input_text", ("caret_visible", "text_appeared"), ("target", "text")),
    "focus_and_input_text": AssertionRule(
        "focus_and_input_text", ("caret_visible", "text_appeared"), ("target", "text")
    ),
    "focus_and_clear_text": AssertionRule("focus_and_clear_text", ("region_changed",), ("target",)),
    "manage_app": AssertionRule("manage_app", ("region_changed",), ("window_box",)),
    "launch_app": AssertionRule("launch_app", ("region_changed",), ("window_box",)),
    "open_link": AssertionRule("open_link", ("region_changed",), ("window_box",)),
    "press_key": AssertionRule("press_key", ("region_changed",), ("window_box",)),
    "swipe": AssertionRule("swipe", ("region_changed",), ("window_box",)),
    # A wait promises nothing about the screen; ADR-021 §2.2 exempts it.
    "wait_for_delay": AssertionRule("wait_for_delay", (), (), "a wait owes no assertion"),
}

#: The whole frame, used when a rule needs a rectangle but the action has no target.
FULL_FRAME: Box = (0, 0, 1000, 1000)


def _point_box(target: Sequence[int] | None, *, half: int = 80) -> Box | None:
    """A square around a normalized target point (the click's own neighbourhood)."""

    if not target or len(target) < 2:
        return None
    x, y = int(target[0]), int(target[1])
    return (max(0, x - half), max(0, y - half), min(1000, x + half), min(1000, y + half))


def _resolve_box(target_box: Any) -> Box | None:
    """A grounding box, when the action carries a valid one."""

    if not target_box or len(target_box) < 4:
        return None
    try:
        left, top, right, bottom = (int(value) for value in target_box[:4])
    except (TypeError, ValueError):
        return None
    if right <= left or bottom <= top:
        return None
    return (max(0, left), max(0, top), min(1000, right), min(1000, bottom))


def infer_assertions(action_item: dict[str, Any]) -> list[Assertion]:
    """The assertions a recorded action owes, inferred from the action itself.

    Text assertions read the **grounding box** when the action carries one, and fall back
    to a full-width band at the target's height otherwise (a 160 px square around the
    model's point missed the text on both JD and WeChat, 2026-11-24). The match mode
    follows the same split: with a box the crop *is* the field, so a cleared field must
    hold exactly the payload (``full``); without one the band carries UI chrome, so only
    the tail can be trusted (``suffix``) — and ``contains`` is never used, because a
    substring hit is what lets ``AirPods Pro Max`` pass for ``AirPods Pro``.
    """

    name = str(action_item.get("action") or action_item.get("name") or "").strip()
    rule = ASSERTION_RULES.get(name)
    if rule is None or not rule.post:
        return []
    target = action_item.get("normalized_coordinates") or action_item.get("coordinates")
    text = str(action_item.get("text") or "")
    box: Box | None
    if "window_box" in rule.needs:
        box = FULL_FRAME
    else:
        box = _point_box(target)
        if box is None:
            return []
    typed_box = _resolve_box(action_item.get("target_box"))
    y = int(target[1]) if isinstance(target, (list, tuple)) and len(target) >= 2 else 500
    band: Box = (0, max(0, y - 60), 1000, min(1000, y + 60))
    region = typed_box or band
    cleared = bool(action_item.get("clear_exist", True))
    match = "full" if (typed_box is not None and cleared) else "suffix"

    assertions: list[Assertion] = []
    for kind in rule.post:
        if kind == "text_appeared":
            if not text:
                continue
            assertions.append(
                Assertion(kind, box=region, text=text.split("\n")[0][:40], match=match)
            )
        elif kind == "caret_visible":
            assertions.append(Assertion(kind, box=region))
        else:
            assertions.append(Assertion(kind, box=box))
    return assertions
