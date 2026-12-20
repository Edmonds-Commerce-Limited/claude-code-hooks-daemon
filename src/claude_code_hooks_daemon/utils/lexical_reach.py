"""What a command's reads reach, placed lexically and answered by the index (GitHub #994).

A guard whose full evaluation stops on time or size warns rather than denies (owner rule
41). A reach the in-memory protected-file index answers without walking the filesystem
is no unknown, though, so it is still checked: each read operand is placed from the
working directory, following only a literal ``cd``, and looked up.

Only a command that reads its operands is judged, and only the way it reads them:

- a file reader (``cat``, ``head`` and kin) reads each file or glob it names, and
  reads nothing from a directory;
- a searcher (``grep`` and kin) reads the files after its pattern, and a directory
  only when it recurses; ``rg`` and ``find`` always recurse, from the working
  directory when given no path;
- an archiver or copier reads a directory when it recurses (``tar`` always);
- a script or program run reads every operand, a directory included (GitHub #911).

Anything else (``git``, ``ls``, ``mv``) is not judged here. A word holding an expansion
cannot be placed and is skipped, and so is a word whose real path leaves the project:
the index never listed what lies there, so it is an unknown, which warns.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
from dataclasses import dataclass
from typing import Final

from claude_code_hooks_daemon.utils.bash_flags import SPAN_SEPARATORS, split_statements
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.protected_file_index import ExemptHook, ProtectedFileIndex
from claude_code_hooks_daemon.utils.resolution_failure import ResolutionFailedError
from claude_code_hooks_daemon.utils.shell_segmentation import split_unquoted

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
_FIND: Final[str] = "find"
_FIND_EXPRESSION_START: Final[frozenset[str]] = frozenset({"!", "("})

#: Read each file named; a directory yields nothing.
_FILE_READERS: Final[frozenset[str]] = frozenset(
    {
        "cat", "tac", "head", "tail", "less", "more", "nl", "strings", "xxd", "hexdump",
        "od", "awk", "sort", "wc", "cut", "cmp", "base64", "md5sum", "sha1sum", "sha256sum",
    }
)
#: Their first operand is a pattern, not a path.
_SEARCHERS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep", "rg"})
#: Recurse with no flag; with no path operand they read the working directory.
_ALWAYS_RECURSIVE: Final[frozenset[str]] = frozenset({"rg", _FIND})
#: Read a directory when they recurse; ``tar`` always does.
_TREE_COPIERS: Final[frozenset[str]] = frozenset({"zip", "cp", "rsync", "diff", "scp"})
_ALWAYS_TREE: Final[frozenset[str]] = frozenset({"tar"})
#: A script handed to them reads any operand, a directory included (GitHub #911).
_INTERPRETERS: Final[frozenset[str]] = frozenset(
    {"bash", "sh", "zsh", "dash", "ksh", "python", "python3", "perl", "ruby", "node"}
)
#: Run the command after their own options (``timeout`` also takes a duration).
_WRAPPERS: Final[frozenset[str]] = frozenset({"env", "nice", "nohup", "sudo", "command", "exec"})
_TIMEOUT: Final[str] = "timeout"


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


def _unwrapped(words: list[str]) -> list[str]:
    """``words`` without leading assignments and the wrappers that run what follows."""
    rest = list(words)
    while rest:
        if _ASSIGNMENT.match(rest[0]):
            rest.pop(0)
        elif os.path.basename(rest[0]) in _WRAPPERS:
            rest.pop(0)
            while rest and (rest[0].startswith(_OPTION_PREFIX) or _ASSIGNMENT.match(rest[0])):
                rest.pop(0)
        elif os.path.basename(rest[0]) == _TIMEOUT:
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
    if verb == _FIND:
        leading: list[str] = []
        for word in operands:
            if word.startswith(_OPTION_PREFIX) or word in _FIND_EXPRESSION_START:
                break
            leading.append(word)
        return _Reads(tuple(leading), directories=True, working_directory=True)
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
    if verb in _INTERPRETERS:
        return _Reads(positional, directories=True, working_directory=False)
    return None


def _placeable(word: str) -> bool:
    return bool(word) and not any(marker in word for marker in _UNPLACEABLE)


def _place(word: str, cwd: str | None) -> str | None:
    """``word`` as an absolute path, or None when the directory it is read from is unknown."""
    if os.path.isabs(word):
        return os.path.normpath(word)
    return None if cwd is None else os.path.normpath(os.path.join(cwd, word))


def _stays_in(path: str, index: ProtectedFileIndex) -> bool:
    """Does ``path``, links resolved, stay in the project the index lists?"""
    root = os.path.realpath(index.project_root)
    real = os.path.realpath(path)
    return real == root or real.startswith(root.rstrip(_PATH_SEPARATOR) + _PATH_SEPARATOR)


def _glob_reach(
    word: str, cwd: str | None, reads: _Reads, index: ProtectedFileIndex, is_exempt: ExemptHook | None
) -> str | None:
    relative = not os.path.isabs(word)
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
        return matched
    if not reads.directories:
        return None
    for directory in index.directories_matching(word, bases, default_expansion=True):
        found = index.find_under(directory, is_exempt=is_exempt)
        if found is not None:
            return found
    return None


def _word_reach(
    word: str, cwd: str | None, reads: _Reads, index: ProtectedFileIndex, is_exempt: ExemptHook | None
) -> str | None:
    """The protected glob one read operand reaches, else None."""
    if any(character in word for character in _GLOB_CHARACTERS):
        return _glob_reach(word, cwd, reads, index, is_exempt)
    placed = _place(word, cwd)
    if placed is None or not _stays_in(placed, index):
        return None
    if not reads.directories and os.path.isdir(placed):
        return None
    return index.find_under(placed, is_exempt=is_exempt)


def _segment_reach(
    segment: str, cwd: str | None, index: ProtectedFileIndex, is_exempt: ExemptHook | None
) -> tuple[str | None, str | None]:
    """``(reach, cwd after this segment)``."""
    try:
        words = _unwrapped(shlex.split(segment))
    except ValueError as exc:
        log_and_continue(
            logger, exc, reason="a segment that cannot be split is left to the advisory", level=logging.DEBUG
        )
        return None, cwd
    if not words:
        return None, cwd
    verb = os.path.basename(words[0])
    operands = words[1:]
    if verb == _CHANGE_DIRECTORY:
        target = operands[0] if len(operands) == 1 else None
        moved = _place(target, cwd) if target is not None and _placeable(target) else None
        return None, moved
    script_run = _PATH_SEPARATOR in words[0]
    reads = (
        _Reads(tuple(w for w in operands if not w.startswith(_OPTION_PREFIX)), True, False)
        if script_run
        else _reads(verb, operands)
    )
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
                logger, exc, reason="an operand the index cannot judge is left to the advisory", level=logging.DEBUG
            )
            continue
        if found is not None:
            return found, cwd
    return None, cwd


def lexical_reach(
    command: str,
    cwd: str | None,
    index: ProtectedFileIndex,
    *,
    is_exempt: ExemptHook | None = None,
) -> str | None:
    """The protected glob a placed read operand of ``command`` reaches in ``index``, else None.

    ``is_exempt`` skips a file found under a directory that the caller confirmed safe
    (encrypted at rest). A glob matching such a file by name is still reported.
    """
    current = cwd
    for segment in _segments(command):
        found, current = _segment_reach(segment, current, index, is_exempt)
        if found is not None:
            return found
    return None
