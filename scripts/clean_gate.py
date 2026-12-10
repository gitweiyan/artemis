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

"""Run the CI-equivalent quality gates on the committed state, in a clean worktree.

A green run in a developer working tree proves little: uncommitted edits, a stale
``.venv``, or provider credentials exported in the shell each make tests pass for
reasons the commit cannot reproduce. This script checks the commit out into a
temporary detached worktree, builds the locked environment there, asserts which code
is on disk, and runs the same commands as the ``architecture`` and ``python-quality``
jobs of ``.github/workflows/ci.yml``.

It does not install anything when the dependency-source check fails, a failed setup
leaves the dependent gates BLOCKED rather than skipped, and everything it does not
run is printed as NOT_RUN. The exit code is 0 only when every gate passed.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[1]

PASS = "PASS"
FAIL = "FAIL"
BLOCKED = "BLOCKED"
NOT_RUN = "NOT_RUN"

GATED_JOBS = ("architecture", "python-quality")
RUNNER_PLATFORM = {
    "ubuntu-latest": "linux",
    "windows-latest": "win32",
    "macos-latest": "darwin",
    "macos-13": "darwin",
}
# Tests compare these tables with ci.yml, so a new CI job or runner leg cannot go unnoticed.
NOT_COVERED_JOBS = (
    ("frontend", "job", "npm tests and the production build are not run by this script"),
    ("package", "job", "the wheel/sdist build and its smoke test are not run by this script"),
)
# Windows is not a CI target (the host runtime is not supported there yet), so it is not a
# leg this script fails to run; see docs/improvement-backlog.md section 21.
NOT_COVERED_LEGS = {
    "ubuntu-latest": ("python-quality",),
}

ENV_GATE = "sync"
STANDALONE_GATES = frozenset({"sources"})
ENV_DEPENDENT_GATES = frozenset(
    {
        "identity",
        "architecture-tests",
        "ruff-format",
        "ruff-check",
        "quality-ratchet",
        "pyright-ratchet",
        "deterministic-tests",
    }
)

SECRET_PATTERN = re.compile(r"API_KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL", re.IGNORECASE)
HOST_INTERFERENCE = (
    "VIRTUAL_ENV",
    "UV_PROJECT_ENVIRONMENT",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
)

# ``python -c`` puts the current directory first on sys.path, so the package that is
# imported is the one checked out in the worktree, unless something else answers first.
IDENTITY_CHECK = """\
import pathlib
import artemis

root = pathlib.Path.cwd().resolve()
location = pathlib.Path(artemis.__file__).resolve()
print(f"artemis imported from {location}")
raise SystemExit(0 if root in location.parents else f"artemis was imported from outside the worktree: {location}")
"""


class Gate(NamedTuple):
    name: str
    jobs: frozenset[str]
    argv: tuple[str, ...]


class GateResult(NamedTuple):
    name: str
    jobs: frozenset[str]
    argv: tuple[str, ...]
    status: str
    seconds: float
    log: Path | None
    note: str = ""


def build_gates(python: str = sys.executable) -> list[Gate]:
    """The local plan. Every CI ``run`` step of the gated jobs appears here, in CI order."""
    architecture = frozenset({"architecture"})
    quality = frozenset({"python-quality"})
    return [
        Gate("sources", quality, (python, "scripts/check_dependency_sources.py")),
        Gate(ENV_GATE, architecture | quality, ("uv", "sync", "--dev", "--locked")),
        Gate("identity", quality, ("uv", "run", "python", "-c", IDENTITY_CHECK)),
        Gate(
            "architecture-tests",
            architecture,
            ("uv", "run", "pytest", "tests/unit/architecture", "-q"),
        ),
        Gate("ruff-format", quality, ("uv", "run", "ruff", "format", "--check", ".")),
        Gate("ruff-check", quality, ("uv", "run", "ruff", "check", ".")),
        Gate("quality-ratchet", quality, ("uv", "run", "python", "scripts/quality_ratchet.py")),
        Gate("pyright-ratchet", quality, ("uv", "run", "python", "scripts/pyright_ratchet.py")),
        Gate(
            "deterministic-tests",
            quality,
            (
                "uv",
                "run",
                "pytest",
                "tests/unit",
                "tests/tools",
                "packages/artemis-client/tests",
                "-q",
                "--cov=artemis",
                "--cov=mcp_server",
                "--cov=apps/admin_console",
                "--cov=third_party",
                "--cov-fail-under=60",
            ),
        ),
    ]


def needs_environment(gate: Gate) -> bool:
    return gate.name in ENV_DEPENDENT_GATES


def not_covered(platform: str) -> list[tuple[str, str, str]]:
    """What CI runs and this script does not, so a green local run is not read as green CI."""
    entries: list[tuple[str, str, str]] = [
        (job, what, reason) for job, what, reason in NOT_COVERED_JOBS
    ]
    for leg, jobs in NOT_COVERED_LEGS.items():
        if RUNNER_PLATFORM[leg] != platform:
            reason = f"the same commands ran here on {platform}, not on {leg}"
            entries.extend((job, f"{leg} leg", reason) for job in jobs)
    return entries


def scrubbed_env(base: Mapping[str, str]) -> dict[str, str]:
    """CI runners have no provider credentials and no host Python state; neither does this."""
    return {
        key: value
        for key, value in base.items()
        if key not in HOST_INTERFERENCE and not SECRET_PATTERN.search(key)
    }


def secret_names(base: Mapping[str, str]) -> list[str]:
    return sorted(key for key in base if SECRET_PATTERN.search(key))


def overall(results: Sequence[GateResult]) -> tuple[str, int]:
    statuses = {result.status for result in results}
    if FAIL in statuses:
        return FAIL, 1
    if BLOCKED in statuses:
        return BLOCKED, 1
    if not results or NOT_RUN in statuses:
        return NOT_RUN, 1
    return PASS, 0


def _git(*args: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace", check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def create_worktree(repo: Path, path: Path, sha: str) -> None:
    """Check the commit out, detached: no branch, no uncommitted file, nothing from the host tree."""
    path.mkdir(parents=True, exist_ok=True)
    _git("worktree", "add", "--detach", str(path.resolve()), sha, cwd=repo)


def remove_worktree(path: Path) -> None:
    # git only knows this worktree from the repository that owns it, which need not be the cwd.
    common_dir = Path(_git("rev-parse", "--git-common-dir", cwd=path)).resolve()
    owner = common_dir.parent
    _git("worktree", "remove", "--force", str(path.resolve()), cwd=owner)
    if path.exists():
        shutil.rmtree(path)
    _git("worktree", "prune", cwd=owner)


def _stream(argv: Sequence[str], cwd: Path, env: Mapping[str, str], log_path: Path) -> int:
    """Run one gate, copying its output to the terminal and to a log kept outside the worktree."""
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            log.write(line)
        sys.stdout.flush()
        return proc.wait()


def _shown(argv: Sequence[str]) -> str:
    """One line per gate: a multi-line ``-c`` program is shown by its first line only."""
    return " ".join(
        part.splitlines()[0] + (" …" if not part.endswith("\n") and "\n" in part else "")
        for part in argv
    )


def _describe_plan(gates: Sequence[Gate], sha: str, ref: str, dirty_count: int) -> None:
    print("GATE_MODE=PLAN")
    print(f"GATE_SHA={sha}")
    print(f"GATE_REF={ref}")
    print(f"SOURCE_DIRTY_FILES={dirty_count} (the working tree is not part of the gate)")
    print("GATE scrubbed from the environment: credentials and host Python state")
    for gate in gates:
        jobs = "/".join(sorted(gate.jobs))
        print(f"[{jobs}] {gate.name}: {_shown(gate.argv)}")
    for job, what, reason in not_covered(sys.platform):
        print(f"NOT_RUN {job} {what}: {reason}")


def _report(results: Sequence[GateResult], artifacts: Path, sha: str, ref: str) -> int:
    status, exit_code = overall(results)
    print()
    print(f"== clean gate: {status} at {sha} ({ref}) on {sys.platform}")
    for result in results:
        jobs = "/".join(sorted(result.jobs))
        note = f"  {result.note}" if result.note else ""
        print(f"{result.status:<8} [{jobs}] {result.name} ({result.seconds:.1f}s){note}")
    for job, what, reason in not_covered(sys.platform):
        print(f"{NOT_RUN:<8} [{job}] {what}: {reason}")
    print(
        f"GATE_SHA={sha} GATE_REF={ref} GATE_RESULT={status} GATE_PLATFORM={sys.platform} "
        f"GATE_LOGS={artifacts / 'logs'}"
    )
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the CI-equivalent quality gates in a clean worktree at a commit."
    )
    parser.add_argument(
        "--plan", action="store_true", help="print the gates; no worktree, no network"
    )
    parser.add_argument("--keep", action="store_true", help="keep the worktree for inspection")
    parser.add_argument("--ref", default="HEAD", help="commit or ref to verify (default: HEAD)")
    args = parser.parse_args(argv)

    try:
        sha = _git("rev-parse", "--verify", f"{args.ref}^{{commit}}", cwd=REPO_ROOT)
        dirty = [line for line in _git("status", "--porcelain", cwd=REPO_ROOT).splitlines() if line]
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 2

    gates = build_gates()
    if args.plan:
        _describe_plan(gates, sha, args.ref, len(dirty))
        return 0

    env = scrubbed_env(os.environ)
    env.setdefault("UV_NO_PROGRESS", "1")
    env.setdefault("PYTHONUTF8", "1")
    dropped = secret_names(os.environ)
    artifacts = Path(tempfile.mkdtemp(prefix="artemis-gate-"))
    worktree = artifacts / "worktree"
    logs = artifacts / "logs"
    logs.mkdir()

    print(f"== clean gate at {sha} ({args.ref})")
    print(
        f"source checkout: {_git('rev-parse', '--abbrev-ref', 'HEAD', cwd=REPO_ROOT)} "
        f"with {len(dirty)} uncommitted path(s), which the gate does not see"
    )
    print(
        f"environment: {len(dropped)} credential variable(s) removed, "
        f"{sum(1 for key in HOST_INTERFERENCE if key in os.environ)} host Python variable(s) removed"
    )

    results: list[GateResult] = []
    environment_ready = False
    install_allowed = True
    try:
        create_worktree(REPO_ROOT, worktree, sha)
        for index, gate in enumerate(gates, start=1):
            if gate.name == ENV_GATE and not install_allowed:
                results.append(
                    GateResult(
                        gate.name,
                        gate.jobs,
                        gate.argv,
                        BLOCKED,
                        0.0,
                        None,
                        "dependency sources were rejected; refusing to install",
                    )
                )
                continue
            if needs_environment(gate) and not environment_ready:
                results.append(
                    GateResult(
                        gate.name,
                        gate.jobs,
                        gate.argv,
                        BLOCKED,
                        0.0,
                        None,
                        f"{ENV_GATE} did not pass",
                    )
                )
                continue
            jobs = "/".join(sorted(gate.jobs))
            print(f"\n-- [{jobs}] {gate.name}: {_shown(gate.argv)}")
            log_path = logs / f"{index:02d}-{gate.name}.log"
            started = time.monotonic()
            note = ""
            try:
                code = _stream(gate.argv, worktree, env, log_path)
            except OSError as error:
                code = 127
                note = f"could not start {gate.argv[0]}: {error}"
                print(note, file=sys.stderr)
            seconds = time.monotonic() - started
            status = PASS if code == 0 else FAIL
            if gate.name == "sources" and status == FAIL:
                install_allowed = False
            if gate.name == ENV_GATE and status == PASS:
                environment_ready = True
            results.append(
                GateResult(gate.name, gate.jobs, gate.argv, status, seconds, log_path, note)
            )
            print(f"-- {gate.name}: {status} exit={code} ({seconds:.1f}s) log={log_path}")
    finally:
        if args.keep:
            print(f"\nworktree kept at {worktree}")
        else:
            try:
                remove_worktree(worktree)
            except (RuntimeError, OSError) as error:
                print(f"could not remove the worktree: {error}", file=sys.stderr)
    return _report(results, artifacts, sha, args.ref)


if __name__ == "__main__":
    sys.exit(main())
