"""Continuously feed finished runs into the grounding evaluation dataset.

Called once at the end of a CLI run, best-effort: evaluation bookkeeping must never
be able to fail a task (the same rule ``runtime/degradations.py`` follows).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from artemis.grounding.dataset import build_dataset
from third_party.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)

_DB = "data_engine.db"
_OUT = Path("data") / "grounding"


def _db_path(explicit: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("ARTEMIS_TRACE_DB")
    if env:
        return Path(env)
    return Path("traces") / _DB


def _newest_session(db_path: Path) -> str | None:
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = con.execute(
                "select session_id from sessions order by start_time desc limit 1"
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return str(row[0]) if row else None


def record_session(session_id: str, *, db_path: str | Path | None = None,
                   out_dir: str | Path | None = None) -> dict | None:
    """Append one session's samples. Returns the build result, or ``None`` on failure."""

    try:
        return build_dataset(Path(db_path) if db_path else _db_path(), out_dir=out_dir or _OUT,
                             session_ids=[session_id])
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        logger.debug(f"Grounding dataset: session {session_id} not captured: {exc}")
        return None


def record_latest_run(*, db_path: str | Path | None = None,
                      out_dir: str | Path | None = None,
                      session_id: str | None = None) -> dict | None:
    """Record the run that just finished (by id, else the newest session)."""

    path = Path(db_path) if db_path else _db_path()
    target = session_id or _newest_session(path)
    if not target:
        return None
    result = record_session(target, db_path=path, out_dir=out_dir)
    if result and result.get("added"):
        logger.info(
            f"Grounding dataset: +{result['added']} sample(s) from {target[:8]}"
            f" ({result['without_locator']} without a locator answer)"
        )
    return result


__all__ = ["record_latest_run", "record_session"]
