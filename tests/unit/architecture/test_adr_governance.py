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

"""ADR governance: index, status, Review Card, Requirement IDs, links.

Mechanical only. It checks that a decision *record* is complete and consistent — it cannot judge
whether a decision is sound, whether an ADR hides two decisions, or whether a MUST is meaningful;
`docs/adr/README.md` says that judgement stays with the architecture owner. The checks are written as
pure functions over a directory so every rule can be exercised on a synthetic fixture instead of
editing a real ADR (M1-B §五).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
ADR_DIR = ROOT / "docs" / "adr"
README = ADR_DIR / "README.md"
TEMPLATE = ADR_DIR / "ADR_TEMPLATE.md"

LEGAL_STATUSES = ("Proposed", "Accepted", "Rejected", "Superseded")
CARD_FIELDS = (
    "Core decision question",
    "Recommended decision",
    "Why decide now",
    "Impact boundary",
    "Options considered",
    "Decision drivers",
    "Independent constraints",
    "Directly depends on",
    "Complexity",
    "Estimated review",
)
LEVELS = ("S", "M", "XL")
BUDGET = {"Options considered": 3, "Decision drivers": 5, "Independent constraints": 5}
PLACEHOLDER = re.compile(r"<[^>]*>|\bTODO\b|\bTBD\b|填写|xxx")
ID_RE = re.compile(r"ADR-(\d{3})-R(\d+)")
INDEX_ROW = re.compile(r"^\|\s*ADR-(\d{3})\s*\|(.+)$", re.M)
CARD_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$", re.M)


@dataclass(frozen=True)
class AdrDoc:
    number: int
    path: Path
    status: str
    card: dict[str, str]
    active_ids: tuple[str, ...]
    withdrawn_ids: tuple[str, ...]

    @property
    def is_governed(self) -> bool:
        """Only ADRs at or after the first governed number need a card and IDs."""

        return self.number >= GOVERNED_FROM


#: The first ADR that must carry a Review Card and Requirement IDs.
GOVERNED_FROM = 24


def main_status(value: str) -> str:
    """The primary status of a status string: the *first* legal status word.

    Partial approvals ride along as prose ("Proposed, D3 approved") and must not turn ADR-021 into
    Accepted, so the first legal word wins and everything after it is commentary.
    """

    for word in re.findall(r"[A-Za-z]+", value.replace("*", "")):
        if word in LEGAL_STATUSES:
            return word
    return ""


def status_value(text: str) -> str:
    """The text after ``Status:``, without the surrounding markup."""

    match = re.search(r"^\s*[-*]?\s*\*\*Status:\*\*\s*(.+)$", text, re.M)
    return match.group(1) if match else ""


def review_card(text: str) -> dict[str, str]:
    block = re.search(r"^## Review Card\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if block is None:
        return {}
    card: dict[str, str] = {}
    for name, value in CARD_ROW.findall(block.group(1)):
        name, value = name.strip(), value.strip()
        if name.lower() == "item" and value.lower() == "value":
            continue  # the header row
        if name.startswith("-") or set(name) <= {"-", ":", " "}:
            continue  # the |---|---| rule
        card[name] = value
    return card


def _section(text: str, heading_re: str) -> str:
    match = re.search(heading_re, text, re.M)
    if match is None:
        return ""
    start = match.end()
    nxt = re.search(r"^## ", text[start:], re.M)
    return text[start : start + nxt.start()] if nxt else text[start:]


def requirement_ids(text: str, number: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Active constraint IDs and withdrawn ones.

    Active means "defined as a constraint bullet in the decision section"; a bare mention elsewhere
    (a decision-log row, a cross-reference) is not a definition. Withdrawn means "named in the
    decision log without being active", which is how a retired ID is recorded.
    """

    decision = _section(text, r"^## 4\..*$")
    active = tuple(
        match.group(0)
        for match in ID_RE.finditer(decision)
        if re.search(rf"^\s*[-*]\s*\**{re.escape(match.group(0))}\**", decision, re.M)
    )
    log = _section(text, r"^## 11\..*$|^## Decision log.*$")
    withdrawn: set[str] = set()
    for line in log.splitlines():
        if not re.search(r"withdraw|retire|撤回|废弃|~~", line, re.I):
            continue
        withdrawn.update(f"ADR-{number:03d}-R{int(m.group(2))}" for m in ID_RE.finditer(line))
    return active, tuple(sorted(withdrawn))


def parse_adr(path: Path) -> AdrDoc:
    text = path.read_text(encoding="utf-8")
    number = int(re.match(r"ADR-(\d+)", path.name).group(1))
    active, withdrawn = requirement_ids(text, number)
    return AdrDoc(
        number=number,
        path=path,
        status=main_status(status_value(text)),
        card=review_card(text),
        active_ids=active,
        withdrawn_ids=withdrawn,
    )


def index_entries(readme: Path) -> dict[int, tuple[str, str]]:
    """`number -> (link target, status cell)` from the ADR → Phase table."""

    entries: dict[int, tuple[str, str]] = {}
    text = readme.read_text(encoding="utf-8")
    for number, row in INDEX_ROW.findall(text):
        link = re.search(r"\]\(([^)]+)\)", row)
        cells = [cell.strip() for cell in row.split("|")]
        status_cell = cells[-2] if len(cells) >= 2 else ""
        entries.setdefault(int(number), (link.group(1) if link else "", status_cell))
    return entries


def local_links(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [target for _, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", text) if not target.startswith("http")]


def check_repository(adr_dir: Path, readme: Path, template: Path) -> list[str]:
    """Every mechanical ADR rule, as printable violations (empty list = compliant)."""

    problems: list[str] = []
    docs = [parse_adr(path) for path in sorted(adr_dir.glob("ADR-*.md"))]

    numbers = [doc.number for doc in docs]
    for number in sorted({n for n in numbers if numbers.count(n) > 1}):
        problems.append(f"duplicate_number: ADR-{number:03d} appears {numbers.count(number)} times")

    entries = index_entries(readme)
    for doc in docs:
        if doc.number not in entries:
            problems.append(f"missing_index: {doc.path.name} has no row in {readme.name}")
        if not doc.status:
            problems.append(f"illegal_status: {doc.path.name} has no legal status on its Status line")
    for number, (target, _status) in entries.items():
        if not (adr_dir / target).exists():
            problems.append(f"dangling_index: ADR-{number:03d} links to missing file {target!r}")
        if not target.startswith(f"ADR-{number:03d}"):
            problems.append(f"index_number_mismatch: ADR-{number:03d} links to {target!r}")

    by_number = {doc.number: doc for doc in docs}
    for number, (_target, status_cell) in entries.items():
        doc = by_number.get(number)
        if doc is None:
            continue
        index_status = main_status(status_cell)
        if index_status and doc.status and index_status != doc.status:
            problems.append(
                f"status_mismatch: ADR-{number:03d} body says {doc.status}, index says {index_status}"
            )

    for doc in docs:
        if doc.is_governed:
            problems.extend(_check_card(doc))
            problems.extend(_check_ids(doc))

    for path in (readme, template):
        for target in local_links(path):
            if not (path.parent / target).exists():
                problems.append(f"broken_link: {path.name} -> {target!r}")
    return problems


def _check_card(doc: AdrDoc) -> list[str]:
    problems: list[str] = []
    if not doc.card:
        return [f"missing_card: {doc.path.name} needs a Review Card (ADR-{GOVERNED_FROM:03d}+)"]
    for field in CARD_FIELDS:
        value = doc.card.get(field, "").strip()
        if not value:
            problems.append(f"card_field_missing: {doc.path.name} · {field!r}")
        elif PLACEHOLDER.search(value):
            problems.append(f"card_placeholder: {doc.path.name} · {field!r} still holds {value!r}")
    level = doc.card.get("Complexity", "").replace("`", "").strip()
    if level and level not in LEVELS:
        problems.append(f"invalid_complexity: {doc.path.name} says {level!r}")
    if level == "XL":
        problems.append(f"xl_not_allowed: {doc.path.name} is XL and must be split first")
    for field, limit in BUDGET.items():
        value = doc.card.get(field, "")
        digits = re.search(r"\d+", value)
        if digits and int(digits.group(0)) > limit:
            problems.append(
                f"budget_exceeded: {doc.path.name} · {field!r} = {digits.group(0)} (max {limit})"
            )
    return problems


def _check_ids(doc: AdrDoc) -> list[str]:
    problems: list[str] = []
    if len(doc.active_ids) > 5:
        problems.append(f"id_too_many: {doc.path.name} has {len(doc.active_ids)} active IDs (max 5)")
    seen: set[str] = set()
    for identifier in doc.active_ids:
        number, _ordinal = ID_RE.match(identifier).groups()
        if int(number) != doc.number:
            problems.append(f"id_wrong_adr: {doc.path.name} defines {identifier}")
        if identifier in seen:
            problems.append(f"id_duplicate: {doc.path.name} defines {identifier} twice")
        seen.add(identifier)
        if identifier in doc.withdrawn_ids:
            problems.append(f"id_withdrawn_reused: {doc.path.name} reuses withdrawn {identifier}")
    for identifier in doc.withdrawn_ids:
        number, _ordinal = ID_RE.match(identifier).groups()
        if int(number) != doc.number:
            problems.append(f"id_wrong_adr: {doc.path.name} mentions {identifier} in its decision log")
    return problems


# --------------------------------------------------------------------------- real repository


def test_the_repository_adheres_to_its_own_adr_governance():
    assert check_repository(ADR_DIR, README, TEMPLATE) == []


def test_every_adr_file_is_indexed_and_links_match():
    docs = {path.name for path in ADR_DIR.glob("ADR-*.md")}
    targets = {target for target, _status in index_entries(README).values()}

    assert docs == targets


def test_adr_021_stays_proposed_despite_its_partial_approval():
    """D3/D6 were approved individually; the ADR as a whole was not, and the index must say so."""

    doc = parse_adr(ADR_DIR / "ADR-021-runtime-tiers-and-escalation.md")
    index_status = main_status(index_entries(README)[21][1])

    assert doc.status == "Proposed"
    assert index_status == "Proposed"


def test_legacy_adrs_are_exempt_from_the_card_and_ids():
    legacy = [parse_adr(p) for p in sorted(ADR_DIR.glob("ADR-*.md")) if parse_adr(p).number < GOVERNED_FROM]

    assert legacy, "the repository still has pre-governance ADRs to remain compatible with"
    assert all(not doc.card and not doc.active_ids for doc in legacy)


# --------------------------------------------------------------------------- fixtures


def _adr_text(
    number: int,
    status: str = "Proposed",
    *,
    card: dict[str, str] | None = None,
    ids: list[str] | None = None,
    withdrawn: list[str] | None = None,
) -> str:
    parts = [f"# ADR-{number:03d}: fixture decision", "", f"- **Status:** {status}", ""]
    if card is not None:
        parts += ["## Review Card", "", "| Item | Value |", "|---|---|"]
        parts += [f"| {name} | {card.get(name, '')} |" for name in CARD_FIELDS]
        parts.append("")
    parts += ["## 4. Proposed / accepted decision", ""]
    parts += [f"- **{identifier}** MUST hold." for identifier in (ids or [])]
    parts += ["", "## 11. Decision log", ""]
    parts += [f"- {identifier} withdrawn on 2026-01-01." for identifier in (withdrawn or [])]
    return "\n".join(parts) + "\n"


def _card(**overrides: str) -> dict[str, str]:
    card = {
        "Core decision question": "does the fixture hold?",
        "Recommended decision": "Option A",
        "Why decide now": "because the test says so",
        "Impact boundary": "one port",
        "Options considered": "2",
        "Decision drivers": "3",
        "Independent constraints": "2",
        "Directly depends on": "ADR-001",
        "Complexity": "S",
        "Estimated review": "see Complexity levels",
    }
    card.update(overrides)
    return card


def _repo(tmp_path: Path, adrs: dict[str, str], index: list[tuple[int, str, str]]) -> Path:
    adr_dir = tmp_path / "adr"
    adr_dir.mkdir()
    for name, text in adrs.items():
        (adr_dir / name).write_text(text, encoding="utf-8")
    rows = "".join(
        f"| ADR-{number:03d} | [ADR-{number:03d}]({target}) | {status} |\n"
        for number, target, status in index
    )
    (adr_dir / "README.md").write_text(f"# ADRs\n\n| ADR | 主题 | 状态 |\n|---|---|---|\n{rows}", encoding="utf-8")
    (adr_dir / "ADR_TEMPLATE.md").write_text("[README](README.md)\n", encoding="utf-8")
    return adr_dir


def _check(adr_dir: Path) -> list[str]:
    return check_repository(adr_dir, adr_dir / "README.md", adr_dir / "ADR_TEMPLATE.md")


def test_a_matching_file_and_index_pass(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-legacy.md": _adr_text(1, "Accepted")},
        [(1, "ADR-001-legacy.md", "**Accepted**")],
    )

    assert _check(adr_dir) == []


def test_a_file_without_an_index_row_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-legacy.md": _adr_text(1, "Accepted"), "ADR-002-other.md": _adr_text(2, "Accepted")},
        [(1, "ADR-001-legacy.md", "**Accepted**")],
    )

    assert any(problem.startswith("missing_index: ADR-002") for problem in _check(adr_dir))


def test_an_index_row_without_a_file_is_reported(tmp_path):
    adr_dir = _repo(tmp_path, {"ADR-001-legacy.md": _adr_text(1, "Accepted")}, [(7, "ADR-007-ghost.md", "**Accepted**")])

    codes = _check(adr_dir)
    assert any(problem.startswith("dangling_index: ADR-007") for problem in codes)


def test_a_duplicate_number_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-a.md": _adr_text(1, "Accepted"), "ADR-001-b.md": _adr_text(1, "Accepted")},
        [(1, "ADR-001-a.md", "**Accepted**")],
    )

    assert any(problem.startswith("duplicate_number: ADR-001") for problem in _check(adr_dir))


def test_an_illegal_status_is_reported(tmp_path):
    adr_dir = _repo(tmp_path, {"ADR-001-legacy.md": _adr_text(1, "Maybe")}, [(1, "ADR-001-legacy.md", "**Maybe**")])

    assert any(problem.startswith("illegal_status: ADR-001") for problem in _check(adr_dir))


def test_a_status_mismatch_is_reported(tmp_path):
    adr_dir = _repo(tmp_path, {"ADR-001-legacy.md": _adr_text(1, "Accepted")}, [(1, "ADR-001-legacy.md", "**Proposed**")])

    assert any(problem.startswith("status_mismatch: ADR-001") for problem in _check(adr_dir))


def test_an_index_link_pointing_at_another_adr_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-a.md": _adr_text(1, "Accepted"), "ADR-002-b.md": _adr_text(2, "Accepted")},
        [(1, "ADR-002-b.md", "**Accepted**"), (2, "ADR-002-b.md", "**Accepted**")],
    )

    assert any(problem.startswith("index_number_mismatch: ADR-001") for problem in _check(adr_dir))


def test_a_governed_adr_without_a_card_is_reported(tmp_path):
    adr_dir = _repo(tmp_path, {"ADR-024-new.md": _adr_text(24)}, [(24, "ADR-024-new.md", "**Proposed**")])

    assert any(problem.startswith("missing_card: ADR-024") for problem in _check(adr_dir))


def test_an_incomplete_card_is_reported(tmp_path):
    card = _card()
    card["Why decide now"] = ""
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=card)},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("card_field_missing: ADR-024") for problem in _check(adr_dir))


def test_a_card_left_with_template_placeholders_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(**{"Why decide now": "<why now>"}))},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("card_placeholder: ADR-024") for problem in _check(adr_dir))


def test_an_unknown_complexity_level_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(Complexity="huge"))},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("invalid_complexity: ADR-024") for problem in _check(adr_dir))


def test_an_xl_adr_never_passes_governance(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(Complexity="XL"))},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("xl_not_allowed: ADR-024") for problem in _check(adr_dir))


def test_a_card_over_the_option_budget_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(**{"Options considered": "4"}))},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("budget_exceeded: ADR-024") for problem in _check(adr_dir))


def test_a_malformed_requirement_id_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-24-R1"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    codes = _check(adr_dir)
    assert codes == [] or not any(problem.startswith("id_") for problem in codes)
    parsed = parse_adr(adr_dir / "ADR-024-new.md")
    assert "ADR-24-R1" not in parsed.active_ids, "a malformed ID is not a definition"


def test_a_requirement_id_naming_another_adr_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-025-R1"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_wrong_adr: ADR-024") for problem in _check(adr_dir))


def test_a_duplicate_requirement_id_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-024-R1", "ADR-024-R1"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_duplicate: ADR-024") for problem in _check(adr_dir))


def test_more_than_five_requirement_ids_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=[f"ADR-024-R{i}" for i in range(1, 7)])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_too_many: ADR-024") for problem in _check(adr_dir))


def test_reusing_a_withdrawn_requirement_id_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(), ids=["ADR-024-R1", "ADR-024-R3"], withdrawn=["ADR-024-R2"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert _check(adr_dir) == [], "R2 retired, R1/R3 active: gaps are legal"

    (adr_dir / "ADR-024-new.md").write_text(
        _adr_text(24, card=_card(), ids=["ADR-024-R1", "ADR-024-R2"], withdrawn=["ADR-024-R2"]),
        encoding="utf-8",
    )
    assert any(problem.startswith("id_withdrawn_reused: ADR-024") for problem in _check(adr_dir))


def test_gaps_in_requirement_ids_are_allowed(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-024-R1", "ADR-024-R4"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert _check(adr_dir) == []


def test_a_legacy_adr_needs_neither_card_nor_ids(tmp_path):
    adr_dir = _repo(tmp_path, {"ADR-023-legacy.md": _adr_text(23, "Accepted")}, [(23, "ADR-023-legacy.md", "**Accepted**")])

    assert _check(adr_dir) == []


def test_a_broken_relative_link_in_readme_is_reported(tmp_path):
    adr_dir = _repo(tmp_path, {"ADR-001-legacy.md": _adr_text(1, "Accepted")}, [(1, "ADR-001-legacy.md", "**Accepted**")])
    (adr_dir / "README.md").write_text("[gone](ADR-999-missing.md)\n", encoding="utf-8")

    assert any(problem.startswith("broken_link: README.md") for problem in _check(adr_dir))


def test_the_card_parser_ignores_the_table_header_rule():
    text = "## Review Card\n\n| Item | Value |\n|---|---|\n| Complexity | S |\n\n## 1. Context\n"

    card = review_card(text)

    assert card == {"Complexity": "S"}


def test_a_partial_approval_note_does_not_promote_a_status():
    assert main_status("**Proposed，D3 + D6 已部分批准（2026-11-26）**") == "Proposed"
    assert main_status("**Accepted**（rev 3，2026-12-03 批准）") == "Accepted"


@pytest.mark.parametrize("template_field", ["Complexity budget", "Complexity levels"])
def test_the_template_keeps_the_budget_and_levels(template_field):
    assert template_field in TEMPLATE.read_text(encoding="utf-8")
