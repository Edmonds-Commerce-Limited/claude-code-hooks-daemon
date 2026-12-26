"""Whether a directory an ``mv`` relocates still leads where it did before (GitHub #1072).

The directory exists when the command is judged, so a bounded walk can tell whether it
holds a link that its new place changes. That answer holds only while no earlier part of
the command may have put a link into it: :func:`operands_written` names the operands a
known statement may write to, and gives None for any statement not known.
"""

from __future__ import annotations

import logging
import os
import posixpath
import re
import time
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: The most entries one walk looks at, and the longest it may take.
MAX_ENTRIES: Final[int] = 10_000
WALK_SECONDS: Final[float] = 0.1

_PARENT: Final[str] = ".."
_HERE: Final[frozenset[str]] = frozenset({"", "."})


def links_unmoved(tree: str, *, absolute: bool) -> bool | None:
    """Does every link in directory ``tree``, or link ``tree`` itself, lead on as before a move?

    A relative link does when its target stays inside ``tree``; an absolute one is taken
    only where the caller says so with ``absolute``. None when that cannot be told: the
    walk was cut short, or ``tree`` is no directory that can be listed.
    """
    unmoved: bool | None = None
    try:
        unmoved = _walked(tree, absolute=absolute)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="what a moved directory holds could not be listed, so where its links lead "
            "is reported as not known",
            level=logging.DEBUG,
        )
    return unmoved


def _walked(tree: str, *, absolute: bool) -> bool | None:
    """:func:`links_unmoved` by a bounded walk; raises OSError for what cannot be listed."""
    if Path(tree).is_symlink():
        return absolute and posixpath.isabs(str(Path(tree).readlink()))
    deadline = time.monotonic() + WALK_SECONDS
    seen = 0
    pending = [(tree, 0)]
    while pending:
        directory, depth = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                seen += 1
                if seen > MAX_ENTRIES or time.monotonic() > deadline:
                    return None
                if entry.is_symlink():
                    target = str(Path(entry.path).readlink())
                    if posixpath.isabs(target):
                        if not absolute:
                            return False
                    elif not _stays_inside(target, depth):
                        return False
                elif entry.is_dir(follow_symlinks=False):
                    pending.append((entry.path, depth + 1))
    return True


def _stays_inside(target: str, depth: int) -> bool:
    """Does relative ``target``, read ``depth`` directories below the tree, stay in the tree?"""
    return target.split("/").count(_PARENT) <= depth and not climbs_after_a_name(target)


def climbs_after_a_name(path: str) -> bool:
    """Does ``path`` hold a ``..`` after a name? If the name is a link, it steps out of that."""
    named = False
    for part in path.split("/"):
        if part == _PARENT and named:
            return True
        named = named or part not in (*_HERE, _PARENT)
    return False


#: Commands that put no link anywhere: they read, print, or make plain files and folders.
#: ``ln``, ``link`` and ``mv`` are here because each link they place is recorded itself.
_NO_LINK_MADE: Final[frozenset[str]] = frozenset(
    {
        "[", "[[", "basename", "cat", "cd", "chmod", "comm", "cut", "date", "df", "diff", "dirname",
        "du", "echo", "false", "fi", "file", "find", "grep", "head", "jq", "link", "ln", "ls",
        "mkdir", "mv", "paste", "printf", "pwd", "readlink", "realpath", "rg", "rm", "rmdir",
        "seq", "set", "sleep", "sort", "stat", "tail", "tee", "test", "touch", "tr", "true",
        "uniq", "wc",
    }
)  # fmt: skip
_COPY: Final[str] = "cp"
_WORKTREE_ADD: Final[list[str]] = ["git", "worktree", "add"]
#: ``cp -t DIR``, alone, in a cluster or with the directory attached, and its long form.
_COPY_TARGET_OPTION: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z]*t|--t")
#: What hides another command in a statement, repeats it or changes what its name runs.
_NOT_ONE_KNOWN_COMMAND: Final[re.Pattern[str]] = re.compile(
    r"\$\(|`|[<>]\(|\(\s*\)|\bPATH\b"
    r"|(?<![\w-])(?:while|until|for|select|function|coproc)(?![\w-])"
)
_BACKGROUND: Final[str] = "&"
#: Where a known command is found when its directory is written; in any other it is a
#: project's own program of that name.
_SYSTEM_DIRECTORIES: Final[frozenset[str]] = frozenset({"", "/bin", "/usr/bin"})
#: Options of a known command that start a program, by the shortest form accepted.
_STARTS_A_PROGRAM: Final[dict[str, tuple[str, ...]]] = {
    "find": ("-exec", "-ok"),
    "rg": ("--pre", "--hostname-bin"),
    "sort": ("--co",),
}

_GIT: Final[str] = "git"
#: Options before the git command that take no value.
_GIT_PLAIN_OPTIONS: Final[frozenset[str]] = frozenset({"--no-pager", "--no-optional-locks"})
#: Options before the git command whose value is the next word.
_GIT_VALUE_OPTIONS: Final[frozenset[str]] = frozenset({"-C", "-c", "--git-dir", "--work-tree"})
#: Git commands that add nothing to the list of files git tracks.
_GIT_KEEPS_INDEX: Final[frozenset[str]] = frozenset(
    {
        "blame", "branch", "cat-file", "describe", "diff", "fetch", "for-each-ref", "grep", "log",
        "ls-files", "ls-remote", "ls-tree", "merge-base", "remote", "rev-list", "rev-parse",
        "shortlog", "show", "show-ref", "status",
    }
)  # fmt: skip


_GIT_ADDS: Final[frozenset[str]] = frozenset({"add", "stage"})
#: ``git add -f``, alone or in a cluster: the files git ignores are added too.
_FORCED: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z]*f[A-Za-z]*|--fo[a-z]*")


#: The files that say what git ignores.
_IGNORE_RULES: Final[re.Pattern[str]] = re.compile(r"\.gitignore|info/exclude|excludesfile", re.I)
_CHANGES_FILES: Final[re.Pattern[str]] = re.compile(r"(?:rm|mv|cp|ln|tee|dd|truncate|sed|perl)")


def changes_ignore_rules(words: list[str], segment: str) -> bool:
    """May the statement ``words`` change which files git ignores (``rm .gitignore``)?"""
    if _IGNORE_RULES.search(segment) is None:
        return False
    return ">" in segment or any(_CHANGES_FILES.fullmatch(word) for word in words[:3])


def git_adds_files(words: list[str]) -> bool | None:
    """Does ``git add`` add ignored files too; None when ``words`` is no plain ``git add``."""
    if words[:1] != [_GIT] or _git_subcommand(words) not in _GIT_ADDS:
        return None
    return any(_FORCED.fullmatch(word) for word in words)


def _git_subcommand(words: list[str]) -> str | None:
    index = 1
    while index < len(words):
        if words[index] in _GIT_VALUE_OPTIONS:
            index += 2
        elif words[index] in _GIT_PLAIN_OPTIONS or "=" in words[index]:
            index += 1
        else:
            return words[index]
    return None


def keeps_tracked_files(words: list[str], segment: str) -> bool:
    """Is git's list of tracked files surely the same after the statement ``words``?

    False for a program not known here, which may run ``git add`` itself, for a loop,
    whose later statements run before its first one does again, and for a substitution.
    """
    if words[:1] != [_GIT]:
        return operands_written(words, segment) is not None
    return (
        _git_subcommand(words) in _GIT_KEEPS_INDEX
        and _NOT_ONE_KNOWN_COMMAND.search(segment) is None
    )


def operands_written(words: list[str], segment: str) -> list[str] | None:
    """The operands the statement ``words``, spelled ``segment``, may place a link under.

    None when it may place one anywhere: a program not known here, a statement run more
    than once, in the background or beside another command it holds.
    """
    if _BACKGROUND in words or _NOT_ONE_KNOWN_COMMAND.search(segment) is not None:
        return None
    if not words:
        return []
    directory, head = posixpath.split(words[0])
    if directory not in _SYSTEM_DIRECTORIES or any(
        word.startswith(_STARTS_A_PROGRAM.get(head, ())) for word in words[1:]
    ):
        return None
    if head in _NO_LINK_MADE:
        return []
    if head == _COPY:
        arguments = words[1:]
        if any(_COPY_TARGET_OPTION.match(word) for word in arguments):
            return None
    elif words[: len(_WORKTREE_ADD)] == _WORKTREE_ADD:
        arguments = words[len(_WORKTREE_ADD) :]
    else:
        return None
    return [word for word in arguments if not word.startswith("-")]
