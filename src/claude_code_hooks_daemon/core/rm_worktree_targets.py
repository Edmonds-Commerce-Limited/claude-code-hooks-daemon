"""What a recursive ``rm`` removes, and which registered worktrees that reaches (GitHub #904).

``git worktree remove`` is judged on what it would lose; an ``rm -rf`` of the same
directory, or of a directory holding it, performs the same removal with no judgement.
This module reads the targets of every recursive ``rm`` in a command so the caller can
hand the worktrees they reach to that same judgement.

A non-recursive ``rm`` cannot delete a directory, so it is not read. A target the text
cannot name (a variable, a substitution, a brace expansion) is a *doubt* when a literal
leading directory is known: any worktree under that directory may be the target. A target
with nothing literal in it (``$X``, ``$X/a``) names no path and is not a doubt.
"""

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.git_commit_parsing import simple_commands
from claude_code_hooks_daemon.utils.git_invocation_directory import placed_moves
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.simple_commands import command_verb_index

_RM: Final[str] = "rm"
_RM_VERBS: Final[frozenset[str]] = frozenset({_RM})
_XARGS: Final[str] = "xargs"
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_OPTIONS_END: Final[str] = "--"
_RECURSIVE_LETTERS: Final[frozenset[str]] = frozenset("rR")
# A cheap text test so a command with no `rm` word is never parsed.
_MENTIONS_RM: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])(?:[\w./-]*/)?rm(?![\w.-])")
# A word bash rewrites in a way this reading cannot follow: a variable, a command or
# arithmetic substitution, a backslash escape, or a brace expansion (`{a,b}`, `{1..3}`).
_UNREADABLE: Final[re.Pattern[str]] = re.compile(r"[$`\\]|\{[^}]*(?:,|\.\.)[^}]*\}")
# A leading `$HOME` / `$PWD` (or braced), whole name only, ending at `/` or the word's end.
_KNOWN_VARIABLE: Final[re.Pattern[str]] = re.compile(r"\$(?:\{(HOME|PWD)\}|(HOME|PWD)\b)(?=/|$)")
_GLOB: Final[re.Pattern[str]] = re.compile(r"[*?\[]")


@dataclass(frozen=True)
class RmTargets:
    """What the recursive ``rm`` statements of one command remove.

    Attributes:
        paths: Absolute targets, with every directory on the way resolved (a target that
            is itself a symlink stays the link: ``rm`` removes the link, not its target).
        doubts: Literal leading directories of targets that could not be read.
    """

    paths: tuple[Path, ...]
    doubts: tuple[Path, ...]


def _is_recursive(options: Iterable[str]) -> bool:
    for option in options:
        if option == _OPTIONS_END:
            return False
        if option == "--recursive":
            return True
        if option.startswith("-") and not option.startswith("--"):
            if _RECURSIVE_LETTERS & set(option[1:]):
                return True
    return False


def _operands(arguments: Iterable[str]) -> list[str]:
    """The words after the options; everything after ``--`` is an operand."""
    operands: list[str] = []
    options_ended = False
    for argument in arguments:
        if options_ended or not argument.startswith("-"):
            operands.append(argument)
        elif argument == _OPTIONS_END:
            options_ended = True
    return operands


def _placed(path: Path) -> Path:
    """``path`` with every directory on the way resolved, its last name left as written."""
    if path.name in {"", ".", ".."}:
        return Path(os.path.realpath(path))
    return Path(os.path.realpath(path.parent)) / path.name


def _through_links(path: Path) -> Path:
    """``path`` with every symlink on the way, its last name included, resolved."""
    return Path(os.path.realpath(path))


def _literal_prefix(word: str, base: Path) -> Path:
    """The leading directories of ``word`` before the first part this reading cannot follow."""
    literal: list[str] = []
    # The last part is a name, not a directory: only the parts before it can be a prefix.
    for part in word.split("/")[:-1]:
        if _UNREADABLE.search(part) or _GLOB.search(part):
            break
        literal.append(part)
    if not literal:
        # Nothing literal leads (`$X/a`, `*$X`): whatever it names, it starts from here.
        return _placed(base)
    joined = "/".join(literal) or "/"
    return _placed(Path(joined) if joined.startswith("/") else base / joined)


def _expand_known(word: str, base: Path) -> str:
    """``word`` with a leading ``$HOME`` or ``$PWD`` (also ``${...}``) spelled out.

    ``$PWD`` is the directory the ``rm`` runs in, as the git readings place it; ``$HOME``
    is the home directory the daemon resolves ``~`` to. Any other variable stays as written.
    """
    match = _KNOWN_VARIABLE.match(word)
    if match is None:
        return word
    value = Path.home() if (match.group(1) or match.group(2)) == "HOME" else base
    return str(value) + word[match.end() :]


def _targets_of(word: str, base: Path) -> tuple[list[Path], Path | None]:
    """The paths ``word`` removes, and the directory it may remove below when unreadable."""
    word = _expand_known(word, base)
    if _UNREADABLE.search(word):
        return [], _literal_prefix(word, base)
    try:
        named = Path(word).expanduser()
    except RuntimeError:
        # `~user` of an unknown user: bash leaves the word as written, a path under cwd.
        named = Path(word)
    full = named if named.is_absolute() else base / named
    # GNU rm of `link/` empties the directory the link points at, so a trailing slash
    # resolves through a final symlink; without it only the link is removed.
    place = _through_links if word.endswith("/") else _placed
    if _GLOB.search(word):
        pattern = full.relative_to(full.anchor).as_posix()
        try:
            matches = sorted(Path(full.anchor).glob(pattern))
        except ValueError:
            # A pattern pathlib refuses is still a pattern bash expands: it stays a doubt.
            return [], _literal_prefix(word, base)
        return [place(match) for match in matches], None
    return [place(full)], None


def _rm_words(words: tuple[str, ...]) -> list[str] | None:
    """The words after ``rm`` when this simple command runs it (behind wrappers), else None.

    The wrapper reading is the shared one (``sudo``, ``env``, ``timeout 5``, ``nice -n 5``,
    ``command``...). ``xargs`` is not a wrapper there; its operands come from stdin, so the
    words after its ``rm`` are only the ones typed.
    """
    listed = [word for word in words if word]
    while listed and _ASSIGNMENT.match(listed[0]):
        listed = listed[1:]
    if not listed:
        return None
    index = command_verb_index(listed, _RM_VERBS)
    if Path(listed[index]).name == _XARGS:
        index = next((i for i in range(index + 1, len(listed)) if Path(listed[i]).name == _RM), -1)
    if index < 0 or Path(listed[index]).name != _RM:
        return None
    return listed[index + 1 :]


def recursive_rm_targets(command: str, cwd: Path) -> RmTargets | None:
    """Every target of every recursive ``rm`` in ``command``, or None when it has none.

    Args:
        command: The Bash command line.
        cwd: The directory the command starts in; a ``cd`` before an ``rm`` is followed.
    """
    if not _MENTIONS_RM.search(command):
        return None
    paths: list[Path] = []
    doubts: list[Path] = []
    found = False
    for step in simple_commands(command):
        words = _rm_words(step.words)
        if words is None or not _is_recursive(words):
            continue
        found = True
        moves, problem = placed_moves(step.directory, cwd)
        base = cwd
        if problem is None:
            for move in moves:
                if move is not None:
                    base = base / move
        for word in _operands(words):
            named, doubt = _targets_of(word, base)
            paths.extend(named)
            if doubt is not None:
                doubts.append(doubt)
        if problem is not None:
            # A `cd` that cannot be placed leaves every relative word in doubt.
            doubts.append(_placed(cwd))
    if not found:
        return None
    return RmTargets(paths=tuple(paths), doubts=tuple(dict.fromkeys(doubts)))


def reached_worktrees(
    worktrees: Iterable[Path], targets: RmTargets
) -> tuple[list[Path], list[Path]]:
    """The worktrees ``targets`` remove, and those a target they cannot read may remove.

    A worktree is reached when it is a target or lies under one. A target inside a
    worktree removes files of it, not the worktree, so it reaches nothing.
    """
    reached: list[Path] = []
    doubtful: list[Path] = []
    for worktree in worktrees:
        placed = _placed(worktree)
        if any(path_is_relative_to(placed, target) for target in targets.paths):
            reached.append(worktree)
        elif any(path_is_relative_to(placed, doubt) for doubt in targets.doubts):
            doubtful.append(worktree)
    return reached, doubtful
