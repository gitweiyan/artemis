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

"""The soak script's safe parts: the plan, the pacing and the refusal to run unarmed."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "tools" / "tap_center_stress.py"


def _load():
    spec = importlib.util.spec_from_file_location("tap_center_stress", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_screen_argument_is_a_size():
    module = _load()

    assert module._parse_screen("1080x2400") == (1080, 2400)
    with pytest.raises(Exception):
        module._parse_screen("1080")
    with pytest.raises(Exception):
        module._parse_screen("0x2400")


def test_percentiles_stay_inside_the_sample():
    module = _load()
    values = [1.0, 2.0, 3.0, 4.0, 100.0]

    assert module._percentile([], 0.95) == 0.0
    assert module._percentile(values, 0.0) == 1.0
    assert module._percentile(values, 0.95) == 100.0
    assert module._percentile(values, 0.5) == 3.0


def test_it_refuses_to_tap_without_yes(capsys):
    module = _load()

    exit_code = module.main(["--port", "/dev/null", "--count", "10"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Refusing to tap without --yes" in out
    assert "540,1200" in out, "the plan names the centre it would hit"


def test_a_dry_run_needs_no_device_and_says_how_long_it_takes(capsys):
    module = _load()

    exit_code = module.main(["--port", "/dev/null", "--dry-run", "--seed", "1"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "10000" in out
    assert "108.3 min" in out, "10000 taps at the mean 0.65 s"
    assert "First intervals would be" in out
