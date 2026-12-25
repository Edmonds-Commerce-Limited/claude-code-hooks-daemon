"""What a command's reads reach, placed lexically and answered by the index (GitHub #994).

A guard whose full evaluation stops on time or size warns rather than denies (owner rule
41). A reach the in-memory protected-file index answers without walking the filesystem
is no unknown, though, so it is still checked: each read operand is placed from the
working directory, following only a literal ``cd``, and looked up.

Only a command that reads its operands is judged, and only the way it reads them:

- a file reader (``cat``, ``head`` and kin) reads each file or glob it names, and
  reads nothing from a directory;
- a searcher (``grep`` and kin) reads the files after its pattern, and a directory
  only when it recurses; ``rg`` always recurses, from the working directory when
  given no path;
- an archiver or copier reads a directory when it recurses (``tar`` always);
- a script or program run reads every bare operand, a directory included (GitHub #911),
  only for a guard whose full evaluation reads them (``program_operands``);
- ``find`` reads the trees under its starting points only when an ``-exec`` family
  action runs a file reader or searcher (GitHub #996).

A reader is known by its basename, so ``/usr/bin/grep`` is ``grep``. Anything else
(``git``, ``ls``, ``mv``, a bare ``find``, which lists names) is not judged here. A word holding an expansion cannot be placed and is skipped, and so is a word
whose real path leaves the project: the index never listed what lies there, so it is
an unknown, which warns. The rule this module keeps: it never denies what the guard's
full evaluation allows (pinned by ``test_budget_stop_never_stricter_994``).
"""

from __future__ import annotations

import logging
import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.bash_flags import SPAN_SEPARATORS, split_statements
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.linear_shlex import split as shell_split
from claude_code_hooks_daemon.utils.protected_file_index import ExemptHook, ProtectedFileIndex
from claude_code_hooks_daemon.utils.recursive_search import (
    program_operands_and_values,
    runs_a_program,
)
from claude_code_hooks_daemon.utils.resolution_failure import ResolutionFailedError
from claude_code_hooks_daemon.utils.shell_segmentation import split_unquoted
from claude_code_hooks_daemon.utils.simple_commands import (
    SHELL_INTERPRETERS,
    nested_command_strings,
    simple_commands,
)

logger = logging.getLogger(__name__)

#: A word only the running shell can place.
_UNPLACEABLE: Final[tuple[str, ...]] = ("$", "`", "~", "<(", ">(")
_GLOB_CHARACTERS: Final[frozenset[str]] = frozenset("*?[")
#: A leading ``NAME=value`` word sets the environment; it is not an operand.
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_RECURSIVE_FLAG: Final[re.Pattern[str]] = re.compile(
    r"^(?:-[A-Za-z]*[rR][A-Za-z]*|--recursive|--dereference-recursive)$"
)
#: ``cp -a`` and ``rsync -a`` copy a tree; ``grep -a`` does not, so it is a copier's flag only.
_ARCHIVE_FLAG: Final[re.Pattern[str]] = re.compile(r"^(?:-[A-Za-z]*a[A-Za-z]*|--archive)$")
_OPTION_PREFIX: Final[str] = "-"
_PATH_SEPARATOR: Final[str] = "/"
_CHANGE_DIRECTORY: Final[str] = "cd"
#: Deepest chain of shells handing code to shells whose bodies are read as commands.
_MAX_NESTED_SHELLS: Final[int] = 8

#: Read each file named; a directory yields nothing.
_FILE_READERS: Final[frozenset[str]] = frozenset(
    {
        "cat",
        "tac",
        "head",
        "tail",
        "less",
        "more",
        "nl",
        "strings",
        "xxd",
        "hexdump",
        "od",
        "awk",
        "sort",
        "wc",
        "cut",
        "cmp",
        "base64",
        "md5sum",
        "sha1sum",
        "sha256sum",
    }
)
#: Their first operand is a pattern, not a path.
_SEARCHERS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep", "rg"})
#: Recurse with no flag; with no path operand they read the working directory.
_ALWAYS_RECURSIVE: Final[frozenset[str]] = frozenset({"rg"})
#: Read a directory when they recurse; ``tar`` always does.
_TREE_COPIERS: Final[frozenset[str]] = frozenset({"zip", "cp", "rsync", "diff", "scp"})
_ALWAYS_TREE: Final[frozenset[str]] = frozenset({"tar"})
#: Shell grouping words before a command (``{ cmd; }``, ``! cmd``); a ``(`` may be glued on.
_GROUP_OPENERS: Final[frozenset[str]] = frozenset({"{", "!", "(", "time"})
_GROUP_CLOSERS: Final[frozenset[str]] = frozenset({"}", ")"})
_SUBSHELL_OPEN: Final[str] = "("
_SUBSHELL_CLOSE: Final[str] = ")"
#: ``cd -`` returns to a directory only the running shell knows.
_PREVIOUS_DIRECTORY: Final[str] = "-"
#: Run the command after their own options (``timeout`` also takes a duration).
_WRAPPERS: Final[frozenset[str]] = frozenset({"env", "nice", "nohup", "sudo", "command", "exec"})
_TIMEOUT: Final[str] = "timeout"
#: ``find`` lists names; an ``-exec`` family action running a reader reads the files.
_FIND: Final[str] = "find"
_FIND_EXEC_ACTIONS: Final[frozenset[str]] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
#: Words that open ``find``'s expression, ending its starting points.
_FIND_EXPRESSION_OPENERS: Final[frozenset[str]] = frozenset({"(", "!", ")", "\\(", "\\!"})


@dataclass(frozen=True)
class Reach:
    """A protected glob a read operand reaches, and the placed root it was read from."""

    pattern: str
    root: str


@dataclass(frozen=True)
class _Reads:
    """How one command reads its operands."""

    paths: tuple[str, ...]
    #: A directory among ``paths`` is read whole.
    directories: bool
    #: With no path, the working directory is read whole.
    working_directory: bool


def _segments(command: str) -> list[str]:
    """The command's statements, then the pipe and ``&&``/``||`` spans within each."""
    segments: list[str] = []
    for statement in split_statements(command, heredoc_bodies_executable=True):
        segments.extend(split_unquoted(statement, SPAN_SEPARATORS))
    return [segment.strip() for segment in segments if segment.strip()]


def _ungrouped(words: list[str]) -> list[str]:
    """``words`` without the shell's grouping around the command, as the main splitter does."""
    rest = list(words)
    while rest and (rest[0] in _GROUP_OPENERS or rest[0].startswith(_SUBSHELL_OPEN)):
        if rest[0] in _GROUP_OPENERS:
            rest.pop(0)
        else:
            rest[0] = rest[0].lstrip(_SUBSHELL_OPEN)
    while rest and (rest[-1] in _GROUP_CLOSERS or rest[-1].endswith(_SUBSHELL_CLOSE)):
        if rest[-1] in _GROUP_CLOSERS:
            rest.pop()
        else:
            rest[-1] = rest[-1].rstrip(_SUBSHELL_CLOSE)
    return [word for word in rest if word]


def _unwrapped(words: list[str]) -> list[str]:
    """``words`` without grouping, leading assignments and the wrappers that run what follows."""
    rest = _ungrouped(words)
    while rest:
        if _ASSIGNMENT.match(rest[0]):
            rest.pop(0)
        elif posixpath.basename(rest[0]) in _WRAPPERS:
            rest.pop(0)
            while rest and (rest[0].startswith(_OPTION_PREFIX) or _ASSIGNMENT.match(rest[0])):
                rest.pop(0)
        elif posixpath.basename(rest[0]) == _TIMEOUT:
            rest.pop(0)
            while rest and rest[0].startswith(_OPTION_PREFIX):
                rest.pop(0)
            if rest:
                rest.pop(0)
        else:
            break
    return rest


def _reads(verb: str, operands: list[str]) -> _Reads | None:
    """How ``verb`` reads ``operands``, or None when it is not a reader judged here."""
    recursive = any(_RECURSIVE_FLAG.match(word) for word in operands)
    positional = tuple(word for word in operands if not word.startswith(_OPTION_PREFIX))
    if verb in _SEARCHERS:
        searches = verb in _ALWAYS_RECURSIVE or recursive
        return _Reads(positional[1:], directories=searches, working_directory=searches)
    if verb in _FILE_READERS:
        return _Reads(positional, directories=False, working_directory=False)
    if verb in _ALWAYS_TREE or verb in _TREE_COPIERS:
        copies_tree = recursive or any(_ARCHIVE_FLAG.match(word) for word in operands)
        return _Reads(
            positional, directories=verb in _ALWAYS_TREE or copies_tree, working_directory=False
        )
    return None


def _find_reads(operands: list[str]) -> _Reads | None:
    """The trees ``find`` hands to a reader through an ``-exec`` family action, else None.

    ``find`` alone lists names, so only an action running a file reader or searcher
    reads; it reads every file under the starting points named before the first
    expression word. A ``find`` naming no starting point is left to the advisory.
    """
    roots: list[str] = []
    for word in operands:
        if word.startswith(_OPTION_PREFIX) or word in _FIND_EXPRESSION_OPENERS:
            break
        roots.append(word)
    if not roots:
        return None
    for position, word in enumerate(operands[:-1]):
        if word not in _FIND_EXEC_ACTIONS:
            continue
        runner = posixpath.basename(operands[position + 1])
        if runner in _FILE_READERS or runner in _SEARCHERS:
            return _Reads(tuple(roots), directories=True, working_directory=False)
    return None


def _placeable(word: str) -> bool:
    return bool(word) and not any(marker in word for marker in _UNPLACEABLE)


def _place(word: str, cwd: str | None) -> str | None:
    """``word`` as an absolute path, or None when the directory it is read from is unknown."""
    if posixpath.isabs(word):
        return posixpath.normpath(word)
    return None if cwd is None else posixpath.normpath(posixpath.join(cwd, word))


def _stays_in(path: str, index: ProtectedFileIndex) -> bool:
    """Does ``path``, links resolved, stay in the project the index lists?"""
    root = os.path.realpath(index.project_root)
    real = os.path.realpath(path)
    return real == root or real.startswith(root.rstrip(_PATH_SEPARATOR) + _PATH_SEPARATOR)


def _glob_reach(
    word: str,
    cwd: str | None,
    reads: _Reads,
    index: ProtectedFileIndex,
    is_exempt: ExemptHook | None,
) -> Reach | None:
    relative = not posixpath.isabs(word)
    if relative and cwd is None:
        return None
    literal = word.split(_PATH_SEPARATOR)
    prefix_parts: list[str] = []
    for part in literal:
        if any(character in part for character in _GLOB_CHARACTERS):
            break
        prefix_parts.append(part)
    prefix = _place(_PATH_SEPARATOR.join(prefix_parts) or ".", cwd)
    if prefix is None or not _stays_in(prefix, index):
        return None
    bases = (cwd,) if relative and cwd is not None else ()
    matched = index.glob_matches(word, bases, default_expansion=True)
    if matched is not None:
        return Reach(matched, prefix)
    if not reads.directories:
        return None
    for directory in index.directories_matching(word, bases, default_expansion=True):
        found = index.find_under(directory, is_exempt=is_exempt)
        if found is not None:
            return Reach(found, directory)
    return None


def _word_reach(
    word: str,
    cwd: str | None,
    reads: _Reads,
    index: ProtectedFileIndex,
    is_exempt: ExemptHook | None,
) -> Reach | None:
    """What one read operand reaches, else None."""
    if any(character in word for character in _GLOB_CHARACTERS):
        return _glob_reach(word, cwd, reads, index, is_exempt)
    placed = _place(word, cwd)
    if placed is None or not _stays_in(placed, index):
        return None
    if not reads.directories and Path(placed).is_dir():
        return None
    found = index.find_under(placed, is_exempt=is_exempt)
    return None if found is None else Reach(found, placed)


def _segment_reach(
    segment: str,
    cwd: str | None,
    index: ProtectedFileIndex,
    is_exempt: ExemptHook | None,
    program_operands: bool,
) -> tuple[Reach | None, str | None]:
    """``(reach, cwd after this segment)``."""
    try:
        words = _unwrapped(shell_split(segment))
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a segment that cannot be split is left to the advisory",
            level=logging.DEBUG,
        )
        return None, cwd
    if not words:
        return None, cwd
    verb = posixpath.basename(words[0])
    operands = words[1:]
    if verb == _CHANGE_DIRECTORY:
        target = operands[0] if len(operands) == 1 else None
        placeable = target is not None and target != _PREVIOUS_DIRECTORY and _placeable(target)
        return None, _place(target, cwd) if placeable and target is not None else None
    # A reader is judged by its basename first, as the full evaluation judges it, so a
    # path-named reader (``/usr/bin/grep``) is not read as a script run (GitHub #996).
    reads: _Reads | None = _reads(verb, operands)
    if reads is None and verb == _FIND:
        reads = _find_reads(operands)
    # The full evaluation's own rule for a script run (#911), and only for a guard whose
    # full evaluation reads a run's operands: never stricter than that evaluation.
    if reads is None and runs_a_program(words):
        if not program_operands:
            return None, cwd
        # A long option's value is a doubt, not a read (GitHub #1082).
        positional, _values = program_operands_and_values(list(operands))
        reads = _Reads(tuple(positional), directories=True, working_directory=False)
    if reads is None:
        return None, cwd
    candidates = [word for word in reads.paths if _placeable(word)]
    if reads.working_directory and not reads.paths and cwd is not None:
        candidates.append(cwd)
    for word in candidates:
        try:
            found = _word_reach(word, cwd, reads, index, is_exempt)
        except ResolutionFailedError as exc:
            log_and_continue(
                logger,
                exc,
                reason="an operand the index cannot judge is left to the advisory",
                level=logging.DEBUG,
            )
            continue
        if found is not None:
            return found, cwd
    return None, cwd


def lexical_reach_from(
    command: str,
    cwd: str | None,
    index: ProtectedFileIndex,
    *,
    program_operands: bool,
    is_exempt: ExemptHook | None = None,
) -> Reach | None:
    """What a placed read operand of ``command`` reaches in ``index``, and from where, else None.

    ``program_operands`` mirrors the guard's own ``search_reads`` call: a script run's
    operands are judged only where its full evaluation judges them. ``is_exempt`` skips
    a file found under a directory that the caller confirmed safe (encrypted at rest).
    A glob matching such a file by name is still reported.
    """
    return _reach_within(command, cwd, index, is_exempt, program_operands, 0)


def _reach_within(
    command: str,
    cwd: str | None,
    index: ProtectedFileIndex,
    is_exempt: ExemptHook | None,
    program_operands: bool,
    depth: int,
) -> Reach | None:
    """:func:`lexical_reach_from`, with the code a shell is handed read as commands too.

    The body of a ``bash -c '...'`` starts where the shell that runs it is, and what it
    moves is the child's own, so it never changes the directory the later segments see.
    """
    current = cwd
    for segment in _segments(command):
        found, after = _segment_reach(segment, current, index, is_exempt, program_operands)
        if found is not None:
            return found
        if depth < _MAX_NESTED_SHELLS:
            for simple in simple_commands(segment, known_verbs=SHELL_INTERPRETERS):
                for body in nested_command_strings(simple):
                    found = _reach_within(
                        body, current, index, is_exempt, program_operands, depth + 1
                    )
                    if found is not None:
                        return found
        current = after
    return None


def lexical_reach(
    command: str,
    cwd: str | None,
    index: ProtectedFileIndex,
    *,
    program_operands: bool,
    is_exempt: ExemptHook | None = None,
) -> str | None:
    """The protected glob a placed read operand of ``command`` reaches in ``index``, else None."""
    found = lexical_reach_from(
        command, cwd, index, program_operands=program_operands, is_exempt=is_exempt
    )
    return None if found is None else found.pattern
