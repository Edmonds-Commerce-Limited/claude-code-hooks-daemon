"""Plan 00360 — the pending release-notes holding area keeps its schema.

A plan closes by leaving a callout in ``CLAUDE/UPGRADES/UNRELEASED/release-notes/``
and the release folds every callout into ``RELEASES/vX.Y.Z.md`` mechanically.
That only works if every callout is the shape the README promises: a
``# Callout:`` title, the plan it came from, an audience the release notes
can group by, and a body in the notes' own voice. This test reads the real
holding area so a malformed callout fails CI at the plan's commit, not at
the release.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.release_slate import PENDING_RELEASE_NOTES_DIR

_REPO_ROOT = Path(__file__).resolve().parents[2]
_HOLDING_AREA = _REPO_ROOT / PENDING_RELEASE_NOTES_DIR
_CALLOUT_NAME = re.compile(r"^\d{3}-[a-z0-9]+(-[a-z0-9]+)*\.md$")
_PLAN_LINE = re.compile(
    r"^\*\*Plan\*\*: (\d{5}|none \(GitHub #[1-9]\d*(, #[1-9]\d*)*\))$",
    re.MULTILINE,
)
_ANY_PLAN_LINE = re.compile(r"^\*\*Plan\*\*:", re.MULTILINE)
_AUDIENCE_LINE = re.compile(
    r"^\*\*Audience\*\*: (operators|handler authors|client projects|everyone)$",
    re.MULTILINE,
)


def _has_one_valid_plan_line(body: str) -> bool:
    """One plan line, in a valid form: a second line would be folded in too."""
    return len(_ANY_PLAN_LINE.findall(body)) == 1 and bool(_PLAN_LINE.search(body))


def _callouts() -> list[Path]:
    return sorted(p for p in _HOLDING_AREA.iterdir() if p.is_file() and p.name != "README.md")


def test_the_holding_area_exists_with_its_readme() -> None:
    assert (_HOLDING_AREA / "README.md").is_file()


def test_the_readme_documents_the_schema_the_release_relies_on() -> None:
    text = (_HOLDING_AREA / "README.md").read_text(encoding="utf-8")
    assert "# Callout:" in text
    assert "**Plan**" in text
    assert "**Audience**" in text


def test_callout_names_sort_in_numeric_arrival_order() -> None:
    """The fixed three-digit width guarantees a string sort is a numeric sort.

    ``release_slate._pending_release_notes`` and the release fold both sort
    callouts by filename as strings. A mixed-width scheme (``9-x.md`` next to
    ``10-x.md``) would put ``10-`` before ``9-`` under a string sort; a fixed
    width cannot, because every ordinal occupies the same number of digits.
    """
    names = [callout.name for callout in _callouts()]
    ordinals = [int(name.partition("-")[0]) for name in names]
    assert sorted(names) == [n for _, n in sorted(zip(ordinals, names, strict=True))]


def test_no_two_callouts_share_an_ordinal() -> None:
    """Parallel agents each take the next ordinal from the same highest note.

    Two of them finishing in one window then both claim it, and the arrival
    order the release folds the notes in is no longer defined. The ordinal is
    the only ordering a callout carries, so it must be unique.
    """
    by_ordinal: dict[str, list[str]] = {}
    for callout in _callouts():
        by_ordinal.setdefault(callout.name.partition("-")[0], []).append(callout.name)
    shared = {ordinal: names for ordinal, names in by_ordinal.items() if len(names) > 1}
    assert not shared, f"callouts sharing an ordinal: {shared}"


@pytest.mark.parametrize("callout", _callouts(), ids=lambda p: p.name)
def test_every_pending_callout_is_the_shape_the_release_folds_in(callout: Path) -> None:
    assert _CALLOUT_NAME.match(callout.name), f"{callout.name}: expected NN-kebab-slug.md"
    text = callout.read_text(encoding="utf-8")
    title, _, body = text.partition("\n")
    assert title.startswith("# Callout: ") and len(title) > len("# Callout: ")
    plan_forms = "`**Plan**: NNNNN` or `**Plan**: none (GitHub #N)`"
    assert _has_one_valid_plan_line(body), f"{callout.name}: needs exactly one {plan_forms}"
    assert _AUDIENCE_LINE.search(body), f"{callout.name}: missing or unknown `**Audience**`"
    prose = body.split("**Audience**", 1)[1].partition("\n")[2].strip()
    assert prose, f"{callout.name}: no sentence after the headers"


@pytest.mark.parametrize(
    "line",
    [
        "**Plan**: 00360",
        "**Plan**: none (GitHub #478)",
        "**Plan**: none (GitHub #478, #799)",
    ],
)
def test_the_plan_line_accepts_a_plan_number_or_the_issues_a_fix_answers(line: str) -> None:
    """An issue fix has no plan; IssueSdlc Step 6 still asks it for a note."""
    assert _PLAN_LINE.search(line)


@pytest.mark.parametrize(
    "line",
    [
        "**Plan**: none",
        "**Plan**: none (GitHub)",
        "**Plan**: none (GitHub #)",
        "**Plan**: none (#478)",
        "**Plan**: none (GitHub #0)",
        "**Plan**: none (GitHub #01)",
        "**Plan**: none (GitHub #478, #0)",
        "**Plan**: 360",
    ],
)
def test_the_plan_line_rejects_malformed_plan_lines(line: str) -> None:
    assert not _PLAN_LINE.search(line)


@pytest.mark.parametrize(
    "body",
    [
        "\n**Plan**: none\n**Plan**: none (GitHub #478)\n**Audience**: everyone\n",
        "\n**Plan**: 00360\n**Plan**: 00361\n**Audience**: everyone\n",
        "\n**Audience**: everyone\n",
    ],
    ids=["a bare none beside a valid line", "two plan numbers", "no plan line"],
)
def test_a_callout_carries_exactly_one_plan_line(body: str) -> None:
    assert not _has_one_valid_plan_line(body)


def test_a_callout_with_one_valid_plan_line_passes() -> None:
    assert _has_one_valid_plan_line("\n**Plan**: none (GitHub #478)\n**Audience**: everyone\n")


def test_the_readme_documents_the_issue_fix_form_and_why_it_exists() -> None:
    text = (_HOLDING_AREA / "README.md").read_text(encoding="utf-8")
    assert "**Plan**: none (GitHub #N[, #M])" in text
    assert "IssueSdlc.md" in text
