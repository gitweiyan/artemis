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
            "--port", "/dev/null", "--count", "10",
            "--x", "500", "--y", "500", "--gap-min", "0.1", "--gap-max", "0.3",
            "--wait", "1",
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
            "--port", "/dev/null", "--dry-run", "--seed", "1",
            "--gap-min", "0.1", "--gap-max", "0.3", "--wait", "1",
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
        ["--port", "/dev/null", "--dry-run", "--count", "5",
         "--double", "--hold-ms", "80", "--gap-ms", "60", "--wait", "1"]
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
