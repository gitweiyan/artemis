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

"""ADR governance checks, moved mechanically from ``test_adr_governance.py``.

The split must not change behavior: the original 29 test cases keep passing against this module.
Fixes for the M1-B audit findings land here afterwards, never in the test file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path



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

