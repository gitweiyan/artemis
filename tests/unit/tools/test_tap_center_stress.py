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

"""The soak script's safe parts: the plan, the pacing arithmetic, the refusal to run unarmed."""

from __future__ import annotations

import importlib.util
import random
import statistics
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "tools" / "tap_center_stress.py"


def _load():
    spec = importlib.util.spec_from_file_location("tap_center_stress", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_percentiles_stay_inside_the_sample():
    module = _load()
    values = [1.0, 2.0, 3.0, 4.0, 100.0]

    assert module._percentile([], 0.95) == 0.0
    assert module._percentile(values, 0.0) == 1.0
    assert module._percentile(values, 0.95) == 100.0
    assert module._percentile(values, 0.5) == 3.0


def test_a_cycle_is_two_clicks_one_gap_and_one_wait():
    module = _load()
    args = SimpleNamespace(gap_min=0.1, gap_max=0.3, wait=1.0)

    assert module._cycle_seconds(args) == pytest.approx(1.2)


def test_it_refuses_to_click_without_yes(capsys):
    module = _load()

    exit_code = module.main(
        [
            "--port",
            "/dev/null",
            "--count",
            "10",
            "--x",
            "500",
            "--y",
            "500",
            "--gap-min",
            "0.1",
            "--gap-max",
            "0.3",
            "--wait",
            "1",
        ]
    )

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Refusing to click without --yes" in out
    assert "amove 500 500" in out, "the plan names the exact firmware conversation"


def test_a_dry_run_needs_no_device_and_says_how_long_it_takes(capsys):
    module = _load()

    exit_code = module.main(
        [
            "--port",
            "/dev/null",
            "--dry-run",
            "--seed",
            "1",
            "--gap-min",
            "0.1",
            "--gap-max",
            "0.3",
            "--wait",
            "1",
        ]
    )

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "10000" in out
    assert "20000 clicks" in out
    assert "200.0 min" in out, "10000 cycles at 1.2 s"
    assert "First click gaps would be" in out


def test_a_double_cycle_plans_one_firmware_adclick(capsys):
    module = _load()

    exit_code = module.main(
        [
            "--port",
            "/dev/null",
            "--dry-run",
            "--count",
            "5",
            "--double",
            "--hold-ms",
            "80",
            "--gap-ms",
            "60",
            "--wait",
            "1",
        ]
    )

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "adclick 80 60" in out, "the plan names the firmware double-click"
    assert "--gap-min/--gap-max are ignored in --double mode" in out


def test_double_click_timings_are_validated_against_the_firmware_ranges():
    module = _load()

    with pytest.raises(SystemExit):
        module.main(["--port", "/dev/null", "--double", "--hold-ms", "5", "--dry-run"])
    with pytest.raises(SystemExit):
        module.main(["--port", "/dev/null", "--double", "--gap-ms", "5000", "--dry-run"])


def test_pointer_coordinates_are_validated_against_the_firmware_frame():
    module = _load()

    with pytest.raises(SystemExit):
        module.main(["--port", "/dev/null", "--x", "1001", "--dry-run"])

    assert module.POINTER_FRAME == 1000


# --- organic layer: coordinate spread + human pacing --------------------------


def test_zero_spread_returns_the_exact_point():
    module = _load()

    assert module._jitter_point(500, 400, 0, random.Random(1)) == (500, 400)


def test_spread_stays_inside_the_box_around_the_target():
    module = _load()
    rng = random.Random(7)

    for _ in range(500):
        x, y = module._jitter_point(500, 400, 30, rng)
        assert 470 <= x <= 530
        assert 370 <= y <= 430


def test_spread_never_leaves_the_pointer_frame():
    module = _load()
    rng = random.Random(3)

    for _ in range(500):
        x, y = module._jitter_point(2, 999, 30, rng)
        assert 0 <= x <= 1000
        assert 0 <= y <= 1000


def test_human_gaps_are_log_normal_and_bounded():
    module = _load()
    rng = random.Random(11)

    samples = [module._human_gap(0.065, rng) for _ in range(2000)]

    assert all(module.GAP_FLOOR_S <= s <= module.GAP_CEILING_S for s in samples)
    # A uniform gap would cluster near its bounds; the log-normal spreads out and
    # its median stays near the requested one.
    assert 0.04 <= statistics.median(samples) <= 0.11
    assert max(samples) > 3 * statistics.median(samples), "the tail is what humans have"


def test_human_gap_never_collapses_to_zero():
    module = _load()
    rng = random.Random(5)

    assert all(module._human_gap(0.0, rng) >= module.GAP_FLOOR_S for _ in range(100))


def test_long_pauses_respect_probability_and_bounds():
    module = _load()
    rng = random.Random(13)

    assert module._long_pause(rng, 0.0) == 0.0
    hits = [module._long_pause(rng, 1.0) for _ in range(50)]
    assert all(module.LONG_PAUSE_MIN_S <= p <= module.LONG_PAUSE_MAX_S for p in hits)


def test_organic_plan_reports_the_spread_and_the_pause_tempo(capsys):
    module = _load()

    exit_code = module.main(
        [
            "--port",
            "/dev/null",
            "--dry-run",
            "--count",
            "10",
            "--seed",
            "2",
            "--organic",
            "--spread",
            "30",
            "--gap-min",
            "0.05",
            "--gap-max",
            "0.08",
            "--wait",
            "1",
        ]
    )

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "organic" in out.lower()
    assert "30" in out, "the plan names the spread"
    assert "log-normal" in out, "the plan names the gap distribution"
    assert "First click gaps would be (log-normal)" in out


def test_the_default_plan_is_unchanged_by_the_organic_layer(capsys):
    module = _load()

    exit_code = module.main(
        [
            "--port",
            "/dev/null",
            "--dry-run",
            "--count",
            "10",
            "--gap-min",
            "0.1",
            "--gap-max",
            "0.3",
            "--wait",
            "1",
        ]
    )

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "organic" not in out.lower()
    assert "First click gaps would be: " in out


def test_organic_defaults_are_bundled_when_only_the_flag_is_given(capsys):
    module = _load()

    exit_code = module.main(["--port", "/dev/null", "--dry-run", "--count", "10", "--organic"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert str(int(module.ORGANIC_SPREAD)) in out


def test_spread_and_pause_probability_are_validated():
    module = _load()

    with pytest.raises(SystemExit):
        module.main(["--port", "/dev/null", "--spread", "2000", "--dry-run"])
    with pytest.raises(SystemExit):
        module.main(["--port", "/dev/null", "--pause-prob", "1.5", "--dry-run"])
    with pytest.raises(SystemExit):
        module.main(["--port", "/dev/null", "--spread", "-1", "--dry-run"])
