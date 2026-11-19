"""A compatibility layer must be an object, not a name (ADR-017 / G3).

``get_action_session = get_action_service`` returned a different type than its name
promised; the Validator kept calling the old methods for six days and every Pro run
failed. An alias is allowed, but it has to say why on the line that creates it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3] / "artemis"

#: `# alias: <reason>` explains a rename; `# deprecated: <reason> (<ADR-id>)` promises a
#: removal and names the decision that governs it.
MARKERS = ("# alias:", "# deprecated:")


def _imported_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _alias_assignments(path: Path) -> list[tuple[int, str, str, str]]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = _imported_names(tree)
    lines = source.splitlines()
    found: list[tuple[int, str, str, str]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not (isinstance(target, ast.Name) and isinstance(node.value, ast.Name)):
            continue
        if node.value.id not in imported:
            continue
        line = node.lineno
        context = f"{lines[line - 2] if line >= 2 else ''}\n{lines[line - 1]}"
        found.append((line, target.id, node.value.id, context))
    return found


def _offenders() -> list[str]:
    problems: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for line, target, source, context in _alias_assignments(path):
            marker = next((item for item in MARKERS if item in context), None)
            if marker is None:
                problems.append(
                    f"{path.relative_to(ROOT.parent)}:{line} {target} = {source}"
                    " (no `# alias:`/`# deprecated:` marker)"
                )
            elif marker == "# deprecated:" and "ADR-" not in context:
                problems.append(
                    f"{path.relative_to(ROOT.parent)}:{line} {target} = {source}"
                    " (a deprecated alias must name its ADR)"
                )
    return problems


def test_every_alias_reexport_declares_its_reason():
    problems = _offenders()

    assert problems == [], "alias re-exports without a declared reason:\n" + "\n".join(problems)


def test_the_alias_scanner_sees_a_known_alias():
    """Guard against a scanner that silently matches nothing."""

    path = ROOT / "devices" / "composition.py"
    aliases = {target for _line, target, _source, _ctx in _alias_assignments(path)}

    assert "CompositionError" in aliases


@pytest.mark.parametrize("marker", MARKERS)
def test_the_marker_vocabulary_is_documented(marker):
    assert marker.startswith("# ")
    assert marker.endswith(":")
