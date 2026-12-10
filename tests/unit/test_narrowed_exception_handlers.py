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

"""M1-B.1-SUP-01 SR-02: the 16 narrowed handlers catch only what their ``try`` can raise.

Each frozen site's exact ``try`` statement is cut out of the source and executed with stubbed
neighbours. The exception the handler was narrowed to is absorbed (the fallback branch runs), and any
other exception propagates instead of being turned into an empty value. A handler that widens back to
``Exception`` fails the static check, so the quality ratchet cannot be repaid by widening later.
"""

from __future__ import annotations

import ast
import builtins
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[2]
NOT_A_PARSING_FAILURE = RuntimeError("not a parsing failure")


@dataclass(frozen=True)
class Site:
    id: str
    path: str
    function: str
    anchor: str
    occurrence: int = 0
    catches: tuple[str, ...] = ("TypeError", "ValueError")
    import_of: str | None = None


SITES = (
    Site(
        "A-01",
        "artemis/agents/validator/execution_loop.py",
        "_shadow_frame",
        "from artemis.actions.shadow import enabled",
        catches=("ImportError",),
        import_of="artemis.actions.shadow",
    ),
    Site(
        "A-02",
        "artemis/agents/validator/execution_loop.py",
        "_input_readback",
        "from artemis.actions.readback import enabled",
        catches=("ImportError",),
        import_of="artemis.actions.readback",
    ),
    Site(
        "A-03",
        "artemis/drivers/macos/window_inspect.py",
        "appkit_available",
        "import AppKit",
        catches=("ImportError",),
        import_of="AppKit",
    ),
    Site("A-04", "apps/admin_console/replay_manager.py", "chunk_session_traces", "step_data[key]"),
    Site("A-05", "apps/admin_console/replay_manager.py", "chunk_session_traces", "trace_dict[key]"),
    Site(
        "A-06", "apps/admin_console/replay_manager.py", "chunk_session_traces", "img_meta[key]", 0
    ),
    Site(
        "A-07", "apps/admin_console/replay_manager.py", "chunk_session_traces", "img_meta[key]", 1
    ),
    Site(
        "A-08", "apps/admin_console/replay_manager.py", "extract_replay_data", "final_submit_args"
    ),
    Site(
        "A-09",
        "apps/admin_console/replay_manager.py",
        "setup_temporary_database",
        "payload_val = json.loads(",
    ),
    Site("A-10", "artemis/data_engine/storage.py", "update_step_summary", "meta = json.loads("),
    Site(
        "A-11", "artemis/data_engine/storage.py", "get_history_chunks", "source_ids = json.loads("
    ),
    Site("A-12", "artemis/data_engine/storage.py", "get_history_chunks", "band1 = json.loads("),
    Site("A-13", "artemis/graph/checkpoints.py", "read_attempt_streams", "loaded = json.loads("),
    Site("A-14", "artemis/graph/graph.py", "_record_turn", "action_taken = json.loads("),
    Site("A-15", "artemis/memory/chunking.py", "_harvest_capsules", "band1 = json.loads("),
    Site("A-16", "artemis/utils/coordinates.py", "_enrich_action_item", "seq = json.loads("),
)


def _locate(site: Site) -> ast.Try:
    source = (ROOT / site.path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == site.function
    )
    tries = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Try)
        and node.handlers
        and (ast.get_source_segment(source, node.body[0]) or "").strip().startswith(site.anchor)
    ]
    assert len(tries) > site.occurrence, f"{site.id}: no try statement starts with {site.anchor!r}"
    return tries[site.occurrence]


def _caught(handler: ast.ExceptHandler) -> list[str]:
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return [ast.unparse(entry) for entry in caught]


def _harness(node: ast.Try, source: str, reseed: list[str]) -> str:
    lines = ast.get_source_segment(source, node).split("\n")
    indent = node.col_offset  # the `try:` column; every following line is at or to the right of it
    body = [lines[0], *(line[indent:] for line in lines[1:])]
    jumps = any(
        isinstance(step, ast.Continue | ast.Break)
        for handler in node.handlers
        for step in ast.walk(handler)
    )
    if jumps:  # a `continue` is only legal inside a loop
        body = ["for _site_loop in (0,):", *(f"    {line}" if line else line for line in body)]
    indented = "\n".join(f"    {line}" if line else line for line in body)
    prelude = "".join(f"    {name} = _site_globals[{name!r}]\n" for name in reseed)
    return f"def _site():\n{prelude}{indented}\n    return ('fell-through',)\n"


def _free_names(node: ast.Try) -> set[str]:
    """Names the statement reads. One that is also assigned (``x = json.loads(x)``) is still read first."""
    loaded = {
        step.id
        for step in ast.walk(node)
        if isinstance(step, ast.Name) and isinstance(step.ctx, ast.Load)
    }
    return loaded - set(dir(builtins))


class _ImportBomb:
    """Make importing one module raise, the way a missing or broken dependency would."""

    def __init__(self, module: str, error: BaseException, fired: list[str]) -> None:
        self.module = module
        self.error = error
        self.fired = fired

    def find_spec(self, fullname: str, path=None, target=None):
        if fullname == self.module:
            self.fired.append(fullname)
            raise self.error
        return None


def _run(site: Site, error: BaseException, monkeypatch: pytest.MonkeyPatch, fired: list):
    """Execute the site's ``try`` statement; ``fired`` proves the error came from inside the try."""
    node = _locate(site)
    source = (ROOT / site.path).read_text(encoding="utf-8")
    namespace = {name: MagicMock(name=name) for name in _free_names(node)}
    stored = {
        step.id
        for step in ast.walk(node)
        if isinstance(step, ast.Name) and isinstance(step.ctx, ast.Store)
    }
    namespace["_site_globals"] = namespace  # read-then-reassigned names start as globals

    def loads(_value):
        fired.append("json.loads")
        raise error

    if site.import_of is None:
        namespace["json"] = SimpleNamespace(loads=loads)
    else:
        monkeypatch.delitem(sys.modules, site.import_of, raising=False)
        bomb = _ImportBomb(site.import_of, error, fired)
        monkeypatch.setattr(sys, "meta_path", [bomb, *sys.meta_path])
    harness = _harness(node, source, sorted(stored & set(_free_names(node))))
    exec(compile(harness, f"<{site.id}>", "exec"), namespace)
    return namespace["_site"]()


@pytest.mark.parametrize("site", SITES, ids=lambda site: site.id)
def test_handler_catches_exactly_what_was_frozen(site: Site) -> None:
    assert _caught(_locate(site).handlers[0]) == list(site.catches)


@pytest.mark.parametrize("site", SITES, ids=lambda site: site.id)
def test_the_narrowed_exception_still_reaches_the_fallback(site: Site, monkeypatch) -> None:
    fired: list = []
    target = ImportError("missing") if site.import_of else ValueError("malformed")
    _run(site, target, monkeypatch, fired)  # reaching the next line means the fallback absorbed it
    assert fired, f"{site.id}: the try never reached the call that can fail"


@pytest.mark.parametrize("site", SITES, ids=lambda site: site.id)
def test_any_other_exception_propagates_instead_of_becoming_a_default(
    site: Site, monkeypatch
) -> None:
    fired: list = []
    with pytest.raises(RuntimeError, match="not a parsing failure"):
        _run(site, NOT_A_PARSING_FAILURE, monkeypatch, fired)
    assert fired, f"{site.id}: the try never reached the call that can fail"
