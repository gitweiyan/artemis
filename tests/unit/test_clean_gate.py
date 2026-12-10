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

"""``scripts/clean_gate.py``: it mirrors CI, scrubs credentials, and cannot pass by assumption.

The local gate is only worth running if it proves the same things the CI jobs prove.
These tests pin that relationship to ``.github/workflows/ci.yml`` itself, so a CI step
that is added or changed without a matching local gate fails here.
"""

from __future__ import annotations

import importlib.util
import os
import shlex
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "clean_gate.py"
CI_FILE = ROOT / ".github" / "workflows" / "ci.yml"
GATED_JOBS = ("architecture", "python-quality")
RUNNER_PLATFORM = {
    "ubuntu-latest": "linux",
    "windows-latest": "win32",
    "macos-latest": "darwin",
    "macos-13": "darwin",
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("clean_gate", SCRIPT)
    assert spec is not None and spec.loader is not None, f"cannot import {SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _workflow() -> dict:
    return yaml.safe_load(CI_FILE.read_text(encoding="utf-8"))


def _ci_run_commands(job: str) -> list[list[str]]:
    steps = _workflow()["jobs"][job].get("steps", [])
    return [shlex.split(step["run"]) for step in steps if "run" in step]


def _normalize(words: Sequence[str]) -> list[str]:
    """The interpreter is whatever runs the script; every other token must match CI exactly."""
    normalized = list(words)
    if Path(normalized[0]).name.startswith("python"):
        normalized[0] = "<python>"
    return normalized


def _is_in_order(expected: Sequence, actual: Sequence) -> bool:
    position = 0
    for item in expected:
        while position < len(actual) and actual[position] != item:
            position += 1
        if position == len(actual):
            return False
        position += 1
    return True


def _git(*args: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr}"
    return proc.stdout


def test_local_plan_covers_every_ci_run_step_in_order() -> None:
    module = _load()
    gates = module.build_gates()
    for job in GATED_JOBS:
        local = [_normalize(gate.argv) for gate in gates if job in gate.jobs]
        expected = [_normalize(words) for words in _ci_run_commands(job)]
        assert _is_in_order(expected, local), (
            f"{job}: a CI step is missing from the local plan, or out of order.\n"
            f"CI: {expected}\nlocal: {local}"
        )


def test_jobs_and_runner_legs_the_gate_does_not_run_are_declared() -> None:
    module = _load()
    workflow = _workflow()
    declared = {(entry[0], entry[1]) for entry in module.not_covered(sys.platform)}

    jobs_with_steps = {
        name
        for name, job in workflow["jobs"].items()
        if any("run" in step for step in job.get("steps", []))
    }
    for job in sorted(jobs_with_steps - set(GATED_JOBS)):
        assert (job, "job") in declared, f"{job} runs in CI but the gate never says NOT_RUN"

    for job in GATED_JOBS:
        legs = workflow["jobs"][job].get("strategy", {}).get("matrix", {}).get("os", [])
        for leg in legs:
            leg_platform = RUNNER_PLATFORM[leg]
            entry = (job, f"{leg} leg")
            if leg_platform == sys.platform:
                assert entry not in declared, f"{entry} runs here, so it must not be NOT_RUN"
            else:
                assert entry in declared, f"{entry} cannot run here and must be declared NOT_RUN"


def test_scrubbed_env_drops_credentials_and_host_interference() -> None:
    module = _load()
    base = {
        "PATH": "/usr/bin",
        "HOME": "/home/dev",
        "LANG": "C.UTF-8",
        "UV_CACHE_DIR": "/cache/uv",
        "GOOGLE_API_KEY": "g",
        "OPENAI_API_KEY": "o",
        "GITHUB_TOKEN": "t",
        "DB_PASSWORD": "p",
        "AWS_SECRET_ACCESS_KEY": "s",
        "VIRTUAL_ENV": "/host/venv",
        "UV_PROJECT_ENVIRONMENT": "/elsewhere/.venv",
        "PYTHONPATH": "/leak",
    }
    env = module.scrubbed_env(base)
    assert {key: env[key] for key in ("PATH", "HOME", "LANG", "UV_CACHE_DIR")} == {
        "PATH": "/usr/bin",
        "HOME": "/home/dev",
        "LANG": "C.UTF-8",
        "UV_CACHE_DIR": "/cache/uv",
    }
    leaked = {
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "DB_PASSWORD",
        "AWS_SECRET_ACCESS_KEY",
        "VIRTUAL_ENV",
        "UV_PROJECT_ENVIRONMENT",
        "PYTHONPATH",
    } & set(env)
    assert not leaked, f"the gate would see host state: {sorted(leaked)}"
    assert module.scrubbed_env({}) == {}
    assert module.secret_names(base) == [
        "AWS_SECRET_ACCESS_KEY",
        "DB_PASSWORD",
        "GITHUB_TOKEN",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
    ]
    assert module.secret_names({"PATH": "/usr/bin"}) == []


def test_environment_dependent_gates_are_blocked_not_skipped_when_setup_fails() -> None:
    module = _load()
    gates = {gate.name: gate for gate in module.build_gates()}
    assert module.ENV_GATE in gates, "the gate that builds the environment must exist"
    assert not module.needs_environment(gates[module.ENV_GATE])
    for name in gates:
        if name != module.ENV_GATE:
            assert module.needs_environment(gates[name]) or name in module.STANDALONE_GATES, (
                f"{name}: say whether it needs the built environment"
            )
    assert "identity" in gates and module.needs_environment(gates["identity"])


def test_overall_result_is_pass_only_when_every_gate_passed() -> None:
    module = _load()
    pass_, fail, blocked, not_run = module.PASS, module.FAIL, module.BLOCKED, module.NOT_RUN

    def results(*statuses: str) -> list:
        return [
            module.GateResult(
                name=f"gate-{index}",
                jobs=frozenset({"python-quality"}),
                argv=(),
                status=status,
                seconds=0.0,
                log=None,
                note="",
            )
            for index, status in enumerate(statuses)
        ]

    assert module.overall(results(pass_, pass_)) == (pass_, 0)
    assert module.overall(results(pass_, fail))[1] == 1
    assert module.overall(results(pass_, blocked))[0] == blocked
    assert (
        module.overall(
            results(
                not_run,
            )
        )[1]
        == 1
    )
    assert module.overall(results(fail, blocked))[0] == fail
    assert module.overall([]) == (not_run, 1)


def test_worktree_helpers_check_out_the_commit_and_clean_up(tmp_path: Path) -> None:
    module = _load()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-q", cwd=repo)
    _git("config", "user.email", "gate@example.com", cwd=repo)
    _git("config", "user.name", "gate", cwd=repo)
    (repo / "tracked.txt").write_text("committed\n", encoding="utf-8")
    (repo / "uncommitted.txt").write_text("only in the working tree\n", encoding="utf-8")
    _git("add", "tracked.txt", cwd=repo)
    _git("commit", "-q", "-m", "one", cwd=repo)
    sha = _git("rev-parse", "HEAD", cwd=repo).strip()

    worktree = tmp_path / "wt"
    module.create_worktree(repo, worktree, sha)
    assert _git("rev-parse", "HEAD", cwd=worktree).strip() == sha
    assert (worktree / "tracked.txt").exists()
    assert not (worktree / "uncommitted.txt").exists(), "the gate must not see uncommitted files"
    assert _git("status", "--porcelain", cwd=worktree) == ""
    assert _git("branch", "--show-current", cwd=worktree) == ""

    module.remove_worktree(worktree)
    assert not worktree.exists()
    assert str(worktree) not in _git("worktree", "list", "--porcelain", cwd=repo)


def test_identity_check_rejects_code_imported_from_outside_the_tree(tmp_path: Path) -> None:
    module = _load()
    outside = tmp_path / "outside" / "artemis"
    outside.mkdir(parents=True)
    (outside / "__init__.py").write_text("", encoding="utf-8")
    inside = tmp_path / "inside" / "artemis"
    inside.mkdir(parents=True)
    (inside / "__init__.py").write_text("", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    path_only = {"PATH": os.environ.get("PATH", "")}

    escaped = subprocess.run(
        [sys.executable, "-c", module.IDENTITY_CHECK],
        cwd=empty,
        env={**path_only, "PYTHONPATH": str(outside.parent)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert escaped.returncode != 0, "an import from outside the worktree must fail the gate"
    assert "outside the worktree" in escaped.stderr

    local = subprocess.run(
        [sys.executable, "-c", module.IDENTITY_CHECK],
        cwd=inside.parent,
        env=path_only,
        capture_output=True,
        text=True,
        check=False,
    )
    assert local.returncode == 0, local.stderr


def test_plan_mode_prints_the_plan_without_creating_a_worktree() -> None:
    before = _git("worktree", "list", "--porcelain", cwd=ROOT)
    head = _git("rev-parse", "HEAD", cwd=ROOT).strip()
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--plan"],
        cwd=ROOT,
        env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "GATE_MODE=PLAN" in proc.stdout
    assert f"GATE_SHA={head}" in proc.stdout
    assert "SOURCE_DIRTY_FILES=" in proc.stdout
    for gate in _load().build_gates():
        assert gate.name in proc.stdout, f"--plan must name the {gate.name} gate"
    assert "NOT_RUN" in proc.stdout, "--plan must say what it does not run"
    assert _git("worktree", "list", "--porcelain", cwd=ROOT) == before
