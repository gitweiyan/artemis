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

The checks live in `adr_governance_checks.py` (mechanical split, no behavior change); this file
holds the frozen QA test cases. Mechanical only. It checks that a decision *record* is complete and
consistent — it cannot judge whether a decision is sound, whether an ADR hides two decisions, or
whether a MUST is meaningful; `docs/adr/README.md` says that judgement stays with the architecture
owner. Every rule is exercised on a synthetic fixture instead of editing a real ADR (M1-B §五).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from adr_governance_checks import (
    CARD_FIELDS,
    GOVERNED_FROM,
    check_repository,
    index_entries,
    main_status,
    parse_adr,
    review_card,
)

ROOT = Path(__file__).resolve().parents[3]
ADR_DIR = ROOT / "docs" / "adr"
README = ADR_DIR / "README.md"
TEMPLATE = ADR_DIR / "ADR_TEMPLATE.md"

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
    legacy = [
        parse_adr(p)
        for p in sorted(ADR_DIR.glob("ADR-*.md"))
        if parse_adr(p).number < GOVERNED_FROM
    ]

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
    (adr_dir / "README.md").write_text(
        f"# ADRs\n\n| ADR | 主题 | 状态 |\n|---|---|---|\n{rows}", encoding="utf-8"
    )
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
        {
            "ADR-001-legacy.md": _adr_text(1, "Accepted"),
            "ADR-002-other.md": _adr_text(2, "Accepted"),
        },
        [(1, "ADR-001-legacy.md", "**Accepted**")],
    )

    assert any(problem.startswith("missing_index: ADR-002") for problem in _check(adr_dir))


def test_an_index_row_without_a_file_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-legacy.md": _adr_text(1, "Accepted")},
        [(7, "ADR-007-ghost.md", "**Accepted**")],
    )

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
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-legacy.md": _adr_text(1, "Maybe")},
        [(1, "ADR-001-legacy.md", "**Maybe**")],
    )

    assert any(problem.startswith("illegal_status: ADR-001") for problem in _check(adr_dir))


def test_a_status_mismatch_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-legacy.md": _adr_text(1, "Accepted")},
        [(1, "ADR-001-legacy.md", "**Proposed**")],
    )

    assert any(problem.startswith("status_mismatch: ADR-001") for problem in _check(adr_dir))


def test_an_index_link_pointing_at_another_adr_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-a.md": _adr_text(1, "Accepted"), "ADR-002-b.md": _adr_text(2, "Accepted")},
        [(1, "ADR-002-b.md", "**Accepted**"), (2, "ADR-002-b.md", "**Accepted**")],
    )

    assert any(problem.startswith("index_number_mismatch: ADR-001") for problem in _check(adr_dir))


def test_a_governed_adr_without_a_card_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path, {"ADR-024-new.md": _adr_text(24)}, [(24, "ADR-024-new.md", "**Proposed**")]
    )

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


def test_ac02_short_adr_number_is_reported(tmp_path):
    """AR-03: the old weak assertion is replaced by a mandatory id_malformed error."""

    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-24-R1"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_malformed") for problem in _check(adr_dir))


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
    adr_dir = _repo(
        tmp_path,
        {"ADR-023-legacy.md": _adr_text(23, "Accepted")},
        [(23, "ADR-023-legacy.md", "**Accepted**")],
    )

    assert _check(adr_dir) == []


def test_a_broken_relative_link_in_readme_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-001-legacy.md": _adr_text(1, "Accepted")},
        [(1, "ADR-001-legacy.md", "**Accepted**")],
    )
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


# --------------------------------------------------------------------------- M1-B acceptance criteria (AC-01..AC-13)


def test_ac01_valid_id_and_matching_number_pass(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-024-R1"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert _check(adr_dir) == []


def test_ac03_r0_ordinal_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-024-R0"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_malformed") for problem in _check(adr_dir))


def test_ac06_card_overstates_the_id_count(tmp_path):
    # _card() defaults to Independent constraints = 2; the body defines only one ID.
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-024-R1"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("constraint_count_mismatch") for problem in _check(adr_dir))


def test_ac07_card_declares_constraints_but_body_has_no_ids(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=[])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("constraint_count_mismatch") for problem in _check(adr_dir))


@pytest.mark.parametrize(
    "field", ["Options considered", "Decision drivers", "Independent constraints"]
)
@pytest.mark.parametrize("bad_value", ["many", "2 or 3", "unknown", "2/3"])
def test_ac08_non_integer_count_fields_are_reported(tmp_path, field, bad_value):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{field: bad_value}), ids=["ADR-024-R1", "ADR-024-R2"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("card_count_not_integer") for problem in _check(adr_dir))


def test_ac09_counts_at_the_budget_pass(tmp_path):
    card = _card(
        **{"Options considered": "3", "Decision drivers": "5", "Independent constraints": "5"}
    )
    ids = [f"ADR-024-R{i}" for i in range(1, 6)]
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=card, ids=ids)},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert _check(adr_dir) == []


@pytest.mark.parametrize(
    ("field", "limit", "id_count"),
    [
        ("Options considered", 3, 2),
        ("Decision drivers", 5, 2),
        ("Independent constraints", 5, 6),
    ],
)
def test_ac10_counts_over_the_budget_are_reported(tmp_path, field, limit, id_count):
    card = _card(**{field: str(limit + 1)})
    ids = [f"ADR-024-R{i}" for i in range(1, id_count + 1)]
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=card, ids=ids)},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("budget_exceeded") for problem in _check(adr_dir))


def test_ac11_duplicate_index_rows_are_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-024-R1", "ADR-024-R2"])},
        [(24, "ADR-024-new.md", "**Proposed**"), (24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("duplicate_index") for problem in _check(adr_dir))


def test_ac12_empty_index_status_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-024-R1", "ADR-024-R2"])},
        [(24, "ADR-024-new.md", "")],
    )

    assert any(problem.startswith("missing_index_status") for problem in _check(adr_dir))


def test_ac13_illegal_index_status_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=_card(), ids=["ADR-024-R1", "ADR-024-R2"])},
        [(24, "ADR-024-new.md", "Maybe")],
    )

    assert any(problem.startswith("illegal_index_status") for problem in _check(adr_dir))


# --------------------------------------------------------------------------- supplementary scenarios (S-01..S-10)


def test_s01_a_cross_reference_is_not_a_declaration(tmp_path):
    text = _adr_text(24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-024-R2"])
    text = text.replace(
        "- **ADR-024-R2** MUST hold.",
        "- 参见 ADR-024-R1 的定义。\n- **ADR-024-R2** MUST hold.",
    )
    adr_dir = _repo(tmp_path, {"ADR-024-new.md": text}, [(24, "ADR-024-new.md", "**Proposed**")])

    assert _check(adr_dir) == []


def test_s02_a_malformed_id_suppresses_the_count_check(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-24-R1"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )
    codes = _check(adr_dir)

    assert any(problem.startswith("id_malformed") for problem in codes)
    assert not any(problem.startswith("constraint_count_mismatch") for problem in codes)


def test_s03_a_link_form_bullet_is_not_a_declaration(tmp_path):
    text = _adr_text(24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-024-R2"])
    text = text.replace(
        "- **ADR-024-R2** MUST hold.",
        "- [ADR-024-R1](ADR-024-R1.md) 链接引用。\n- **ADR-024-R2** MUST hold.",
    )
    adr_dir = _repo(tmp_path, {"ADR-024-new.md": text}, [(24, "ADR-024-new.md", "**Proposed**")])

    assert _check(adr_dir) == []


def test_s04_zero_is_a_valid_count(tmp_path):
    card = _card(**{"Options considered": "0", "Independent constraints": "0"})
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=card, ids=[])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert _check(adr_dir) == []


def test_s05_a_leading_zero_ordinal_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-024-R01"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_malformed") for problem in _check(adr_dir))


def test_s06_a_four_digit_adr_number_is_reported(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-0024-R1"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert any(problem.startswith("id_malformed") for problem in _check(adr_dir))


def test_s07_whitespace_padded_counts_parse(tmp_path):
    card = _card(**{"Options considered": " 2 "})
    adr_dir = _repo(
        tmp_path,
        {"ADR-024-new.md": _adr_text(24, card=card, ids=["ADR-024-R1", "ADR-024-R2"])},
        [(24, "ADR-024-new.md", "**Proposed**")],
    )

    assert _check(adr_dir) == []


def test_s08_trailing_commentary_keeps_the_primary_status(tmp_path):
    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, "Accepted", card=_card(), ids=["ADR-024-R1", "ADR-024-R2"]
            )
        },
        [(24, "ADR-024-new.md", "**Accepted**（rev 3）")],
    )

    assert _check(adr_dir) == []


def test_s09_a_masked_illegal_status_is_reported(tmp_path):
    """AR-01: a legal word later in the text must not mask an illegal primary status."""

    assert main_status("Maybe (Proposed)") == ""

    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, "Maybe (Proposed)", card=_card(), ids=["ADR-024-R1", "ADR-024-R2"]
            )
        },
        [(24, "ADR-024-new.md", "Maybe (Proposed)")],
    )
    codes = _check(adr_dir)

    assert any(problem.startswith("illegal_status") for problem in codes)
    assert any(problem.startswith("illegal_index_status") for problem in codes)


def test_s10_duplicates_are_reported_before_dedup_for_counting(tmp_path):
    """Non-blocking suggestion: duplicate detection runs on the raw list, dedup only for counting."""

    adr_dir = _repo(
        tmp_path,
        {
            "ADR-024-new.md": _adr_text(
                24, card=_card(**{"Independent constraints": "1"}), ids=["ADR-024-R1", "ADR-024-R1"]
            )
        },
        [(24, "ADR-024-new.md", "**Proposed**")],
    )
    codes = _check(adr_dir)

    assert any(problem.startswith("id_duplicate") for problem in codes)
    assert not any(problem.startswith("constraint_count_mismatch") for problem in codes)
