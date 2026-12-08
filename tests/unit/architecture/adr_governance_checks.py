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

"""ADR governance checks, split out of ``test_adr_governance.py``.

The split itself is mechanical; the fixes for the M1-B audit findings (M1-B.1) land here:

* Requirement IDs are recognised per §4 bullet and then validated as a whole token, so a malformed
  ID is reported instead of silently ignored.
* The Review Card's ``Independent constraints`` count must equal the number of valid, deduplicated
  Requirement IDs actually declared in §4.
* Count fields must parse completely as non-negative integers; a vague value is an error, not a
  reason to skip the budget check.
* README index rows are kept whole (``index_rows``) so a duplicated row is reported, and a missing
  or illegal index status is an error rather than a skipped comparison.

The rules themselves are unchanged: this module only makes the existing ADR template and README
rules enforceable. See ``docs/requirements/20261208-M1-B.1-product-plan.md``.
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
#: A full, canonical Requirement ID (``ADR-NNN-Rn``): three digits, ordinal starting at R1.
ID_STRICT = re.compile(r"ADR-\d{3}-R[1-9]\d*")
#: Loose shape used to spot "this token tries to be a Requirement ID" before strict validation.
ID_CANDIDATE = re.compile(r"ADR-\d+-R\d+")
ID_MENTION = re.compile(r"ADR-(\d{3})-R(\d+)")
INDEX_ROW = re.compile(r"^\|\s*ADR-(\d{3})\s*\|(.+)$", re.M)
CARD_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$", re.M)
BULLET = re.compile(r"^\s*[-*]\s+(\S+)", re.M)

#: The first ADR that must carry a Review Card and Requirement IDs.
GOVERNED_FROM = 24


@dataclass(frozen=True)
class AdrDoc:
    number: int
    path: Path
    status: str
    card: dict[str, str]
    #: Strictly valid, deduplicated IDs — the only source for the constraint-count comparison.
    active_ids: tuple[str, ...]
    withdrawn_ids: tuple[str, ...]

    @property
    def is_governed(self) -> bool:
        """Only ADRs at or after the first governed number need a card and IDs."""

        return self.number >= GOVERNED_FROM


def main_status(value: str) -> str:
    """The primary status of a status string: the *first* word, if it is a legal status.

    Partial approvals ride along as prose ("Proposed, D3 approved") and must not turn ADR-021 into
    Accepted, so everything after the first word is commentary. A legal word appearing later must
    not rescue an illegal primary status: "Maybe (Proposed)" has no legal primary status.
    """

    match = re.match(r"([A-Za-z]+)", value.replace("*", "").strip())
    if match is None or match.group(1) not in LEGAL_STATUSES:
        return ""
    return match.group(1)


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


def declared_id_tokens(text: str) -> tuple[str, ...]:
    """Every token in §4 that *tries* to declare a Requirement ID, valid or not.

    A declaration is the first whitespace-separated token of a §4 bullet, with the surrounding
    ``*`` emphasis stripped. Link-form bullets (``- [ADR-024-R1](...)``) are cross-references, and a
    bare mention inside prose ("参见 ADR-024-R1 的定义") is not a bullet's first token, so neither is
    treated as a declaration. The order is kept as written, duplicates included: duplicate detection
    must run before deduplication.
    """

    tokens: list[str] = []
    for match in BULLET.finditer(_section(text, r"^## 4\..*$")):
        token = match.group(1).strip("*")
        if token.startswith("["):
            continue
        if ID_CANDIDATE.search(token):
            tokens.append(token)
    return tuple(tokens)


def _withdrawn_ids(text: str, number: int) -> tuple[str, ...]:
    """IDs named in the decision log as withdrawn/retired, canonicalised to ``ADR-NNN-Rn``."""

    log = _section(text, r"^## 11\..*$|^## Decision log.*$")
    withdrawn: set[str] = set()
    for line in log.splitlines():
        if not re.search(r"withdraw|retire|撤回|废弃|~~", line, re.I):
            continue
        withdrawn.update(f"ADR-{number:03d}-R{int(m.group(2))}" for m in ID_MENTION.finditer(line))
    return tuple(sorted(withdrawn))


def parse_adr(path: Path) -> AdrDoc:
    text = path.read_text(encoding="utf-8")
    number = int(re.match(r"ADR-(\d+)", path.name).group(1))
    declared = declared_id_tokens(text)
    # Only strictly valid IDs count, and each counts once; the bad ones are reported separately.
    active = tuple(dict.fromkeys(token for token in declared if ID_STRICT.fullmatch(token)))
    return AdrDoc(
        number=number,
        path=path,
        status=main_status(status_value(text)),
        card=review_card(text),
        active_ids=active,
        withdrawn_ids=_withdrawn_ids(text, number),
    )


def index_rows(readme: Path) -> list[tuple[int, str, str]]:
    """Every `(number, link target, status cell)` row of the ADR → Phase table, in file order.

    Duplicated source rows are kept: dropping them here is what used to hide a double registration.
    """

    rows: list[tuple[int, str, str]] = []
    text = readme.read_text(encoding="utf-8")
    for number, row in INDEX_ROW.findall(text):
        link = re.search(r"\]\(([^)]+)\)", row)
        cells = [cell.strip() for cell in row.split("|")]
        status_cell = cells[-2] if len(cells) >= 2 else ""
        rows.append((int(number), link.group(1) if link else "", status_cell))
    return rows


def index_entries(readme: Path) -> dict[int, tuple[str, str]]:
    """`number -> (link target, status cell)` from the ADR → Phase table (first row wins)."""

    entries: dict[int, tuple[str, str]] = {}
    for number, target, status_cell in index_rows(readme):
        entries.setdefault(number, (target, status_cell))
    return entries


def local_links(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [
        target
        for _, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", text)
        if not target.startswith("http")
    ]


def check_repository(adr_dir: Path, readme: Path, template: Path) -> list[str]:
    """Every mechanical ADR rule, as printable violations (empty list = compliant)."""

    problems: list[str] = []
    docs = [parse_adr(path) for path in sorted(adr_dir.glob("ADR-*.md"))]

    numbers = [doc.number for doc in docs]
    for number in sorted({n for n in numbers if numbers.count(n) > 1}):
        problems.append(f"duplicate_number: ADR-{number:03d} appears {numbers.count(number)} times")

    rows = index_rows(readme)
    entries: dict[int, tuple[str, str]] = {}
    row_counts: dict[int, int] = {}
    for number, target, status_cell in rows:
        entries.setdefault(number, (target, status_cell))
        row_counts[number] = row_counts.get(number, 0) + 1
    for number in sorted(n for n, count in row_counts.items() if count > 1):
        problems.append(
            f"duplicate_index: ADR-{number:03d} has {row_counts[number]} rows in {readme.name}"
        )

    for doc in docs:
        if doc.number not in entries:
            problems.append(f"missing_index: {doc.path.name} has no row in {readme.name}")
        if not doc.status:
            problems.append(
                f"illegal_status: {doc.path.name} has no legal status on its Status line"
            )
    for number, (target, _status) in entries.items():
        if not (adr_dir / target).exists():
            problems.append(f"dangling_index: ADR-{number:03d} links to missing file {target!r}")
        if not target.startswith(f"ADR-{number:03d}"):
            problems.append(f"index_number_mismatch: ADR-{number:03d} links to {target!r}")

    by_number = {doc.number: doc for doc in docs}
    for number, (_target, status_cell) in entries.items():
        if not status_cell.strip():
            problems.append(
                f"missing_index_status: ADR-{number:03d} has an empty status in {readme.name}"
            )
            index_status = ""
        else:
            index_status = main_status(status_cell)
            if not index_status:
                problems.append(
                    f"illegal_index_status: ADR-{number:03d} index says {status_cell!r}"
                )
        doc = by_number.get(number)
        if doc is None:
            continue
        if index_status and doc.status and index_status != doc.status:
            problems.append(
                f"status_mismatch: ADR-{number:03d} body says {doc.status}, index says {index_status}"
            )

    for doc in docs:
        if doc.is_governed:
            declared = declared_id_tokens(doc.path.read_text(encoding="utf-8"))
            problems.extend(_check_card(doc, declared))
            problems.extend(_check_ids(doc, declared))

    for path in (readme, template):
        for target in local_links(path):
            if not (path.parent / target).exists():
                problems.append(f"broken_link: {path.name} -> {target!r}")
    return problems


def _count(value: str) -> int | None:
    """A count field as an integer, or ``None`` when the value is not a plain non-negative integer."""

    text = value.strip()
    return int(text) if re.fullmatch(r"\d+", text) else None


def _check_card(doc: AdrDoc, declared: tuple[str, ...]) -> list[str]:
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
    counts: dict[str, int | None] = {}
    for field, limit in BUDGET.items():
        value = doc.card.get(field, "")
        if not value.strip():
            continue  # already reported as card_field_missing
        count = _count(value)
        counts[field] = count
        if count is None:
            problems.append(
                f"card_count_not_integer: {doc.path.name} · {field!r} holds {value.strip()!r}"
            )
        elif count > limit:
            problems.append(f"budget_exceeded: {doc.path.name} · {field!r} = {count} (max {limit})")
    constraints = counts.get("Independent constraints")
    malformed = any(ID_STRICT.fullmatch(token) is None for token in declared)
    if constraints is not None and not malformed and constraints != len(doc.active_ids):
        problems.append(
            f"constraint_count_mismatch: {doc.path.name} card says {constraints} "
            f"independent constraints, §4 declares {len(doc.active_ids)} valid IDs"
        )
    return problems


def _check_ids(doc: AdrDoc, declared: tuple[str, ...]) -> list[str]:
    problems: list[str] = []
    if len(doc.active_ids) > 5:
        problems.append(
            f"id_too_many: {doc.path.name} has {len(doc.active_ids)} active IDs (max 5)"
        )
    seen: set[str] = set()
    for token in declared:
        if ID_STRICT.fullmatch(token) is None:
            problems.append(
                f"id_malformed: {doc.path.name} declares {token!r}, expected ADR-NNN-Rn"
            )
            continue
        if token in seen:
            problems.append(f"id_duplicate: {doc.path.name} defines {token} twice")
            continue
        seen.add(token)
        if int(token[4:7]) != doc.number:
            problems.append(f"id_wrong_adr: {doc.path.name} defines {token}")
        if token in doc.withdrawn_ids:
            problems.append(f"id_withdrawn_reused: {doc.path.name} reuses withdrawn {token}")
    for identifier in doc.withdrawn_ids:
        if int(identifier[4:7]) != doc.number:
            problems.append(
                f"id_wrong_adr: {doc.path.name} mentions {identifier} in its decision log"
            )
    return problems
