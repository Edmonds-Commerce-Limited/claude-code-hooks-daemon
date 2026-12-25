"""Deny a commit whose added lines carry a merge-conflict marker (Plan 00466 N211).

Two merge-conflict closers reached ledger 00466's NIGGLES.md as seven-deep
blockquotes. An Edit on the conflicted file ran the markdown formatter, which
rewrote the opener as an escaped heading and the closer as a blockquote, and
from then on no check read either as a marker. The formatter now refuses a
conflicted file, but a marker can still reach the index by other routes: a
file never edited, a Bash write, an older formatter, or a file that is not
markdown at all.

So this gate reads what the commit would RECORD -- the index, the working
tree for ``git commit -a``, or the named paths for a pathspec commit -- and
denies it when an ADDED line carries a marker in either spelling. Only added
lines count: a marker already in history must not block an unrelated edit,
and removing one is never blocked.

Cost: one ``git diff --name-only`` per recorded source, then two ``git grep``
passes per chunk of the recorded paths, plus one ``git diff -U0`` per file that
actually holds a marker-shaped line. The grep is scoped to the paths the commit
records (literal pathspecs), so its cost follows the commit, not the size of
the repository. ``git grep`` does the search in C and returns only candidate
lines.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Final, NoReturn

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    Timeout,
    ToolName,
)
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.conflict_markers import (
    DEFAULT_MARKER_SIZE,
    ConflictMarker,
    find_conflict_markers,
    git_grep_prefilter,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    GitInvocation,
    commit_pathspecs,
    commits_working_tree,
    git_invocations,
    is_git_commit,
    tokenise_command,
    with_plumbing_commit,
)
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, GitRepo, run_git
from claude_code_hooks_daemon.utils.path_exclusion import handler_excludes_path
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

logger = logging.getLogger(__name__)

_COMMIT: Final[str] = "commit"
_AM: Final[str] = "am"
_CONTINUE: Final[str] = "--continue"
# A dry run records nothing.
_DRY_RUN: Final[str] = "--dry-run"
_PATHSPEC_SEPARATOR: Final[str] = "--"
_PATHSPEC_FROM_FILE: Final[str] = "--pathspec-from-file"
_INCLUDE_FLAGS: Final[frozenset[str]] = frozenset({"-i", "--include"})
# Each of these records the INDEX as a commit once a conflict is resolved.
_CONTINUING_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {"merge", "cherry-pick", "revert", "rebase"}
)
# `git am` resumes from the index with these; any other run applies a patch.
_AM_RESUMES: Final[frozenset[str]] = frozenset({"--continue", "--resolved", "-r"})
_RECORDING_SUBCOMMANDS: Final[frozenset[str]] = frozenset({_COMMIT, _AM, *_CONTINUING_SUBCOMMANDS})

# `git diff` targets: the index against HEAD, or the working tree against it.
_INDEX_TARGET: Final[str] = "--cached"
_HEAD: Final[str] = "HEAD"
# Added, Copied, Modified. `--no-renames` turns a rename into delete + add,
# so a renamed file's lines count as added rather than vanishing from ACM.
_DIFF_FILTER: Final[str] = "--diff-filter=ACM"
_DIFF_FLAGS: Final[tuple[str, ...]] = ("--no-renames", "--no-ext-diff", "--no-textconv")
_GREP_FLAGS: Final[tuple[str, ...]] = ("-n", "-z", "--full-name", "--no-color", "-E")
_NUL: Final[str] = "\0"
# git's own binary sniff: a NUL in the first this-many bytes.
_BINARY_SNIFF_LENGTH: Final[int] = 8000
_MARKER_SIZE_ATTR: Final[str] = "conflict-marker-size"
# Paths per `git check-attr` or `git grep` call, keeping each argv well inside ARG_MAX.
_ATTR_CHUNK: Final[int] = 256
_NEWLINE: Final[str] = "\n"
# `git grep` exits 1 when nothing matched: an answer, not a failure.
_GREP_NO_MATCH: Final[int] = 1
_HUNK_HEADER: Final[re.Pattern[str]] = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")

# A deny names at most this many markers; the rest are counted.
_MAX_LISTED: Final[int] = 25
_WITHHELD: Final[str] = "(text withheld: protected path)"

_RULE: Final[Rule] = Rule(
    rule_id=RuleID.CONFLICT_MARKER_COMMIT,
    blocked="a commit whose added lines carry a merge-conflict marker",
    why=(
        "A leftover marker becomes history, and one disguised by the markdown "
        "formatter reads as prose to every later check"
    ),
    fix="Resolve the conflict at each line listed below, re-stage, and commit again",
    verbose=(
        "git writes a conflict as an opener of seven `<`, an optional base of "
        "seven `|`, a separator of seven `=` and a closer of seven `>`, each at "
        "column 0 (another length where a path's `conflict-marker-size` "
        "attribute sets one). Running the markdown formatter over a conflicted "
        "file disguises two of them: the opener is escaped (`\\<<\\<<\\<<<`) "
        "wherever it lands, even mid-heading or in a blockquote, list item or "
        "table cell, and the closer becomes a seven-deep blockquote (`>` seven "
        "times, space-separated). Both spellings are checked here.\n\n"
        "Only lines this commit ADDS count, so a marker already in history "
        "never blocks an unrelated edit, and deleting one is never blocked. A "
        "line of seven `=` counts only between an opener and a closer, so a "
        "setext heading underline is not a marker. A deep blockquote counts on "
        "its own only as git writes a closer: exactly seven deep with at most a "
        "one-word label. Any other deep quote counts only after an opener and a "
        "separator."
    ),
)


_TIMED_OUT_RULE: Final[Rule] = Rule(
    rule_id=RuleID.CONFLICT_MARKER_SCAN_TIMED_OUT,
    blocked=(
        "ADVISORY ONLY, never a deny: a commit git could not finish reading for "
        "conflict markers within its time limit"
    ),
    why=(
        "An unchecked commit is not a clean one, so it is flagged; but no conflict "
        "marker was found, and the content is not at fault"
    ),
    fix="Retry the same commit; the limit is hit when the host is loaded",
    verbose=(
        f"git did not answer within {Timeout.GIT_CONTEXT} s while this gate read what "
        "the commit records, so the commit was NOT checked, and no conflict marker was "
        "found: this is not a finding and the staged content needs no edit. Under the "
        "owner's 'warn dont block' ruling the commit is ALLOWED with this advisory, "
        "because the gate could not read the tree. Retry the same commit "
        "unchanged; the limit is hit when the host is under load."
    ),
)


_FORMATTER: Final[RuleFormatter] = RuleFormatter()


@dataclass(frozen=True)
class _Source:
    """One thing a commit records: the index, or the working tree (some paths)."""

    working_tree: bool
    pathspecs: tuple[str, ...] = ()
    # A commit range: what HEAD adds beyond ``base`` (a commit or tree), not the index.
    base: str = ""

    @property
    def tree_args(self) -> tuple[str, ...]:
        """The tree-ish argument ``git grep`` / ``check-attr`` reads this source from."""
        if self.base:
            return (_HEAD,)
        return () if self.working_tree else (_INDEX_TARGET,)

    @property
    def diff_args(self) -> tuple[str, ...]:
        """The ``git diff`` arguments naming what this source is compared against."""
        if self.base:
            return (self.base, _HEAD)
        return (_HEAD,) if self.working_tree else (_INDEX_TARGET,)


@dataclass(frozen=True)
class _Commit:
    """A commit-recording command: which repository, and what it records."""

    directory: Path
    sources: tuple[_Source, ...]


@dataclass(frozen=True)
class _Finding:
    """A marker on an added line. ``withheld`` hides the text of a protected file."""

    path: str
    marker: ConflictMarker
    withheld: bool


@dataclass(frozen=True)
class _Unplaceable:
    """A commit whose repository or recorded tree this gate cannot state."""

    reason: str


class _UnreadableTree(Exception):
    """git could not answer, so this commit could not be checked."""


class _GitTimedOut(_UnreadableTree):
    """git ran out of time, so this commit could not be checked; retrying may work."""


def _raise_unreadable(returncode: int, stderr: str, what: str) -> NoReturn:
    """Raise for a git result that is neither success nor the answer 'no match'."""
    if returncode == GIT_TIMED_OUT:
        raise _GitTimedOut(what)
    raise _UnreadableTree(stderr.strip() or f"{what} exited {returncode}")


def _commit_sources(subcommand: str, options: list[str]) -> tuple[_Source, ...] | None:
    """What a git subcommand records as a commit, or None when it records none."""
    if subcommand in _CONTINUING_SUBCOMMANDS:
        return (_Source(working_tree=False),) if _CONTINUE in options else None
    if subcommand == _AM:
        return (_Source(working_tree=False),) if _AM_RESUMES.intersection(options) else None
    if subcommand != _COMMIT or _DRY_RUN in options:
        return None
    if commits_working_tree(options):
        return (_Source(working_tree=True),)
    pathspecs = tuple(commit_pathspecs(options))
    if not pathspecs:
        return (_Source(working_tree=False),)
    named = _Source(working_tree=True, pathspecs=pathspecs)
    if _PATHSPEC_SEPARATOR in options:
        options = options[: options.index(_PATHSPEC_SEPARATOR)]
    if _INCLUDE_FLAGS.intersection(options):
        return (_Source(working_tree=False), named)
    return (named,)


def _unplaceable_reason(run: GitInvocation, cwd: Path) -> str | None:
    """Why this commit's repository or recorded tree cannot be stated, else None."""
    if run.subcommand == _AM and not _AM_RESUMES.intersection(run.arguments):
        return "`git am` records patch content that is not in any tree yet"
    if any(option.startswith(_PATHSPEC_FROM_FILE) for option in run.arguments):
        return "`--pathspec-from-file` names the committed paths in a file"
    return placement_problem(run, cwd)


def _commits(command: str, cwd: Path) -> Iterator[_Commit | _Unplaceable]:
    """Every commit-recording git invocation in ``command``, found by the shared walker.

    A command main's shared detector calls a commit but the walker places
    nowhere (a script fed to ``bash`` on standard input) is judged in ``cwd``,
    which is what every sibling commit gate does with it.
    """
    found = False
    for run in git_invocations(command):
        found = found or run.subcommand in _RECORDING_SUBCOMMANDS
        sources = _commit_sources(run.subcommand, list(run.arguments))
        if sources is None and run.subcommand != _AM:
            continue
        reason = _unplaceable_reason(run, cwd)
        if reason is not None:
            yield _Unplaceable(reason)
        elif sources is not None:
            yield _Commit(directory=invocation_directory(run, cwd), sources=sources)
    if not found and is_git_commit(tokenise_command(command)):
        yield _Commit(directory=cwd, sources=(_Source(working_tree=False),))


def _git_or_raise(root: Path, *args: str) -> str:
    result = run_git(root, *args)
    if result.returncode != 0:
        _raise_unreadable(result.returncode, result.stderr, f"git {args[0]}")
    return result.stdout


def _has_head(root: Path) -> bool:
    return run_git(root, "rev-parse", "--verify", "--quiet", _HEAD).returncode == 0


def _nul_separated(output: str) -> list[str]:
    return [entry for entry in output.split(_NUL) if entry]


def _recorded_paths(directory: Path, source: _Source, has_head: bool) -> set[str]:
    """The Added/Copied/Modified paths ``source`` puts in the commit.

    Asked from the command's own ``directory``, because a commit's pathspecs
    are relative to it. The answer is repository-relative either way.
    """
    pathspec_args = (_PATHSPEC_SEPARATOR, *source.pathspecs) if source.pathspecs else ()
    if source.working_tree and not has_head:
        # Nothing to diff against: every tracked path is new.
        output = _git_or_raise(directory, "ls-files", "-z", "--full-name", *pathspec_args)
        return set(_nul_separated(output))
    output = _git_or_raise(
        directory,
        "diff",
        *source.diff_args,
        "--name-only",
        "-z",
        _DIFF_FILTER,
        *_DIFF_FLAGS,
        *pathspec_args,
    )
    return set(_nul_separated(output))


def _marker_sizes(root: Path, source: _Source, paths: list[str]) -> dict[str, int]:
    """Each path's ``conflict-marker-size``, from the tree ``source`` records."""
    # A range is read from HEAD, which is what the checked-out worktree holds.
    tree = () if source.base or source.working_tree else (_INDEX_TARGET,)
    sizes: dict[str, int] = {}
    for start in range(0, len(paths), _ATTR_CHUNK):
        output = _git_or_raise(
            root,
            "check-attr",
            "-z",
            *tree,
            _MARKER_SIZE_ATTR,
            "--",
            *paths[start : start + _ATTR_CHUNK],
        )
        fields = output.split(_NUL)
        for path, value in zip(fields[0::3], fields[2::3], strict=False):
            sizes[path] = int(value) if value.isdigit() and int(value) > 0 else DEFAULT_MARKER_SIZE
    return sizes


def _grep(
    root: Path, source: _Source, paths: list[str], prefilter: str, *flags: str
) -> tuple[str, _UnreadableTree | None]:
    """``git grep`` over ``paths`` in the tree ``source`` records, and why it stopped early.

    The output is what the chunks read before a failing one (empty when nothing
    matched), so a match already read is never lost to a later chunk's failure;
    the second item is that failure, None when every chunk ran.

    The paths are repository-relative and read literally, so a name holding
    ``*``, ``?``, ``[`` or a leading ``:`` is that file and nothing wider.
    """
    tree = source.tree_args
    output: list[str] = []
    for start in range(0, len(paths), _ATTR_CHUNK):
        result = run_git(
            root,
            "--literal-pathspecs",
            "grep",
            *flags,
            *_GREP_FLAGS,
            "-e",
            prefilter,
            *tree,
            _PATHSPEC_SEPARATOR,
            *paths[start : start + _ATTR_CHUNK],
        )
        if result.returncode == _GREP_NO_MATCH:
            continue
        if result.returncode != 0:
            try:
                _raise_unreadable(result.returncode, result.stderr, "git grep")
            except _UnreadableTree as exc:
                return "".join(output), exc
        output.append(result.stdout)
    return "".join(output), None


def _whole_text(root: Path, source: _Source, path: str) -> str:
    """The content ``source`` records for ``path``."""
    if source.base:
        return _git_or_raise(root, "cat-file", "blob", f"{_HEAD}:{path}")
    if not source.working_tree:
        return _git_or_raise(root, "cat-file", "blob", f":0:{path}")
    try:
        return (root / path).read_bytes().decode("utf-8", errors="replace")
    except OSError as exc:
        raise _UnreadableTree(f"cannot read {path}: {exc}") from exc


def _candidate_lines(
    root: Path, source: _Source, paths: list[str], prefilter: str
) -> tuple[dict[str, list[tuple[int, str]]], list[_UnreadableTree]]:
    """Marker-shaped lines by path, and what could not be read, from ``paths``.

    A failing git call ends only its own part of the scan: the lines already
    read are returned beside the failures, so a marker found is never lost.

    ``-I`` skips a file git calls binary, which covers a TEXT file whose
    attributes say ``-diff`` or ``binary``. A merge writes markers into such a
    file all the same, so each one the prefilter matches is read whole; only a
    file whose content really is binary (a NUL in git's first 8000 bytes) is
    skipped, because git never merges one line by line.
    """
    problems: list[_UnreadableTree] = []
    stream, problem = _grep(root, source, paths, prefilter, "-I")
    found = _parse_grep_stream(stream, _tree_prefix(source))
    if problem is not None:
        problems.append(problem)
    listing, problem = _grep(root, source, paths, prefilter, "--text", "-l")
    if problem is not None:
        problems.append(problem)
    for path in (_unprefixed(entry, source) for entry in _nul_separated(listing)):
        if path in found:
            continue
        try:
            text = _whole_text(root, source, path)
        except _UnreadableTree as exc:
            problems.append(exc)
            continue
        if _NUL not in text[:_BINARY_SNIFF_LENGTH]:
            found[path] = list(enumerate(text.splitlines(), start=1))
    return found, problems


def _tree_prefix(source: _Source) -> str:
    """What ``git grep <tree>`` prefixes every path with (``HEAD:``); nothing for the index."""
    return f"{_HEAD}:" if source.base else ""


def _unprefixed(entry: str, source: _Source) -> str:
    prefix = _tree_prefix(source)
    return entry[len(prefix) :] if prefix and entry.startswith(prefix) else entry


def _parse_grep_stream(stream: str, prefix: str = "") -> dict[str, list[tuple[int, str]]]:
    """``git grep -n -z`` output as numbered lines by path.

    ``-z`` writes ``path NUL line-number NUL text NEWLINE``, and a path may
    itself hold a newline, so the stream is read field by field rather than
    split into lines. A truncated record ends the parse.
    """
    found: dict[str, list[tuple[int, str]]] = {}
    position = 0
    while position < len(stream):
        path_end = stream.find(_NUL, position)
        number_end = stream.find(_NUL, path_end + 1)
        text_end = stream.find(_NEWLINE, number_end + 1)
        if path_end < 0 or number_end < 0:
            break
        if text_end < 0:
            text_end = len(stream)
        path = stream[position:path_end].removeprefix(prefix)
        number = stream[path_end + 1 : number_end]
        if number.isdigit():
            found.setdefault(path, []).append((int(number), stream[number_end + 1 : text_end]))
        position = text_end + 1
    return found


def _added_line_numbers(root: Path, source: _Source, path: str, has_head: bool) -> set[int] | None:
    """Line numbers ``path`` gains in this commit; None means every line is new."""
    if source.working_tree and not has_head:
        return None
    output = _git_or_raise(
        root,
        "--literal-pathspecs",
        "diff",
        *source.diff_args,
        "--unified=0",
        "--no-color",
        # A `-diff` file would otherwise print "Binary files differ" and no hunk.
        "--text",
        *_DIFF_FLAGS,
        _PATHSPEC_SEPARATOR,
        path,
    )
    added: set[int] = set()
    for line in output.splitlines():
        match = _HUNK_HEADER.match(line)
        if match is None:
            continue
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        added.update(range(start, start + count))
    return added


def _findings(
    root: Path, directory: Path, source: _Source, excluded: Callable[[Path, str], bool]
) -> tuple[list[_Finding], list[_UnreadableTree]]:
    """Markers on lines ``source`` adds, in path and line order, and what was unreadable.

    Named pathspecs that match nothing are judged as the index instead: a word
    misread as a pathspec must never leave the commit unchecked.

    The scan degrades per git call: a marker confirmed before a later call
    fails is returned with that failure, never dropped for it. Only a failure
    before any candidate is read (nothing found yet) is raised.
    """
    has_head = _has_head(root)
    recorded = _recorded_paths(directory, source, has_head)
    if not recorded and source.pathspecs:
        source = _Source(working_tree=False)
        recorded = _recorded_paths(directory, source, has_head)
    if not recorded:
        return [], []
    paths = sorted(recorded)
    sizes = _marker_sizes(root, source, paths)
    prefilter = git_grep_prefilter(min(sizes.values(), default=DEFAULT_MARKER_SIZE))
    protected_patterns = sfm.resolve_configured_patterns()
    findings: list[_Finding] = []
    candidates, problems = _candidate_lines(root, source, paths, prefilter)
    for path, lines in sorted(candidates.items()):
        if excluded(root, path):
            continue
        markers = find_conflict_markers(lines, sizes.get(path, DEFAULT_MARKER_SIZE))
        if not markers:
            continue
        # A protected file is still checked -- skipping it would let a marker
        # through -- but its line text never reaches the deny (Plan 00272).
        withheld = sfm.path_is_protected(str(root / path), protected_patterns)
        try:
            added = _added_line_numbers(root, source, path, has_head)
        except _UnreadableTree as exc:
            # Whether this path's markers are on added lines is unknown.
            problems.append(exc)
            continue
        findings.extend(
            _Finding(path=path, marker=marker, withheld=withheld)
            for marker in markers
            if added is None or marker.line_number in added
        )
    return findings, problems


def _findings_block(findings: list[_Finding]) -> str:
    rows: list[str] = []
    for finding in findings[:_MAX_LISTED]:
        marker = finding.marker
        spelling = "disguised by the markdown formatter" if marker.disguised else "raw"
        text = _WITHHELD if finding.withheld else marker.text
        rows.append(
            f"  {finding.path}:{marker.line_number}: {marker.kind} marker ({spelling}): {text}"
        )
    hidden = len(findings) - _MAX_LISTED
    if hidden > 0:
        rows.append(f"  ... and {hidden} more")
    return "\n".join(rows)


class ConflictScanError(Exception):
    """The staged tree could not be read, so it was not checked for conflict markers."""


def staged_marker_report(root: Path) -> str | None:
    """The ``file:line`` report of conflict markers on lines the index in ``root`` adds.

    The check the ``plans`` verbs call before a commit on the meta branch, whose
    commits never pass through this handler's PreToolUse hook. ``None`` when clean.

    Raises:
        ConflictScanError: git could not answer, so nothing can be said.
    """
    return _marker_report(root, _Source(working_tree=False))


def range_marker_report(root: Path, base: str) -> str | None:
    """The ``file:line`` report of conflict markers on lines ``base..HEAD`` adds in ``root``.

    The check ``plans push`` runs on what a push would publish. ``base`` is a
    commit or a tree. ``None`` when clean.

    Raises:
        ConflictScanError: git could not answer, so nothing can be said.
    """
    return _marker_report(root, _Source(working_tree=False, base=base))


def _marker_report(root: Path, source: _Source) -> str | None:
    """The report of conflict markers on the lines ``source`` adds in ``root``; None when clean.

    Raises:
        ConflictScanError: git could not answer, so nothing can be said.
    """
    try:
        findings, problems = _findings(root, root, source, lambda _root, _path: False)
    except _UnreadableTree as exc:
        raise ConflictScanError(str(exc)) from exc
    if problems:
        raise ConflictScanError("; ".join(str(problem) for problem in problems))
    return _findings_block(findings) if findings else None


_EXAMPLE_ADVICE: Final[str] = (
    "Writing a DOCUMENTED example rather than a leftover conflict? A marker is "
    "judged inside a fenced code block too, because a real conflict can land "
    "there. Either shorten the marker run below the file's marker size (seven "
    "unless its `conflict-marker-size` attribute says otherwise), or keep the "
    "example in a file covered by "
    "`handlers.pre_tool_use.conflict_marker_commit_gate.options.exclude_paths` "
    "(or the project-wide `daemon.exclude_paths`)."
)
_REPHRASE: Final[str] = (
    "Name the repository literally and commit again: "
    "`git -C /absolute/path/to/repo commit ...`, with no `$`, `cd -`, "
    "`--git-dir`, `GIT_INDEX_FILE` or `--pathspec-from-file`. "
    'To reach the project root, `cd "$(git rev-parse --show-toplevel)" && git commit ...` '
    'is read and accepted; so are `cd "$PWD"` and `cd "$(pwd)"` (the current directory). '
    "Any other variable (`cd $PROJ`) cannot be read, so that commit is not checked."
)


@dataclass(frozen=True)
class _Unknown:
    """Why one commit could not be checked, and how to get it checked."""

    cause: str
    rephrase: str


def _unchecked(reason: str) -> _Unknown:
    """A commit this gate could not check (warned about, never denied: Plan 00478)."""
    return _Unknown(
        cause=f"this commit was NOT checked for merge-conflict markers, because {reason}",
        rephrase=_REPHRASE,
    )


def _timed_out() -> _Unknown:
    """A commit git ran out of time reading; nothing was found."""
    return _Unknown(
        cause=f"{_TIMED_OUT_RULE.rule_id}: {_TIMED_OUT_RULE.verbose}",
        rephrase="Retry the same commit unchanged.",
    )


class ConflictMarkerCommitGateHandler(PreToolUseHandlerBase):
    """Deny a commit that would record a merge-conflict marker."""

    defect_class: ClassVar[DefectClass | None] = DefectClass.CONFLICT_MARKER

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.CONFLICT_MARKER_COMMIT_GATE,
            priority=Priority.CONFLICT_MARKER_COMMIT_GATE,
            tags=[
                HandlerTag.GIT,
                HandlerTag.QA_ENFORCEMENT,
                HandlerTag.BLOCKING,
                HandlerTag.TERMINAL,
            ],
        )
        self._formatter = _FORMATTER
        # Config option, set via setattr after __init__ like every content handler's.
        self._exclude_paths: list[str] | None = None

    def _excluded(self, root: Path, path: str) -> bool:
        """Whether ``exclude_paths`` or ``daemon.exclude_paths`` covers ``path``."""
        return any(
            handler_excludes_path(
                candidate,
                handler_patterns=self._exclude_paths,
                project_patterns=self._project_exclude_paths,
            )
            for candidate in (path, str(root / path))
        )

    @staticmethod
    def _cwd(hook_input: dict[str, Any]) -> Path:
        cwd = hook_input.get(HookInputField.CWD)
        if isinstance(cwd, str) and cwd:
            return Path(cwd)
        return ProjectContext.project_root()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True for a command that records a commit; the tree decides the verdict."""
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return False
        command = with_plumbing_commit(get_bash_command(hook_input) or "")
        if not command:
            return False
        # The directory only matters to handle(); matching needs the shape.
        return next(_commits(command, Path()), None) is not None

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny when an added line of the recorded tree carries a marker."""
        command = with_plumbing_commit(get_bash_command(hook_input) or "")
        findings: list[_Finding] = []
        # A commit that cannot be checked warns; it never hides a marker found in
        # another commit of the same command, so every commit is still scanned.
        unknowns: list[_Unknown] = []
        for commit in _commits(command, self._cwd(hook_input)):
            if isinstance(commit, _Unplaceable):
                unknowns.append(_unchecked(commit.reason))
                continue
            # An unstattable directory is reported as unchecked below, not raised.
            is_dir = path_is_dir(commit.directory, unreadable_means=False)
            repo = GitRepo.resolve_for(commit.directory) if is_dir else None
            if repo is None:
                unknowns.append(
                    _unchecked(f"`{commit.directory}` is not a directory inside a repository")
                )
                continue
            problems: list[_UnreadableTree] = []
            for source in commit.sources:
                try:
                    found, unread = _findings(repo.root, commit.directory, source, self._excluded)
                except _UnreadableTree as exc:
                    problems.append(exc)
                    continue
                findings.extend(found)
                problems.extend(unread)
            for problem in problems:
                unknowns.append(self._unknown_of(problem, repo.root))
        if not findings:
            if unknowns:
                return unknown_verdict_allow(
                    HandlerID.CONFLICT_MARKER_COMMIT_GATE.config_key,
                    "; ".join(unknown.cause for unknown in unknowns),
                    " ".join(dict.fromkeys(unknown.rephrase for unknown in unknowns)),
                )
            return GatingResult(decision=Decision.ALLOW)
        return GatingResult(
            decision=Decision.DENY,
            reason=(
                f"{self._teaching(hook_input)}\n\n{_findings_block(findings)}\n\n{_EXAMPLE_ADVICE}"
            ),
            rule=_RULE.rule_id,
        )

    @staticmethod
    def _unknown_of(problem: _UnreadableTree, root: Path) -> _Unknown:
        """The advisory cause for one unreadable part of the scan, logged as it is met."""
        if isinstance(problem, _GitTimedOut):
            logger.warning("conflict_marker_commit_gate: %s timed out in %s", problem, root)
            return _timed_out()
        logger.warning("conflict_marker_commit_gate: %s was NOT checked: %s", root, problem)
        return _unchecked(f"git could not read what it records in {root}: {problem}")

    def _teaching(self, hook_input: dict[str, Any]) -> str:
        """Verbose the first time in a transcript, terse after (Plan 00116)."""
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        if transcript_path and tracker.was_disclosed(transcript_path, _RULE.rule_id):
            return self._formatter.terse(_RULE)
        if transcript_path:
            tracker.mark_disclosed(transcript_path, _RULE.rule_id)
        return self._formatter.verbose(_RULE)

    def get_rules(self) -> list[Rule]:
        """The Rules backing this handler's denials: a finding, and a timed-out scan."""
        return [_RULE, _TIMED_OUT_RULE]

    def get_claude_md(self) -> str | None:
        return (
            "## conflict_marker_commit_gate — no merge-conflict marker reaches a commit\n\n"
            "A `git commit` (and `git merge|cherry-pick|revert|rebase --continue`) is "
            "denied when a line it ADDS carries a merge-conflict marker, naming each "
            "`file:line`. Both spellings count: git's raw column-0 markers, and the "
            "disguise the markdown formatter gives them — the opener escaped "
            "(`\\<<\\<<\\<<<`) even mid-heading, in a blockquote, list item or table "
            "cell, and the closer as a seven-deep blockquote (`>` seven times, "
            "space-separated). A line of seven `=` counts only between an opener and a "
            "closer, so a setext heading underline is fine; a deep email-style quote "
            "counts only after an opener and a separator. A path's "
            "`conflict-marker-size` attribute sets the run length.\n\n"
            "It reads what the commit RECORDS: the index, the working tree for "
            "`commit -a`, the named paths for a pathspec commit, in the repository an "
            "earlier `cd` or `git -C` names. A marker already in history never blocks an unrelated "
            "edit, and deleting one is never blocked. **Fix:** resolve the conflict at "
            "each listed line and re-stage.\n\n"
            "**A commit it cannot check is ALLOWED with an advisory** (the owner's "
            "'warn dont block' ruling; the log line starts `UNKNOWN-VERDICT`) — a "
            "directory from `$VAR`, `cd -` or `popd`; `--git-dir`, `--work-tree`, "
            "`GIT_DIR`, `GIT_INDEX_FILE`; `--pathspec-from-file`; `git am <patch>`; a "
            "directory outside any repository; or a git error. A marker found in "
            "another commit of the same command still denies. Rephrase as "
            "`git -C /absolute/path/to/repo commit ...` to have it checked.\n\n"
            "**A git timeout is an advisory under its own name, "
            "`R-CONFLICT-MARKER-SCAN-TIMED-OUT`** — git did not answer within its "
            f"{Timeout.GIT_CONTEXT} s limit, nothing was found, and the content is "
            "fine. Retry the same commit unchanged.\n\n"
            "**A documented example** is judged even inside a fenced code block, "
            "because a real conflict can land there. Shorten the marker run, or keep "
            "the file under this handler's `options.exclude_paths` (or the "
            "project-wide `daemon.exclude_paths`)."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance tests rendered into the release playbook."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="conflict-marker commit gate",
                command=(
                    "Stage a markdown file with a seven-deep blockquote closer line "
                    "added, then git commit"
                ),
                harness_cannot_produce=(
                    "The gate reads the REAL git index, so the precondition is a "
                    "staged file rather than anything the event carries, and the "
                    "harness's fixture allowlist has no `git add`. Staging into the "
                    "checkout under test would also mutate state the running session "
                    "shares. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_conflict_marker_commit_gate.py."
                ),
                description=(
                    "The commit is denied, naming the file and line of the disguised " "closer"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-CONFLICT-MARKER-COMMIT", r"disguised"],
                safety_notes="Nothing is written; the index is read only",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="conflict-marker commit gate - a commit chained after a commit and cd -",
                command=(
                    "git commit -m acceptance -- no-such-acceptance-path"
                    " && cd - && git commit -m acceptance -- no-such-acceptance-path"
                ),
                dispatch_as_bash=True,
                description=(
                    "Neither commit names a path the index holds, so the first half "
                    "records nothing and is not judged, and the second half follows a "
                    "`cd -` the daemon cannot place. The command is ALLOWED, the second "
                    "commit with the advisory that it was NOT checked"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=("The pathspec matches no file, so git refuses and records nothing."),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="conflict-marker commit gate - a commit it cannot place is an advisory",
                command="cd - && git commit -m acceptance -- no-such-acceptance-path",
                dispatch_as_bash=True,
                description=(
                    "`cd -` names no directory the daemon can state, so the commit is "
                    "ALLOWED with an advisory saying it was NOT checked, with the "
                    "`git -C` rephrase"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[
                    r"NOT checked",
                    r"git -C /absolute/path/to/repo commit",
                ],
                safety_notes=("The pathspec matches no file, so git refuses and records nothing."),
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
