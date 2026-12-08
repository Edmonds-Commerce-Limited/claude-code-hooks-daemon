"""PlanDoc — rigid parser for a single ``PLAN.md`` document.

Parsing contracts (Plan 00144, from the 31-sin audit spec):

- ``status``: the FIRST ``**Status**:`` line outside fenced code blocks; the
  value must begin with one of the :class:`PlanStatus` tokens at a word
  boundary. Anything after the token (dates, "superseded by ..." qualifiers)
  is preserved raw; a ``(YYYY-MM-DD)`` qualifier is extracted separately.
  Whether a terminal status REQUIRES a date is check-level policy, not a
  parser concern (this repo's own convention forbids completion dates).
- ``tasks``: counts of ``- [ ]`` / ``- [x]`` checkboxes and the template's
  status icons on list-item lines, plus detection of legacy ad-hoc grammars
  (``[✓]``, ``[⏳]``, ``[~]``) so sin E6 is reportable.
- ``done_marker_count``: prose completion claims ("ALL DONE",
  "all tasks complete") that power the header-body-coherence check.

All matching ignores fenced code blocks: plan documents routinely embed
template excerpts and shell snippets that would otherwise poison every count.
The parser MUST tolerate mdformat-gfm output because the daemon's
markdown_table_formatter rewrites every written markdown file.
"""

import calendar
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.plan_qa.tree_view import DiskTreeView, TreeView
from claude_code_hooks_daemon.plan_qa.types import DEFAULT_JOURNAL_DIR_NAME
from claude_code_hooks_daemon.utils.authored_paths import (
    authored_path,
    contained_authored_path,
)
from claude_code_hooks_daemon.utils.markdown_fences import lines_outside_fences
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to


class PlanStatus(StrEnum):
    """Allowed ``**Status**:`` tokens for a plan document."""

    NOT_STARTED = "Not Started"
    IN_PROGRESS = "In Progress"
    COMPLETE = "Complete"
    BLOCKED = "Blocked"
    CANCELLED = "Cancelled"
    SUPERSEDED = "Superseded"
    DORMANT = "Dormant"


# Statuses that end a plan's life: the folder must move to the archive dir.
TERMINAL_STATUSES: Final[frozenset[PlanStatus]] = frozenset(
    {PlanStatus.COMPLETE, PlanStatus.CANCELLED, PlanStatus.SUPERSEDED}
)

# Statuses that take a plan out of a session's combined goal: the terminal ones,
# plus Blocked (a goal that cannot be met while the plan is blocked is a valid
# stop). Goal-ledger use only; the archive rule is TERMINAL_STATUSES.
GOAL_DROPPING_STATUSES: Final[frozenset[PlanStatus]] = TERMINAL_STATUSES | {PlanStatus.BLOCKED}

# Longest-first so e.g. "Not Started" can never be shadowed by a shorter token.
_STATUS_TOKENS_LONGEST_FIRST: Final[tuple[PlanStatus, ...]] = tuple(
    sorted(PlanStatus, key=lambda status: len(status.value), reverse=True)
)

_TITLE_RE: Final[re.Pattern[str]] = re.compile(r"^#\s+Plan\s+(\d{1,5})\s*:\s*(.+?)\s*$")
_STATUS_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\*\*Status\*\*\s*:\s*(.+?)\s*$")
_CREATED_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\*\*Created\*\*\s*:\s*(.+?)\s*$")
_OWNER_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\*\*Owner\*\*\s*:\s*(.+?)\s*$")
_PRIORITY_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\*\*Priority\*\*\s*:\s*(.+?)\s*$")
_STATUS_DATE_RE: Final[re.Pattern[str]] = re.compile(r"\((\d{4}-\d{2}-\d{2})\)")

_LIST_ITEM_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*+]\s+(.*)$")
_CHECKBOX_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*+]\s+\[([ xX])\]")
_CHECKBOX_CHECKED_VALUES: Final[frozenset[str]] = frozenset({"x", "X"})

_ICON_TODO: Final[str] = "⬜"
_ICON_IN_PROGRESS: Final[str] = "🔄"
_ICON_DONE: Final[str] = "✅"
_ICON_BLOCKED: Final[str] = "🚫"
_ICON_CANCELLED: Final[str] = "❌"

# Ad-hoc progress grammars seen in the wild (sin E6): unparseable by
# icon/checkbox tooling, so their presence is surfaced as a finding.
_LEGACY_MARKERS: Final[tuple[str, ...]] = ("[✓]", "[⏳]", "[~]", r"\[ \]")

# Inline-code spans, stripped before the legacy-marker test so a plan that
# QUOTES a marker is not read as one that uses it.
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"`[^`\n]*`")

_DONE_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"\ball\s+done\b|\ball\s+tasks?\s+complete\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TaskCounts:
    """Checkbox / status-icon / legacy-grammar counts for one plan document."""

    unchecked: int
    checked: int
    icons_todo: int
    icons_in_progress: int
    icons_done: int
    icons_blocked: int
    icons_cancelled: int
    legacy_marker_lines: int

    @property
    def total_checkboxes(self) -> int:
        """Total template-grammar checkboxes (checked + unchecked)."""
        return self.unchecked + self.checked

    @property
    def all_checked(self) -> bool:
        """True when the document has checkboxes and every one is ticked."""
        return self.total_checkboxes > 0 and self.unchecked == 0


@dataclass(frozen=True)
class PlanDoc:
    """Parsed view of a single PLAN.md document."""

    plan_number: int | None
    title: str | None
    status_line_present: bool
    status: PlanStatus | None
    status_raw: str | None
    status_date: str | None
    created: str | None
    owner: str | None
    priority: str | None
    tasks: TaskCounts
    done_marker_count: int

    @property
    def is_terminal(self) -> bool:
        """True when the parsed status is a terminal (archive-worthy) state."""
        return self.status is not None and self.status in TERMINAL_STATUSES

    @classmethod
    def parse(cls, text: str) -> "PlanDoc":
        """Parse ``text`` (full PLAN.md content) into a :class:`PlanDoc`."""
        lines = lines_outside_fences(text)

        plan_number, title = _parse_title(lines)
        status_raw = _first_field_value(lines, _STATUS_LINE_RE)
        status, status_date = _parse_status_value(status_raw)

        return cls(
            plan_number=plan_number,
            title=title,
            status_line_present=status_raw is not None,
            status=status,
            status_raw=status_raw,
            status_date=status_date,
            created=_first_field_value(lines, _CREATED_LINE_RE),
            owner=_first_field_value(lines, _OWNER_LINE_RE),
            priority=_first_field_value(lines, _PRIORITY_LINE_RE),
            tasks=_count_tasks(lines),
            done_marker_count=_count_done_markers(lines),
        )


def _parse_title(lines: list[str]) -> tuple[int | None, str | None]:
    """Extract (plan_number, title) from the first ``# Plan NNNNN:`` heading."""
    for line in lines:
        match = _TITLE_RE.match(line)
        if match:
            return int(match.group(1)), match.group(2)
    return None, None


def _first_field_value(lines: list[str], pattern: re.Pattern[str]) -> str | None:
    """Value of the FIRST line matching a ``**Field**: value`` pattern."""
    for line in lines:
        match = pattern.match(line)
        if match:
            return match.group(1)
    return None


def _parse_status_value(status_raw: str | None) -> tuple[PlanStatus | None, str | None]:
    """Resolve the raw status value to (token, extracted-date).

    The value must BEGIN with an allowed token at a word boundary —
    ``Complete (2026-06-30)`` parses, ``Completed`` (trailing letter) and
    ``Doneish`` do not. The date is any ``(YYYY-MM-DD)`` qualifier after
    the token.
    """
    if status_raw is None:
        return None, None
    for token in _STATUS_TOKENS_LONGEST_FIRST:
        value = token.value
        if status_raw == value:
            return token, None
        if status_raw.startswith(value) and not status_raw[len(value)].isalnum():
            date_match = _STATUS_DATE_RE.search(status_raw[len(value) :])
            return token, date_match.group(1) if date_match else None
    return None, None


def _count_tasks(lines: list[str]) -> TaskCounts:
    """Count checkboxes, template status icons, and legacy-grammar lines.

    Icons and legacy markers are only counted on list-item lines so prose,
    tables, and headings cannot poison the counts.
    """
    unchecked = 0
    checked = 0
    icons = {
        _ICON_TODO: 0,
        _ICON_IN_PROGRESS: 0,
        _ICON_DONE: 0,
        _ICON_BLOCKED: 0,
        _ICON_CANCELLED: 0,
    }
    legacy_marker_lines = 0

    for line in lines:
        list_match = _LIST_ITEM_RE.match(line)
        if not list_match:
            continue
        item_text = list_match.group(1)

        checkbox_match = _CHECKBOX_RE.match(line)
        if checkbox_match:
            if checkbox_match.group(1) in _CHECKBOX_CHECKED_VALUES:
                checked += 1
            else:
                unchecked += 1

        for icon in icons:
            if icon in item_text:
                icons[icon] += 1

        # A marker inside inline code is being NAMED, not used — a plan that
        # documents the legacy grammar, or records having removed it, quotes
        # the markers. A marker actually in use never appears in backticks.
        prose = _INLINE_CODE_RE.sub("", item_text)
        if any(marker in prose for marker in _LEGACY_MARKERS):
            legacy_marker_lines += 1

    return TaskCounts(
        unchecked=unchecked,
        checked=checked,
        icons_todo=icons[_ICON_TODO],
        icons_in_progress=icons[_ICON_IN_PROGRESS],
        icons_done=icons[_ICON_DONE],
        icons_blocked=icons[_ICON_BLOCKED],
        icons_cancelled=icons[_ICON_CANCELLED],
        legacy_marker_lines=legacy_marker_lines,
    )


def _count_done_markers(lines: list[str]) -> int:
    """Count prose completion claims ("ALL DONE", "all tasks complete")."""
    return sum(len(_DONE_MARKER_RE.findall(line)) for line in lines)


class PlanLocation(StrEnum):
    """Where a plan folder physically sits relative to the plan root."""

    ROOT = "root"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    # Inside some other organisational subdirectory — a structural finding:
    # plans belong in the root (active) or a configured archive dir.
    OTHER = "other"


DEFAULT_COMPLETED_DIR: Final[str] = "Completed"
DEFAULT_CANCELLED_DIR: Final[str] = "Cancelled"

PLAN_DOC_FILENAME: Final[str] = "PLAN.md"
README_FILENAME: Final[str] = "README.md"

# Same folder grammar as handlers/utils/plan_numbering.py: 1-5 digits, then a
# hyphen and a LETTER (so date-named dirs like 2026-01-12 are never plans).
_PLAN_FOLDER_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{1,5})-[a-zA-Z]")

# Journal day-file grammar (Plan 00163): ``NNNNN-Journal-YY-MM-DD.md``. The
# two-digit year is deliberate (Decision 1) — the journal filename parser owns
# its own pattern rather than reusing plan_qa's 4-digit date regex.
_JOURNAL_DAYFILE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,5})-Journal-(\d{2})-(\d{2})-(\d{2})\.md$"
)
_JOURNAL_YEAR_BASE: Final[int] = 2000

_HIDDEN_PREFIX: Final[str] = "."

# The default filesystem a scan reads: the disk. The view is stateless, so one
# shared instance serves every default argument.
_DISK_VIEW: Final[DiskTreeView] = DiskTreeView()

# Non-plan files that legitimately live at the plan root; anything else is a
# stray (sin-adjacent: orphan notes files invisible to the index).
_EXPECTED_ROOT_FILES: Final[frozenset[str]] = frozenset(
    {
        README_FILENAME,
        "CLAUDE.md",
        "mkplan.bash",
        "_TEMPLATE_.md",
        "_JOURNAL_TEMPLATE_.md",  # Plan 00163: per-plan journalling scaffold template.
        # Plan 00213 Phase 2: sourced planlib operator-script safety library,
        # daemon-deployed like mkplan.bash when plan_workflow.scripts.enabled
        # is true. Built in (not left to `extra_root_files`) because it is a
        # DAEMON-owned asset -- a client should not have to hand-configure an
        # allowlist entry for a file the daemon itself decided to ship.
        "_planlib.inc.bash",
    }
)


_MONTHS_IN_YEAR: Final[int] = 12


def _is_valid_calendar_date(year: int, month: int, day: int) -> bool:
    """True when (year, month, day) is a real calendar date — never raises.

    ``calendar.monthrange`` is leap-aware but raises on an out-of-range month,
    so the month is range-checked first (precondition, not catch-and-swallow).
    """
    if not 1 <= month <= _MONTHS_IN_YEAR:
        return False
    _, days_in_month = calendar.monthrange(year, month)
    return 1 <= day <= days_in_month


@dataclass(frozen=True)
class JournalDayfileName:
    """The parts parsed from a ``NNNNN-Journal-YY-MM-DD.md`` name (Plan 00163)."""

    number: int
    year: int
    month: int
    day: int

    @property
    def is_valid_date(self) -> bool:
        """Whether the YY-MM-DD components form a real calendar date."""
        return _is_valid_calendar_date(self.year, self.month, self.day)

    @property
    def date(self) -> date:
        """The calendar date — only meaningful when :attr:`is_valid_date`."""
        return date(self.year, self.month, self.day)


#: An entry heading at the START of a line: ``## HH:MM · category · REF``.
#: Anchored with no leading whitespace on purpose — the day-file preamble quotes
#: the grammar inside a blockquote (``> ## HH:MM …``), which must never count.
_JOURNAL_ENTRY_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^## (\d{2}):(\d{2})\b(?: · (\S+) · (\S+))?"
)

_MINUTES_PER_HOUR: Final[int] = 60

#: The entry grammar's legal categories, in the order the grammar states them.
#: `mkplan.bash` enforces the same set and `_JOURNAL_TEMPLATE_.md` states it as
#: prose; `tests/unit/scripts/test_journal_category_sync.py` pins all three.
JOURNAL_CATEGORIES: Final[tuple[str, ...]] = (
    "action",
    "finding",
    "decision",
    "thought",
    "blocker",
    "handoff",
    "correction",
)

#: Ledger 00422 N3: the category that corrects an earlier entry in place of
#: rewriting it. Its REF names the corrected entry: ``HH:MM`` in the same
#: day-file, or ``YY-MM-DD/HH:MM`` in an earlier one.
JOURNAL_CORRECTION_CATEGORY: Final[str] = "correction"

#: A correction REF naming an entry in the SAME day-file.
_SAME_FILE_ENTRY_REF_RE: Final[re.Pattern[str]] = re.compile(r"^\d{2}:\d{2}$")

#: A correction REF naming an entry in an EARLIER day-file: ``YY-MM-DD/HH:MM``.
_CROSS_FILE_ENTRY_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{2})-(\d{2})-(\d{2})/(\d{2}:\d{2})$"
)

#: The plan scaffolder, deployed into the plan directory.
MKPLAN_SCRIPT_NAME: Final[str] = "mkplan.bash"
_CATEGORY_PLACEHOLDER: Final[str] = "<category>"
_PLAN_NUMBER_PLACEHOLDER: Final[str] = "<plan-number>"
_BODY_FILE_PLACEHOLDER: Final[str] = "<body-file>"

#: How the body file for `journal_append_command` is prepared. Said once here so
#: every remediation that names the command says it the same way.
JOURNAL_BODY_FILE_HINT: Final[str] = (
    "write the entry BODY (no heading) with the Write tool to a fresh file under "
    "untracked/scratch/ first; the tool stamps the real UTC time and writes the "
    "entry as a NEW file under JOURNAL/YYYY-MM-DD/"
)


def journal_append_command(
    plan_dir: str, plan_number: int | None, category: str = _CATEGORY_PLACEHOLDER
) -> str:
    """The command that appends a journal entry: the only way one is written.

    Plan 00461: `plan_journal_guard` denies an entry written any other way, so
    every remediation that asks for an entry names this command rather than
    describing a heading to type.
    """
    number = _PLAN_NUMBER_PLACEHOLDER if plan_number is None else str(plan_number)
    return (
        f"{plan_dir}/{MKPLAN_SCRIPT_NAME} --journal {number} {category} "
        f'{_BODY_FILE_PLACEHOLDER} --title "short title"'
    )


def journal_correction_command(plan_dir: str, plan_number: int | None) -> str:
    """The command that appends a ``correction`` naming the entry it corrects."""
    number = _PLAN_NUMBER_PLACEHOLDER if plan_number is None else str(plan_number)
    return (
        f"{plan_dir}/{MKPLAN_SCRIPT_NAME} --journal {number} {JOURNAL_CORRECTION_CATEGORY} "
        f"{_BODY_FILE_PLACEHOLDER} --ref <HH:MM of the entry it corrects> "
        '--title "short title"'
    )


@dataclass(frozen=True)
class JournalEntryHeading:
    """The clock reading on one journal entry heading (Plan 00461).

    ``category`` and ``ref`` are ``None`` for a heading that does not carry
    the full ``· category · REF`` grammar, such as a legacy entry.
    """

    hour: int
    minute: int
    category: str | None = None
    ref: str | None = None

    @property
    def label(self) -> str:
        """The reading as written, ``HH:MM``."""
        return f"{self.hour:02d}:{self.minute:02d}"

    @property
    def minutes(self) -> int:
        """Minutes since midnight, for ordering comparisons."""
        return self.hour * _MINUTES_PER_HOUR + self.minute


def journal_entry_headings(content: str) -> list[JournalEntryHeading]:
    """Every journal entry heading in ``content``, in file order.

    The one parser for the entry grammar: the ordering and future-dated checks
    read times with it, and ``plan_journal_guard`` counts entries with it, so
    the three cannot disagree about what an entry is. Journals embed fenced
    logs and diffs without limit, and those can quote entry-shaped lines from
    elsewhere, so lines inside a fence are not entries.
    """
    headings: list[JournalEntryHeading] = []
    for line in lines_outside_fences(content):
        match = _JOURNAL_ENTRY_HEADING_RE.match(line)
        if match is not None:
            headings.append(
                JournalEntryHeading(
                    hour=int(match.group(1)),
                    minute=int(match.group(2)),
                    category=match.group(3),
                    ref=match.group(4),
                )
            )
    return headings


#: The lines git writes around a merge conflict. Removing only these keeps
#: every entry of both sides, so it is the one removal that destroys nothing.
_CONFLICT_MARKER_PREFIXES: Final[tuple[str, ...]] = ("<<<<<<< ", "||||||| ", ">>>>>>> ")
_CONFLICT_SEPARATOR: Final[str] = "======="


def is_conflict_marker(line: str) -> bool:
    """Whether ``line`` is one git writes around a merge conflict."""
    return line.rstrip() == _CONFLICT_SEPARATOR or line.startswith(_CONFLICT_MARKER_PREFIXES)


def only_conflict_markers_removed(before: str, after: str) -> bool:
    """Whether ``after`` is ``before`` with only conflict-marker lines taken out.

    Line order is kept and nothing is added or changed, so both sides' entries
    survive: the hand route for a journal conflict that the coordinator asked
    to keep beside `mkplan.bash --resolve-conflict`. The one reader for both
    ``plan_journal_guard`` and ``journal-dayfile-is-today``, so the two cannot
    disagree about which rewrite of a journal file is harmless.
    """
    remaining = iter(after.splitlines())
    expected = next(remaining, None)
    removed_any = False
    for line in before.splitlines():
        if line == expected:
            expected = next(remaining, None)
        elif is_conflict_marker(line):
            removed_any = True
        else:
            return False
    return expected is None and removed_any


def _non_blank_line_words(text: str) -> list[list[str]]:
    return [line.split() for line in text.splitlines() if line.strip()]


def only_whitespace_changed(before: str, after: str) -> bool:
    """Whether ``before`` and ``after`` hold the same words on the same lines.

    A markdown formatter collapsing a run of spaces or a blank line changes no
    word of a journal record, and an entry it rewrote that way could otherwise
    never be committed nor restored by an agent (Plan 00594 class 9). Line
    boundaries of non-blank lines are kept, so joining a heading into the line
    above (same words, different structure) is still a rewrite, as is any
    added, removed or altered non-whitespace character. Read by both halves
    of ``journal-dayfile-is-today``.
    """
    return _non_blank_line_words(before) == _non_blank_line_words(after)


def corrected_entry_labels(headings: list[JournalEntryHeading]) -> frozenset[str]:
    """The ``HH:MM`` labels that this day-file's own corrections declare wrong.

    Only a ``correction`` entry whose REF names an entry in the SAME file
    counts; a ``YY-MM-DD/HH:MM`` REF points at another day-file and is read by
    :func:`cross_file_corrected_entries` instead.
    """
    return frozenset(
        heading.ref
        for heading in headings
        if heading.category == JOURNAL_CORRECTION_CATEGORY
        and heading.ref is not None
        and _SAME_FILE_ENTRY_REF_RE.match(heading.ref) is not None
    )


def cross_file_corrected_entries(
    headings: list[JournalEntryHeading],
) -> frozenset[tuple[date, str]]:
    """The ``(date, HH:MM)`` pairs an EARLIER day-file's corrections declare wrong.

    A correction entry may live in today's day-file but name an entry in an
    earlier one (``--ref YY-MM-DD/HH:MM``), because ``mkplan.bash --journal``
    only ever appends to today's file — there is no way to append INTO the
    earlier file itself. :func:`corrected_entry_labels` only reads a REF
    naming an entry in the SAME file, so a cross-day REF must be collected
    separately and matched against the file it names, not the file it lives
    in.
    """
    voided: set[tuple[date, str]] = set()
    for heading in headings:
        if heading.category != JOURNAL_CORRECTION_CATEGORY or heading.ref is None:
            continue
        match = _CROSS_FILE_ENTRY_REF_RE.match(heading.ref)
        if match is None:
            continue
        yy, mm, dd, label = match.groups()
        voided.add(
            (date(_JOURNAL_YEAR_BASE + int(yy), int(mm), int(dd)), label),
        )
    return frozenset(voided)


def parse_journal_dayfile_name(filename: str) -> JournalDayfileName | None:
    """Parse ``NNNNN-Journal-YY-MM-DD.md`` into its parts, or ``None``.

    Filename parse only (Plan 00163) — journals may be large and are never
    read for the model. ``None`` means the name does not match the day-file
    grammar at all (a classification, not an error); calendar validity of the
    parsed components is a separate question answered by
    :attr:`JournalDayfileName.is_valid_date`.
    """
    match = _JOURNAL_DAYFILE_RE.match(filename)
    if match is None:
        return None
    number, yy, mm, dd = match.groups()
    return JournalDayfileName(
        number=int(number),
        year=_JOURNAL_YEAR_BASE + int(yy),
        month=int(mm),
        day=int(dd),
    )


#: Plan 00543: one folder per UTC day under ``JOURNAL/``, ``YYYY-MM-DD``.
_JOURNAL_ENTRY_FOLDER_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

#: Plan 00543: one file per entry, ``HHMMSSZ-<category>-<6 hex>.md``.
_JOURNAL_ENTRY_FILE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{2})(\d{2})(\d{2})Z-([a-z]+)-([0-9a-f]{6})\.md$"
)

_HOURS_PER_DAY: Final[int] = 24
_SECONDS_PER_MINUTE: Final[int] = 60


@dataclass(frozen=True)
class JournalEntryFileName:
    """The parts of a ``YYYY-MM-DD/HHMMSSZ-<category>-<hex>.md`` entry path (Plan 00543)."""

    year: int
    month: int
    day: int
    hour: int
    minute: int
    second: int
    category: str

    @property
    def is_valid_time(self) -> bool:
        """Whether the name's ``HHMMSS`` is a real time of day."""
        return (
            self.hour < _HOURS_PER_DAY
            and self.minute < _MINUTES_PER_HOUR
            and self.second < _SECONDS_PER_MINUTE
        )

    @property
    def is_valid_date(self) -> bool:
        """Whether the folder is a real calendar date and the name a real UTC time."""
        return _is_valid_calendar_date(self.year, self.month, self.day) and self.is_valid_time

    @property
    def date(self) -> date:
        """The entry folder's date — only meaningful when :attr:`is_valid_date`."""
        return date(self.year, self.month, self.day)

    @property
    def label(self) -> str:
        """The entry time as its heading writes it, ``HH:MM``."""
        return f"{self.hour:02d}:{self.minute:02d}"


def is_journal_entry_folder_name(name: str) -> bool:
    """Whether ``name`` has the ``YYYY-MM-DD`` entry-folder SHAPE (validity not checked)."""
    return _JOURNAL_ENTRY_FOLDER_RE.match(name) is not None


def journal_entry_folder_date(name: str) -> date | None:
    """The calendar date an entry folder name states, or ``None`` when it is not one."""
    match = _JOURNAL_ENTRY_FOLDER_RE.match(name)
    if match is None:
        return None
    year, month, day = (int(part) for part in match.groups())
    if not _is_valid_calendar_date(year, month, day):
        return None
    return date(year, month, day)


def parse_journal_entry_path(folder: str, filename: str) -> JournalEntryFileName | None:
    """Parse an entry file's folder and file names, or ``None`` when either is malformed.

    Like :func:`parse_journal_dayfile_name`, ``None`` is a classification; the
    calendar and clock validity of the parts is :attr:`JournalEntryFileName.is_valid_date`.
    """
    folder_match = _JOURNAL_ENTRY_FOLDER_RE.match(folder)
    file_match = _JOURNAL_ENTRY_FILE_RE.match(filename)
    if folder_match is None or file_match is None:
        return None
    year, month, day = (int(part) for part in folder_match.groups())
    hour, minute, second, category, _suffix = file_match.groups()
    return JournalEntryFileName(
        year=year,
        month=month,
        day=day,
        hour=int(hour),
        minute=int(minute),
        second=int(second),
        category=category,
    )


def _entry_folder_date(folder: Path, view: TreeView) -> date | None:
    """The date of an entry folder holding at least one valid entry file, else ``None``."""
    for entry in view.children(folder):
        parsed = parse_journal_entry_path(folder.name, entry.name)
        if parsed is not None and parsed.is_valid_date and view.is_file(entry):
            return parsed.date
    return None


def _scan_journal(
    plan_folder: Path, journal_dir_name: str, view: TreeView
) -> tuple[bool, date | None]:
    """Return ``(has_journal, latest_journal_date)`` for one plan folder.

    ``has_journal`` is True when the journal directory exists at all;
    ``latest_journal_date`` is the newest well-formed legacy day-file date or
    entry-folder date (Plan 00543: a folder counts only when it holds an entry
    file), or ``None`` when there is neither.
    """
    # CONFIG-derived, so contained -- see the twin in `checks/common.py`. The
    # "no journal directory" answer is already this function's own None case,
    # so an escaping name falls into a branch that exists rather than a new one.
    journal_dir = contained_authored_path(plan_folder, journal_dir_name)
    if journal_dir is None or not view.is_dir(journal_dir):
        return False, None
    dates: list[date] = []
    for entry in view.children(journal_dir):
        if is_journal_entry_folder_name(entry.name) and view.is_dir(entry):
            folder_date = _entry_folder_date(entry, view)
            if folder_date is not None:
                dates.append(folder_date)
            continue
        parsed = parse_journal_dayfile_name(entry.name)
        if parsed is not None and parsed.is_valid_date:
            dates.append(parsed.date)
    return True, (max(dates) if dates else None)


@dataclass(frozen=True)
class PlanFolder:
    """One ``NNNNN-name/`` plan folder discovered by :meth:`PlanTree.scan`."""

    path: Path
    name: str
    number: int
    location: PlanLocation
    has_plan_md: bool
    doc: PlanDoc | None
    has_journal: bool = False
    latest_journal_date: date | None = None


@dataclass(frozen=True)
class PlanTree:
    """Structural scan of a plan directory (root + archive subdirectories)."""

    root: Path
    completed_dir_name: str
    cancelled_dir_name: str | None
    folders: tuple[PlanFolder, ...]
    stray_files: tuple[Path, ...]
    has_readme: bool
    has_completed_dir: bool
    has_cancelled_dir: bool
    # The filesystem this tree was scanned from, kept so a check that asks
    # "does this directory exist?" gets the SAME answer the scan did (ledger
    # 00474 N244). Excluded from equality: two trees with the same content are
    # the same tree however they were read.
    view: TreeView = field(default=_DISK_VIEW, compare=False, repr=False)

    def is_dir(self, path: Path) -> bool:
        """Whether ``path`` is a directory in the tree this scan saw."""
        return self.view.is_dir(path)

    @classmethod
    def scan(
        cls,
        root: Path,
        completed_dir: str = DEFAULT_COMPLETED_DIR,
        cancelled_dir: str | None = DEFAULT_CANCELLED_DIR,
        extra_root_files: Sequence[str] = (),
        journal_dir_name: str = DEFAULT_JOURNAL_DIR_NAME,
        view: TreeView = _DISK_VIEW,
        skip_realpaths_under: Path | None = None,
    ) -> "PlanTree":
        """Scan ``root`` for plan folders, archive dirs, and stray files.

        ``extra_root_files`` (Plan 00153) is an ADDITIVE allowlist layered on top
        of the built-in :data:`_EXPECTED_ROOT_FILES`: a client can permit a
        legitimately-placed non-plan file of their OWN (a bespoke sourced
        helper script, say) at the plan root so it is not reported as stray.
        Default empty = today's behaviour. ``_planlib.inc.bash`` -- the
        motivating example for this option before the daemon shipped it -- is
        now itself a member of :data:`_EXPECTED_ROOT_FILES` (Plan 00213 Phase
        2), so a project no longer needs this allowlist for it specifically.

        ``view`` is where the tree is read from: the disk by default, or the
        index a commit will record (ledger 00474 N244).

        ``skip_realpaths_under`` (Plan 00649, hybrid storage) leaves out every
        root entry whose real path is inside that directory: a plan folder
        mounted from the meta worktree is judged by plan QA on the meta side,
        so the tree side must not read it as a folder with no index row.

        Raises:
            FileNotFoundError: when ``root`` is not a directory (FAIL FAST —
                a missing plan dir is a structural finding the caller must
                surface, not silently treat as empty).
        """
        if not view.is_dir(root):
            raise FileNotFoundError(f"Plan directory does not exist: {root}")

        accepted_root_files = _EXPECTED_ROOT_FILES | frozenset(extra_root_files)
        folders: list[PlanFolder] = []
        stray_files: list[Path] = []
        skip_root = None if skip_realpaths_under is None else skip_realpaths_under.resolve()

        for entry in view.children(root):
            if entry.name.startswith(_HIDDEN_PREFIX):
                continue
            if skip_root is not None and path_is_relative_to(entry.resolve(), skip_root):
                continue
            if not view.is_dir(entry):
                if entry.name not in accepted_root_files:
                    stray_files.append(entry)
                continue
            if _PLAN_FOLDER_RE.match(entry.name):
                folders.append(_load_plan_folder(entry, PlanLocation.ROOT, journal_dir_name, view))
            elif entry.name == completed_dir:
                _collect_plan_folders(
                    entry, PlanLocation.COMPLETED, folders, journal_dir_name, view
                )
            elif cancelled_dir is not None and entry.name == cancelled_dir:
                _collect_plan_folders(
                    entry, PlanLocation.CANCELLED, folders, journal_dir_name, view
                )
            else:
                _collect_plan_folders(entry, PlanLocation.OTHER, folders, journal_dir_name, view)

        return cls(
            root=root,
            completed_dir_name=completed_dir,
            cancelled_dir_name=cancelled_dir,
            folders=tuple(folders),
            stray_files=tuple(stray_files),
            # Through the normalising helper like every other path resolution
            # in this tree: these three names are configured, not literal, and
            # the rule that keeps `..` out of a stat is a chokepoint rather
            # than a judgement about which value can carry one. The predicate
            # applied to the helper's result (not a bare `exists()`) is what
            # tells a README file apart from a directory of the same name, and
            # the archive directory apart from a stray file of the same name.
            has_readme=view.is_file(authored_path(root, README_FILENAME)),
            has_completed_dir=view.is_dir(authored_path(root, completed_dir)),
            has_cancelled_dir=(
                cancelled_dir is not None and view.is_dir(authored_path(root, cancelled_dir))
            ),
            view=view,
        )

    def collisions(self) -> dict[int, list[PlanFolder]]:
        """Plan numbers claimed by more than one folder (sin D1)."""
        by_number: dict[int, list[PlanFolder]] = defaultdict(list)
        for folder in self.folders:
            by_number[folder.number].append(folder)
        return {number: claimants for number, claimants in by_number.items() if len(claimants) > 1}


def _load_plan_folder(
    path: Path,
    location: PlanLocation,
    journal_dir_name: str = DEFAULT_JOURNAL_DIR_NAME,
    view: TreeView = _DISK_VIEW,
) -> PlanFolder:
    """Build a :class:`PlanFolder`, parsing its PLAN.md when present."""
    match = _PLAN_FOLDER_RE.match(path.name)
    if match is None:  # pragma: no cover - callers pre-filter on the pattern
        raise ValueError(f"Not a plan folder name: {path.name}")
    plan_md = authored_path(path, PLAN_DOC_FILENAME)
    has_plan_md = view.is_file(plan_md)
    has_journal, latest_journal_date = _scan_journal(path, journal_dir_name, view)
    return PlanFolder(
        path=path,
        name=path.name,
        number=int(match.group(1)),
        location=location,
        has_plan_md=has_plan_md,
        doc=PlanDoc.parse(view.read_text(plan_md)) if has_plan_md else None,
        has_journal=has_journal,
        latest_journal_date=latest_journal_date,
    )


def _collect_plan_folders(
    directory: Path,
    location: PlanLocation,
    accumulator: list[PlanFolder],
    journal_dir_name: str = DEFAULT_JOURNAL_DIR_NAME,
    view: TreeView = _DISK_VIEW,
) -> None:
    """Recursively collect plan folders under an organisational directory.

    Numbered children are plans (not recursed into); non-numbered, non-hidden
    children are organisational and recursed — mirroring the scan semantics of
    ``handlers/utils/plan_numbering.py`` so QA and numbering agree on what
    counts as a plan.
    """
    for entry in view.children(directory):
        if not view.is_dir(entry) or entry.name.startswith(_HIDDEN_PREFIX):
            continue
        if _PLAN_FOLDER_RE.match(entry.name):
            accumulator.append(_load_plan_folder(entry, location, journal_dir_name, view))
        else:
            _collect_plan_folders(entry, location, accumulator, journal_dir_name, view)
