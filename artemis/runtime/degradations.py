"""Runtime degradations that a run must not hide from its own conclusion.

``run_outcome.json`` is what a reader trusts. On 2026-10-09 the 18:32 run lost its
memory-compression prompt path 9 times and its visual step summaries 8 times,
finished ``completed`` with ``passed=2 / failed=0``, and recorded none of it; the
14:30 run did the same with 7 degradations. A run that keeps working while a
capability is missing is not the same object as a healthy run, and the difference
belongs in the verdict rather than in a log nobody greps.

Design: the counter rides the **run context** (like ``ctx.transcript_ledger``), so
each call site is a one-liner and no node has to thread extra state. Counting can
never raise: bookkeeping must not be able to break a run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import subprocess
from typing import Any

from artemis.clients.screen_client_factory import hierarchy_backend_summary
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

#: The operator's transcript prompt path failed and the turn fell back to the
#: legacy two-message build: memory compression is not what the model saw.
TRANSCRIPT_FALLBACK = "transcript_prompt_fallback"
#: A visual step summary could not be produced: the image history is not being
#: compressed for later turns.
VISUAL_SUMMARY_FAILURE = "visual_summary_failure"
#: The run's archive could not carry what the run produced (frames or steps): the
#: trace a reader opens would not describe the run that happened.
ARCHIVE_INCOMPLETE = "archive_incomplete"

#: How many uncommitted paths an identity names before it stops listing them.
DIRTY_PATHS_LIMIT = 20
#: A lens could not be built at all on this run (a role resolved in the wrong
#: config namespace, a missing credential): the capability is missing, not retried.
LENS_UNAVAILABLE = "lens_unavailable"

#: An action the run dispatched did not succeed. Counted once per action, not per retry.
ACTION_FAILED = "action_failed"
#: The pre-execution safety net could not run (no image, no model, repeated errors) and
#: the action was let through unverified: the gate that exists to stop bad taps is off.
PRECHECK_BYPASSED = "precheck_bypassed"
#: An action was dispatched on a screen older than the staleness budget.
OBSERVATION_STALE = "observation_stale"
#: The coordinate target could not be located (no capability, no frame, locator failed,
#: or the model gave no description): the dispatched point is the model's own guess.
#: Counted once per action, and only when the action carried a coordinate target.
RESOLUTION_UNAVAILABLE = "resolution_unavailable"

#: Kinds that mean a capability was missing, as opposed to a retried call.
CAPABILITY_KINDS = frozenset(
    {TRANSCRIPT_FALLBACK, VISUAL_SUMMARY_FAILURE, ARCHIVE_INCOMPLETE, LENS_UNAVAILABLE}
)

#: Kinds that record a failure the run survived. They are not capability losses on their
#: own — one retried tap is normal — but they are the evidence a reader needs.
FAILURE_KINDS = frozenset(
    {ACTION_FAILED, PRECHECK_BYPASSED, OBSERVATION_STALE, RESOLUTION_UNAVAILABLE}
)

#: A run that lost this many actions is not "healthy with retries".
ACTION_FAILED_DEGRADED_THRESHOLD = 3

_LOG_ATTR = "run_degradations"
_EXAMPLE_CHARS = 200


@dataclass
class DegradationLog:
    """Counts per kind, with one example each, for the run's conclusion."""

    counts: dict[str, int] = field(default_factory=dict)
    examples: dict[str, str] = field(default_factory=dict)

    def record(self, kind: str, detail: Any = None) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if detail is not None and kind not in self.examples:
            text = " ".join(str(detail).split())
            if text:
                self.examples[kind] = text[:_EXAMPLE_CHARS]

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def failure_counts(self) -> dict[str, int]:
        """The failure kinds alone, for readers that do not care about the rest."""
        return {kind: count for kind, count in self.counts.items() if kind in FAILURE_KINDS}

    def capability_degraded(self) -> bool:
        """A missing capability, a bypassed safety net, or a run that kept losing actions.

        A bypass belongs here even though nothing was "missing": the pre-execution
        gate is a capability, and running without it is not the same object as a run
        that had it (2026-11-18: 7 bypasses, ``degradations`` still said 0).
        """
        if any(kind in CAPABILITY_KINDS for kind in self.counts):
            return True
        if self.counts.get(PRECHECK_BYPASSED, 0) > 0:
            return True
        return self.counts.get(ACTION_FAILED, 0) >= ACTION_FAILED_DEGRADED_THRESHOLD

    def summary(self) -> dict[str, Any]:
        """The block that goes into ``run_outcome.environment``."""
        return {
            "counts": dict(self.counts),
            "total": self.total,
            "examples": dict(self.examples),
            "failure_counts": self.failure_counts(),
            "capability_degraded": self.capability_degraded(),
        }


def log_for(ctx: Any) -> DegradationLog:
    """The run's log, created on first use. Never raises."""
    existing = getattr(ctx, _LOG_ATTR, None)
    if isinstance(existing, DegradationLog):
        return existing
    created = DegradationLog()
    try:
        setattr(ctx, _LOG_ATTR, created)
    except (AttributeError, TypeError, ValueError):
        # A context that cannot hold attributes still gets a usable, if local, log.
        return created
    return created


def record(ctx: Any, kind: str, detail: Any = None) -> None:
    """Count one degradation. Safe to call from any failure handler."""
    try:
        log_for(ctx).record(kind, detail)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.debug(f"Degradation recording skipped: {exc}")


def amend_run_outcome(ctx: Any) -> bool:
    """Refresh the verdict's degradation block after it was written.

    The graph settles ``run_outcome`` at the end of the run, and the archive is
    compiled *after* that (the tracer needs the run to be over). A degradation
    found there — an archive that could not carry the run's steps or frames —
    would ride a context nobody reads again, which is precisely the silence
    ``ARCHIVE_INCOMPLETE`` exists to break.

    Only ``environment.degradations`` is refreshed; the verdict itself and the
    rest of the environment block stay exactly as written. Best-effort: returns
    whether the file changed.
    """
    engine = getattr(ctx, "data_engine", None)
    base_dir = getattr(engine, "base_dir", None)
    if not base_dir:
        return False
    try:
        # Imported here: the graph imports this module, so a top-level import
        # would close a cycle.
        from artemis.graph.checkpoints import RUN_OUTCOME_FILENAME

        path = Path(base_dir) / RUN_OUTCOME_FILENAME
        if not path.is_file():
            return False
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return False
        environment = payload.get("environment")
        if not isinstance(environment, dict):
            environment = {}
            payload["environment"] = environment
        environment["degradations"] = log_for(ctx).summary()
        payload["environment"] = environment
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except (OSError, ValueError, TypeError, ImportError) as exc:
        logger.debug(f"Could not amend the run outcome with late degradations: {exc}")
        return False


def _porcelain_path(line: str) -> str:
    """The path of one ``git status --porcelain`` line (renames keep the new name)."""
    text = line.rstrip()
    path = text[3:] if len(text) > 3 else text.strip()
    if " -> " in path:
        path = path.split(" -> ", 1)[1]
    return path.strip().strip('"')


def code_identity(repo: Path | str | None = None) -> dict[str, Any]:
    """Which revision ran: branch, HEAD, and which files stay uncommitted.

    The count alone was not enough to reason about a run: on 2026-10-10 the
    workspace carried two dirty paths, one of them the provider tier in
    ``config/artemis.jsonc`` — the same configuration/​code mismatch that broke the
    Flash run on 2026-10-09 (battery P1). Names are capped so a verdict never
    becomes a file listing; the count stays exact.

    Best-effort by design — a workspace without git reports ``unknown`` rather
    than failing the run that is trying to describe itself.
    """
    if repo is None:
        try:
            from artemis.config import ROOT_DIR

            repo = ROOT_DIR
        except Exception:  # pylint: disable=broad-exception-caught
            repo = None
    identity: dict[str, Any] = {
        "head": "unknown",
        "branch": "unknown",
        "dirty_files": -1,
        "dirty_paths": [],
        "dirty_paths_truncated": False,
    }
    if repo is None:
        return identity

    def _git(*args: str) -> str | None:
        try:
            out = subprocess.run(
                ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=15
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout if out.returncode == 0 else None

    head = _git("rev-parse", "--short", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    status = _git("status", "--porcelain")
    if head:
        identity["head"] = head.strip()
    if branch:
        identity["branch"] = branch.strip()
    if status is not None:
        paths = [_porcelain_path(line) for line in status.splitlines() if line.strip()]
        paths = [path for path in paths if path]
        identity["dirty_files"] = len(paths)
        identity["dirty_paths"] = paths[:DIRTY_PATHS_LIMIT]
        identity["dirty_paths_truncated"] = len(paths) > DIRTY_PATHS_LIMIT
    return identity


def build_run_environment(ctx: Any, client: Any = None) -> dict[str, Any]:
    """``run_outcome.environment``: backend, degradations and code identity.

    The backend block is the existing hierarchy-source summary (which already
    carries the switch history); this only adds what was missing from the verdict.
    """
    if client is None:
        client = getattr(ctx, "ui_adb_client", None)
    try:
        environment = dict(hierarchy_backend_summary(client) or {})
    except Exception as exc:  # pylint: disable=broad-exception-caught
        logger.debug(f"Backend summary unavailable: {exc}")
        environment = {}
    environment["degradations"] = log_for(ctx).summary()
    environment["code"] = code_identity()
    return environment


__all__ = [
    "ACTION_FAILED",
    "ACTION_FAILED_DEGRADED_THRESHOLD",
    "ARCHIVE_INCOMPLETE",
    "OBSERVATION_STALE",
    "RESOLUTION_UNAVAILABLE",
    "PRECHECK_BYPASSED",
    "FAILURE_KINDS",
    "amend_run_outcome",
    "CAPABILITY_KINDS",
    "TRANSCRIPT_FALLBACK",
    "VISUAL_SUMMARY_FAILURE",
    "DIRTY_PATHS_LIMIT",
    "LENS_UNAVAILABLE",
    "DegradationLog",
    "build_run_environment",
    "code_identity",
    "log_for",
    "record",
]
