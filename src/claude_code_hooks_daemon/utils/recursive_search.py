"""Recursive searches that read a tree without naming a file in it (Plan 00483, D1).

``grep -r x .``, ``rg x``, ``find . | xargs rg x`` and ``git grep x`` read
every file under their roots, so a protected file or a quarantined DETAIL
artefact is disclosed although no word of the command names it. The text scan
of a command cannot see that; this module finds the roots such a command reads,
and which files the tool reads under them (:class:`TreeView`), and asks the
protected-file index (:mod:`protected_file_index`) whether any of them is
protected. The answer is a lookup in memory: nothing here walks the filesystem.

The roots are placed from the directory the command runs in, which follows a
literal ``cd`` earlier in the command, and a literal ``git -C`` for a ``git
grep`` (:func:`git_placement`). A glob root is answered from the index; a root
only the running shell can place (a variable, a substitution, ``$PWD`` once the
command may have moved) raises :class:`UncertainReadRootError` rather than being
left out, and so does a ``git`` move that cannot be placed.
A read inside another command (a ``<( )`` group, a script a shell reads on stdin,
a ``find -exec`` action, a function or alias body) is judged as a command too.

The option reader (:func:`search_command`, :func:`scan_options`) and the
command splitter (:func:`command_segments`) live here because
``flaggable_content_channel_guard`` reads the same commands for the same
reason, and two readers of one grammar drift.

Scope, deliberately: literal spellings. A search hidden behind an obfuscated
command word (``g\\rep``, ``"grep"``, ``$G``) is dismissed (ledger 00474 N152),
and a producer other than ``find`` or a search that lists names (``grep -rl x src``)
feeding ``xargs`` names no root, so the directory ``xargs`` runs in is judged instead
(the paths it will be handed are unknown). Commands
that hand a whole directory to a reader (``find -exec``, ``xargs``, ``tar``, ``cp``,
``diff``, ``zip``, ``rsync``, ``git diff --no-index``) are judged the same way as a search.
"""

import contextvars
import fnmatch
import functools
import itertools
import logging
import os
import posixpath
import re
import shlex
import stat
import time
from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils import git_pathspec, linear_shlex, path_exclusion
from claude_code_hooks_daemon.utils.bash_flags import SPAN_SEPARATORS, split_statements
from claude_code_hooks_daemon.utils.command_evasion import GIT_GLOBAL_OPTIONS_TAKING_SEPARATE_VALUE
from claude_code_hooks_daemon.utils.command_position import SHELL_NAMES
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import deadline_within
from claude_code_hooks_daemon.utils.find_expression import (
    FIND_EXEC_ACTIONS,
    find_exec_end,
    find_listed_names,
)
from claude_code_hooks_daemon.utils.git_repo import RELOCATING_VARIABLES
from claude_code_hooks_daemon.utils.grep_option_grammar import (
    RG_CONFIG_ENV,
    grammar_for,
    parse_arguments,
)
from claude_code_hooks_daemon.utils.link_reach import LinkFollow, reached_through_links
from claude_code_hooks_daemon.utils.literal_variable_values import literal_value_views
from claude_code_hooks_daemon.utils.moved_tree import (
    changes_ignore_rules,
    climbs_after_a_name,
    git_adds_files,
    keeps_tracked_files,
    links_unmoved,
    operands_written,
)
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir
from claude_code_hooks_daemon.utils.protected_file_index import (
    ExemptHook,
    ProtectedFileIndex,
    TreeView,
)
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanError,
    ReadRootDeadlineError,
    ShellPlacedRootError,
    UncertainProgramOperandError,
    UncertainReadRootError,
    fails_closed,
)
from claude_code_hooks_daemon.utils.secret_file_matching import (
    CDPATH_VARIABLE,
    EXTGLOB_OPENERS,
    LINK_DIRECTORY_CAP,
    chdir_wrapper_targets,
    directory_ancestors,
    expand_directory_glob,
    link_scan_scope,
    path_mention_words,
    place_outside_project,
    toplevel_move_length,
    toplevel_relocated,
)
from claude_code_hooks_daemon.utils.shell_expansion import (
    TooManyToEnumerateError,
    expand_braces,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    UnplaceableSubstitutionError,
    iter_shell_words,
    peel_command_wrappers,
    split_unquoted_spans,
    substitution_inner_spans,
)
from claude_code_hooks_daemon.utils.shell_snapshot import default_glob_semantics

logger = logging.getLogger(__name__)

# Whether the command being read names the ripgrep config variable; set by
# :func:`search_reads` for the duration of one read, so the nested readers see it.
_rg_config_named: Final[contextvars.ContextVar[bool]] = contextvars.ContextVar(
    "rg_config_named", default=False
)
# Whether the command being read names a variable that steers git (its config, its
# editor, its home): set by :func:`search_reads`. Unset, git is assumed steered.
_git_environment_named: Final[contextvars.ContextVar[bool]] = contextvars.ContextVar(
    "git_environment_named", default=True
)
_GIT_STEERING_VARIABLE: Final[re.Pattern[str]] = re.compile(r"GIT_|HOME|EDITOR|VISUAL")
# Whether the command could redefine what a later search word runs (a function, an alias,
# GREP_OPTIONS): set by :func:`search_reads`; no search is then proven to follow no link.
_follow_steering_named: Final[contextvars.ContextVar[bool]] = contextvars.ContextVar(
    "follow_steering_named", default=True
)
# Whether a directory handed to a script or program run counts as read (GitHub #911): set
# by :func:`search_reads` for a caller that opts in. The script's text is never read, so
# what it does with the directory is unknown, and the directory is judged as searched.
_program_operands_read: Final[contextvars.ContextVar[bool]] = contextvars.ContextVar(
    "program_operands_read", default=False
)
# Where a program operand only the running shell can place is set aside (GitHub #988): a
# doubt, not a reach, so the caller warns on it. With no list, such an operand raises.
_unplaced_program_operands: Final[contextvars.ContextVar[list[str] | None]] = (
    contextvars.ContextVar("unplaced_program_operands", default=None)
)
# Where a folder handed to a run is set aside (GitHub #1082): it says where the
# program works, so the caller warns. With no list, it counts as read.
_handed_folders: Final[contextvars.ContextVar["list[HandedFolder] | None"]] = (
    contextvars.ContextVar("handed_folders", default=None)
)
# Where a read only the running shell can place is set aside, as its word and why it could
# not be placed (GitHub #1075): a doubt the caller warns on. With no list, it raises.
_unplaced_reads: Final[contextvars.ContextVar[list[tuple[str, str]] | None]] = (
    contextvars.ContextVar("unplaced_reads", default=None)
)
#: Interpreters that run a script file they are handed (a ``-c`` body is judged as text).
_SCRIPT_INTERPRETER: Final[re.Pattern[str]] = re.compile(
    r"(?:a|ba|z|da|k|mk|c|tc|fi|nu)?sh|busybox|(?:python|pypy)[0-9.]*|node(?:js)?[0-9.]*|deno|bun|tsx|ts-node"
    r"|perl[0-9.]*|ruby[0-9.]*|php[0-9.]*|lua[0-9.]*|tclsh|Rscript|pwsh|osascript"
)

TOOL_GREP: Final[str] = "grep"
TOOL_RG: Final[str] = "rg"
TOOL_GIT: Final[str] = "git"

# grep-like: recursive only when asked (-r, -R, --recursive, -d recurse).
_GREP_COMMANDS: Final[frozenset[str]] = frozenset(
    {"grep", "egrep", "fgrep", "zgrep", "ugrep", "ug"}
)
# rg-like: recursive by default, and read piped stdin instead when given no root.
_RG_COMMANDS: Final[frozenset[str]] = frozenset({"rg", "ag", "ack"})
# Global git options that move the search somewhere the payload cwd does not describe.
_GIT_DASH_C: Final[str] = "-C"
_GIT_WORK_TREE: Final[str] = "--work-tree"
_GIT_DIR: Final[str] = "--git-dir"
_GIT_RELOCATING_OPTIONS: Final[frozenset[str]] = frozenset({_GIT_DASH_C, _GIT_DIR, _GIT_WORK_TREE})
# Global options whose value is the next word: read as the subcommand, it hides the search.
_GIT_OPTIONS_TAKING_VALUE: Final[frozenset[str]] = GIT_GLOBAL_OPTIONS_TAKING_SEPARATE_VALUE | {
    "--attr-source"
}
# A configuration override naming this key moves the work tree as `--work-tree` does.
_GIT_CONFIG_OPTIONS: Final[frozenset[str]] = frozenset({"-c", "--config-env"})
_GIT_WORKTREE_KEY: Final[str] = "core.worktree"
# The option and the variable that name a work tree outright.
_WORK_TREE_NAMES: Final[frozenset[str]] = frozenset({_GIT_WORK_TREE, "GIT_WORK_TREE"})
# Where a link leads that an earlier statement made, when that cannot be told.
_EVERYTHING: Final[str] = "/"
# Why a read is a doubt: each names its own case, for the warning.
_UNKNOWN_LINK: Final[str] = "it makes a link and only the running shell knows where that leads"
_UNKNOWN_REPOSITORY: Final[str] = "only the running shell knows which work tree git searches"
_UNKNOWN_TILDE: Final[str] = "only the running shell knows the directory this tilde names"
_UNKNOWN_BRACES: Final[str] = "its brace group cannot be listed in full"
_UNKNOWN_PARENT: Final[str] = "a `..` after a wildcard has no one place"
_GLOB_OPTIONS: Final[frozenset[str]] = frozenset({"-g", "--glob", "--iglob"})
_DIRECTORIES_OPTIONS: Final[frozenset[str]] = frozenset({"-d", "--directories"})
_EXCLUDE_DIR_OPTION: Final[str] = "--exclude-dir"
_EXCLUDE_OPTION: Final[str] = "--exclude"
_INCLUDE_OPTION: Final[str] = "--include"
#: A file-name glob every tool and this module read alike: no bracket, brace, escape or ``/``.
_PLAIN_NAME_GLOB: Final[re.Pattern[str]] = re.compile(r"[\w.*?+@%,~-]+")
#: The ``grep`` spellings whose ``--include`` leaves every other file unread.
_INCLUDING_GREPS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep"})
_NEGATION: Final[str] = "!"
_END_OF_OPTIONS: Final[str] = "--"

_SHELL_COMMAND_FLAG: Final[str] = "-c"
_EVAL: Final[str] = "eval"
_XARGS: Final[str] = "xargs"
#: The options with which a search prints the names of files and no line of them. To ``rg``
#: ``-L`` means to follow links.
_NAMES_ONLY_FLAGS: Final[frozenset[str]] = frozenset(
    {"-l", "--files-with-matches", "--files-without-match", "--name-only"}
)
_NAMES_ONLY_FLAGS_NOT_RG: Final[frozenset[str]] = _NAMES_ONLY_FLAGS | {"-L"}
#: A pathspec that is more than a plain path: magic, or a wildcard that crosses directories.
_GIT_MATCHED_PATHSPEC: Final[re.Pattern[str]] = re.compile(r"\A:|[*?\[]")
_GIT_LS_FILES: Final[str] = "ls-files"
#: ``git ls-files`` options that choose which files below the folders are listed.
_GIT_LS_FILES_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-z", "-c", "-d", "-m", "-o", "--cached", "--deleted", "--modified", "--others"}
    | {"--exclude-standard", "--deduplicate"}
)
#: Those that list files git does not track.
_GIT_LS_FILES_UNTRACKED: Final[frozenset[str]] = frozenset({"-o", "--others"})
#: ``git ls-files '*.py'``: a pattern every listed path ends with.
_GIT_NAME_ENDING: Final[re.Pattern[str]] = re.compile(r"\*[\w.+@%,~-]+")
_GIT_DIFF: Final[str] = "diff"
_GIT_NAME_ONLY: Final[str] = "--name-only"
#: ``git diff`` options that leave ``--name-only`` a list of the files that differ.
_GIT_DIFF_LIST_OPTIONS: Final[frozenset[str]] = frozenset({_GIT_NAME_ONLY, "-z"})
#: Comparisons that also name a file git no longer tracks, unless deletions are filtered out.
_GIT_DIFF_WITH_DELETED: Final[frozenset[str]] = frozenset({"--cached", "--staged", "HEAD"})
_GIT_DIFF_NO_DELETED: Final[re.Pattern[str]] = re.compile(r"--diff-filter=(?:[ACMRT]+|d)")
_XARGS_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {"-I", "-n", "-P", "-L", "-s", "-d", "-E", "-a", "-J"}
)
#: Walkers with ``find``'s grammar: roots first, then an expression with ``-exec`` actions.
_FIND_COMMANDS: Final[frozenset[str]] = frozenset({"find", "gfind", "bfs"})
#: Walkers that run a command on each file they list: ``fd [OPTIONS] [PATTERN] [PATH]...``.
_FD_COMMANDS: Final[frozenset[str]] = frozenset({"fd", "fdfind"})
#: ``fd``'s options that run a command per file (``-x``) or once for all files (``-X``).
_FD_EXEC_LONG: Final[tuple[str, ...]] = ("--exec", "--exec-batch")
_FD_EXEC_TERMINATOR: Final[str] = ";"
#: ``fd`` options whose value is the next word (so it is neither the pattern nor a path).
_FD_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {
        "-d",
        "-e",
        "-E",
        "-t",
        "-c",
        "-j",
        "-S",
        "-o",
        "--max-depth",
        "--min-depth",
        "--exact-depth",
        "--extension",
        "--exclude",
        "--type",
        "--color",
        "--threads",
        "--size",
        "--owner",
        "--changed-within",
        "--changed-before",
        "--newer",
        "--older",
        "--path-separator",
        "--ignore-file",
        "--batch-size",
        "--max-results",
        "--hyperlink",
        "--and",
        "--format",
        "--strip-cwd-prefix",
    }
)
_BRACE_OPEN: Final[str] = "{"
_FD_SEARCH_PATH: Final[str] = "--search-path"
_FD_BASE_DIRECTORY: Final[str] = "--base-directory"
_FIND_LEADING_OPTIONS: Final[frozenset[str]] = frozenset({"-H", "-L", "-P"})
_FIND_EXPRESSION_STARTS: Final[frozenset[str]] = frozenset({"(", "!", ")"})
# git grep reads the working tree instead of the index with either of these.
_GIT_GREP_WORKING_TREE_FLAGS: Final[frozenset[str]] = frozenset({"--no-index", "--untracked"})
_PATHSPEC_MAGIC_PREFIX: Final[str] = ":"
_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# A root carrying any of these is not one directory the command line names.
_UNPLACEABLE_ROOT: Final[re.Pattern[str]] = re.compile(r"[$`*?\[{]")
# Of those, the ones that are not a glob: a glob root carrying one is not judged.
_EXPANSION_ROOT: Final[re.Pattern[str]] = re.compile(r"[$`{]")
_DIRECTORY_GLOB: Final[re.Pattern[str]] = re.compile(r"[*?\[]")
# What is left of ANSI-C/locale quoting, an expansion or a substitution once the word is split.
_EXPANSION_MARK: Final[re.Pattern[str]] = re.compile(r"[$`]")
# Beside one of those, a glob, an escape or a `..` makes where the root reads unknowable.
_PATH_SIGNIFICANT: Final[re.Pattern[str]] = re.compile(r"[*?\[\\]|\.\.")


@dataclass
class SearchArguments:
    """What a grep-family invocation's arguments say about where it searches."""

    recursive: bool
    operands: list[str] = field(default_factory=list)
    exclude_dirs: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    globs: list[str] = field(default_factory=list)
    pattern_given: bool = False
    uncertain: bool = False
    # Whether the tool may search its default root (the cwd) besides the operands.
    default_root_possible: bool = False

    def take_value(self, option: str, value: str) -> None:
        """Record the value of an option that takes one."""
        if option == _EXCLUDE_DIR_OPTION:
            self.exclude_dirs.append(value)
        elif option == _EXCLUDE_OPTION:
            self.excludes.append(value)
        elif option == _INCLUDE_OPTION:
            self.includes.append(value)
        elif option in _GLOB_OPTIONS:
            self.globs.append(value)
        elif option in _DIRECTORIES_OPTIONS and value == "recurse":
            self.recursive = True


def command_segments(command: str, *, nested_quotes: bool = False) -> list[tuple[str, bool]]:
    """Top-level command segments: statements, then pipe/&&/|| spans within each.

    Quote-aware and heredoc-safe via ``split_statements``/``split_unquoted_spans``.
    Each segment carries whether a pipe feeds it, because a search with no path
    operand reads that stdin instead of the working directory. ``nested_quotes`` -- see
    ``split_unquoted_spans``.
    """
    segments: list[tuple[str, bool]] = []
    for statement in split_statements(
        command,
        heredoc_bodies_executable=True,
        quoted_continuations_kept=True,
        nested_quotes=nested_quotes,
    ):
        for start, end in split_unquoted_spans(
            statement, SPAN_SEPARATORS, nested_quotes=nested_quotes
        ):
            segment = statement[start:end].strip()
            piped = statement[:start].rstrip().endswith("|")
            piped = piped and not statement[:start].rstrip().endswith("||")
            if piped and segment.startswith(_PIPE_STDERR_TAIL):
                # `a |& b` pipes stdout and stderr: the `&` is the operator's, not b's.
                segment = segment[len(_PIPE_STDERR_TAIL) :].lstrip()
            if segment:
                segments.append((segment, piped))
    return segments


#: What the ``|`` split leaves of a ``|&`` operator at the head of the next segment.
_PIPE_STDERR_TAIL: Final[str] = "&"


def search_command(words: list[str]) -> tuple[str, int, bool] | None:
    """``(tool, index of the first argument, relocated)`` of a grep-family call, else None.

    ``relocated`` is True for a ``git -C``/``--git-dir``/``--work-tree`` search,
    whose working directory the payload cwd does not describe.
    """
    for index, word in enumerate(words):
        name = posixpath.basename(word)
        if name in _GREP_COMMANDS:
            return TOOL_GREP, index + 1, False
        if name in _RG_COMMANDS:
            return TOOL_RG, index + 1, False
        if name == TOOL_GIT:
            git_index = _running_git_index(words, index)
            if git_index is None:
                return None
            options = _git_global_options(words, git_index)
            relocated = any(
                word.partition("=")[0] in _GIT_RELOCATING_OPTIONS for word, _value in options
            )
            return TOOL_GIT, _git_options_end(words, git_index) + 1, relocated
    return None


def _git_options_end(words: list[str], git_index: int) -> int:
    """The index of the first word after the global options of the git at ``git_index``."""
    position = git_index + 1
    while position < len(words) and words[position].startswith("-"):
        position += 2 if words[position] in _GIT_OPTIONS_TAKING_VALUE else 1
    return position


def _running_git_index(words: list[str], start: int = 0) -> int | None:
    """The index of the ``git`` (from ``start`` on) whose subcommand is ``grep``, else None.

    A wrapper's value can be named ``git`` (``sudo -u git git -C .. grep``): that
    word is not the git that runs, so each ``git``-named word is tried in turn.
    """
    for index in range(start, len(words)):
        if posixpath.basename(words[index]) != TOOL_GIT:
            continue
        end = _git_options_end(words, index)
        if end < len(words) and words[end] == "grep":
            return index
    return None


def _git_global_options(words: list[str], git_index: int) -> list[tuple[str, str]]:
    """``(word, value)`` for each global option of the git at ``git_index``.

    ``word`` is the option as written (``--work-tree=x`` or ``-C``); ``value`` is
    its value, from after the ``=`` or from the next word.
    """
    options: list[tuple[str, str]] = []
    position = git_index + 1
    end = _git_options_end(words, git_index)
    while position < end:
        word = words[position]
        if word in _GIT_OPTIONS_TAKING_VALUE:
            options.append((word, words[position + 1] if position + 1 < len(words) else ""))
            position += 2
        else:
            _name, equals, value = word.partition("=")
            options.append((word, value if equals else ""))
            position += 1
    return options


def git_overrides_worktree(words: list[str]) -> bool:
    """Does a ``git ... grep`` in ``words`` override ``core.worktree`` (``-c``/``--config-env``)?

    Every global option is read, in any order: the override moves the tree git
    greps to one a configuration value names, which no ``-C`` describes. A
    relative ``core.worktree`` is resolved from the git dir, so ``..`` is the
    repository root wherever ``-C`` points.
    """
    git_index = _running_git_index(words)
    if git_index is None:
        return False
    return any(
        word.partition("=")[0] in _GIT_CONFIG_OPTIONS
        and value.partition("=")[0].lower() == _GIT_WORKTREE_KEY
        for word, value in _git_global_options(words, git_index)
    )


@dataclass(frozen=True)
class GitPlacement:
    """Where git's global options move a ``git ... grep`` (Plan 00618 S-1).

    ``directory`` is where git runs: the payload cwd moved by each literal ``-C``
    in turn, exactly as a ``cd`` to the same path moves it (None when a relative
    step has no absolute directory to start from, as for ``cd``). ``work_trees``
    are the literal ``--work-tree`` values, placed both where they stand and
    where git finally runs. ``foreign`` says the project's index does not
    describe what is read, so its tracked flags cannot narrow the read.
    ``unplaceable`` says where the search reads cannot be stated at all: a value
    needs an expansion, or ``--git-dir``/``core.worktree`` lets a configuration
    file choose the work tree. ``hidden`` narrows that to a ``-C`` directory
    no expansion the caller can see names: a ``~-``/``~N`` tilde, an ``xargs``
    replacement token. A caller that only warns on an expansion denies these.
    """

    directory: str | None
    work_trees: tuple[str, ...] = ()
    foreign: bool = False
    unplaceable: bool = False
    hidden: bool = False


_UNPLACEABLE_GIT: Final[GitPlacement] = GitPlacement(None, foreign=True, unplaceable=True)
_HIDDEN_GIT: Final[GitPlacement] = GitPlacement(None, foreign=True, unplaceable=True, hidden=True)
# The replacement token of `xargs -I R`/`-IR`/`--replace[=R]`/`-i[R]`, `{}` by default.
_XARGS_REPLACE_SHORT: Final[str] = "-I"
_XARGS_REPLACE_DEFAULTED: Final[tuple[str, ...]] = ("--replace", "-i")
_DEFAULT_REPLACE_TOKEN: Final[str] = "{}"
# A runner that substitutes into any word (`parallel`): no token can be ruled out.
_SUBSTITUTING_RUNNERS: Final[frozenset[str]] = frozenset({"parallel"})


def _replacement_tokens(words: list[str], git_index: int) -> list[str] | None:
    """The tokens a runner before ``git_index`` replaces in git's words; None: any word."""
    tokens: list[str] = []
    for index, word in enumerate(words[:git_index]):
        name = posixpath.basename(word)
        if name in _SUBSTITUTING_RUNNERS:
            return None
        if name != _XARGS:
            continue
        options = words[index + 1 : git_index]
        for position, option in enumerate(options):
            if option == _XARGS_REPLACE_SHORT and position + 1 < len(options):
                tokens.append(options[position + 1])
            elif option.startswith(_XARGS_REPLACE_SHORT) and option != _XARGS_REPLACE_SHORT:
                tokens.append(option[len(_XARGS_REPLACE_SHORT) :])
            elif option.startswith(_XARGS_REPLACE_DEFAULTED):
                prefix = next(p for p in _XARGS_REPLACE_DEFAULTED if option.startswith(p))
                tokens.append(option[len(prefix) :].removeprefix("=") or _DEFAULT_REPLACE_TOKEN)
    return tokens


def git_placement(words: list[str], cwd: str | None) -> GitPlacement:
    """Read the global options of the ``git`` that runs ``grep`` in ``words`` from ``cwd``."""
    git_index = _running_git_index(words)
    if git_index is None:
        return GitPlacement(cwd)
    if git_overrides_worktree(words):
        return _UNPLACEABLE_GIT
    tokens = _replacement_tokens(words, git_index)
    here = cwd
    work_trees: list[tuple[str, str | None]] = []
    for word, raw_value in _git_global_options(words, git_index):
        name = word.partition("=")[0]
        if name == _GIT_DIR:
            return _UNPLACEABLE_GIT
        if name not in (_GIT_DASH_C, _GIT_WORK_TREE):
            continue
        value = expand_tilde(raw_value)
        substituted = tokens is None or any(token and token in raw_value for token in tokens)
        if value is None or (substituted and name == _GIT_DASH_C):
            return _HIDDEN_GIT
        if _UNPLACEABLE_ROOT.search(value):
            return _UNPLACEABLE_GIT
        if name == _GIT_WORK_TREE:
            work_trees.append((value, here))
        elif value:
            # `git -C ''` is a no-op, as git documents.
            here = _place(value, here)
    placed: list[str] = []
    for value, standing in work_trees:
        for base in (standing, here):
            tree = _place(value, base)
            if tree is not None and tree not in placed:
                placed.append(tree)
    return GitPlacement(here, tuple(placed), foreign=bool(work_trees))


def git_search_directory(words: list[str], cwd: str | None) -> str | None:
    """The directory a ``git ... grep`` searches from, or None when it cannot be stated.

    None also for a search whose work tree is moved (``--work-tree``,
    ``--git-dir``, ``core.worktree``): the directory alone does not describe it.
    """
    placement = git_placement(words, cwd)
    if placement.unplaceable or placement.foreign:
        return None
    return placement.directory


def scan_options(
    arguments: list[str], *, tool: str, command: str = "", rg_config: bool = False
) -> SearchArguments:
    """Read options and operands of a grep-family invocation's arguments.

    ``command`` is the word that ran the search (``rg``, ``/usr/bin/rg``): the
    option grammar differs per tool (:mod:`grep_option_grammar`). The pattern
    operand is skipped only on positive proof. An option the grammar cannot
    place (an unknown name, an ambiguous abbreviation, an ``ug`` that reads its
    own config) keeps EVERY operand as a possible root, drops the exclusions, and
    leaves the default root possible whenever the unplaced options could have
    eaten all the operands: skipping a word on a guess hides a searched path.

    ``rg_config`` says the command names ``RIPGREP_CONFIG_PATH``: an ``rg`` then
    reads further options (a pattern among them) from a file, so it is uncertain.
    """
    chosen = grammar_for(command, git_grep=tool == TOOL_GIT, rg_config=rg_config)
    parsed = parse_arguments(chosen, arguments)
    scan = SearchArguments(recursive=tool != TOOL_GREP or parsed.recursive)
    scan.pattern_given = parsed.pattern_supplied
    scan.uncertain = parsed.uncertain
    for option, value in parsed.values:
        scan.take_value(option, value)
    operands = [arguments[position] for position in parsed.operands]
    if parsed.uncertain:
        scan.operands = operands
        scan.exclude_dirs, scan.excludes, scan.includes, scan.globs = [], [], [], []
        scan.default_root_possible = len(operands) <= 1 + parsed.maybe_consumed
        return scan
    scan.operands = operands if parsed.pattern_supplied else operands[1:]
    scan.default_root_possible = not scan.operands
    return scan


@dataclass(frozen=True)
class _Rules:
    """What a search tool leaves unread under its roots, by default and by option.

    ``negated_globs`` are ``rg -g '!glob'`` exclusions, kept only while EVERY
    glob given is negated: one positive glob could re-include what a negation
    removed, so none is tolerated.

    ``only_files`` are the name globs a file must match one of to be read at all
    (``grep --include=*.py``, ``rg -g '*.py'``); ``rg`` then reads a matching file even
    when it is hidden or ignored. Case is ignored, which only keeps more files read.

    ``listed_names`` are the name globs a listed path must match one of (``find -name``):
    a file is left out when neither it nor a folder above it matches, since a reader that
    is handed a matching folder may open all of it. ``tracked_only`` is a list git made of
    the files it tracks (``git ls-files``).
    """

    skip_hidden: bool = False
    honour_ignore: bool = False
    exclude_dirs: tuple[str, ...] = ()
    exclude_files: tuple[str, ...] = ()
    negated_globs: tuple[str, ...] = ()
    only_files: tuple[str, ...] = ()
    listed_names: tuple[str, ...] = ()
    tracked_only: bool = False

    def predicate(self, root: str) -> Callable[[str, bool], bool] | None:
        """The ``skip(path, is_dir)`` hook for a walk of ``root``, or None to read it all."""
        named = self.exclude_dirs or self.exclude_files or self.negated_globs or self.only_files
        if not (self.skip_hidden or named or self.listed_names):
            return None

        def skip(path: str, is_dir: bool) -> bool:
            name = posixpath.basename(path)
            if self.listed_names and not is_dir:
                parts = posixpath.relpath(path, root).lower().split("/")
                return not any(
                    fnmatch.fnmatchcase(part, glob) for part in parts for glob in self.listed_names
                )
            if self.only_files and not is_dir:
                lowered = name.lower()
                return not any(fnmatch.fnmatchcase(lowered, glob) for glob in self.only_files)
            if self.skip_hidden and name.startswith("."):
                return True
            names = self.exclude_dirs if is_dir else self.exclude_files
            if any(fnmatch.fnmatchcase(name, glob) for glob in names):
                return True
            relative = posixpath.relpath(path, root)
            return any(_glob_excludes(glob, relative, is_dir) for glob in self.negated_globs)

        return skip


_NO_RULES: Final[_Rules] = _Rules()


def _glob_excludes(glob: str, relative: str, is_dir: bool) -> bool:
    """Does a gitignore-style ``glob`` exclude the entry at ``relative``?

    A glob with no inner ``/`` matches an entry's name at any depth; one with a
    ``/`` is anchored at the root and matches component by component, so ``*``
    never crosses a separator. A trailing ``/**`` and a trailing ``/`` both
    name a directory, whose subtree goes with it when the walk prunes it.
    """
    if glob.endswith("/") and not is_dir:
        return False
    body = glob.removesuffix("/**").strip("/")
    if "/" not in body and not glob.startswith("/"):
        return fnmatch.fnmatchcase(posixpath.basename(relative), body)
    wanted = body.split("/")
    have = relative.split("/")
    return len(wanted) == len(have) and all(
        fnmatch.fnmatchcase(part, pattern) for part, pattern in zip(have, wanted, strict=True)
    )


def _only_files(globs: Sequence[str]) -> tuple[str, ...]:
    """``globs`` as the only file names read, or none when one of them is read some other way."""
    if not all(_PLAIN_NAME_GLOB.fullmatch(glob) for glob in globs):
        return ()
    return tuple(glob.lower() for glob in globs)


def _tool_rules(name: str, arguments: list[str], scan: SearchArguments) -> _Rules:
    """The rules of the grep-family tool ``name`` for these ``arguments``.

    ``rg`` and ``ag`` skip hidden entries and honour ignore files unless told
    not to; ``grep`` reads both. ``ack`` is left unrestricted: it reads
    dotfiles, and what it ignores is not modelled.
    """
    if name == "rg":
        level = sum(len(word) - 1 for word in arguments if re.fullmatch(r"-u+", word))
        hidden = level < 2 and "--hidden" not in arguments and "-." not in arguments
        ignore = level < 1 and not any(word.startswith("--no-ignore") for word in arguments)
        globs = scan.globs
        negated = (
            tuple(glob.removeprefix(_NEGATION) for glob in globs)
            if globs and all(glob.startswith(_NEGATION) for glob in globs)
            else ()
        )
        only = _only_files([glob for glob in globs if not glob.startswith(_NEGATION)])
        return _Rules(
            skip_hidden=hidden,
            honour_ignore=ignore and not only,
            negated_globs=negated,
            only_files=only,
        )
    if name == "ag":
        unrestricted = any(word in ("-u", "--unrestricted") for word in arguments)
        return _Rules(
            skip_hidden=not unrestricted and "--hidden" not in arguments,
            honour_ignore=not unrestricted
            and not any(word in ("-U", "--skip-vcs-ignores") for word in arguments),
        )
    if name in _GREP_COMMANDS:
        return _Rules(
            exclude_dirs=tuple(glob.rstrip("/") for glob in scan.exclude_dirs),
            exclude_files=tuple(scan.excludes),
            # Beside an --exclude, the order decides whether an unnamed file is read.
            only_files=(
                _only_files(scan.includes) if name in _INCLUDING_GREPS and not scan.excludes else ()
            ),
        )
    return _NO_RULES


@dataclass(frozen=True)
class Read:
    """One tree a search reads: a directory, which files the tool reads, and what it skips.

    ``view`` is ``TRACKED`` for ``git grep`` (the index), ``UNIGNORED`` for a
    tool that honours ignore files and ``ALL`` for one that reads everything;
    ``skip`` is the hook for hidden and excluded entries. A ``glob`` read is a glob
    ending in ``/``: ``root`` is the absolute pattern, and the directories it names
    are found in the protected-file index (:func:`protected_reached`), with the
    tool's ``rules`` deciding what each of them skips.
    """

    root: str
    view: TreeView = TreeView.ALL
    skip: Callable[[str, bool], bool] | None = None
    glob: bool = False
    rules: _Rules = field(default_factory=_Rules)
    default_expansion: bool = False
    #: The links below ``root`` the reader follows; ALL unless proven otherwise (Plan 00613).
    follows: LinkFollow = LinkFollow.ALL
    #: ``root`` is where a ``link/..`` root really points; outside the project nothing is indexed.
    physical: bool = False
    #: The ``mv`` that placed what this read passes, when where that leads could not be told
    #: and ``root`` only stands for it (GitHub #1072).
    led_by: str = ""


#: How long the whole recursive-read evaluation of one command may run, well under the
#: hook's own timeout: past it the command is denied, never left to run unjudged.
EVALUATION_DEADLINE_SECONDS: Final[float] = 0.5
#: The longest a token naming the statement that ran out of time is shown.
_TOKEN_PREVIEW: Final[int] = 60


@dataclass
class _Evaluation:
    """One :func:`search_reads` call's deadline, and the text it already split."""

    deadline: float
    #: Each text's statements, as :func:`command_segments` splits them.
    segments: dict[str, list[tuple[str, bool]]] = field(default_factory=dict)
    #: Each segment's command words (:func:`_command_words`), split once.
    words: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Each segment's shell words (:func:`_split_words`).
    split: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: The segments that cannot be split, and why.
    unsplittable: dict[str, ValueError] = field(default_factory=dict)

    def check_deadline(self, token: str) -> None:
        """Raise :class:`ReadRootDeadlineError` once the evaluation has run out of time."""
        if time.monotonic() > self.deadline:
            raise ReadRootDeadlineError(
                token.strip()[:_TOKEN_PREVIEW], "the command takes too long to judge"
            )

    def statements(self, text: str) -> list[tuple[str, bool]]:
        """:func:`command_segments` of ``text``, split once per evaluation."""
        found = self.segments.get(text)
        if found is None:
            found = self.segments[text] = command_segments(text)
        return found


#: The evaluation in progress: set by :func:`search_reads` for the duration of one call.
_evaluation: Final[contextvars.ContextVar[_Evaluation | None]] = contextvars.ContextVar(
    "_evaluation", default=None
)


def _check_any_deadline(token: str) -> None:
    """Check the deadline of the evaluation in progress, when there is one."""
    evaluation = _evaluation.get()
    if evaluation is not None:
        evaluation.check_deadline(token)


def _current_evaluation() -> _Evaluation:
    """The evaluation :func:`search_reads` started; a read judged outside one is a defect."""
    evaluation = _evaluation.get()
    if evaluation is None:
        raise RuntimeError("a recursive read was judged outside search_reads")
    return evaluation


@dataclass(frozen=True)
class HandedFolder:
    """What a script or program run is handed as an argument (GitHub #1082).

    ``program`` is where the command word may lie, empty or holding None when that is not
    known. ``reads`` are the trees ``word`` names, or None when it cannot be placed.
    ``moved`` says that the run starts in a directory nobody knows (GitHub #990), so a
    relative ``word`` may name another tree than ``reads``.
    """

    program: tuple[str | None, ...]
    word: str
    reads: tuple[Read, ...] | None
    moved: bool = False


@fails_closed
def search_reads(
    command: str,
    cwd: str | None,
    *,
    program_operands: bool = False,
    unplaced: list[str] | None = None,
    unplaced_reads: list[tuple[str, str]] | None = None,
    handed_folders: list[HandedFolder] | None = None,
) -> list[Read]:
    """Every tree a recursive search anywhere in ``command`` reads.

    Relative roots are placed from ``cwd``, moved by any literal ``cd`` that
    precedes the search; with no absolute directory to place them from they are
    left out (the hook always supplies one). A root only the running shell can
    place raises :class:`UncertainReadRootError`.

    With ``program_operands`` every path operand of a script or program run
    (:func:`_runs_a_program`) is read as a whole tree too (GitHub #911): the script's
    text is never read, so a directory it is handed may be searched. A program operand only
    the running shell can place is appended to ``unplaced`` when a list is given (GitHub
    #988), so the caller can warn on the doubt; with none it raises. With a list for
    ``unplaced_reads``, any root or statement that cannot be placed is appended to it, as
    its word and the reason, and the rest of the command is still read (GitHub #1075).
    With a list for ``handed_folders``, what a run is handed is appended to it instead
    of read (:class:`HandedFolder`, GitHub #1082).
    """
    reads_reset = _unplaced_reads.set(unplaced_reads)
    operands_reset = _program_operands_read.set(program_operands)
    unplaced_reset = _unplaced_program_operands.set(unplaced)
    folders_reset = _handed_folders.set(handed_folders)
    try:
        return _operand_bound_search_reads(command, cwd)
    finally:
        _unplaced_reads.reset(reads_reset)
        _handed_folders.reset(folders_reset)
        _unplaced_program_operands.reset(unplaced_reset)
        _program_operands_read.reset(operands_reset)


def _operand_bound_search_reads(command: str, cwd: str | None) -> list[Read]:
    """:func:`search_reads` once the program-operand choice is bound."""
    bases = (cwd,) if cwd is not None and posixpath.isabs(cwd) else ()
    evaluation_reset = _evaluation.set(
        _Evaluation(deadline=deadline_within(EVALUATION_DEADLINE_SECONDS))
    )
    reset = _rg_config_named.set(RG_CONFIG_ENV in command)
    git_reset = _git_environment_named.set(_GIT_STEERING_VARIABLE.search(command) is not None)
    follow_reset = _follow_steering_named.set(_FOLLOW_STEERING.search(command) is not None)
    pwd_reset = _unmoved_pwd.set(_hook_pwd(command, cwd))
    followed_reset = _pwd_followed.set(
        cwd is not None
        and _SHELL_SAFE_PATH.fullmatch(cwd) is not None
        and _PWD_REBINDERS.search(command) is None
    )
    home_reset = _home_rebound.set(_HOME_REBINDING.search(command) is not None)
    tracker = _SearchCwds(
        cdpath=CDPATH_VARIABLE in command,
        command=command,
        physical_possible=_PHYSICAL_STEERING.search(command) is not None,
        startup_environment=_STARTUP_ENVIRONMENT.search(command) is not None,
    )
    try:
        # One link scan for the command's many computed moves, even outside a guard's scope.
        with link_scan_scope():
            reads = list(dict.fromkeys(_reads(command, bases, 0, tracker)))
    finally:
        _home_rebound.reset(home_reset)
        _pwd_followed.reset(followed_reset)
        _unmoved_pwd.reset(pwd_reset)
        _follow_steering_named.reset(follow_reset)
        _git_environment_named.reset(git_reset)
        _rg_config_named.reset(reset)
        _evaluation.reset(evaluation_reset)
    if tracker.physical_places:
        reads = _marked_physical(reads, tracker.physical_places)
    if any(read.glob for read in reads):
        default_expansion = default_glob_semantics(command)
        reads = [
            replace(read, default_expansion=default_expansion) if read.glob else read
            for read in reads
        ]
    return reads


def _marked_physical(reads: list[Read], places: Sequence[str]) -> list[Read]:
    """``reads`` with each one at or below a physical landing place marked ``physical``.

    A move that followed a link may land outside the project, where the index lists
    nothing: such a read is judged as a ``link/..`` root is (:func:`protected_reached`).
    """
    return [
        (
            read
            if read.physical or not any(_at_or_below(read.root, place) for place in places)
            else replace(read, physical=True)
        )
        for read in reads
    ]


def _at_or_below(path: str, place: str) -> bool:
    return path == place or path.startswith(place.rstrip("/") + "/")


@fails_closed
def protected_reached(
    reads: Sequence[Read],
    index: ProtectedFileIndex,
    *,
    is_exempt: ExemptHook | None = None,
    on_stopped: Callable[[str], None] | None = None,
    on_fail_closed: Callable[[str], None] | None = None,
) -> tuple[str, str] | None:
    """``(pattern, searched root)`` when one of ``reads`` reaches a protected file in ``index``.

    ``is_exempt`` skips a protected file the caller confirmed safe to read. A read
    that follows links is also judged on what lies behind each link below its root
    (Plan 00613: a worktree's seeded links into the main checkout). A link walk that
    stops before judging every link is handed to ``on_stopped`` and the other reads
    are still judged (GitHub #952); with no ``on_stopped`` it fails closed. A raise while
    judging (a root holding a NUL byte) is a :class:`ResolutionFailedError`, which
    every caller denies: a read that could not be judged is never allowed. A link walk
    that fails closed for any other reason is handed to ``on_fail_closed`` with why.
    """
    reach = protected_reach(
        reads, index, is_exempt=is_exempt, on_stopped=on_stopped, on_fail_closed=on_fail_closed
    )
    return None if reach is None else (reach.pattern, reach.root)


@dataclass(frozen=True)
class Reach:
    """How a read reached a protected file: the pattern, the searched root, and the route.

    ``through_link`` is True when the file lies behind a link below the root, or the
    root stepped out of a link to a place the project's index never listed (#927).
    ``led_by`` names the statement whose link could not be followed: no file was found.
    """

    pattern: str
    root: str
    through_link: bool
    led_by: str = ""


def protected_reach(
    reads: Sequence[Read],
    index: ProtectedFileIndex,
    *,
    is_exempt: ExemptHook | None = None,
    on_stopped: Callable[[str], None] | None = None,
    on_fail_closed: Callable[[str], None] | None = None,
) -> Reach | None:
    """:func:`protected_reached`, saying also whether a link was followed to the file.

    A read that only stands for a link nobody could follow comes last, so a file that is
    really reached is the one named.
    """
    for read in sorted(reads, key=lambda each: bool(each.led_by)):
        if read.physical and _outside_project(read.root, index):
            # `link/..` stepped out of a link to a place the project's index never listed
            # (a worktree-root daemon, the main checkout): no file there is vouched for.
            if not index.patterns:
                return None
            return Reach(index.patterns[0], read.root, True, read.led_by)
        for searched in _directories_read(read, index):
            hit = index.find_under(
                searched.root, view=searched.view, skip=searched.skip, is_exempt=is_exempt
            )
            if hit is not None:
                return Reach(hit, searched.root, False)
        if read.follows is LinkFollow.NONE:
            continue
        root = _glob_literal_directory(read.root) if read.glob else read.root
        hit = reached_through_links(
            root,
            read.follows,
            index,
            is_exempt=is_exempt,
            on_stopped=on_stopped,
            on_fail_closed=on_fail_closed,
        )
        if hit is not None:
            return Reach(hit, root, True)
    return None


def _outside_project(path: str, index: ProtectedFileIndex) -> bool:
    """Does ``path`` lie outside the project ``index`` lists, however either is spelled?"""
    tops = {index.project_root, os.path.realpath(index.project_root)}
    return not any(path == top or path.startswith(top.rstrip("/") + "/") for top in tops)


def _glob_literal_directory(pattern: str) -> str:
    """The directory an absolute glob spells before its first wildcard component.

    Every link a recursive reader of the glob's matches can follow lies below it.
    """
    literal: list[str] = []
    for part in pattern.split("/"):
        if any(char in part for char in _GLOB_CHARACTERS):
            break
        literal.append(part)
    return "/".join(literal) or "/"


def _directories_read(read: Read, index: ProtectedFileIndex) -> list[Read]:
    """``read`` itself, or for a ``glob`` read the directories of ``index`` it names.

    A recursive reader searches each directory the glob expands to as it searches a
    literal directory, with or without a trailing ``/``; only those holding a
    protected file matter.
    """
    if not read.glob:
        return [read]
    return [
        Read(directory, view=read.view, skip=read.rules.predicate(directory))
        for directory in index.directories_matching(
            read.root, default_expansion=read.default_expansion
        )
    ]


# Nested wrappers (`bash -c "bash -c ..."`) end here rather than recursing for ever.
_MAX_WRAPPER_DEPTH: Final[int] = 4
_DIRECTORY_CHANGERS: Final[frozenset[str]] = frozenset({"cd", "pushd"})
#: How many directories a search is placed from before its later moves are not followed.
SEARCH_DIRECTORY_CAP: Final[int] = 64
#: Wrappers with an option that runs the wrapped command elsewhere.
_CHDIR_WRAPPERS: Final[frozenset[str]] = frozenset({"env", "sudo"})
_BUILTIN: Final[str] = "builtin"
_EXEC: Final[str] = "exec"
#: ``exec -a NAME``: the option whose value is the next word.
_EXEC_NAME_OPTION: Final[str] = "-a"
_GLOB_CHARACTERS: Final[frozenset[str]] = frozenset("*?[")
#: A redirection with its file glued on (``>/dev/null``, ``2>&1``), and one without (``2>``).
_REDIRECTION_WORD: Final[re.Pattern[str]] = re.compile(r"\d*(?:&>>?|>>?|<>?|>&|<&)\S+")
_BARE_REDIRECTION: Final[re.Pattern[str]] = re.compile(r"\d*(?:&>>?|>>?|<>?|>&|<&)")
#: The start of any redirection word, its operand attached or not (``<<<$'...'``, ``2>f``).
_REDIRECTION_START: Final[re.Pattern[str]] = re.compile(r"\d*(?:&>|[<>])")


#: A segment head that opens a subshell: a ``cd`` behind it ADDS a directory.
_SUBSHELL_HEAD: Final[re.Pattern[str]] = re.compile(r"\s*(?:[A-Za-z_][A-Za-z0-9_]*=)?(?:\$\(|`|\()")
#: A segment head bash reads past to the command name, in the current shell.
_RESERVED_HEAD: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:[{!]|if|then|else|elif|do|while|until|time)(?:\s+|$)"
)
#: The characters a segment's trailing run of closers is made of, besides whitespace.
_CLOSER_CHARACTERS: Final[frozenset[str]] = frozenset(")}`")


def _trailing_closers_start(segment: str) -> int:
    """Where the run of whitespace, ``)``, ``}`` and backticks ending ``segment`` starts.

    A backward scan, linear in the run: a regex anchored at the end would retry
    from every position of every whitespace run in the text. An escaped ``\\)`` ends the
    run: it is a word of the command (``find . \\( -name x \\)``) and closes nothing.
    """
    start = len(segment)
    while start and (segment[start - 1].isspace() or segment[start - 1] in _CLOSER_CHARACTERS):
        if segment[start - 1] == ")":
            slash = start - 2
            while slash >= 0 and segment[slash] == "\\":
                slash -= 1
            if (start - slash) % 2:
                break
        start -= 1
    return start


#: A function definition's head (``f()``, ``function f``, ``function f()``) before its body.
_FUNCTION_HEAD: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:function\s+[^\s(){}]+(?:\s*\(\s*\))?|[^\s(){}=$`'\"]+\s*\(\s*\))\s*(?=[{(])"
)
_QUOTED_SUBSTITUTION: Final[tuple[tuple[str, str], ...]] = (("$(", ")"), ("`", "`"))


def _unwrapped(segment: str) -> tuple[str, int, int]:
    """``segment`` without the group and keyword words around its command.

    Also how many subshells (``(``, ``$(``, a backtick) open before it and close
    after it. Review F1: ``(cd x``, ``{ cd x``, ``if cd x``, ``x=$(cd x`` and
    ``grep -r . l)`` are how a list split on its operators hands a wrapped
    command over.
    """
    opens = 0
    # Each head is matched where the last one ended, so the text is copied once.
    position = 0
    while True:
        opened = _SUBSHELL_HEAD.match(segment, position)
        if opened and opened.end() > position:
            position, opens = opened.end(), opens + 1
            continue
        defined = _FUNCTION_HEAD.match(segment, position)
        if defined and defined.end() > position:
            # `f() { grep -r x "$1"`: the body's command is judged where it is defined. The
            # body may never run, or run later: like a subshell, the directories it moves
            # to are ADDED to the ones before it when its `}` closes.
            position, opens = defined.end(), opens + 1
            continue
        reserved = _RESERVED_HEAD.match(segment, position)
        if not reserved or reserved.end() == position:
            break
        position = reserved.end()
    segment = segment[position:]
    start = _trailing_closers_start(segment)
    if start == len(segment):
        return segment, opens, 0
    kept, tail = segment[:start], segment[start:]
    unclosed = kept.count("{") - kept.count("}")
    if unclosed > 0 and "}" in tail:
        # The `}` of a `${NAME}` or `{a,b}` ending the segment is part of its last word:
        # as many as the kept text leaves open are given back to it, in one pass.
        given = 0
        cut = 0
        for position, char in enumerate(tail):
            if char == "}":
                given += 1
                cut = position + 1
                if given == unclosed:
                    break
        kept, tail = kept + tail[:cut], tail[cut:]
    # A `}` closes a function body (or a group, whose pop only widens the directories).
    return kept, opens, tail.count(")") + tail.count("`") + tail.count("}")


def _substitution_bodies(segment: str) -> list[str]:
    """The command text inside each outermost ``$( )`` or backtick pair of a segment.

    Each one is a command of its own (#1075). Where one cannot be placed, or stands in
    single quotes that another shell may still read, the widest text is read as well.
    """
    if not any(opener in segment for opener, _ in _QUOTED_SUBSTITUTION):
        return []
    try:
        spans = substitution_inner_spans(segment)
    except UnplaceableSubstitutionError:
        return _widest_substitution_bodies(segment)
    ticks = {edge for start, end in spans if segment[start - 1] == "`" for edge in (start - 1, end)}
    dollars = {start - 2 for start, _ in spans if segment.startswith("$(", start - 2)}
    bodies: list[str] = []
    past = 0
    for start, end in sorted(spans):
        if start >= past and (start - 1 in ticks or start - 2 in dollars):
            bodies.append(segment[start:end])
            past = end
    if ticks != _found_at(segment, "`") or dollars != _found_at(segment, "$("):
        bodies.extend(_widest_substitution_bodies(segment))
    return [body for body in dict.fromkeys(bodies) if " " in body]


def _found_at(text: str, mark: str) -> set[int]:
    """Every offset at which ``mark`` stands in ``text``."""
    return {found.start() for found in re.finditer(re.escape(mark), text)}


def _widest_substitution_bodies(segment: str) -> list[str]:
    """The text from the first opener to the last closer: too much where there are several."""
    bodies: list[str] = []
    for opener, closer in _QUOTED_SUBSTITUTION:
        start = segment.find(opener)
        end = segment.rfind(closer)
        if start != -1 and end > start + len(opener):
            body = segment[start + len(opener) : end]
            if " " in body:
                bodies.append(body)
    return bodies


class _Resolution(Enum):
    """How a directory change resolves a ``..`` that follows a link.

    LOGICAL steps out of the link's spelling (bash's default ``cd``), PHYSICAL out of
    its target (``cd -P``, ``set -P``, ``chdir``), BOTH when either may be true.
    """

    LOGICAL = "logical"
    PHYSICAL = "physical"
    BOTH = "both"


_CD: Final[str] = "cd"
_PUSHD: Final[str] = "pushd"
#: The ``pushd`` option bash accepts; any other (``-P``) fails, and the shell stays.
_PUSHD_NO_CHANGE: Final[str] = "-n"
_SET: Final[str] = "set"
_SHOPT: Final[str] = "shopt"
_ALIAS: Final[str] = "alias"
#: A ``-c`` body that may use its positional parameters: ``$0``..``$9``, ``$@``, ``$*``,
#: ``$#``, ``${1}``, an indirect ``${!i}``, a ``for NAME`` loop with no list (it walks
#: ``"$@"``), ``shift`` or ``getopts``.
_POSITIONAL: Final[re.Pattern[str]] = re.compile(
    r"\$(?:[0-9@*#]|\{\s*[0-9@*#!])|\bfor\s+\w+\s*(?:;|\n|do\b)|\b(?:shift|getopts)\b"
)
_PHYSICAL_OPTION: Final[str] = "physical"
_PHYSICAL_FLAG: Final[str] = "P"
_LOGICAL_FLAG: Final[str] = "L"
_SET_OPTION_NAME_FLAG: Final[str] = "o"
#: Words that may turn physical resolution on where no ``set`` word is read (a shell's own
#: ``-o physical``, an inherited SHELLOPTS): every move is then judged both ways.
_PHYSICAL_STEERING: Final[re.Pattern[str]] = re.compile(r"\bphysical\b|SHELLOPTS")
#: Variables naming a file a shell runs before a ``-c`` body (bash's, and sh's when interactive).
_STARTUP_ENVIRONMENT: Final[re.Pattern[str]] = re.compile(r"\b(?:BASH_)?ENV\b")
#: Option letters that make a shell interactive or a login shell, which reads startup files.
_SHELL_STARTUP_LETTERS: Final[frozenset[str]] = frozenset("il")
#: Option letters whose value is the next word (``-o name``, ``-O name``).
_SHELL_NAMED_OPTION_LETTERS: Final[frozenset[str]] = frozenset("oO")
_SHELL_NAMED_OPTION_SET: Final[str] = "o"
_SHELL_BODY_LETTER: Final[str] = "c"
#: Long options that make a shell read a startup file; the valued ones take the next word.
_SHELL_STARTUP_LONG: Final[frozenset[str]] = frozenset({"--login"})
_SHELL_STARTUP_VALUED_LONG: Final[frozenset[str]] = frozenset({"--rcfile", "--init-file"})
#: Shells that read a startup file (``.zshenv``) before every body, interactive or not.
_ALWAYS_STARTUP_SHELLS: Final[frozenset[str]] = frozenset({"zsh"})


@dataclass(frozen=True)
class _ShellBody:
    """The ``-c`` body a shell runs, and how its own options start that body.

    ``physical`` is True when the body starts with physical moves or may (``-P``,
    ``-o physical``, an option the reader cannot see), False when it starts logical
    (``+P``, ``+o physical``), None when the options say nothing. ``startup_files``
    says a startup file may run first, which can set any option or move anywhere.
    """

    text: str
    invocation: str
    physical: bool | None
    startup_files: bool
    #: The words after a ``-c`` body: ``$0``, ``$1``... inside it.
    arguments: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ShellOptions:
    """What a shell's own options say, read up to its first operand (at ``index``)."""

    physical: bool | None
    startup_files: bool
    takes_body: bool
    reads_stdin: bool
    index: int


def _shell_body(words: list[str]) -> _ShellBody | None:
    """The body ``words`` run when they are a ``bash``/``sh``/... ``-c`` call, else None.

    Options are read up to the first operand: ``c`` in any cluster (``-Pc``, ``-ec``)
    makes that operand the body. A ``-c`` past an operand is still read as the body,
    as before, because a body there is better judged than missed.
    """
    if posixpath.basename(words[0]) not in SHELL_NAMES:
        return None
    options = _shell_options(words)
    index = options.index
    if options.takes_body and index < len(words):
        body_index = index
    elif _SHELL_COMMAND_FLAG in words[1:-1]:
        body_index = words.index(_SHELL_COMMAND_FLAG, 1) + 1
    else:
        return None
    return _ShellBody(
        text=words[body_index],
        invocation=" ".join(words[:body_index]),
        physical=options.physical,
        startup_files=options.startup_files,
        arguments=tuple(words[body_index + 1 :]),
    )


def _shell_options(words: list[str]) -> _ShellOptions:
    """Read the options of the shell ``words`` run, up to its first operand."""
    head = posixpath.basename(words[0])
    physical: bool | None = None
    startup = head in _ALWAYS_STARTUP_SHELLS
    takes_body = False
    reads_stdin = False
    index = 1
    while index < len(words):
        word = words[index]
        if word in (_END_OF_OPTIONS, _LONE_DASH):
            index += 1
            break
        if _REDIRECTION_START.match(word):
            # `bash <<<$'...' -s`: a redirection, attached or spaced, is no option (nor an
            # unknown one for its `$`); the stdin reader collects it from every word.
            index += 2 if _takes_next_word(word) else 1
            continue
        if not takes_body and _EXPANSION_MARK.search(word):
            # Options only known at run time: any of them may be `-P` or `-i`.
            physical, startup = True, True
            index += 1
            continue
        if word.startswith(_LONG_OPTION_PREFIX):
            name, equals, _value = word.partition("=")
            startup = startup or name in _SHELL_STARTUP_LONG or name in _SHELL_STARTUP_VALUED_LONG
            index += 2 if name in _SHELL_STARTUP_VALUED_LONG and not equals else 1
            continue
        if len(word) < 2 or word[0] not in "-+":
            break
        on = word[0] == "-"
        index += 1
        for letter in word[1:]:
            if letter == _SHELL_BODY_LETTER:
                takes_body = takes_body or on
            elif letter == _SHELL_STDIN_LETTER:
                reads_stdin = reads_stdin or on
            elif letter == _PHYSICAL_FLAG:
                physical = on
            elif letter in _SHELL_STARTUP_LETTERS:
                startup = startup or on
            elif letter in _SHELL_NAMED_OPTION_LETTERS:
                name = words[index] if index < len(words) else ""
                index += 1
                if _EXPANSION_MARK.search(name):
                    physical = True
                elif letter == _SHELL_NAMED_OPTION_SET and name == _PHYSICAL_OPTION:
                    physical = on
    return _ShellOptions(physical, startup, takes_body, reads_stdin, index)


def _takes_next_word(word: str) -> bool:
    """Is ``word`` a redirection operator whose operand is the next word (``<<<``, ``2>``)?"""
    return word == _HERE_STRING or _BARE_REDIRECTION.fullmatch(word) is not None


_SHELL_STDIN_LETTER: Final[str] = "s"
_HERE_STRING: Final[str] = "<<<"
_HERE_STRING_WORD: Final[re.Pattern[str]] = re.compile(r"\d*<<<")
_HEREDOC: Final[str] = "<<"
_ECHO: Final[str] = "echo"
_PRINTF: Final[str] = "printf"
_CAT: Final[str] = "cat"
#: Producers whose operands ARE the text they write: a pipe from one hands it to the shell.
_ECHOING_PRODUCERS: Final[frozenset[str]] = frozenset({_ECHO, _PRINTF})
#: A leading ``echo`` option cluster (``-n``, ``-neE``): any other leading word is text.
_ECHO_OPTION_CLUSTER: Final[re.Pattern[str]] = re.compile(r"-[neE]+")
_ECHO_NO_NEWLINE: Final[str] = "n"
_ECHO_ESCAPES: Final[str] = "e"
#: The one printf format modelled with arguments: each argument written on its own line.
_PRINTF_LINE_FORMAT: Final[str] = "%s\\n"
#: The one escape modelled in a printf format with no directive.
_PRINTF_NEWLINE: Final[str] = "\\n"
#: ANSI-C or locale quoting: the splitter keeps its ``$`` and none of its escapes are decoded.
_DECODED_QUOTING: Final[re.Pattern[str]] = re.compile(r"\$['\"]")
#: Script operands that read the shell's own stdin: ``bash /dev/stdin <<< '...'``, and
#: the spellings of its descriptor 0.
_STDIN_SCRIPTS: Final[frozenset[str]] = frozenset(
    {
        "/dev/stdin",
        "/".join(("", "dev", "fd", "0")),
        "/".join(("", "proc", "self", "fd", "0")),
        "/".join(("", "proc", "thread-self", "fd", "0")),
    }
)
#: The producer recorded for a pipe a command group feeds: the text it writes is not
#: rebuilt, so a shell that runs it is denied.
_GROUPED_OUTPUT: Final[str] = "<command group>"
#: Compound-command closers: what such a command writes is a group's output.
_COMPOUND_CLOSERS: Final[frozenset[str]] = frozenset({"fi", "done", "esac"})
#: Commands that pass their stdin through to their stdout unchanged (with no file operand).
_PASS_THROUGH: Final[frozenset[str]] = frozenset({"cat", "tee"})


def _stdin_shell_body(words: list[str], producer: str | None, segment: str) -> _ShellBody | None:
    """The script text the command itself writes into a shell's stdin, judged like ``-c``.

    ``segment`` is the text ``words`` were split from. A here-string
    (``bash <<< '...'``) and a pipe from ``echo``/``printf`` of literal words
    carry their script in the command; one the outer shell expands first
    (``bash <<< "$X"``) is not known and is denied. A file redirected in
    (``bash < f``), a pipe from ``cat f`` or from any other command, and a
    script FILE operand are programs the command does not show: None, and no
    file is read. A heredoc's body is judged as part of the command.
    """
    head = posixpath.basename(words[0])
    # `source` or `.` of a stdin path (_STDIN_SCRIPTS) runs the stdin as a shell does.
    sourcing = head in _SOURCING
    if head not in SHELL_NAMES and not sourcing:
        return None
    options = _shell_options(words)
    if options.takes_body:
        return None
    here_strings: list[str] = []
    redirected: list[str] = []
    operands: list[str] = []
    # Redirections are read wherever they stand, before the options too (`bash <<<'x' -s`).
    index = 1
    while index < len(words):
        word = words[index]
        following = words[index + 1] if index + 1 < len(words) else ""
        if word == _HERE_STRING:
            here_strings.append(following)
            index += 2
            continue
        if word.startswith(_HERE_STRING):
            here_strings.append(word[len(_HERE_STRING) :])
        elif word == _INPUT_REDIRECT:
            redirected.append(following)
            index += 2
            continue
        elif word.startswith(_INPUT_REDIRECT) and not word.startswith((_HEREDOC, "<(", "<&", "<>")):
            redirected.append(word[1:])
        elif _BARE_REDIRECTION.fullmatch(word):
            index += 1
        elif not _REDIRECTION_WORD.fullmatch(word) and index >= options.index:
            operands.append(word)
        index += 1
    if operands and operands[0] in _STDIN_SCRIPTS:
        # The script operand is the shell's own stdin: the rest are its arguments.
        operands = []
    elif sourcing:
        # A sourced file is a program the command does not show.
        return None
    if operands and not options.reads_stdin:
        return None
    if here_strings:
        if _outer_shell_expands(segment):
            raise UncertainReadRootError(
                words[0], "a here-string the outer shell expands before a shell runs it"
            )
        text = "\n".join(here_strings)
    elif redirected or producer is None:
        return None
    else:
        literal = _literal_producer_text(producer)
        if literal is None:
            return None
        text = literal
    return _ShellBody(
        text=text,
        invocation=" ".join(words[: options.index]),
        physical=options.physical,
        startup_files=options.startup_files,
    )


def _literal_producer_text(producer: str) -> str | None:
    """The exact text ``producer`` writes, when it is script text the command carries.

    ``echo``/``printf`` of literal words, or ``cat`` of a here-string. None for
    any other command, or words only the running shell expands (another
    command's output gets main's verdict). Text the guard cannot rebuild exactly
    (ANSI-C or locale quoting, an escape, a printf format other than
    ``'%s\\n'`` or plain text with ``\\n``, ``echo -e``) raises
    :class:`UncertainReadRootError`: a shell runs it, and it cannot be judged.
    """
    if producer == _GROUPED_OUTPUT:
        raise UncertainReadRootError(producer, "a shell runs what a command group writes")
    words = _command_words(producer)
    head = posixpath.basename(words[0]) if words else ""
    arguments = words[1:]
    if head == _CAT:
        here_strings = _cat_here_strings(arguments)
        if here_strings is None:
            return None
        arguments = here_strings
    elif head not in _ECHOING_PRODUCERS:
        return None
    if _DECODED_QUOTING.search(producer):
        raise UncertainReadRootError(head, "script text written with $'...' or $\"...\" quoting")
    if _outer_shell_expands(producer):
        # A `$` or backtick inside single quotes is literal text the shell is handed; any
        # other one is expanded first, so the text the shell runs is not known.
        raise UncertainReadRootError(
            head, "script text the outer shell expands before a shell runs it"
        )
    if head == _CAT:
        return "".join(f"{text}\n" for text in arguments)
    text = _echo_text(arguments) if head == _ECHO else _printf_text(arguments)
    if text is None:
        raise UncertainReadRootError(head, "script text the guard cannot rebuild exactly")
    return text


def _outer_shell_expands(text: str) -> bool:
    """Does the shell running ``text`` expand a ``$`` or backtick in it before using it?

    One linear scan: a single-quoted or ANSI-C quoted span is skipped, as nothing
    in it is expanded. A ``$`` or backtick anywhere else counts, an escaped one too (it is
    literal, but counting it only denies more), and so does an unclosed quote.
    """
    index, length = 0, len(text)
    in_double = False
    while index < length:
        char = text[index]
        if not in_double and text.startswith("$'", index):
            # ANSI-C quoting expands nothing either; it is decoded where it is judged.
            decoded = _ansi_c_body(text, index + 2)
            if decoded is None:
                return True
            index = decoded[1]
            continue
        if char in _EXPANSION_CHARACTERS:
            return True
        if char == "\\":
            index += 2
            if text[index - 1 : index] in _EXPANSION_CHARACTERS:
                return True
            continue
        if char == '"':
            in_double = not in_double
        elif char == "'" and not in_double:
            close = text.find("'", index + 1)
            if close == -1:
                return True
            index = close
        index += 1
    return in_double


_EXPANSION_CHARACTERS: Final[frozenset[str]] = frozenset("$`")


#: The single-letter ANSI-C escapes bash decodes, and what each stands for.
_ANSI_C_LETTERS: Final[dict[str, str]] = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
#: ANSI-C escapes not decoded here (Unicode, control characters): the text is denied.
_ANSI_C_UNMODELLED: Final[frozenset[str]] = frozenset("uUc")
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")
_OCTAL_DIGITS: Final[frozenset[str]] = frozenset("01234567")


def _decoded_or_denied(segment: str) -> str:
    """``segment`` with each ``$'...'`` decoded (:func:`_ansi_c_decoded`); raise if it cannot be."""
    decoded = _ansi_c_decoded(segment)
    if decoded is None:
        raise UncertainReadRootError(
            segment.strip()[:_TOKEN_PREVIEW], "script text in quoting not decoded exactly"
        )
    return decoded


def _ansi_c_decoded(segment: str) -> str | None:
    """``segment`` with each ``$'...'`` replaced by a single-quoted word of its decoded text.

    One linear scan that follows quoting: ``$'`` is decoded only outside quotes.
    Locale quoting (``$"..."``) is read as double quotes, which it is with no message
    catalogue. None where the text cannot be decoded exactly: a Unicode or control
    escape, a NUL (bash cuts the word there), or an unclosed quote.
    """
    out: list[str] = []
    index, length = 0, len(segment)
    while index < length:
        char = segment[index]
        if char == "\\":
            out.append(segment[index : index + 2])
            index += 2
        elif char == "'" or char == '"':
            close = _quote_end(segment, index)
            if close is None:
                return None
            out.append(segment[index:close])
            index = close
        elif segment.startswith("$$", index):
            out.append("$$")  # the process id: what follows is quoted as usual
            index += 2
        elif segment.startswith('$"', index):
            index += 1  # a text no catalogue translates is the double-quoted one
        elif segment.startswith("$'", index):
            decoded = _ansi_c_body(segment, index + 2)
            if decoded is None:
                return None
            text, index = decoded
            out.append(shlex.quote(text))
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _ansi_c_body(segment: str, index: int) -> tuple[str, int] | None:
    """The decoded text of the ``$'`` body starting at ``index``, and where it ends."""
    text: list[str] = []
    length = len(segment)
    while index < length:
        char = segment[index]
        if char == "'":
            decoded = "".join(text)
            return None if "\0" in decoded else (decoded, index + 1)
        if char != "\\":
            text.append(char)
            index += 1
            continue
        letter = segment[index + 1 : index + 2]
        if not letter or letter in _ANSI_C_UNMODELLED:
            return None
        if letter in _ANSI_C_LETTERS:
            text.append(_ANSI_C_LETTERS[letter])
            index += 2
        elif letter == "x":
            end = index + 2
            while end < min(index + 4, length) and segment[end] in _HEX_DIGITS:
                end += 1
            if end == index + 2:
                text.append("\\x")
            else:
                text.append(_ascii_byte(int(segment[index + 2 : end], 16)))
            index = end
        elif letter in _OCTAL_DIGITS:
            end = index + 1
            while end < min(index + 4, length) and segment[end] in _OCTAL_DIGITS:
                end += 1
            text.append(_ascii_byte(int(segment[index + 1 : end], 8)))
            index = end
        else:
            # bash keeps an unknown escape as written.
            text.append(segment[index : index + 2])
            index += 2
    return None


#: The first byte value that is not ASCII: a lone such byte has no exact text form.
_FIRST_NON_ASCII: Final[int] = 0x80


def _ascii_byte(value: int) -> str:
    """The character an escaped byte stands for; NUL for a byte with no exact text form.

    A NUL makes the caller deny the text, as it does for a decoded NUL.
    """
    return chr(value) if value < _FIRST_NON_ASCII else "\0"


def _cat_here_strings(arguments: list[str]) -> list[str] | None:
    """The here-strings a ``cat`` with no file operand writes, else None."""
    here_strings: list[str] = []
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word == _HERE_STRING and index + 1 < len(arguments):
            here_strings.append(arguments[index + 1])
            index += 2
            continue
        if word.startswith(_HERE_STRING):
            here_strings.append(word[len(_HERE_STRING) :])
        elif word != "-":
            return None
        index += 1
    return here_strings or None


def _echo_text(arguments: list[str]) -> str | None:
    """What ``echo`` writes for ``arguments``; None where an escape may be interpreted."""
    newline = "\n"
    while arguments and _ECHO_OPTION_CLUSTER.fullmatch(arguments[0]):
        if _ECHO_ESCAPES in arguments[0]:
            return None
        if _ECHO_NO_NEWLINE in arguments[0]:
            newline = ""
        arguments = arguments[1:]
    if any("\\" in word for word in arguments):
        # Some shells' echo interprets escapes with no option: not exact.
        return None
    return " ".join(arguments) + newline


def _printf_text(arguments: list[str]) -> str | None:
    """What ``printf`` writes for the two modelled formats; None for any other."""
    if not arguments:
        return None
    form, rest = arguments[0], arguments[1:]
    if form == _PRINTF_LINE_FORMAT:
        return "".join(f"{word}\n" for word in rest or [""])
    if rest or form.startswith("-") or "%" in form or "\\" in form.replace(_PRINTF_NEWLINE, ""):
        return None
    return form.replace(_PRINTF_NEWLINE, "\n")


def _change_resolution(words: list[str], start: int, physical_possible: bool) -> _Resolution:
    """How the ``cd``/``pushd`` at ``words[start - 1]`` resolves its operand.

    ``cd``'s last ``-L``/``-P`` decides; with neither, the shell's mode does.
    """
    explicit = ""
    if posixpath.basename(words[start - 1]) == _CD:
        for word in words[start:]:
            if word == _END_OF_OPTIONS or word == "-" or not word.startswith("-"):
                break
            for letter in word[1:]:
                if letter in (_PHYSICAL_FLAG, _LOGICAL_FLAG):
                    explicit = letter
    if explicit == _PHYSICAL_FLAG:
        return _Resolution.PHYSICAL
    if explicit == _LOGICAL_FLAG or not physical_possible:
        return _Resolution.LOGICAL
    return _Resolution.BOTH


def _pushd_refused(words: list[str], start: int) -> bool:
    """Does the ``pushd`` at ``words[start - 1]`` carry an option bash rejects, so stays put?"""
    if posixpath.basename(words[start - 1]) != _PUSHD:
        return False
    for word in words[start:]:
        if word == _END_OF_OPTIONS or not word.startswith("-") or word[1:].isdigit():
            return False
        if word != _PUSHD_NO_CHANGE:
            return True
    return False


#: A ``pushd``/``popd`` operand that names a place on the directory stack (``+1``, ``-0``).
_STACK_ENTRY: Final[re.Pattern[str]] = re.compile(r"[+-]\d+")


def _pushd_rotates(words: list[str]) -> bool:
    """Does the ``pushd`` ``words`` move to a directory-stack entry (no operand, ``+N``, ``-N``)?"""
    rest = [word for word in words[1:] if word not in (_PUSHD_NO_CHANGE, _END_OF_OPTIONS)]
    return not rest or _STACK_ENTRY.fullmatch(rest[0]) is not None


def _physical_after_set(arguments: list[str], physical_possible: bool) -> bool:
    """Whether a ``cd`` may resolve physically after ``set`` with ``arguments``.

    ``-P``/``-o physical`` turn it on; the first word that is not an option ends
    them. A word carrying an expansion may be ``-P``. ``+P``/``+o physical`` never
    turn it off: within one command the mode only turns on, because the ``set``
    may run in a subshell (``$(set +P)``, a pipe stage) or be skipped
    (``false && set +P``), and neither is visible here.
    """
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if _EXPANSION_ROOT.search(word):
            return True
        if word in (_END_OF_OPTIONS, "-") or not word.startswith(("-", "+")):
            break
        on = word.startswith("-")
        if on and _PHYSICAL_FLAG in word[1:]:
            physical_possible = True
        if _SET_OPTION_NAME_FLAG in word[1:]:
            index += 1
            name = arguments[index] if index < len(arguments) else ""
            if _EXPANSION_ROOT.search(name):
                return True
            if on and name == _PHYSICAL_OPTION:
                physical_possible = True
        index += 1
    return physical_possible


def _physical_after_shopt(arguments: list[str], physical_possible: bool) -> bool:
    """``shopt -o`` reaches ``set``'s options: naming ``physical`` (or an expansion) may set it."""
    if any(_EXPANSION_ROOT.search(word) or word == _PHYSICAL_OPTION for word in arguments):
        return True
    return physical_possible


#: The operand of `cd` that means the directory the shell was in before, and the tilde for it.
_PREVIOUS_DIRECTORY: Final[str] = "-"
_PREVIOUS_DIRECTORY_TILDE: Final[str] = "~-"


def _directory_change(
    words: list[str], start: int, current: tuple[str, ...], cwds: "_SearchCwds"
) -> tuple[str, ...]:
    """Where a ``cd``/``pushd`` at ``words[start - 1]`` leaves the search, from each of ``current``."""
    if _pushd_refused(words, start):
        return current
    operands = _operands(words[start:])
    if not operands and posixpath.basename(words[start - 1]) != _PUSHD:
        return cwds.moved(_TILDE, current)
    if not operands or operands[0] == _PREVIOUS_DIRECTORY:
        return cwds.unknown(" ".join(words), current)
    spelled = words[start:]
    while spelled and spelled[0].startswith("-"):
        spelled = spelled[1:]
    if toplevel_move_length(spelled, cwds.command) and current and not toplevel_relocated(current):
        # An ancestor of where the search is, each one kept.
        root = path_exclusion.resolve_project_root()
        above = (ancestor for base in current for ancestor in directory_ancestors(base, root))
        return tuple(dict.fromkeys(above))
    resolution = _change_resolution(words, start, cwds.physical_possible)
    return cwds.moved(operands[0], current, resolution)


_POPD: Final[str] = "popd"
# Words that open a group or negate before the command a segment runs: `( cd sub`, `{ cd sub`.
_GROUP_OPENERS: Final[frozenset[str]] = frozenset({"(", "{", "!"})


def shell_directory_after(words: list[str], current: str | None) -> str | None:
    """Where the shell is after the segment ``words``, starting from ``current``.

    A ``cd``/``pushd`` (also inside an opening ``(``/``{``) moves it; a ``popd``,
    or a move whose target cannot be placed, leaves it unknown (None). Leaving a
    subshell is not followed: a caller that also judges the payload cwd loses
    nothing by it.
    """
    start = 0
    while start < len(words) and words[start] in _GROUP_OPENERS:
        start += 1
    head = posixpath.basename(words[start]) if start < len(words) else ""
    if head == _POPD:
        return None
    if head in _DIRECTORY_CHANGERS:
        return _after_directory_change(words[start:], current)
    return current


def _after_directory_change(words: list[str], current: str | None) -> str | None:
    """The directory a ``cd``/``pushd`` leaves the command in; None when it cannot be told."""
    operands = [word for word in words[1:] if not word.startswith("-")]
    if not operands or operands[0] == "-":
        return None
    return _place(operands[0], current)


@dataclass(frozen=True)
class _MadeLink:
    """A link a statement of the command creates: where it leads, where it is placed.

    ``destinations`` is None when the place cannot be told, so any later reader
    may pass through it. ``origin`` is the creating statement's own words.
    """

    sources: tuple[str, ...]
    destinations: tuple[str, ...] | None
    origin: tuple[str, ...]

    @property
    def moved(self) -> bool:
        """Did an ``mv`` place it, rather than a command that makes a new link?"""
        return posixpath.basename(self.origin[0]) == _MOVE


@dataclass
class _SearchCwds:
    """What the statements before a search changed about where and how it reads."""

    # The directories passed SEARCH_DIRECTORY_CAP: later moves are not followed.
    overflowed: bool = False
    # The command names CDPATH: a relative cd may land in any directory it lists.
    cdpath: bool = False
    # The whole command, for what a move's spelling depends on (git's top level).
    command: str = ""
    # Links earlier statements of the command create: the filesystem the hook sees lacks them.
    made_links: list[_MadeLink] = field(default_factory=list)
    # Where earlier statements may have put a link nothing records; None: anywhere (#1072).
    written: list[tuple[str, ...] | None] = field(default_factory=list)
    # A `cd` may resolve physically (`set -P`, or a mode the hook cannot rule out).
    physical_possible: bool = False
    # Where a physical move landed apart from the lexical place: a read below one is physical.
    physical_places: list[str] = field(default_factory=list)
    # The command names BASH_ENV or ENV: a nested shell may run a startup file before its body.
    startup_environment: bool = False
    # Aliases an earlier statement defined: a later command word may run one.
    aliases: dict[str, str] = field(default_factory=dict)
    # An earlier statement may have made git track any file (a script, a commit's hook).
    may_track_any: bool = False
    # What git tracks after the `git add` of the statements before: a plain one leaves out
    # the files git ignores.
    tracked: TreeView = TreeView.TRACKED
    # A statement before may have changed what git ignores (`rm .gitignore`).
    ignore_rules_changed: bool = False
    # The segment piping into the one being judged: a shell reading stdin runs its output.
    producer: str | None = None
    # The word of a move no walk can place (`popd`, `pushd +1`, a `cd` under CDPATH or to
    # an unknown variable, a `~` after HOME is reassigned): a later reader is a doubt naming it.
    unplaceable: str | None = None

    def unknown(self, move: str, current: tuple[str, ...]) -> tuple[str, ...]:
        """Note that only the running shell knows where ``move`` leads (GitHub #1075).

        A later reader of a relative root is a doubt naming ``move``, never a read of a
        place that stands in for it.
        """
        self.unplaceable = move
        return current

    def moved(
        self,
        target: str,
        current: tuple[str, ...],
        resolution: _Resolution = _Resolution.LOGICAL,
    ) -> tuple[str, ...]:
        """Where a move to ``target`` leaves the search, from each of ``current``."""
        outside = place_outside_project(target, self.command)
        if outside:
            # Plan 00623: ~, $HOME or $TMPDIR outside the project is placed there. A move
            # to what is not a directory fails, and leaves the search where it was.
            stays = not all(path_is_dir(place, unreadable_means=False) for place in outside)
            return tuple(dict.fromkeys((*outside, *(current if stays else ()))))
        if any(opener in target for opener in EXTGLOB_OPENERS):
            # Review 614c N3: an extended glob names no directory this walk can list.
            return self.unknown(target, current)
        if self.cdpath and not posixpath.isabs(target):
            # Review 614c N3: bash may find a relative operand under a CDPATH entry instead,
            # anywhere CDPATH names: no walk lists those places, so a later reader is a doubt.
            return self.unknown(target, self._moved(target, current, resolution))
        return self._moved(target, current, resolution)

    def _moved(
        self, target: str, current: tuple[str, ...], resolution: _Resolution
    ) -> tuple[str, ...]:
        bases: tuple[str | None, ...] = current or (None,)
        if any(char in _GLOB_CHARACTERS for char in target):
            return self._globbed(target, bases)
        placed = [
            (base, path) for base in bases for path in self._placements(target, base, resolution)
        ]
        result = tuple(dict.fromkeys(path for _base, path in placed if path is not None))
        if not result:
            return self.unknown(target, current)
        # A cd to what is not a directory fails, and a command after `;` or `||`
        # then runs where the shell already was (review 614b): that place stays.
        stayed = [
            base
            for base, path in placed
            if base is not None and (path is None or not path_is_dir(path, unreadable_means=False))
        ]
        return tuple(dict.fromkeys((*result, *stayed)))

    def _placements(
        self, target: str, base: str | None, resolution: _Resolution
    ) -> tuple[str | None, ...]:
        """Where a move to ``target`` from ``base`` lands under ``resolution``.

        A logical move whose place is no directory falls back to the physical path, as
        bash's ``cd`` does, so ``link/../name`` may land beside the link's target. Only a
        ``..`` makes the two differ, and only then is the filesystem asked.
        """
        logical = _place(target, base)
        if resolution is _Resolution.LOGICAL and (
            _PARENT not in target.split("/")
            or (logical is not None and path_is_dir(logical, unreadable_means=False))
        ):
            return (logical,)
        physical = _physical_place(target, base)
        if physical is not None and physical != logical:
            self.physical_places.append(physical)
        if resolution is _Resolution.PHYSICAL:
            return (physical,)
        return (logical, physical)

    def _globbed(self, target: str, bases: tuple[str | None, ...]) -> tuple[str, ...]:
        """The directories a globbed ``cd`` target matches from each base, as bash expands it.

        Bash expands the glob physically, so a ``..`` after a link also lists the
        directories beside the link's target: those are added to the lexical answer.
        """
        stayed = tuple(base for base in bases if base is not None)
        beside_targets = self._physical_glob_matches(target, bases)
        if beside_targets is None:
            return self.unknown(target, stayed)
        return tuple(dict.fromkeys((*self._lexical_globbed(target, bases), *beside_targets)))

    def _physical_glob_matches(
        self, target: str, bases: tuple[str | None, ...]
    ) -> tuple[str, ...] | None:
        """The directories a glob after ``link/..`` matches beside each target; None: unplaceable."""
        matched: dict[str, None] = {}
        for base in bases:
            anchored = _anchored(target, base, _EXPANSION_ROOT)
            if anchored is None or _PARENT not in anchored.split("/"):
                continue
            if _parent_follows_wildcard(anchored):
                return None
            physical = _physical_glob(anchored)
            if physical is None:
                continue
            found = expand_directory_glob("/", physical)
            if not found.complete:
                return None
            matched.update(dict.fromkeys(found.value))
        self.physical_places.extend(matched)
        return tuple(matched)

    def _lexical_globbed(self, target: str, bases: tuple[str | None, ...]) -> tuple[str, ...]:
        stayed = tuple(base for base in bases if base is not None)
        matched: dict[str, None] = {}
        for base in bases:
            placed = _place(target, base, unplaceable=_EXPANSION_ROOT)
            if placed is None:
                continue
            found = expand_directory_glob("/", placed)
            if found.complete:
                matched.update(dict.fromkeys(found.value))
            if not found.complete or len(matched) > LINK_DIRECTORY_CAP:
                # Too wide to follow (reviews 614b, 614c X1).
                return self.unknown(target, stayed)
        if not matched:
            # An earlier statement may make the directory it will match.
            return self.unknown(target, stayed)
        if len(matched) == len(bases) == 1:
            return tuple(matched)
        # The cd may still fail (several matches are too many arguments): the base stays too.
        return tuple(dict.fromkeys((*matched, *stayed)))


#: A loop whose own condition is the statement: what stands in its body runs before it again.
_LOOP_HEAD: Final[re.Pattern[str]] = re.compile(r"\s*(?:while|until)\s")
#: A statement that is one comment and nothing else: no newline, so no code after it.
_COMMENT_LINE: Final[re.Pattern[str]] = re.compile(r"[ \t]*(?:#[^\n]*)?")


def _reads(command: str, cwds: tuple[str, ...], depth: int, tracker: _SearchCwds) -> Iterator[Read]:
    """Every tree a search anywhere in ``command`` reads, from each of ``cwds``.

    A ``cd`` REPLACES the directories, inside a subshell (``(``, ``$(``, a
    backtick) as at the top level. When a subshell closes, the directories it
    left are ADDED to those it started from rather than dropped: the list is
    split on its operators, so which closer ends which group is a guess, and
    a wrong guess must over-approximate (``(cd a && true); cd b && cat l``).
    """
    if depth > _MAX_WRAPPER_DEPTH:
        # N664 (Plan 00623): a body past the limit is not walked, so one that could
        # read a tree is unknown, never "no read"; a harmless body still ends here.
        if _could_read(command):
            raise IncompleteScanError("a search is nested deeper than the walk follows")
        return
    feeder: tuple[str, ...] | None = None
    listed_so_far: dict[str, None] = {}
    current = cwds
    saved: list[tuple[str, ...]] = []
    # The resolution mode each open subshell started with: a `set +P` inside one ends there.
    saved_modes: list[bool] = []
    lifted = _lifted_process_substitutions(command)
    command = lifted.command
    for body in lifted.bodies:
        # Each `<( )`/`>( )` runs its own command, from where the shell is: judged as one.
        yield from _reads(body, current, depth + 1, tracker)
    for consumer, body in lifted.run:
        yield from _sourced_group_reads(consumer, body, current, depth, tracker)
    previous: str | None = None
    # What wrote the previous segment's stdin, for a stage that passes it on unchanged.
    previous_source: str | None = None
    evaluation = _current_evaluation()
    statements = evaluation.statements(command)
    for position, (raw, piped_in) in enumerate(statements):
        evaluation.check_deadline(raw)
        if _COMMENT_LINE.fullmatch(raw):
            # A whole-line comment (a script's are most of its lines) runs nothing.
            continue
        for body in _substitution_bodies(raw):
            yield from _reads(body, current, depth + 1, tracker)
        segment, opens, closes = _unwrapped(raw)
        saved.extend([current] * opens)
        saved_modes.extend([tracker.physical_possible] * opens)
        fed_by = feeder if piped_in else None
        if fed_by is not None and _takes_another_input(statements, position):
            fed_by = None
        source = _stdin_source(previous, previous_source) if piped_in else None
        # The segment as written is judged too: unwrapping is a guess that can
        # misread one (`FOO=$(true) grep -r x .`, `grep -r x a\(1\)`), and it
        # may only ever add reads.
        for judged in dict.fromkeys((raw, segment)):
            tracker.producer = source
            yield from _segment_reads(judged, piped_in, fed_by, current, depth, tracker)
        previous_source = source
        ends_group = _ends_a_group(segment, opens, closes)
        previous = _GROUPED_OUTPUT if ends_group else segment
        feeder, current = _segment_state(segment, fed_by, current, tracker)
        _note_added_files(_command_words(segment), raw, tracker)
        listed_so_far.update(dict.fromkeys(feeder or ()))
        if ends_group and feeder is not None:
            # `(find a; find b) | xargs cat`: a group hands on what each of its statements lists.
            # `(cat list; echo a)`: a typed path does not say what stands beside it.
            typed = isinstance(feeder, _Listed) and feeder.typed
            feeder = None if typed else tuple(listed_so_far)
        if len(current) > SEARCH_DIRECTORY_CAP:
            # Each failed `cd` keeps its base beside its target, so the set can double
            # per `cd`. Past the cap no later move is followed, and a later reader of a
            # relative root is a doubt.
            tracker.overflowed = True
            current = tracker.unknown(segment.strip(), current[:SEARCH_DIRECTORY_CAP])
        for _ in range(min(closes, len(saved))):
            current = tuple(dict.fromkeys((*saved.pop(), *current)))
            # As for the directories, which closer ends which group is a guess: a mode
            # either side of it may hold, so a physical one is kept.
            tracker.physical_possible = saved_modes.pop() or tracker.physical_possible


#: One quoted text, escaped character, input redirect or parenthesis of a statement. A redirect
#: of another descriptor (``3<f``) is found first, so that it is not taken for one of stdin.
#: ``\'`` does not end a ``$'…'``; in ``$$'…'`` the quote is a plain one behind ``$$``.
_SHELL_SIGNS: Final[re.Pattern[str]] = re.compile(
    r"\\.|\$\$|\$'(?:[^'\\]|\\.)*'|'[^']*'|"
    r"\"(?:[^\"\\]|\\.)*\"|(?<!\S)0*[1-9]\d*<|(?P<input><(?!\())|(?P<paren>[()])",
    re.DOTALL,
)
_GROUP_HEAD: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:!\s+|(?:then|do|else|elif)\s+)*"
    r"(?P<opener>\(|(?:\{|if|while|until|for|select|case)(?=\s|$))"
)
_GROUP_CLOSERS: Final[dict[str, str]] = {
    "{": "}",
    "if": "fi",
    "case": "esac",
    **dict.fromkeys(("while", "until", "for", "select"), "done"),
}


def _takes_another_input(statements: Sequence[tuple[str, bool]], position: int) -> bool:
    """Does the statement at ``position``, or a group it opens, read a redirect, not the pipe?"""
    text = statements[position][0]
    return _redirects_input(text) or any(
        _redirects_input(_group_end(statements, position, opener))
        for opener in dict.fromkeys(_opened_groups(text))
    )


def _redirects_input(text: str) -> bool:
    return "<" in text and any(sign["input"] for sign in _SHELL_SIGNS.finditer(text))


def _opened_groups(text: str) -> list[str]:
    """The groups and compound commands ``text`` starts with, outermost first."""
    openers: list[str] = []
    opened = _GROUP_HEAD.match(text)
    while opened is not None:
        openers.append(opened["opener"])
        opened = _GROUP_HEAD.match(text, opened.end())
    return openers


def _group_end(statements: Sequence[tuple[str, bool]], position: int, opener: str) -> str:
    """Every statement that closes an ``opener``, up to the one that closes all of them."""
    closer = _GROUP_CLOSERS.get(opener)
    evaluation = _current_evaluation()
    ends: list[str] = []
    depth = 0
    for text, _piped in statements[position:]:
        evaluation.check_deadline(text)
        if closer is None:
            parens = [sign["paren"] for sign in _SHELL_SIGNS.finditer(text) if sign["paren"]]
            closed = parens.count(")")
            depth += len(parens) - 2 * closed
        else:
            depth += sum(_GROUP_CLOSERS.get(head) == closer for head in _opened_groups(text))
            closed = int(re.match(rf"\s*{closer}(?![\w-])", text) is not None)
            depth -= closed
        if closed:
            ends.append(text)
        if depth <= 0:
            break
    return "\n".join(ends)


def _note_added_files(words: list[str], raw: str, tracker: _SearchCwds) -> None:
    """Note in ``tracker`` which files git may track once the statement ``words`` has run."""
    if words and posixpath.basename(words[0]) == _XARGS:
        # Bare, it echoes what it is handed.
        words = _xargs_command(words) or [_ECHO]
    tracker.ignore_rules_changed |= changes_ignore_rules(words, raw)
    if keeps_tracked_files(words, raw):
        return
    forced = git_adds_files(words)
    if forced is None:
        tracker.may_track_any = True
        return
    if forced or tracker.ignore_rules_changed:
        tracker.tracked = TreeView.ALL
    elif tracker.tracked is TreeView.TRACKED:
        tracker.tracked = TreeView.UNIGNORED
    if _LOOP_HEAD.match(raw):
        tracker.may_track_any = True


def _ends_a_group(segment: str, opens: int, closes: int) -> bool:
    """Does the segment close a group or compound command opened in an earlier statement?

    ``{ echo a; echo b; } | bash`` pipes the whole group's output, which no single
    statement's text describes.
    """
    if closes > opens:
        return True
    words = _command_words(segment)
    return bool(words) and words[0] in _COMPOUND_CLOSERS


def _stdin_source(previous: str | None, previous_source: str | None) -> str | None:
    """The command whose output a piped segment reads: ``previous``, or what fed it.

    A ``cat`` or ``tee`` stage passes its own stdin on unchanged, so the text
    ``echo '...' | cat | bash`` hands the shell is what ``echo`` wrote.
    """
    if previous is None or previous_source is None or previous == _GROUPED_OUTPUT:
        return previous
    words = _command_words(previous)
    if not words or posixpath.basename(words[0]) not in _PASS_THROUGH:
        return previous
    if posixpath.basename(words[0]) == _CAT and any(not word.startswith("-") for word in words[1:]):
        # `cat f` writes the file, not its stdin; `cat <<< '...'` is a producer of its own.
        return previous
    return previous_source


def _plain_statements(text: str) -> list[str] | None:
    """The statements of ``text`` when none holds an expansion, a group or a pipe; else None."""
    if _EXPANSION_MARK.search(text) or any(char in text for char in "(){}|&"):
        return None
    return [statement for statement, _piped in command_segments(text)]


def _segment_state(
    segment: str, fed_by: tuple[str, ...] | None, current: tuple[str, ...], tracker: _SearchCwds
) -> tuple[tuple[str, ...] | None, tuple[str, ...]]:
    """The roots a segment feeds the next one, and the directories it leaves the command in.

    A stage that lists no files passes the producer's roots on
    (``find d | sort | xargs cat``).
    """
    if _DECODED_QUOTING.search(segment):
        segment = _ansi_c_decoded(segment) or segment
    words = _command_words(segment)
    if not words:
        return fed_by, current
    head = posixpath.basename(words[0])
    if head == _POPD or (head == _PUSHD and _pushd_rotates(words)):
        # The directory stack is not tracked: where `popd`/`pushd +N` lands is unplaceable.
        _unmoved_pwd.set(None)
        tracker.unplaceable = " ".join(words)
        return fed_by, current
    if head in _DIRECTORY_CHANGERS:
        # The shell may have moved: a later `$PWD` may differ from the hook cwd.
        _unmoved_pwd.set(None)
        words = [words[0], *(_settled_tilde(word) for word in words[1:])]
        operands = _operands(words[1:])
        if tracker.overflowed:
            # The move is not followed: a later reader is a doubt already.
            return fed_by, current
        if operands and (
            operands[0] == _PREVIOUS_DIRECTORY
            or unknown_tilde(operands[0])
            or operands[0].partition("/")[0] == _PREVIOUS_DIRECTORY_TILDE
            or (_home_tilde(operands[0]) and _home_rebound.get())
        ):
            # The previous directory is known to the running shell only, as `$D` is.
            tracker.unplaceable = operands[0]
        elif (
            operands and posixpath.isabs(operands[0]) and not _UNPLACEABLE_ROOT.search(operands[0])
        ):
            # A literal absolute move places the shell again, whatever came before it.
            tracker.unplaceable = None
        return fed_by, _directory_change(words, 1, current, tracker)
    if head == _EVAL:
        for statement in _plain_statements(_evaluated_once(words[1:])) or ():
            _fed, current = _segment_state(statement, None, current, tracker)
        return fed_by, current
    if head == _ALIAS:
        for word in words[1:]:
            name, equals, value = word.partition("=")
            if equals:
                tracker.aliases[name] = value
    if head == _SET:
        tracker.physical_possible = _physical_after_set(words[1:], tracker.physical_possible)
    elif head == _SHOPT:
        tracker.physical_possible = _physical_after_shopt(words[1:], tracker.physical_possible)
    if head in _FIND_COMMANDS:
        return _find_lists(words), current
    listed = _listed_roots(words)
    if isinstance(listed, _Listed) and any(
        word.partition("=")[0] in RELOCATING_VARIABLES
        for word in _leading_assignments(segment, words)
    ):
        # Another repository's list: what this one tracks does not say what is in it.
        listed = tuple(listed)
    if isinstance(listed, _Listed) and listed.rules.tracked_only:
        # The index as it is now does not say what it will list when the command gets there.
        listed = _Listed(listed, _rules_of_tracked(listed.rules, tracker))
    if listed is None:
        listed = _typed_paths(words, segment) or _ls_lists(words, current)
    if listed is None and isinstance(fed_by, _Listed) and not _keeps_lines(words):
        if fed_by.typed:
            # `echo src/a.py | cut -c 5-`: a changed text may name any file.
            return None, current
        # The stage may change what it hands on: the roots stand, the names do not.
        listed = tuple(fed_by)
    return listed or fed_by, current


def _rules_of_tracked(rules: _Rules, tracker: _SearchCwds) -> _Rules:
    """``rules`` of a list of tracked files, made after the statements ``tracker`` has seen."""
    if not tracker.may_track_any and tracker.tracked is TreeView.TRACKED:
        return rules
    unignored = not tracker.may_track_any and tracker.tracked is TreeView.UNIGNORED
    return replace(rules, tracked_only=False, honour_ignore=unignored)


def runs_a_program(words: list[str]) -> bool:
    """Does this command's word list run a script or program the hook never reads (#911)?

    The give-up re-check (:mod:`lexical_reach`) shares this rule so it never judges a
    run the full evaluation leaves alone (GitHub #994 review).
    """
    return bool(words) and _runs_a_program(words, posixpath.basename(words[0]))


def _runs_a_program(words: list[str], head: str) -> bool:
    """Does the command run a script or program whose text the hook never reads (#911)?

    A path-qualified command word (``./x.sh``, ``tools/x``, ``/opt/x``), ``source``/``.``,
    or an interpreter handed a script file rather than only a ``-c`` body or a module.
    A launcher (``uv run``, ``npx``) is judged by what it launches: a script file, or one
    of the forms above. ``awk -f PROGRAM`` and ``make -C DIRECTORY`` run a file too (#935).
    """
    if not words:
        return False
    if posixpath.sep in words[0] or head in _SOURCING:
        return True
    launched = _launched_words(words, head)
    if launched:
        program = posixpath.basename(launched[0])
        return bool(_SCRIPT_FILE.fullmatch(program)) or _runs_a_program(launched, program)
    if head in _FILE_RUN_OPTIONS:
        options = _FILE_RUN_OPTIONS[head]
        return any(word.partition("=")[0] in options for word in _before_background(words[1:]))
    if not _SCRIPT_INTERPRETER.fullmatch(head):
        return False
    for word in _before_background(words[1:]):
        if not word.startswith("-"):
            return True  # the first operand is the script file
        if _is_inline_code_option(word, head):
            return False  # `bash -c BODY`, `python3 -c`, `node -e`: no script file
        if _PYTHON_HEAD.fullmatch(head) and _PYTHON_MODULE_FLAG.fullmatch(word):
            return False  # `python3 -m pytest tests/`: a module run, its operands are not scripts
    return False


#: Launchers of another command, with the subcommands that launch it (none: it always does).
_LAUNCHERS: Final[dict[str, frozenset[str]]] = {
    "uv": frozenset({"run"}),
    "poetry": frozenset({"run"}),
    "pipenv": frozenset({"run"}),
    "bundle": frozenset({"exec"}),
    "npm": frozenset({"exec", "x"}),
    "pnpm": frozenset({"exec", "dlx"}),
    "yarn": frozenset({"exec", "dlx"}),
    "npx": frozenset(),
    "bunx": frozenset(),
    "uvx": frozenset(),
}
#: Their options whose value is the next word.
_LAUNCHER_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"--with", "--with-editable", "--with-requirements", "--from", "--python", "--project"}
    | {"--directory", "--extra", "--group", "--package", "--env-file", "--index", "--filter"}
    | {"--dir", "-p", "-P", "-C", "-F"}
)
#: A script a launcher runs by its name alone.
_SCRIPT_FILE: Final[re.Pattern[str]] = re.compile(r".+\.(?:py|[cm]?[jt]s|sh|bash|rb|pl|php|lua)")
#: Options with which a command that is no interpreter runs a file the hook never reads.
_AWK_PROGRAM_FILE: Final[frozenset[str]] = frozenset({"-f", "--file"})
_MAKE_DIRECTORY: Final[frozenset[str]] = frozenset({"-C", "--directory"})
_FILE_RUN_OPTIONS: Final[dict[str, frozenset[str]]] = {
    **dict.fromkeys(("awk", "gawk", "mawk", "nawk"), _AWK_PROGRAM_FILE),
    **dict.fromkeys(("make", "gmake"), _MAKE_DIRECTORY),
}


def _launched_words(words: list[str], head: str) -> list[str]:
    """The command a launcher (``uv run tool.py d``) runs, or an empty list for no launcher."""
    verbs = _LAUNCHERS.get(head)
    if verbs is None:
        return []
    awaiting_verb = bool(verbs)
    skip = False
    for position, word in enumerate(words[1:], start=1):
        if skip or word.startswith("-"):
            skip = not skip and word in _LAUNCHER_VALUE_OPTIONS
        elif not awaiting_verb:
            return words[position:]
        elif word in verbs:
            awaiting_verb = False
        else:
            return []
    return []


#: Interpreter options whose value is program text to run, not a script file.
_INLINE_CODE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-c", "-e", "-E", "-r", "-p", "--eval", "--print", "--command", "-Command"}
)
#: Shells take `-c` inside a cluster of short options (`bash -lc`, `sh -ec`, `tcsh -fc`).
#: Every member must also match :data:`_SCRIPT_INTERPRETER` (a test holds the two together).
_SHELL_HEADS: Final[frozenset[str]] = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash", "csh", "tcsh", "fish"}
)
#: Python-family interpreters, whose `-m MODULE` runs a module rather than a script file.
_PYTHON_HEAD: Final[re.Pattern[str]] = re.compile(r"(?:python|pypy)[0-9.]*")
#: `-m`, alone or last in a cluster of short options (`-Im`), or with the module attached.
_PYTHON_MODULE_FLAG: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z]*m|-m\S+")
#: The background operator; the shell splitter leaves a lone `&` among a segment's words.
_BACKGROUND: Final[str] = "&"


def _is_inline_code_option(word: str, head: str) -> bool:
    """Is ``word`` an option that hands ``head`` program text rather than a script?

    A shell's only such option is ``-c``, alone or in a cluster (``-lc``); its ``-e``
    is errexit. Every other interpreter is judged by :data:`_INLINE_CODE_OPTIONS`.
    """
    if head in _SHELL_HEADS:
        return not word.startswith("--") and len(word) > 1 and "c" in word[1:]
    return word in _INLINE_CODE_OPTIONS


def _before_background(words: list[str]) -> list[str]:
    """``words`` up to an unquoted background ``&``, which ends the command it follows."""
    return words[: words.index(_BACKGROUND)] if _BACKGROUND in words else words


def _set_aside(doubt: UncertainReadRootError) -> None:
    """Keep ``doubt`` for the caller to warn on, or raise it where no list is bound for it."""
    unplaced = _unplaced_reads.get()
    if unplaced is None:
        raise doubt
    unplaced.append((doubt.token, str(doubt)))


def _segment_reads(
    segment: str,
    piped_in: bool,
    fed_by: tuple[str, ...] | None,
    current: tuple[str, ...],
    depth: int,
    tracker: _SearchCwds,
) -> Iterator[Read]:
    """The trees the one command of ``segment`` reads, from each of ``current``.

    With a list bound for them, what cannot be placed is set aside there, so the
    statements around it are still judged (GitHub #1075).
    """
    if _DECODED_QUOTING.search(segment):
        segment = _ansi_c_decoded(segment) or segment
    pieces = _process_substitution_pieces.set(_pieces_of_process_substitutions(segment))
    raw = _raw_segment.set(segment)
    try:
        yield from _command_reads(segment, piped_in, fed_by, current, depth, tracker)
    except (ReadRootDeadlineError, UncertainProgramOperandError):
        raise
    except UncertainReadRootError as exc:
        _set_aside(exc)
        log_and_continue(
            logger,
            exc,
            reason="the caller warns on what it was handed; the statements after it are still judged",
            level=logging.INFO,
        )
    finally:
        _raw_segment.reset(raw)
        _process_substitution_pieces.reset(pieces)


def _command_reads(
    segment: str,
    piped_in: bool,
    fed_by: tuple[str, ...] | None,
    current: tuple[str, ...],
    depth: int,
    tracker: _SearchCwds,
) -> Iterator[Read]:
    """:func:`_segment_reads` once the segment's process-substitution pieces are bound."""
    producer = tracker.producer
    words = _command_words(segment)
    if not words and _DECODED_QUOTING.search(segment):
        # `bash -c $'echo it\'s'`: the splitter cannot read an escaped quote in ANSI-C
        # text, so the segment is judged with each `$'...'` decoded, or denied.
        segment = _decoded_or_denied(segment)
        words = _command_words(segment)
    if not words or _shell_body(words) is None or operands_written([], segment) is None:
        # The statements of a plain `bash -c` body are noted one by one as they are judged.
        written = operands_written(words, segment)
        if written is None or (not words and not _only_assigns(segment)):
            tracker.written.append(None)
        elif written:
            tracker.written.append(_places(written, current))
    if not words:
        # `$(<file)` runs no command word and still reads its redirect (re-review R4).
        yield from _reads_through_made_links(words, segment, current, tracker)
        return
    here = current
    alias = tracker.aliases.get(words[0])
    if alias is not None:
        if _EXPANSION_MARK.search(alias):
            raise UncertainReadRootError(words[0], "an alias only the running shell can expand")
        # An alias defined earlier in the command may run in place of the command word.
        yield from _reads(f"{alias} {shlex.join(words[1:])}", here, depth + 1, tracker)
    assigned = _leading_assignments(segment, words)
    relocating_env = tuple(
        word for word in assigned if word.partition("=")[0] in RELOCATING_VARIABLES
    )
    # `env -C dir cmd` runs cmd in dir; the wrapper is peeled from `words`. The
    # segment already split cleanly into `words`, so this split cannot raise.
    raw_words = _past_command_prefix(_split_words(segment))
    wrapper = posixpath.basename(raw_words[0]) if raw_words else ""
    if wrapper in _CHDIR_WRAPPERS:
        _unmoved_pwd.set(None)
        for target in chdir_wrapper_targets(wrapper, raw_words, 1):
            # The wrapper calls chdir(2), which follows a link before a `..`.
            here = tracker.moved(target, here, _Resolution.BOTH)
        # The scan reads a `-C` of the wrapped command as the wrapper's too
        # (`env git -C d grep`), and git places its own `-C`: where the command
        # started stays a base, so a move read twice never loses the real one.
        here = tuple(dict.fromkeys((*here, *current)))
    yield from _substituted_list_reads(words, segment, here, tracker)
    head = posixpath.basename(words[0])
    if tracker.unplaceable is not None and head not in _DIRECTORY_CHANGERS:
        if _reads_files(words, head):
            _set_aside(
                UncertainReadRootError(
                    tracker.unplaceable, "a reader runs after a move the guard cannot place"
                )
            )
            # An absolute root does not depend on the move, so it is still judged.
            here = ()
    yield from _reads_through_made_links(words, segment, here, tracker)
    if _program_operands_read.get() and _runs_a_program(words, head):
        # GitHub #911: the run's operands may be searched by a script no one reads.
        # GitHub #988: a file the run's output is redirected to is written, never read.
        handed = _without_unread_redirections(_before_background(words[1:]))
        folders = _handed_folders.get()
        operands = path_operands(handed)
        if folders is None:
            for operand in operands:
                yield from _program_operand_reads(operand, here)
        else:
            moved = tracker.unplaceable is not None
            folders.extend(_handed_folder(words[0], word, here, moved) for word in operands)
    if head in _TAR_COMMANDS:
        # #933 review: a program tar runs is judged as the command it is.
        for program in _tar_program_values(words[1:]):
            yield from _reads(program, here, depth + 1, tracker)
    made = _made_link(words, here, segment, tracker)
    if made is not None and made not in tracker.made_links:
        tracker.made_links.append(made)
    fed = producer if piped_in else None
    body_flag = _shell_body(words)
    if body_flag is not None and _body_word_expands(segment, body_flag):
        substituted = _substituted_script(segment, body_flag.text, body_flag.invocation)
        if substituted is None or _DECODED_QUOTING.search(segment):
            # A decoded segment is split again below, which would lose the text found here.
            yield from _reads(body_flag.text, here, depth + 1, tracker)
            raise UncertainReadRootError(
                body_flag.invocation, "a -c body the outer shell expands before a shell runs it"
            )
        yield from _reads(substituted.producer, here, depth + 1, tracker)
        if substituted.text is None:
            # Another command's output is the body: main's verdict, unless words are
            # handed to that unknown body, which may run them.
            if body_flag.arguments:
                raise UncertainReadRootError(
                    body_flag.invocation, "words handed to a -c body that is not known"
                )
            if fed is not None:
                yield from _written_script_reads(fed, body_flag.invocation, here, depth, tracker)
            return
        body_flag = replace(body_flag, text=substituted.text.rstrip("\n"))
    if head == _EVAL and _outer_shell_expands(segment):
        argument = words[1] if len(words) == 2 else None
        substituted = _substituted_script(segment, argument, _EVAL)
        if substituted is None:
            yield from _reads(" ".join(words[1:]), here, depth + 1, tracker)
            raise UncertainReadRootError(
                _EVAL, "eval text the outer shell expands before eval runs it"
            )
        yield from _reads(substituted.producer, here, depth + 1, tracker)
        if substituted.text is None and fed is not None:
            # `echo '...' | eval "$(cat)"`: the command may pass on the text it is fed.
            yield from _written_script_reads(fed, _EVAL, here, depth, tracker)
        if substituted.text is not None:
            yield from _reads(substituted.text, here, depth + 1, tracker)
            # eval runs in this shell: a move inside it leaves later readers unplaceable.
            _note_sourced_state(_EVAL, substituted.text, tracker)
        return
    shell_body = body_flag or _stdin_shell_body(words, fed, segment)
    if (shell_body is not None or head == _EVAL) and _DECODED_QUOTING.search(segment):
        # `bash -c $'grep -r x\nd'`, `eval $'...'`: the splitter decodes no ANSI-C escape,
        # so the segment is judged with each `$'...'` decoded exactly, or denied.
        invocation = shell_body.invocation if shell_body is not None else _EVAL
        decoded = _decoded_or_denied(segment)
        words = _command_words(decoded)
        if head == _EVAL and shell_body is None:
            if not words or posixpath.basename(words[0]) != _EVAL:
                raise UncertainReadRootError(invocation, "an eval whose decoded text is not found")
        else:
            body_flag = _shell_body(words) if words else None
            shell_body = body_flag or (_stdin_shell_body(words, None, decoded) if words else None)
            if shell_body is None:
                raise UncertainReadRootError(
                    invocation, "a shell whose decoded script is not found"
                )
    if body_flag is not None and fed is not None:
        # `echo '...' | bash -c 'bash'`: the body may run its stdin as a script (a nested
        # shell, `source /dev/stdin`, `"$(cat)"`), so written text it is fed is judged too.
        yield from _written_script_reads(fed, body_flag.invocation, here, depth, tracker)
    if shell_body is not None:
        yield from _shell_body_reads(shell_body, here, depth, tracker)
        if head in _SOURCING:
            _note_sourced_state(head, shell_body.text, tracker)
    elif head == _EVAL:
        evaluated = " ".join(words[1:])
        yield from _reads(evaluated, here, depth + 1, tracker)
        # eval runs in this shell: a move inside it that is not followed leaves later
        # readers unplaceable.
        if _plain_statements(evaluated) is None:
            _note_sourced_state(_EVAL, evaluated, tracker)
    elif head in _FIND_COMMANDS:
        if _find_execs_a_reader(words):
            # find hands each link it lists to its command, which may follow it
            # (`-exec grep -r {}`, `-exec cat {}/x`): no find proves it follows none.
            listed = _find_lists(words)
            rules = listed.rules if _execs_open_as_listed(words) else _NO_RULES
            yield from _reads_from_each(listed, here, rules=rules)
            yield from _find_exec_reads(words, here, depth, tracker)
    elif (fd_roots := _fd_exec_roots(words)) is not None:
        # fd hands each file it lists to its `-x`/`-X` command, as find does.
        yield from _reads_from_each(fd_roots, here)
    elif head == _CPIO and _cpio_reads_listed(words):
        # `cpio -o`/`-p` reads every path its stdin lists: what `find` lists, else the tree.
        yield from _reads_from_each(fed_by or (".",), here)
    elif head == _XARGS:
        inner_words = _xargs_command(words)
        if inner_words and _is_search(inner_words):
            for base in here or (None,):
                yield from _search_reads(inner_words, base, piped_in=True, tracked=tracker.tracked)
        if _runs_a_reader(inner_words):
            # Fed by `find` or `grep -l`, xargs reads what that lists. Fed by anything else the
            # paths are unknown, so the tree it runs in is judged.
            opened = _handed_by_xargs(words, fed_by)
            rules = opened.rules if isinstance(opened, _Listed) else _NO_RULES
            yield from _reads_from_each(opened or (".",), here, rules=rules)
    elif (directory_roots := _directory_reader_roots(words)) is not None:
        yield from _reads_from_each(directory_roots, here, single_files=_single_file_words(words))
    elif _is_search(words):
        for base in here or (None,):
            yield from _search_reads(
                words,
                base,
                piped_in=piped_in,
                tracked=tracker.tracked,
                relocating_env=relocating_env,
                # An `export` earlier in the command counts, wherever it stands.
                redefined=git_pathspec.pathspecs_are_redefined(
                    (*assigned, *words, *tracker.command.split())
                ),
            )


def _substituted_list_reads(
    words: list[str], segment: str, here: tuple[str, ...], tracker: _SearchCwds
) -> Iterator[Read]:
    """What a reader opens of the files a command in place of an operand lists.

    ``cat $(find d -type f)`` opens what ``find d -type f | xargs cat`` opens. A substitution
    whose list is not known adds nothing, and one in quotes is a single word.
    """
    if posixpath.basename(words[0]) not in _LIST_OPENERS:
        return
    for word in words[1:]:
        inner = next(
            (found["inner"] for p in _WHOLE_SUBSTITUTION if (found := p.fullmatch(word))), None
        )
        if inner is None or f'"{word}"' in segment or not _plain_substituted_command(inner):
            continue
        listed: tuple[str, ...] | None = None
        for stage, piped_in in command_segments(inner):
            stage_words = _command_words(stage)
            if not stage_words or posixpath.basename(stage_words[0]) in _MOVES_THE_SHELL:
                listed = None
                break
            listed, _ = _segment_state(stage, listed if piped_in else None, here, tracker)
        if listed:
            rules = listed.rules if isinstance(listed, _Listed) else _NO_RULES
            yield from _reads_from_each(listed, here, rules=rules)


def _body_word_expands(segment: str, body: _ShellBody) -> bool:
    """Does the outer shell expand anything in the ``-c`` body word of ``segment``?

    A body with no ``$`` or backtick holds nothing to expand. Otherwise the body
    word is found as written (counted back from the end past its arguments) and
    checked with :func:`_outer_shell_expands`; a word that cannot be found or does
    not unquote to the body counts as expanded.
    """
    if not _EXPANSION_MARK.search(body.text):
        return False
    written = list(iter_shell_words(segment))
    position = len(written) - len(body.arguments) - 1
    raw = written[position] if position >= 0 and None not in written else None
    if raw is None:
        return True
    try:
        unquoted = linear_shlex.split(raw)
    except ValueError:
        return True
    return unquoted != [body.text] or _outer_shell_expands(raw)


@dataclass(frozen=True)
class _SubstitutedScript:
    """Script text one command substitution hands to ``eval`` or a ``-c`` shell.

    ``producer`` is the command inside the substitution. ``text`` is what it
    writes when that is literal text the command carries, None when it is
    another command's output (main's verdict).
    """

    producer: str
    text: str | None


#: A whole word that is one command substitution, ``$( )`` or backticks.
_WHOLE_SUBSTITUTION: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\$\((?P<inner>.*)\)", re.DOTALL),
    re.compile(r"`(?P<inner>[^`\\]*)`"),
)
#: Commands whose output may be literal text: their text is judged, never trusted.
_TEXT_WRITERS: Final[frozenset[str]] = frozenset({*_ECHOING_PRODUCERS, _CAT})


def _substituted_script(
    segment: str, word: str | None, invocation: str
) -> _SubstitutedScript | None:
    """The script text ``word`` hands on, when it is exactly one quoted command substitution.

    ``word`` is the eval argument or ``-c`` body as split. None (denied) for a
    word that is anything else: a variable, text mixed with a substitution, an
    unquoted substitution (split and globbed, and its extent is guessed when a
    segment is unwrapped), one whose extent is not certain. A literal writer
    whose text cannot be rebuilt exactly (a heredoc, several statements) raises.
    """
    if word is None:
        return None
    inner = next(
        (found.group("inner") for p in _WHOLE_SUBSTITUTION if (found := p.fullmatch(word))), None
    )
    if inner is None or not inner.strip() or not _plain_substituted_command(inner):
        return None
    if f'"{word}"' not in segment:
        # Unquoted, or unquoting changed the word (an escape, a nested quote).
        return None
    statements = command_segments(inner)
    writers = [
        words[0]
        for raw, _piped in statements
        if (words := _command_words(_unwrapped(raw)[0]))
        and posixpath.basename(words[0]) in _TEXT_WRITERS
    ]
    # A heredoc or here-string is literal script input: whatever command reads it
    # (`sort`, `tr`, `tee`) may pass it on to the shell unchanged, so it is never
    # another command's unknown output.
    literal_input = _HEREDOC in inner
    if len(statements) != 1:
        if writers or literal_input:
            raise UncertainReadRootError(invocation, "a shell runs what several commands write")
        return _SubstitutedScript(inner, None)
    text = _literal_producer_text(inner)
    if text is None and literal_input:
        raise UncertainReadRootError(invocation, "a shell runs literal input a command passes on")
    return _SubstitutedScript(inner, text)


def _plain_substituted_command(inner: str) -> bool:
    """Is ``inner`` one substitution's command, with no nested group or substitution?

    A quote-aware scan: an unquoted ``(`` or ``)``, any backtick or ``$(``, or an
    unclosed quote means the substitution's extent is not certain.
    """
    if "`" in inner or "$(" in inner:
        return False
    quote = ""
    index = 0
    while index < len(inner):
        char = inner[index]
        if quote:
            if char == quote:
                quote = ""
            elif char == "\\" and quote == '"':
                index += 1
        elif char in "'\"":
            quote = char
        elif char == "\\":
            index += 1
        elif char in "()":
            return False
        index += 1
    return not quote


def _shell_body_reads(
    body: _ShellBody, here: tuple[str, ...], depth: int, tracker: _SearchCwds
) -> Iterator[Read]:
    """The trees a nested shell's body reads, started in the mode the shell's options set.

    A shell that may run a startup file first (which can set any option or move
    anywhere) may read other trees than its body shows: a body the plain-shell
    judgement finds a tree read in is judged as shown, and is a doubt too. A body
    with no tree read is judged exactly as a
    plain ``-c`` body is. The mode the options set lasts for the body only: the
    shell is a child process.
    """
    yield from _handed_command_reads(body, here, depth, tracker)
    outer = tracker.physical_possible
    if body.physical is not None:
        tracker.physical_possible = body.physical
    try:
        # GitHub #965: a body that shows every value of its own variables is read with each.
        reads = [
            read
            for text in literal_value_views(body.text) or [body.text]
            for read in _reads(text, here, depth + 1, tracker)
        ]
    finally:
        tracker.physical_possible = outer
    if reads and (body.startup_files or tracker.startup_environment):
        _set_aside(
            UncertainReadRootError(
                body.invocation, "a shell that may run a startup file reads a tree"
            )
        )
    yield from reads


#: Commands after which the sourcing shell is no longer where the walk placed it.
_SHELL_STATE_CHANGERS: Final[frozenset[str]] = frozenset(
    {*_DIRECTORY_CHANGERS, _POPD, _SET, _SHOPT, _ALIAS}
)


def _sourced_group_reads(
    consumer: str, body: str, here: tuple[str, ...], depth: int, tracker: _SearchCwds
) -> Iterator[Read]:
    """The trees the script a ``<( )`` group writes reads, when ``consumer`` runs it.

    ``source <(echo ...)``, ``. <(printf ...)`` and ``bash <(echo ...)`` run the
    text the group's ``echo``/``printf``/``cat <<<`` writes: it is judged as a
    script (text that cannot be rebuilt exactly is denied). A group of several
    statements writes text that is not rebuilt: denied. Any other command's
    output gets main's verdict. A sourced script that moves the shell or changes
    how it resolves leaves every later reader unplaceable.
    """
    statements = command_segments(body)
    if len(statements) != 1:
        raise UncertainReadRootError(consumer, "a shell runs what several commands write")
    producer, opens, closes = _unwrapped(statements[0][0])
    if opens != closes:
        # `<((echo ...) )`, `<({ echo ...; })`: a group writes it, which is not rebuilt.
        raise UncertainReadRootError(consumer, "a shell runs what a command group writes")
    text = yield from _written_script_reads(producer, consumer, here, depth, tracker)
    if text is not None and consumer in _SOURCING:
        _note_sourced_state(consumer, text, tracker)


def _written_script_reads(
    producer: str, invocation: str, here: tuple[str, ...], depth: int, tracker: _SearchCwds
) -> Generator[Read, None, str | None]:
    """The trees the script text ``producer`` writes reads when a shell runs it.

    Returns that text; None when ``producer`` is another command, whose output
    keeps main's verdict. Text that cannot be rebuilt exactly raises.
    """
    text = _literal_producer_text(producer)
    if text is None:
        return None
    script = _ShellBody(text=text, invocation=invocation, physical=None, startup_files=False)
    yield from _shell_body_reads(script, here, depth, tracker)
    return text


def _note_sourced_state(consumer: str, text: str, tracker: _SearchCwds) -> None:
    """Leave later readers unplaceable when a sourced script moves the shell or its modes."""
    for raw, _piped_in in command_segments(text):
        words = _command_words(_unwrapped(raw)[0])
        if words and posixpath.basename(words[0]) in _SHELL_STATE_CHANGERS:
            tracker.unplaceable = consumer
            return


#: A body that may run its handed words from past ``$1``: ``$2``.., ``${N}``, an indirect
#: ``${!n}``, a slice ``${@:n}``, a copy into an array, ``shift``, ``set``, ``getopts``.
_POSITIONAL_SHIFT: Final[re.Pattern[str]] = re.compile(
    r"\$[2-9]|\$\{\s*(?:!|[2-9]|[1-9]\d|[@*]\s*:)|\(\s*\"?\$[@*]|\b(?:shift|set|getopts)\b"
)
#: A handed word that is a statement on its own line and nothing more: no quoting, escape,
#: expansion, redirection, operator, group or comment that could reach the next line.
_PLAIN_HANDED_WORD: Final[re.Pattern[str]] = re.compile(r"[\w ./:=,+%@^~*?\[\]-]*")
#: Past this many handed words, a body that may shift them is judged from its first two
#: positions only (each position costs a judgement of the words after it).
_HANDED_WORDS_CAP: Final[int] = 256


def _handed_command_reads(
    body: _ShellBody, here: tuple[str, ...], depth: int, tracker: _SearchCwds
) -> Iterator[Read]:
    """What the words handed to a body read when it runs them as a command: also a doubt.

    ``bash -c '"$@"' _ grep -r x d`` runs the words after ``$0``. A body that only
    names ``$0``, ``$1``, ``$@`` or ``$*`` runs them from the first or second
    position, so those two runs and each word on its own (``for w; do eval "$w"``)
    are judged: linear in the words. A body that may shift them is judged from
    every position, up to :data:`_HANDED_WORDS_CAP` words. Which words the body really
    runs is not worked out, so a reader among them is set aside besides.
    The evaluation deadline is checked before each judgement.
    """
    arguments = body.arguments
    if not arguments or not _POSITIONAL.search(body.text):
        return
    starts = range(min(len(arguments), 2))
    if _POSITIONAL_SHIFT.search(body.text):
        if len(arguments) > _HANDED_WORDS_CAP:
            _set_aside(
                UncertainReadRootError(
                    body.invocation,
                    "a shell handed too many words to judge from every position",
                )
            )
        else:
            starts = range(len(arguments))
    evaluation = _current_evaluation()
    runs = (" ".join(arguments[start:]) for start in starts)
    distinct = list(dict.fromkeys(arguments))
    # Plain words are judged together, one per line: each line is a statement of its
    # own. A word that could join the next line (a quote, an escape, an operator, a
    # redirection, an expansion) is judged alone.
    plain = [word for word in distinct if _PLAIN_HANDED_WORD.fullmatch(word)]
    alone = [word for word in distinct if not _PLAIN_HANDED_WORD.fullmatch(word)]
    together = ["\n".join(plain)] if plain else []
    for text in itertools.chain(runs, together, alone):
        evaluation.check_deadline(body.invocation)
        if _could_read(text):
            _set_aside(
                UncertainReadRootError(
                    body.invocation, "a shell runs the words it is handed as a command"
                )
            )
            yield from _reads(text, here, depth + 1, tracker)


# --- A link made earlier in the same command (Plan 00613 F-BYPS F5) ------------------------------
#
# The hook judges the filesystem as it is before the command runs, so a link the command makes
# (`ln -s main/conf conf2 && cat conf2/vault.txt`) does not exist yet when a later statement is
# placed. Each link-making statement is recorded with where it leads and where it lands; a later
# statement that names that place, or a place above or below it, is judged as a read of where
# the link leads. A link that leads outside the project fails closed (see `Read.physical`).

#: Every ``ln``/``link`` makes a link, whatever its flags (re-review R4: an
#: abbreviated ``--sym`` is still ``--symbolic``, and a hard link is a link too).
_LINK_COMMANDS: Final[frozenset[str]] = frozenset({"ln", "link"})
_SYMBOLIC_COPY: Final[str] = "cp"
_SYMBOLIC_COPY_LONG: Final[str] = "--symbolic-link"
#: ``install -l <flags>`` (BSD) links instead of copying; ``-l`` takes a value.
_INSTALL: Final[str] = "install"
_INSTALL_LINK_OPTION: Final[str] = "-l"
#: ``mv`` relocates an existing link (a seeded one): its target is read from where it lands.
_MOVE: Final[str] = "mv"
#: Multi-call binaries that run the applet named by their first argument.
_MULTI_CALL: Final[frozenset[str]] = frozenset({"busybox", "toybox"})
_TARGET_DIRECTORY_OPTIONS: Final[frozenset[str]] = frozenset({"-t", "--target-directory"})
_SUFFIX_OPTIONS: Final[frozenset[str]] = frozenset({"-S", "--suffix"})
_SEED_WORKTREE: Final[str] = "seed-worktree"
_HOOKS_DAEMON: Final[str] = "hooks-daemon"
_INPUT_REDIRECT: Final[str] = "<"
#: An interpreter one-liner may make a link: :func:`_program_link` reads the ends it writes out.
_INTERPRETER: Final[re.Pattern[str]] = re.compile(
    r"(?:python|pypy)[0-9.]*|node(?:js)?[0-9.]*|deno|bun|perl|ruby|php|lua"
)
#: A call of a link-making function (``os.symlink(``, ``fs.symlinkSync(``,
#: ``Path.symlink_to(``, ``os.link(``, perl ``symlink "a", "b"``) or an ``ln``
#: run as a quoted program; ``unlink``/``readlink``/``islink``/``is_symlink``
#: are not link-makers, hence the lookbehind.
_INTERPRETER_LINK_CALL: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z_])(?:symlink(?:Sync|_to)?|(?:hard)?link(?:Sync|_to)?)(?=\s*[(\"'$])" r"|[\"']ln\b"
)
_LN_PROGRAM: Final[str] = "ln"
_PROGRAM_STRING: Final[str] = r"\\?[\"']([^\"'\\]+)\\?[\"']"
#: The target of such a call, and the link's name when both are plain strings.
_INTERPRETER_LINK_ENDS: Final[re.Pattern[str]] = re.compile(
    rf"\s*\(?\s*{_PROGRAM_STRING}(?:\s*,\s*{_PROGRAM_STRING})?(?=\s*(?:[),;]|\\?[\"']|$))"
)
#: A program that moves itself first: a relative end is then read from there.
_PROGRAM_CHDIR: Final[re.Pattern[str]] = re.compile(r"chdir\b")


def _only_assigns(segment: str) -> bool:
    """Does ``segment``, which runs no command word, hold nothing but assignments?"""
    try:
        return all(_ASSIGNMENT.match(word) for word in _split_words(segment))
    except ValueError:
        return False  # the splitter cannot read it, so what it does is not known


def _made_link(
    words: list[str], here: tuple[str, ...], segment: str, tracker: _SearchCwds
) -> _MadeLink | None:
    """The link a statement creates or relocates, or None.

    ``ln``/``link`` (any flags), ``cp -s``, ``install -l``, ``mv`` of what may be a
    link, an interpreter one-liner calling a link function, and
    ``hooks-daemon seed-worktree``; a ``busybox``/``toybox`` applet is its applet.
    """
    head = posixpath.basename(words[0])
    if head in _MULTI_CALL and len(words) > 1:
        words = words[1:]
        head = posixpath.basename(words[0])
    if head == _HOOKS_DAEMON:
        operands = _link_operands(words[1:])[0]
        if not operands or operands[0] != _SEED_WORKTREE:
            return None
        destinations = _places(operands[1:2], here)
        # What a seed list links is the project's configuration: every file may be behind one.
        return _MadeLink((_EVERYTHING,), destinations, tuple(words))
    if _INTERPRETER.fullmatch(head) and _INTERPRETER_LINK_CALL.search(segment):
        return _program_link(words, here, segment)
    if head == _MOVE:
        return _moved_link(words, here, segment, tracker)
    if not _makes_a_link(head, words[1:]):
        return None
    valued = frozenset({_INSTALL_LINK_OPTION}) if head == _INSTALL else frozenset()
    operands, target_directory = _link_operands(words[1:], valued)
    if target_directory is not None:
        sources, destination_words = operands, [target_directory]
    elif len(operands) >= 2:
        sources, destination_words = operands[:-1], [operands[-1]]
    elif operands:
        sources, destination_words = operands, [posixpath.basename(operands[0])]
    else:
        return None
    destinations = _places(destination_words, here)
    # A symbolic link's relative target is read from the directory the link lands in,
    # and only from there (#931); a hard link's source is opened from where ln runs.
    anchors = (
        *(() if _surely_symbolic(head, words[1:]) and destinations else here),
        *(posixpath.dirname(place) for place in destinations or ()),
        *(destinations or ()),
    )
    placed: dict[str, None] = {}
    for source in sources:
        found = [
            place
            for anchor in dict.fromkeys(anchors or (None,))
            if (place := _place(source, anchor)) is not None
        ]
        placed.update(dict.fromkeys(found or [_EVERYTHING]))
    return _MadeLink(tuple(placed), destinations, tuple(words))


def _program_link(words: list[str], here: tuple[str, ...], segment: str) -> _MadeLink:
    """The links an interpreter one-liner makes, placed from the ends it writes out.

    A call whose target is not a plain string may lead anywhere. One whose link name is not
    may land anywhere, and a relative target is then read from an unknown directory.
    """
    sources: dict[str, None] = {}
    destinations: dict[str, None] = {}
    lands_anywhere = False
    moves = _PROGRAM_CHDIR.search(segment) is not None
    for call in _INTERPRETER_LINK_CALL.finditer(segment):
        ends = _INTERPRETER_LINK_ENDS.match(segment, call.end())
        if moves or ends is None or call.group().endswith(_LN_PROGRAM):
            sources[_EVERYTHING] = None
            lands_anywhere = True
            continue
        target, name = ends.groups()
        landed = _places([name], here) if name else None
        if landed is None:
            lands_anywhere = True
            if not posixpath.isabs(target):
                sources[_EVERYTHING] = None
        destinations.update(dict.fromkeys(landed or ()))
        beside = tuple(posixpath.dirname(place) for place in landed or ())
        symbolic = call.group().startswith("symlink")
        anchors = beside if symbolic and beside else (*beside, *here)
        sources.update(dict.fromkeys(_places([target], anchors) or (_EVERYTHING,)))
    return _MadeLink(tuple(sources), None if lands_anywhere else tuple(destinations), tuple(words))


def _surely_symbolic(head: str, arguments: list[str]) -> bool:
    """Is this certainly a symbolic link: ``ln -s``/``--symbolic`` or a ``cp -s``?

    ``install -l`` and ``link`` may make a hard link, so they are never certain. An
    ``ln -r``/``--relative`` reads its source from where ln runs before rewriting it, so
    it is not counted: its source stays placed from there too.
    """
    if head == _SYMBOLIC_COPY:
        return True
    if head != "ln":
        return False
    symbolic = False
    for word in arguments:
        if word == _END_OF_OPTIONS:
            break
        if word.startswith(_LONG_OPTION_PREFIX):
            name = word.partition("=")[0]
            if len(name) > 2 and "--relative".startswith(name):
                return False
            symbolic = symbolic or (len(name) > 3 and "--symbolic".startswith(name))
        elif word.startswith("-") and word != _LONE_DASH:
            if "r" in word[1:]:
                return False
            symbolic = symbolic or "s" in word[1:]
    return symbolic


def _makes_a_link(head: str, arguments: list[str]) -> bool:
    """Does the command make a link: any ``ln``, a ``cp -s``, an ``install -l``?

    A ``cp`` long option is matched by any unambiguous abbreviation (``--sy``),
    as GNU getopt accepts one.
    """
    if head in _LINK_COMMANDS:
        return True
    if head not in (_SYMBOLIC_COPY, _INSTALL):
        return False
    letter = "s" if head == _SYMBOLIC_COPY else _INSTALL_LINK_OPTION[1]
    for word in arguments:
        if word == _END_OF_OPTIONS:
            return False
        name = word.partition("=")[0]
        if head == _SYMBOLIC_COPY and len(name) > 3 and _SYMBOLIC_COPY_LONG.startswith(name):
            return True
        if word.startswith("-") and not word.startswith("--") and letter in word[1:]:
            return True
    return False


def _moved_link(
    words: list[str], here: tuple[str, ...], segment: str, tracker: _SearchCwds
) -> _MadeLink | None:
    """What an ``mv`` relocates, judged as a link made where it lands.

    A renamed link keeps its target text, and a relative target is then read
    from the new directory; a moved directory may hold such links. A link that
    changes directory is judged as leading anywhere, and so is a directory unless
    :func:`_moves_unchanged`; one renamed in place, or a plain file, leads where the
    source does now. A source moved into a directory beside it does too, unless a link
    in it may lead elsewhere from there, or the command itself made one in it.
    """
    operands, target_directory = _link_operands(words[1:])
    if target_directory is not None:
        sources, destination_words = operands, [target_directory]
    elif len(operands) >= 2:
        sources, destination_words = operands[:-1], [operands[-1]]
    else:
        return None
    destinations = _places(destination_words, here)
    stays = target_directory is None and len(sources) == 1
    placed: dict[str, None] = {}
    for base in here or (None,):
        for source in sources:
            place = _place(source, base)
            if place is None:
                placed[_EVERYTHING] = None
                continue
            beside = (
                stays
                and destinations is not None
                and all(
                    posixpath.dirname(landed) == posixpath.dirname(place) for landed in destinations
                )
            )
            if beside:
                lands_inside = any(
                    path_is_dir(landed, unreadable_means=True) for landed in destinations or ()
                )
                relocates = _link_made_below(place, tracker) or (
                    lands_inside
                    and _may_hold_links(place)
                    and links_unmoved(place, absolute=True) is not True
                )
            else:
                relocates = climbs_after_a_name(source) or (
                    _may_hold_links(place) and not _moves_unchanged(place, words, segment, tracker)
                )
            placed[_EVERYTHING if relocates else place] = None
    return _MadeLink(tuple(placed), destinations, tuple(words))


def _link_made_below(place: str, tracker: _SearchCwds) -> bool:
    """Does an earlier statement make a link inside ``place``? A plain ``mv`` makes none."""
    return any(
        landed.startswith(place.rstrip("/") + "/")
        for link in tracker.made_links
        if not link.moved
        for landed in link.destinations or ()
    )


def _moves_unchanged(place: str, words: list[str], segment: str, tracker: _SearchCwds) -> bool:
    """Does a move leave what is now at ``place`` leading where it does now?

    The hook sees it as it is before the command runs, so nothing earlier in the command
    may have put a link into it, and no loop may repeat what comes later (GitHub #1072).
    """
    if operands_written(words, segment) is None:
        return False
    earlier = [link.destinations for link in tracker.made_links]
    for places in (*tracker.written, *earlier):
        if places is None or any(_overlaps(place, written) for written in places):
            return False
    # An absolute link may lead to what an earlier statement made or moved.
    return links_unmoved(place, absolute=not earlier) is True


def _may_hold_links(path: str) -> bool:
    """Is ``path`` a link or a directory (which may hold links)? Unreadable counts."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISLNK(mode) or stat.S_ISDIR(mode)


def _link_operands(
    arguments: list[str], valued: frozenset[str] = frozenset()
) -> tuple[list[str], str | None]:
    """The operands of an ``ln``/``cp``/``mv``/``hooks-daemon`` command, and its ``-t`` directory.

    ``valued`` names further options that take the next word as their value.
    """
    operands: list[str] = []
    target_directory: str | None = None
    options_ended = False
    skip_value = False
    take_target = False
    for word in arguments:
        if skip_value:
            skip_value = False
            if take_target:
                target_directory = word
            continue
        if options_ended or not word.startswith("-") or word == _LONE_DASH:
            operands.append(word)
        elif word == _END_OF_OPTIONS:
            options_ended = True
        elif word in _TARGET_DIRECTORY_OPTIONS or word in _SUFFIX_OPTIONS or word in valued:
            skip_value, take_target = True, word in _TARGET_DIRECTORY_OPTIONS
        elif word.startswith("--target-directory="):
            target_directory = word.partition("=")[2]
    return operands, target_directory


def _places(words: list[str], here: tuple[str, ...]) -> tuple[str, ...] | None:
    """Where each of ``words`` lies from each of ``here``; None when one cannot be placed."""
    placed: dict[str, None] = {}
    for base in here or (None,):
        for word in words:
            place = _place(word, base)
            if place is None:
                return None
            placed[place] = None
    return tuple(placed)


def _reads_through_made_links(
    words: list[str], segment: str, here: tuple[str, ...], tracker: _SearchCwds
) -> Iterator[Read]:
    """The places earlier-made links lead to, when this statement names where they land.

    Besides the operands, every path-shaped word of the statement counts, split
    as the direct mention scan splits it (re-review R4): a leading or attached
    redirect, ``dd if=``, an interpreter literal, a ``file://`` URL. Any input
    redirect makes the statement a reader, whatever its command: ``$(<file)``
    reads even with no command word, or inside an ``echo``.
    """
    if not tracker.made_links:
        return
    head = posixpath.basename(words[0]) if words else ""
    if words and head in _DIRECTORY_CHANGERS:
        return
    if _INPUT_REDIRECT not in segment and not _runs_a_reader(words):
        return
    # GitHub #931: only a reader that descends a tree, following links, reaches a link
    # from above it; a git builtin walking a work tree records a link as a link.
    recursive = bool(words) and (
        (_reads_files(words, head) and not _git_follows_no_link(words))
        or (_program_operands_read.get() and _runs_a_program(words, head))
    )
    candidates = [*path_operands(words[1:]), *(["."] if recursive else [])]
    mentioned = path_mention_words(segment)
    named: list[str | None] = []
    for base in here or (None,):
        named.extend(_place(word, base) for word in candidates)
        # A crude word that cannot be placed is not a path operand: it is dropped.
        named.extend(place for word in mentioned if (place := _place(word, base)) is not None)
    for link in tracker.made_links:
        if link.origin == tuple(words):
            continue
        if link.destinations is None or any(
            place is None
            or any(_reaches(place, landed, descends=recursive) for landed in link.destinations)
            for place in named
        ):
            for source in link.sources:
                origin = " ".join(link.origin)
                if source == _EVERYTHING and not link.moved:
                    _set_aside(UncertainReadRootError(origin, _UNKNOWN_LINK))
                    continue
                led_by = origin if source == _EVERYTHING else ""
                yield Read(source, view=TreeView.ALL, physical=True, led_by=led_by)


#: The value-taking global option that only moves where git starts.
_GIT_DIRECTORY_OPTION: Final[str] = "-C"


def _git_follows_no_link(words: list[str]) -> bool:
    """Is ``words`` a git command that never opens a link's target in the tree (#931)?

    Exactly the commands :func:`_git_reads_no_tree` trusts (a status, commit, merge or
    pull with every option in its allowlist, so no strategy, editor or program it may
    run), here also after literal ``-C <dir>`` options: they move where git starts, and
    git records a link in the work tree as a link wherever it starts.
    """
    if posixpath.basename(words[0]) != TOOL_GIT:
        return False
    rest = words[1:]
    while rest and rest[0] == _GIT_DIRECTORY_OPTION and len(rest) > 1:
        if _GIT_NON_LITERAL.search(rest[1]):
            return False
        rest = rest[2:]
    return _git_reads_no_tree([words[0], *rest])


def _reaches(place: str, landed: str, *, descends: bool) -> bool:
    """Does a reader naming ``place`` pass through a link at ``landed``?

    Naming the link or a path below it does; naming a directory above it does only
    for a reader that descends the tree (#931).
    """
    if place == landed or place.startswith(landed.rstrip("/") + "/"):
        return True
    return descends and _overlaps(place, landed)


def _overlaps(place: str, landed: str) -> bool:
    """Is ``place`` the directory ``landed``, below it, or above it?"""
    return (
        place == landed
        or place.startswith(landed.rstrip("/") + "/")
        or landed.startswith(place.rstrip("/") + "/")
    )


def _reads_from_each(
    roots: tuple[str, ...],
    bases: tuple[str, ...],
    *,
    rules: _Rules = _NO_RULES,
    follows: LinkFollow = LinkFollow.ALL,
    single_files: frozenset[str] = frozenset(),
) -> Iterator[Read]:
    for base in bases or (None,):
        yield from _reads_of_roots(roots, base, rules, follows=follows, single_files=single_files)


#: Text the shell reads to the same words however often it reads it.
_PLAIN_SHELL_TEXT: Final[re.Pattern[str]] = re.compile(r"[\w ./:@%+=,-]*")


def _could_read(command: str) -> bool:
    """Could any command in ``command``, or in a body nested inside it, read a tree?

    A ``bash -c`` or ``eval`` body is looked into rather than counted as a reader,
    so a harmless body stays harmless however deep; each level is shorter text,
    so this ends. Inside an evaluation, its deadline is checked at every statement.
    """
    evaluation = _evaluation.get()
    for raw, _piped_in in command_segments(command):
        if evaluation is not None:
            evaluation.check_deadline(raw)
        if any(_could_read(body) for body in _substitution_bodies(raw)):
            return True
        for text in dict.fromkeys((raw, _unwrapped(raw)[0])):
            words = _command_words(text)
            if not words:
                continue
            head = posixpath.basename(words[0])
            shell_body = _shell_body(words)
            if shell_body is not None:
                inner = shell_body.text
                # A body no shorter than its command is not looked into: it may read.
                if len(inner) >= len(command) or _could_read(inner):
                    return True
                continue
            if head == _EVAL:
                if _could_read(_evaluated_once(words[1:])):
                    return True
                continue
            if _reads_files(words, head):
                return True
    return False


def _evaluated_once(words: list[str]) -> str:
    """The text an ``eval`` of ``words`` runs, without the further ``eval`` words it starts with.

    Each of those reads the rest again to the same words when nothing in it is quoted or
    expanded, so ``eval eval … true`` is looked into once and not once a prefix (GitHub #1077).
    """
    text = " ".join(words)
    if words[:1] != [_EVAL] or not _PLAIN_SHELL_TEXT.fullmatch(text):
        return text
    return " ".join(itertools.dropwhile(lambda word: word == _EVAL, words))


def _reads_files(words: list[str], head: str) -> bool:
    """Could the segment ``words`` read a tree, by any of the routes :func:`_reads` judges?"""
    return (
        head in _FIND_COMMANDS
        or head in (_XARGS, _EVAL)
        or _fd_exec_roots(words) is not None
        or (head == _CPIO and _cpio_reads_listed(words))
        or _shell_body(words) is not None
        or _directory_reader_roots(words) is not None
        or (_is_search(words) and not _git_reads_no_tree(words))
    )


@dataclass(frozen=True)
class _GitOptionGrammar:
    """The options of one subcommand trusted to print no file content.

    An allowlist, not a denylist of diff options: an option this does not
    name, an abbreviation included, keeps the command a reader.
    """

    flags: frozenset[str]
    long_flags: frozenset[str]
    long_valued: frozenset[str] = frozenset()
    short_valued: frozenset[str] = frozenset()
    # A short option whose value is the rest of its word only (`-uno`).
    short_attached: frozenset[str] = frozenset()
    message_options: frozenset[str] = frozenset()


# Subcommands that read the index and lstat the work tree, never through a link
# (Plan 00623 probes #350/#351). A commit is trusted only with a message
# given, so no editor shows its template, and with no dry run, which under
# `commit.verbose` from any config git reads prints the diff (review 3).
_GIT_TREELESS_GRAMMARS: Final[dict[str, _GitOptionGrammar]] = {
    "status": _GitOptionGrammar(
        flags=frozenset("sbz"),
        short_attached=frozenset("u"),
        long_flags=frozenset(
            {
                "short",
                "branch",
                "porcelain",
                "long",
                "null",
                "show-stash",
                "ahead-behind",
                "no-ahead-behind",
                "untracked-files",
                "ignored",
                "ignore-submodules",
                "column",
                "no-column",
                "renames",
                "no-renames",
                "find-renames",
            }
        ),
    ),
    # `-S`/`--gpg-sign` signs the commit object: it reads no work tree (#853). A key id
    # attached to `-S` is not parsed, so it leaves the commit a possible reader.
    "commit": _GitOptionGrammar(
        flags=frozenset("aqsnS"),
        short_valued=frozenset("mF"),
        long_flags=frozenset(
            {
                "all",
                "quiet",
                "signoff",
                "no-signoff",
                "no-verify",
                "verify",
                "allow-empty",
                "allow-empty-message",
                "amend",
                "no-edit",
                "include",
                "only",
                "reset-author",
                "no-gpg-sign",
                "gpg-sign",
            }
        ),
        long_valued=frozenset({"message", "file", "author", "date", "cleanup"}),
        message_options=frozenset({"m", "F", "message", "file"}),
    ),
    # A merge or pull prints refs, a diffstat and conflict paths, never file
    # content (#849). Left out on purpose: `-s`/`--strategy` (runs
    # `git-merge-<name>` from PATH), `-X`/`--strategy-option` (its options),
    # `--rebase` (`=interactive` runs an editor over a todo list), `--edit`,
    # and pull's `--upload-pack` (runs a program) and `--recurse-submodules`.
    "merge": _GitOptionGrammar(
        flags=frozenset("qvn"),
        short_valued=frozenset("m"),
        long_flags=frozenset(
            {
                "no-edit",
                "ff",
                "no-ff",
                "ff-only",
                "quiet",
                "verbose",
                "stat",
                "no-stat",
                "summary",
                "no-summary",
                "log",
                "no-log",
                "squash",
                "no-squash",
                "commit",
                "no-commit",
                "abort",
                "continue",
                "quit",
                "progress",
                "no-progress",
                "signoff",
                "no-signoff",
                "verify",
                "no-verify",
                "allow-unrelated-histories",
                "autostash",
                "no-autostash",
                "no-gpg-sign",
            }
        ),
        long_valued=frozenset({"message"}),
    ),
    "pull": _GitOptionGrammar(
        flags=frozenset("qv"),
        long_flags=frozenset(
            {
                "quiet",
                "verbose",
                "ff",
                "no-ff",
                "ff-only",
                "no-rebase",
                "no-edit",
                "stat",
                "no-stat",
                "autostash",
                "no-autostash",
                "tags",
                "no-tags",
                "prune",
                "progress",
                "no-progress",
                "verify",
                "no-verify",
                "commit",
                "no-commit",
                "signoff",
                "no-signoff",
                "all",
            }
        ),
    ),
}
# Global options that change only how git prints.
_GIT_PRINT_ONLY_OPTIONS: Final[frozenset[str]] = frozenset({"--no-pager", "-P"})
# Characters through which bash may turn a word into another (`$V`, `$'-v'`,
# `{-v,-v}`, a glob): a word holding one may become a diff option.
_GIT_NON_LITERAL: Final[re.Pattern[str]] = re.compile(r"[$`*?\[\]{}\\~()!]")


def _git_reads_no_tree(words: list[str]) -> bool:
    """Is ``words`` a git status/commit/merge/pull that recurses into no tree and prints no file?

    ``git`` is otherwise a possible reader after a computed move, so every
    directory link is judged as a root of it. Only a literal subcommand, after
    print-only global options, with every option in its allowlist and every
    word literal, is trusted; and only in a command naming no variable that
    steers git (``GIT_*``, ``HOME``, an editor). A file operand (``-F``, a
    pathspec) is a word the mention scan resolves through every link from
    every effective cwd, which this does not change.
    """
    if _git_environment_named.get() or posixpath.basename(words[0]) != TOOL_GIT:
        return False
    position = 1
    while position < len(words) and words[position] in _GIT_PRINT_ONLY_OPTIONS:
        position += 1
    if position >= len(words):
        return False
    grammar = _GIT_TREELESS_GRAMMARS.get(words[position])
    if grammar is None:
        return False
    named = _git_options_named(words[position + 1 :], grammar)
    if named is None:
        return False
    return not grammar.message_options or bool(named & grammar.message_options)


def _git_options_named(arguments: list[str], grammar: _GitOptionGrammar) -> set[str] | None:
    """The options ``arguments`` name, or ``None`` when one is outside ``grammar`` or not literal."""
    named: set[str] = set()
    expects_value = False
    message_value = False
    for position, word in enumerate(arguments):
        if message_value:
            # A message is one argument git takes whole (#853): only text the shell may
            # still split into more words (an expansion, a glob, a brace) is a risk.
            if _GIT_SPLITTABLE.search(word):
                return None
            expects_value = message_value = False
            continue
        if _GIT_NON_LITERAL.search(word):
            return None
        if expects_value:
            expects_value = False
            continue
        if word == _END_OF_OPTIONS:
            # A dash-led word after `--` is not trusted to be an operand: some git
            # subcommands (pull) pass words on to another command (security review).
            rest = arguments[position + 1 :]
            if any(after.startswith("-") or _GIT_NON_LITERAL.search(after) for after in rest):
                return None
            break
        if word.startswith("--"):
            name, has_value, _value = word[2:].partition("=")
            if name in grammar.long_valued:
                expects_value = not has_value
                message_value = expects_value and name in _GIT_MESSAGE_OPTIONS
            elif name not in grammar.long_flags or (has_value and name not in _GIT_OPTIONAL_VALUED):
                return None
            named.add(name)
        elif word.startswith("-") and len(word) > 1:
            cluster = _git_short_cluster(word[1:], grammar)
            if cluster is None:
                return None
            letters, expects_value = cluster
            message_value = expects_value and word[-1] in _GIT_MESSAGE_OPTIONS
            named.update(letters)
    return None if expects_value else named


#: Options whose value is a commit or tag message: one argument, never an option (#853).
_GIT_MESSAGE_OPTIONS: Final[frozenset[str]] = frozenset({"m", "message"})
#: What lets the shell turn one written word into several: an expansion, a glob, a brace.
_GIT_SPLITTABLE: Final[re.Pattern[str]] = re.compile(r"[$`*?\[\]{}]")


# Long status options whose value is optional and attached (`--porcelain=v2`).
_GIT_OPTIONAL_VALUED: Final[frozenset[str]] = frozenset(
    {
        "porcelain",
        "untracked-files",
        "ignored",
        "ignore-submodules",
        "column",
        "find-renames",
        "gpg-sign",
    }
)


def _git_short_cluster(cluster: str, grammar: _GitOptionGrammar) -> tuple[set[str], bool] | None:
    """The letters of a short cluster and whether the next word is its value, or ``None``."""
    letters: set[str] = set()
    for index, letter in enumerate(cluster):
        letters.add(letter)
        if letter in grammar.short_attached:
            return letters, False
        if letter in grammar.short_valued:
            return letters, index == len(cluster) - 1
        if letter not in grammar.flags:
            return None
    return letters, False


def _leading_assignments(segment: str, words: list[str]) -> tuple[str, ...]:
    """Each ``NAME=value`` ``segment`` sets for the command ``words``.

    The assignments are the words :func:`_command_words` stripped: those the
    segment holds before its command word, as a prefix or after ``env``.
    """
    try:
        every_word = _split_words(segment)
    except ValueError:
        return ()
    stripped = every_word[: len(every_word) - len(words)]
    return tuple(word for word in stripped if _ASSIGNMENT.match(word))


def _command_words(segment: str) -> list[str]:
    """The words of the command a segment runs, past assignments and wrappers.

    An unparseable segment yields nothing: the text scan already denies an
    unclosed quote, and nothing here can place its roots. Within one evaluation a
    segment is split once, however many times it is asked about.
    """
    evaluation = _evaluation.get()
    if evaluation is None:
        return _split_command_words(segment)
    found = evaluation.words.get(segment)
    if found is None:
        found = evaluation.words[segment] = tuple(_split_command_words(segment))
    return list(found)


def _split_words(segment: str) -> list[str]:
    """``linear_shlex.split(segment)``, split once per evaluation; ValueError when unparseable."""
    evaluation = _evaluation.get()
    if evaluation is None:
        return linear_shlex.split(segment)
    refused = evaluation.unsplittable.get(segment)
    if refused is not None:
        raise ValueError(f"unparseable segment: {segment[:_TOKEN_PREVIEW]}") from refused
    found = evaluation.split.get(segment)
    if found is None:
        try:
            found = evaluation.split[segment] = tuple(linear_shlex.split(segment))
        except ValueError as exc:
            # Remembered so the next caller is refused the same way, then raised to this one.
            evaluation.unsplittable[segment] = exc
            raise
    return list(found)


def _split_command_words(segment: str) -> list[str]:
    """:func:`_command_words`, split afresh."""
    try:
        words = _joined_substitutions(_split_words(segment))
    except ValueError:
        return []
    return _command_of(words)


#: Wrappers the shared wrapper table does not peel, which take no valued option.
_PLAIN_WRAPPERS: Final[frozenset[str]] = frozenset({"setsid"})


def _command_of(words: list[str]) -> list[str]:
    """``words`` from the command they run: past assignments, redirections and wrappers."""
    while True:
        words = _past_command_prefix(words)
        _names, start = peel_command_wrappers(words)
        if start == 0 and len(words) > 1 and posixpath.basename(words[0]) in _MULTI_CALL:
            # `busybox sh -c ...`, `toybox grep -r ...`: the applet is the command.
            start = 1
        if start == 0 and words and posixpath.basename(words[0]) in _PLAIN_WRAPPERS:
            # `setsid -f bash`: the options, then the command.
            start = 1
            while start < len(words) and words[start].startswith("-"):
                start += 1
        if start == 0:
            return words
        # ``env VAR=x rg ...``: assignments can follow a wrapper too.
        words = words[start:]


_BACKTICK: Final[str] = "`"
_SUBSTITUTION_OPEN: Final[str] = "$("


def _joined_substitutions(words: list[str]) -> list[str]:
    """``words`` with each ``$( )`` or backtick group the splitter broke at a space rejoined.

    The shell reads ``\\`pwd -P\\`/..`` as ONE word; split, ``-P\\`/..`` passes for an
    option and the ``..`` never reaches the root checks. A group that does not close
    within the words is left split, as the segment splitter may have cut it.
    """
    joined: list[str] = []
    index = 0
    while index < len(words):
        end = _substitution_group_end(words, index)
        joined.append(" ".join(words[index : end + 1]))
        index = end + 1
    return joined


def _substitution_group_end(words: list[str], start: int) -> int:
    """The index of the word that closes a group opened in ``words[start]``, else ``start``."""
    word = words[start]
    if _BACKTICK not in word and _SUBSTITUTION_OPEN not in word:
        return start
    backticks = 0
    depth = 0
    for index in range(start, len(words)):
        backticks += words[index].count(_BACKTICK)
        depth += words[index].count("(") - words[index].count(")")
        if backticks % 2 == 0 and depth <= 0:
            return index
    return start


def _past_command_prefix(words: list[str]) -> list[str]:
    """``words`` from the command name: past assignments, redirections and ``builtin``.

    Review 614b R3: ``>/dev/null cd x`` and ``builtin cd x`` run ``cd``.
    """
    while words:
        head = words[0]
        if head == _EXEC:
            # Review D4: `exec [-cl] [-a NAME] cmd` runs cmd.
            words = words[1:]
            while words and words[0].startswith("-") and words[0] != "-":
                words = words[2:] if words[0] == _EXEC_NAME_OPTION else words[1:]
        elif _ASSIGNMENT.match(head) or head == _BUILTIN or _REDIRECTION_WORD.fullmatch(head):
            words = words[1:]
        elif _BARE_REDIRECTION.fullmatch(words[0]):
            words = words[2:]
        else:
            break
    return words


def _operands(words: list[str]) -> list[str]:
    """The words of ``words`` that are operands: not options, redirections or their files."""
    operands: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        if _BARE_REDIRECTION.fullmatch(word):
            index += 2
            continue
        if not _REDIRECTION_WORD.fullmatch(word) and (not word.startswith("-") or word == "-"):
            operands.append(word)
        index += 1
    return operands


def _is_search(words: list[str]) -> bool:
    """Is the command's own head a grep-family tool (not a word that merely follows)?"""
    head = posixpath.basename(words[0])
    return head in _GREP_COMMANDS or head in _RG_COMMANDS or head == TOOL_GIT


def _search_reads(
    words: list[str],
    cwd: str | None,
    *,
    piped_in: bool,
    tracked: TreeView = TreeView.TRACKED,
    relocating_env: tuple[str, ...] = (),
    redefined: bool = False,
) -> Iterator[Read]:
    """The trees one grep-family command reads, if it recurses.

    ``tracked`` are the files git tracks by then (``git add -A && git grep x``).
    ``redefined`` says an option or a variable gives git's pathspecs another meaning.
    """
    # An earlier `-C` does not move what `~+` names, so it is the shell's directory itself.
    words = [_settled_tilde(word, cwd or ".") for word in words]
    found = search_command(words)
    if found is None:
        return
    tool, start, _relocated = found
    scan = scan_options(
        words[start:], tool=tool, command=words[start - 1], rg_config=_rg_config_named.get()
    )
    if not scan.recursive:
        return
    if tool == TOOL_GIT:
        for read in _relocated_git_grep_reads(
            words, start, scan, cwd, relocating_env, redefined=redefined
        ):
            yield replace(read, view=tracked) if read.view is TreeView.TRACKED else read
        return
    roots = tuple(scan.operands)
    if scan.default_root_possible and not (tool == TOOL_RG and piped_in):
        roots = (*roots, ".")
    rules = (
        _NO_RULES
        if scan.uncertain
        else _tool_rules(posixpath.basename(words[0]), words[start:], scan)
    )
    follows = _search_link_follow(posixpath.basename(words[start - 1]), words[start:], scan)
    yield from _reads_of_roots(roots, cwd, rules, follows=follows)


@dataclass
class _GitMove:
    """Where the options and variables of one ``git grep`` move it, as far as they say."""

    #: Where git runs; None when only the running shell knows.
    directory: str | None
    #: The values that name a work tree.
    work_trees: list[str] = field(default_factory=list)
    #: A repository or a setting is named, so a configuration file may choose the tree.
    configured: bool = False
    #: A value only the running shell can expand.
    unknown: bool = False

    def take(self, name: str, value: str) -> None:
        """Follow one option, or one variable set for the command."""
        if name == _GIT_DASH_C:
            if value:
                self.directory = _one_directory(value, self.directory)
            return
        if name in _GIT_CONFIG_OPTIONS:
            key, _equals, value = value.partition("=")
            if key.lower() != _GIT_WORKTREE_KEY:
                return
            # `--config-env` names a variable, not the value.
            self.unknown = self.unknown or name != "-c"
            self.configured = True
        elif name not in _WORK_TREE_NAMES:
            self.configured = True
        if _UNPLACEABLE_ROOT.search(value) or unknown_tilde(value):
            self.unknown = True
        elif name in _WORK_TREE_NAMES or name in _GIT_CONFIG_OPTIONS:
            self.work_trees.append(value)

    def trees(self, cwd: str | None) -> tuple[str, ...]:
        """Each place a named work tree may stand: a setting's is relative to the git directory."""
        bases = [cwd, self.directory]
        if self.directory is not None:
            bases.append(posixpath.join(self.directory, ".git"))
        placed = (_place(value, base) for value in self.work_trees for base in bases)
        return tuple(dict.fromkeys(tree for tree in placed if tree is not None))


def _one_directory(value: str, base: str | None) -> str | None:
    """Where a ``-C`` value leads from ``base``: a glob counts when it names one directory."""
    if not _UNPLACEABLE_ROOT.search(value):
        return _place(value, base)
    placed = _place(value, base, unplaceable=_EXPANSION_ROOT)
    if placed is None:
        return None
    found = expand_directory_glob("/", placed)
    return found.value[0] if found.complete and len(found.value) == 1 else None


def _git_move(words: list[str], cwd: str | None, relocating_env: tuple[str, ...]) -> _GitMove:
    """Follow every option and variable that moves the ``git grep`` in ``words``."""
    move = _GitMove(cwd)
    git_index = _running_git_index(words)
    if git_index is not None:
        for option, value in _git_global_options(words, git_index):
            name = option.partition("=")[0]
            if name in _GIT_RELOCATING_OPTIONS or name in _GIT_CONFIG_OPTIONS:
                move.take(name, value)
    for assignment in relocating_env:
        name, _equals, value = assignment.partition("=")
        move.take(name, value)
    return move


def _relocated_git_grep_reads(
    words: list[str],
    start: int,
    scan: SearchArguments,
    cwd: str | None,
    relocating_env: tuple[str, ...],
    *,
    redefined: bool,
) -> Iterator[Read]:
    """The trees a ``git grep`` reads once git's global options have moved it.

    A literal ``-C`` is judged as the ``cd`` it equals. A move that is not certain (an
    expansion, ``--git-dir``, ``core.worktree``, a relocating environment variable) is a
    doubt, and every tree the command does write out is still read.
    """
    behind_link = _git_directory_behind_link(words, cwd)
    placement = git_placement(words, cwd)
    if placement.unplaceable or relocating_env:
        move = _git_move(words, cwd, relocating_env)
        unknown = placement.hidden or move.unknown or move.directory is None
        if unknown or move.configured:
            _set_aside(UncertainReadRootError(" ".join(words), _UNKNOWN_REPOSITORY))
        if unknown:
            for word in dict.fromkeys((*scan.operands, *words[start:])):
                if posixpath.isabs(word) and not _UNPLACEABLE_ROOT.search(word):
                    yield Read(word, view=TreeView.ALL)
        else:
            foreign = move.configured or bool(move.work_trees)
            directory = behind_link or move.directory
            yield from _git_grep_reads(
                words[start:], scan, directory, foreign=foreign, redefined=redefined
            )
        for tree in move.trees(cwd):
            yield Read(tree, view=TreeView.ALL)
        return
    if behind_link is not None:
        yield from _git_grep_reads(
            words[start:], scan, behind_link, foreign=True, redefined=redefined
        )
        return
    yield from _git_grep_reads(
        words[start:],
        scan,
        placement.directory,
        foreign=placement.foreign,
        redefined=redefined,
    )
    for tree in placement.work_trees:
        yield Read(tree, view=TreeView.ALL)


def _git_directory_behind_link(words: list[str], cwd: str | None) -> str | None:
    """Where the ``-C`` options leave git when a ``..`` in one steps out of a link, else None.

    :func:`git_placement` places each value lexically, as a logical ``cd`` does:
    ``-C a/link/..`` names the link's parent. git's own chdir steps out of the
    link's TARGET instead. A ``--work-tree`` that does so is not placed.
    """
    git_index = _running_git_index(words)
    if git_index is None:
        return None
    here = cwd
    behind_link = False
    for option, value in _git_global_options(words, git_index):
        name = option.partition("=")[0]
        if name not in (_GIT_DASH_C, _GIT_WORK_TREE):
            continue
        physical = _physical_place(value, here)
        if _PARENT in value.split("/"):
            for base in dict.fromkeys((here, cwd)):
                lexical = _place(value, base)
                if lexical is not None and os.path.realpath(lexical) != _physical_place(
                    value, base
                ):
                    if name == _GIT_WORK_TREE or physical is None:
                        raise UncertainReadRootError(
                            value, "a git directory whose `..` follows a link"
                        )
                    behind_link = True
        if name == _GIT_DASH_C and value:
            here = physical
    return here if behind_link else None


def _git_grep_reads(
    arguments: list[str],
    scan: SearchArguments,
    cwd: str | None,
    *,
    foreign: bool = False,
    redefined: bool = False,
) -> Iterator[Read]:
    """The trees ``git grep`` reads: tracked files, or the working tree with ``--no-index``.

    Operands before a ``--`` are revisions and pathspecs are the words after it;
    with no ``--`` an operand is a path only if it exists. An exclusion that is
    surely understood (:func:`git_pathspec.exclusion_of`) is kept from the read,
    unless ``redefined`` says pathspecs mean something else here; a pathspec with
    other magic cannot be placed and is left out, so the search is judged over the
    rest. ``foreign`` (a moved work tree) reads every file,
    because the project's index does not say what that tree tracks.
    """
    for word in arguments:
        if unknown_tilde(word):
            raise UncertainReadRootError(word, _UNKNOWN_TILDE)
    # `--untracked` is really tracked plus non-ignored untracked files; ALL is the safe superset.
    view = (
        TreeView.ALL
        if foreign or any(word in _GIT_GREP_WORKING_TREE_FLAGS for word in arguments)
        else TreeView.TRACKED
    )
    named = _without_unread_redirections(
        arguments[arguments.index(_END_OF_OPTIONS) + 1 :]
        if _END_OF_OPTIONS in arguments
        else scan.operands
    )
    for word in named:
        if _EXPANSION_MARK.search(word):
            # A pathspec (or a path that may be one) only the running shell can place.
            raise UncertainReadRootError(word, "a git grep path only the running shell can place")
    if cwd is not None and any(_PARENT in word.split("/") for word in named):
        # git runs from where the directory's links really lead, and resolves `..` from there.
        cwd = os.path.realpath(cwd)
    if _END_OF_OPTIONS in arguments:
        candidates = named
    else:
        candidates = [operand for operand in scan.operands if _exists(operand, cwd)]
    roots = tuple(c for c in candidates if not c.startswith(_PATHSPEC_MAGIC_PREFIX))
    if not roots or scan.default_root_possible:
        roots = (*roots, ".")
    # git reads a tracked link as a link; only a working-tree read is not proven so.
    follows = LinkFollow.ALL if view is TreeView.ALL else LinkFollow.NONE
    skip = None if redefined else _left_out_by_git(named, cwd)
    for root in _placed(roots, cwd):
        yield Read(root, view=view, skip=skip, follows=follows)


def _left_out_by_git(named: list[str], cwd: str | None) -> Callable[[str, bool], bool] | None:
    """The ``skip(path, is_dir)`` hook of the exclusions in ``named``, placed from ``cwd``."""
    exclusions = [found for word in named if (found := git_pathspec.exclusion_of(word))]
    if cwd is None or not exclusions:
        return None

    def skip(path: str, is_dir: bool) -> bool:
        relative = posixpath.relpath(path, cwd)
        return any(found.leaves_out(relative, is_dir=is_dir) for found in exclusions)

    return skip


def _exists(operand: str, cwd: str | None) -> bool:
    placed = _place(operand, cwd)
    return placed is not None and os.path.lexists(placed)


class _Listed(tuple[str, ...]):
    """The roots a producer lists files below, and which of those files it can list.

    ``typed`` says that the command itself spells the names out (``echo a.py``), so they hold
    only while no stage changes them.
    """

    rules: _Rules
    typed: bool

    def __new__(
        cls, roots: Iterable[str], rules: _Rules = _NO_RULES, *, typed: bool = False
    ) -> "_Listed":
        listed = super().__new__(cls, roots)
        listed.rules = rules
        listed.typed = typed
        return listed


#: Commands that open what they are handed and nothing beside it.
_PLAIN_READERS: Final[frozenset[str]] = _GREP_COMMANDS | frozenset(
    {"cat", "head", "tail", "wc", "nl", "tac", "sort", "cksum", "file", "awk", "less", "jq"}
    | {"md5sum", "sha1sum", "sha256sum", "sha512sum", "ls", "stat", "du", "strings", "xxd"}
)
#: The ones that show what a file holds, and not only its name or size.
_LIST_OPENERS: Final[frozenset[str]] = _PLAIN_READERS - {"ls", "stat", "du"}
#: Commands whose effect on the shell ends with the substitution they stand in.
_MOVES_THE_SHELL: Final[frozenset[str]] = _DIRECTORY_CHANGERS | {
    _POPD,
    _EVAL,
    _ALIAS,
    _SET,
    _SHOPT,
}
#: ``xargs`` options that leave each listed line one whole operand of its own.
_XARGS_PLAIN_OPTION: Final[re.Pattern[str]] = re.compile(
    r"-[0rt]+|-[nLP]\d+|--null|--no-run-if-empty|--verbose|--max-(?:args|procs|lines)=\d+"
)
_XARGS_PLAIN_COUNT: Final[frozenset[str]] = frozenset({"-n", "-L", "-P"})
#: Stages that hand on lines they were given and add none, when given no operand.
_LINE_KEEPERS: Final[frozenset[str]] = frozenset({"sort", "uniq", "head", "tail", "tac", "shuf"})
_LINE_KEEPING_WORD: Final[re.Pattern[str]] = re.compile(r"-(?:[A-Zabd-z0-9]+|n\+?\d+)|\+?\d+")


#: ``xargs -a FILE``, alone or in a cluster of options without a value: the list is that file.
_XARGS_LIST_FILE: Final[re.Pattern[str]] = re.compile(r"-[0rtpxo]*a.*|--arg-file(?:=.*)?")
#: ``xargs -I{} cat {}``: each line is put in place of the mark.
_XARGS_PUT_IN: Final[str] = "-I"


def _handed_by_xargs(xargs: list[str], fed_by: tuple[str, ...] | None) -> tuple[str, ...] | None:
    """What ``xargs`` hands its command of the paths a pipe feeds it; None when it is unknown.

    A list file takes the place of the pipe. A typed path holds only while
    it is handed on as it is: ``-I{} cat lib/{}`` and a script make another name of it.
    """
    options = xargs[: len(xargs) - len(_xargs_command(xargs))]
    if any(map(_XARGS_LIST_FILE.fullmatch, options)):
        return None
    if not isinstance(fed_by, _Listed) or _is_opened_as_listed(xargs):
        return fed_by
    return None if fed_by.typed else tuple(fed_by)


def _is_opened_as_listed(xargs: list[str]) -> bool:
    """Does ``xargs`` hand the listed paths, unchanged, to a command that opens only those?"""
    if any(word.startswith("<") for word in xargs):
        return False
    index = 1
    mark = ""
    while index < len(xargs) and xargs[index].startswith("-"):
        if xargs[index] in _XARGS_PLAIN_COUNT:
            index += 1
        elif xargs[index] == _XARGS_PUT_IN:
            index += 1
            mark = xargs[index] if index < len(xargs) else ""
        elif xargs[index].startswith(_XARGS_PUT_IN):
            mark = xargs[index].removeprefix(_XARGS_PUT_IN)
        elif not _XARGS_PLAIN_OPTION.fullmatch(xargs[index]):
            return False
        index += 1
    if mark and any(mark in word and word != mark for word in xargs[index:]):
        # `-I{} cat lib/{}` opens another path than the listed one.
        return False
    # `(find . | xargs cat)`: the segment as written still holds the group's closer.
    return index < len(xargs) and xargs[index].rstrip(")}`") in _PLAIN_READERS


def _keeps_lines(words: list[str]) -> bool:
    """Is this stage of a pipe one that hands on lines it was given, and no other?"""
    return words[0] in _LINE_KEEPERS and all(map(_LINE_KEEPING_WORD.fullmatch, words[1:]))


#: A path the shell and ``xargs`` both take as it is written: no quote, blank or expansion.
_PLAIN_PATH: Final[re.Pattern[str]] = re.compile(r"(?!-)[A-Za-z0-9_./@%+=:,-]+")
#: The same with a file pattern in it.
_PLAIN_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?!-)[A-Za-z0-9_./@%+=:,*?-]+")
_LINE_FORMATS: Final[frozenset[str]] = frozenset({"'%s\\n'", '"%s\\n"'})
_LS: Final[str] = "ls"
#: ``ls`` options that change the order only, or name a folder instead of what it holds (``-d``).
_LS_NAMES_ONLY: Final[re.Pattern[str]] = re.compile(r"-[1rtUSd]+")
_LS_FOLDER_ITSELF: Final[str] = "d"
#: The most entries of a folder looked at to learn what a pattern names.
_LS_MOST_ENTRIES: Final[int] = 5_000


def _typed_paths(words: list[str], segment: str) -> _Listed | None:
    """The paths ``echo`` or ``printf '%s\\n'`` prints, or None when the text may hold others."""
    written = segment.split()
    if words[0] == _ECHO and written == words:
        paths = words[1:]
    elif (
        words[0] == _PRINTF
        and len(written) == len(words) > 1
        and written[1] in _LINE_FORMATS
        and written[2:] == words[2:]
    ):
        paths = words[2:]
    else:
        return None
    if not paths or not all(map(_PLAIN_PATH.fullmatch, paths)):
        return None
    return _Listed(paths, typed=True)


def _ls_lists(words: list[str], current: tuple[str, ...]) -> _Listed | None:
    """The files ``ls src/*.py`` names, or None when it may print another name.

    ``ls`` prints the names inside a folder without the folder, and ``xargs`` cuts a name at a
    blank: with either among what is named now, the list says nothing about what is read.
    """
    if words[0] != _LS:
        return None
    options = [word for word in words[1:] if word.startswith("-")]
    operands = [word for word in words[1:] if not word.startswith("-")]
    if not operands or not all(map(_LS_NAMES_ONLY.fullmatch, options)):
        return None
    folder_itself = any(_LS_FOLDER_ITSELF in option for option in options)
    folders: list[str] = []
    names: list[str] = []
    found = 0
    for operand in operands:
        folder, name = posixpath.split(operand)
        if (
            not name
            or _PLAIN_PATTERN.fullmatch(operand) is None
            or _DIRECTORY_GLOB.search(folder)
            or _PARENT in operand.split("/")
        ):
            return None
        for base in current:
            matches = _plain_matches(folder or ".", name, base, folder_itself=folder_itself)
            if matches is None:
                return None
            found += matches
        folders.append(folder or ".")
        names.append(name.lower())
    if not found:
        return None
    return _Listed(dict.fromkeys(folders), _Rules(listed_names=tuple(names)), typed=True)


def _plain_matches(folder: str, name: str, base: str, *, folder_itself: bool) -> int | None:
    """How many entries of ``folder`` match ``name``; None when one is a folder or no plain path."""
    placed = _place(folder, base)
    if placed is None or not Path(placed).is_dir():
        return 0
    if not os.access(placed, os.R_OK | os.X_OK):
        return None
    matches = 0
    with os.scandir(placed) as entries:
        for count, entry in enumerate(entries):
            if count >= _LS_MOST_ENTRIES:
                return None
            if not fnmatch.fnmatchcase(entry.name, name):
                continue
            if _PLAIN_PATH.fullmatch(entry.name) is None or not (folder_itself or entry.is_file()):
                return None
            matches += 1
    return matches


def _find_lists(words: list[str]) -> _Listed:
    """The starting points of a ``find``, with the names every file it lists has."""
    listed = _Listed(_find_roots(words))
    first = next(
        (
            i
            for i, w in enumerate(words)
            if i
            and (w.startswith("-") or w in _FIND_EXPRESSION_STARTS)
            and w not in _FIND_LEADING_OPTIONS
        ),
        len(words),
    )
    names = find_listed_names(words[first:])
    # `find deep -name 'd*'` lists `deep` itself, and so all of it.
    starts = {posixpath.basename(root.rstrip("/")).lower() for root in listed}
    if (
        names is not None
        and not any(_UNPLACEABLE_ROOT.search(root) for root in listed)
        and not any(fnmatch.fnmatchcase(start, glob) for start in starts for glob in names)
    ):
        return _Listed(listed, _Rules(listed_names=names))
    return listed


def _execs_open_as_listed(words: list[str]) -> bool:
    """Is every command a ``find`` runs a plain reader of the one file it is handed?"""
    for index, word in enumerate(words):
        if word in FIND_EXEC_ACTIONS:
            inner = words[index + 1 : find_exec_end(words, index + 1)]
            if not inner or inner[0] not in _PLAIN_READERS:
                return False
            if any(_FIND_MATCH in each and each != _FIND_MATCH for each in inner):
                return False
    return True


def _find_roots(words: list[str]) -> tuple[str, ...]:
    """The starting points of a ``find`` command (``.`` when it names none)."""
    roots: list[str] = []
    for word in words[1:]:
        if word in _FIND_LEADING_OPTIONS and not roots:
            continue
        if word.startswith("-") or word in _FIND_EXPRESSION_STARTS:
            break
        roots.append(word)
    return tuple(roots) or (".",)


def _listed_roots(words: list[str]) -> tuple[str, ...] | None:
    """The roots of a search that prints file NAMES only (``grep -rl x src``), else None.

    Every name it prints lies under a root it was given, so a later ``xargs`` reads nothing
    outside them. None when that is not certain: an option that cannot be placed, no root
    given, a moved ``git``, or a pathspec ``git`` matches by its own rules.
    """
    found = search_command(words) if _is_search(words) else None
    if found is None:
        return _git_listed_roots(words)
    tool, start, relocated = found
    arguments, command = words[start:], words[start - 1]
    config = _rg_config_named.get()
    parsed = parse_arguments(
        grammar_for(command, git_grep=tool == TOOL_GIT, rg_config=config), arguments
    )
    listing = _NAMES_ONLY_FLAGS if tool == TOOL_RG else _NAMES_ONLY_FLAGS_NOT_RG
    if relocated or parsed.uncertain or not listing.intersection(parsed.flags):
        return None
    roots = scan_options(arguments, tool=tool, command=command, rg_config=config).operands
    if tool == TOOL_GIT and any(_GIT_MATCHED_PATHSPEC.search(root) for root in roots):
        return None
    return tuple(roots) or None


def _git_diff_lists(words: list[str]) -> _Listed | None:
    """The tracked files ``git diff --name-only`` lists, else None when it may name others."""
    deletions_out = any(_GIT_DIFF_NO_DELETED.fullmatch(word) for word in words)
    known = _GIT_DIFF_LIST_OPTIONS | (_GIT_DIFF_WITH_DELETED if deletions_out else frozenset())
    if _GIT_NAME_ONLY not in words or not all(
        word in known or _GIT_DIFF_NO_DELETED.fullmatch(word) for word in words
    ):
        return None
    return _Listed((".",), _Rules(tracked_only=True))


def _git_listed_roots(words: list[str]) -> tuple[str, ...] | None:
    """The folders git lists the files of (``git ls-files src``), else None.

    None for a moved ``git``, an option not known to keep the list below its folders, or a
    pathspec matched by git's own rules, but for ``*.py``: every path it lists ends so.
    """
    if words[:2] == [TOOL_GIT, _GIT_DIFF]:
        return _git_diff_lists(words[2:])
    if words[:2] != [TOOL_GIT, _GIT_LS_FILES]:
        return None
    roots: list[str] = []
    names: list[str] = []
    tracked = _GIT_LS_FILES_UNTRACKED.isdisjoint(words)
    options_over = False
    for word in words[2:]:
        if not options_over and word == _END_OF_OPTIONS:
            options_over = True
        elif not options_over and word.startswith("-"):
            if word not in _GIT_LS_FILES_OPTIONS:
                return None
        elif _GIT_NAME_ENDING.fullmatch(word):
            names.append(word.lower())
        elif _GIT_MATCHED_PATHSPEC.search(word):
            return None
        else:
            roots.append(word)
    if roots and names:
        return None
    return _Listed(roots or (".",), _Rules(listed_names=tuple(names), tracked_only=tracked))


def _find_execs_a_reader(words: list[str]) -> bool:
    """Does any ``-exec``-style action of a ``find`` command run a reader on what it finds?"""
    for index, word in enumerate(words):
        if word not in FIND_EXEC_ACTIONS:
            continue
        end = find_exec_end(words, index + 1)
        if _runs_a_reader(words[index + 1 : end]):
            return True
    return False


#: ``find`` actions that run their command in the directory of each match.
_FIND_DIRECTORY_ACTIONS: Final[frozenset[str]] = frozenset({"-execdir", "-okdir"})
_FIND_MATCH: Final[str] = "{}"
#: A ``..`` component anywhere in a word, which may be a whole ``sh -c`` body.
_PARENT_COMPONENT: Final[re.Pattern[str]] = re.compile(r"(?:^|[/\s'\"=])\.\.(?:$|[/\s'\";)])")


def _find_exec_reads(
    words: list[str], here: tuple[str, ...], depth: int, tracker: "_SearchCwds"
) -> Iterator[Read]:
    """The trees the command of each ``-exec``-style action of a ``find`` reads.

    The command is judged as a command in its own right, once per ``find`` root,
    with each ``{}`` standing for that root: every match lies under it, and the
    root's own read covers the links below it. ``-execdir``/``-okdir`` run from
    each match's directory, which lies under the root, so the command is placed
    from the root. A word built from ``{}`` that climbs with ``..``, or a relative
    ``..`` word in a command run from a match's directory, names a place relative
    to a match the guard cannot list: it is denied.
    """
    roots = _find_roots(words)
    for index, action in enumerate(words):
        if action not in FIND_EXEC_ACTIONS:
            continue
        end = find_exec_end(words, index + 1)
        inner = words[index + 1 : end]
        if not _runs_a_reader(inner):
            continue
        in_match_directory = action in _FIND_DIRECTORY_ACTIONS
        for word in inner:
            climbs = _PARENT_COMPONENT.search(word) is not None
            if climbs and (
                _FIND_MATCH in word or (in_match_directory and not word.startswith("/"))
            ):
                raise UncertainReadRootError(word, "a find action path that climbs out of a match")
        for root in roots:
            _check_any_deadline(root)
            command = shlex.join(word.replace(_FIND_MATCH, root) for word in inner)
            if in_match_directory:
                bases = tuple(
                    placed for base in here or (None,) if (placed := _place(root, base)) is not None
                )
                if not bases:
                    raise UncertainReadRootError(
                        root, "a find root only the running shell can place"
                    )
            else:
                bases = here
            yield from _reads(command, bases, depth + 1, tracker)


def _fd_exec_roots(words: list[str]) -> tuple[str, ...] | None:
    """Where ``fd`` walks when it runs a reader on each file, or None when it does not.

    ``fd [OPTIONS] [PATTERN] [PATH]...``: the first operand is the pattern, the
    rest (and each ``--search-path``) are roots, and with none it walks the
    current directory. ``-x``/``--exec`` and ``-X``/``--exec-batch`` take a
    command up to ``;``. An option this does not know is read as an operand,
    which can only add a root.
    """
    if posixpath.basename(words[0]) not in _FD_COMMANDS:
        return None
    operands: list[str] = []
    searched: list[str] = []
    base = ""
    runs_reader = False
    index = 1
    while index < len(words):
        word = words[index]
        index += 1
        if word == _END_OF_OPTIONS:
            operands.extend(words[index:])
            break
        command_start = _fd_exec_start(word)
        if command_start is not None:
            first = [command_start] if command_start else []
            end = next(
                (i for i in range(index, len(words)) if words[i] == _FD_EXEC_TERMINATOR),
                len(words),
            )
            runs_reader = runs_reader or _runs_a_reader([*first, *words[index:end]])
            index = end + 1
        elif word in (_FD_SEARCH_PATH, _FD_BASE_DIRECTORY) and index < len(words):
            if word == _FD_SEARCH_PATH:
                searched.append(words[index])
            else:
                base = words[index]
            index += 1
        elif word.startswith(_FD_SEARCH_PATH + "="):
            searched.append(word.partition("=")[2])
        elif word.startswith(_FD_BASE_DIRECTORY + "="):
            base = word.partition("=")[2]
        elif word in _FD_VALUE_OPTIONS:
            index += 1
        elif not word.startswith("-") or word == _LONE_DASH:
            operands.append(word)
    if not runs_reader:
        return None
    roots = (*operands[1:], *searched) or (".",)
    return tuple(posixpath.join(base, root) for root in roots) if base else roots


def _fd_exec_start(word: str) -> str | None:
    """The first word of the command an ``fd`` option runs, ``""`` when it follows, else None.

    ``-x``, ``-X`` (also clustered, ``-uX``), ``--exec`` and ``--exec-batch`` take
    the command from the next words; ``--exec=cat`` carries its first word.
    """
    if word.startswith("--"):
        name, equals, value = word.partition("=")
        if name not in _FD_EXEC_LONG:
            return None
        return value if equals else ""
    if word.startswith("-") and len(word) > 1 and word[1:].isalpha() and word[-1] in "xX":
        return ""
    return None


def _xargs_command(words: list[str]) -> list[str]:
    """The command ``xargs`` runs: the words after its own options."""
    index = 1
    while index < len(words) and words[index].startswith("-"):
        takes_value = words[index] in _XARGS_VALUE_FLAGS | _XARGS_LONG_VALUE_FLAGS
        index += 2 if takes_value else 1
    return words[index:]


# --- Readers of a whole directory that are not a search -----------------------------------------
#
# A command that hands a directory to `find -exec`, `xargs`, an archiver, a copier or a
# directory diff puts every file under it into its output, whatever flags it carries. The
# rule is fail closed: only a command on the short allowlist below is known to open no file
# for its content, so every other command word (an unresolvable one, a wrapper around
# nothing, a shell, an interpreter) counts as a reader of every root it is handed.

_XARGS_LONG_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--arg-file",
        "--delimiter",
        "--max-args",
        "--max-procs",
        "--max-lines",
        "--max-chars",
        "--eof",
        "--process-slot-var",
    }
)
# Matched on the exact bare word: `./ls` and `/tmp/ls` are not `ls`.
_CONTENT_FREE_COMMANDS: Final[frozenset[str]] = frozenset(
    {
        "echo",
        "printf",
        "true",
        "false",
        "ls",
        "stat",
        "basename",
        "dirname",
        "test",
        "[",
        "rm",
        "rmdir",
        "chmod",
        "chown",
        "touch",
        "mkdir",
    }
)
# The git commands that work on revisions and paths by name and open no file they are handed.
_GIT_NAME_COMMANDS: Final[frozenset[str]] = frozenset(
    {
        "branch",
        "check-ignore",
        "describe",
        "ls-files",
        "ls-tree",
        "merge-base",
        "name-rev",
        "rev-list",
        "rev-parse",
    }
)
# The global git options that may stand before one, with the words each takes up.
_GIT_PLAIN_OPTIONS: Final[dict[str, int]] = {"-C": 2, "--no-pager": 1}
_DIFF_COMMANDS: Final[frozenset[str]] = frozenset({"diff", "sdiff", "diff3", "colordiff"})
_ARCHIVE_COMMANDS: Final[frozenset[str]] = frozenset({"zip", "7z", "7za", "7zr"})
_TAR_COMMANDS: Final[frozenset[str]] = frozenset({"tar", "gtar", "bsdtar"})
# The last operand of these is where the copy goes, which is not read.
_COPY_COMMANDS: Final[frozenset[str]] = frozenset({"cp", "rsync", "scp"})
_CP: Final[str] = "cp"
_COPY_TARGET_DIRECTORY_OPTION: Final[str] = "--target-directory"
_TAR_DIRECTORY_OPTIONS: Final[frozenset[str]] = frozenset({"-C", "--directory"})
#: tar modes that read only the archive (#927): extract and list. ``-C`` and the member
#: names then say where tar writes or what it lists, never a path it reads.
_TAR_ARCHIVE_ONLY_MODES: Final[frozenset[str]] = frozenset("xt")
#: tar modes that read the paths they are handed: create, append, update, catenate, diff.
_TAR_PATH_READING_MODES: Final[frozenset[str]] = frozenset("cruAd")
_TAR_ARCHIVE_ONLY_LONG: Final[frozenset[str]] = frozenset({"--extract", "--get", "--list"})
#: Every other long mode option, which reads paths or rewrites the archive (``--delete``).
_TAR_OTHER_MODE_LONG: Final[frozenset[str]] = frozenset(
    {"--create", "--append", "--update", "--catenate", "--concatenate", "--diff", "--compare"}
    | {"--delete", "--test-label"}
)
#: Short options whose value follows (attached or as the next word): the rest of a
#: cluster after one of them is its value, never more option letters.
_TAR_VALUE_LETTERS: Final[frozenset[str]] = frozenset("fCTXbHKNgLFVI")
#: The files an archive-only tar reads besides the archive: its member and exclude lists.
_TAR_LIST_FILE_SHORT: Final[frozenset[str]] = frozenset({"-T", "-X"})
_TAR_LIST_FILE_LONG: Final[frozenset[str]] = frozenset({"--files-from", "--exclude-from"})
#: Long options whose value is a program tar runs (#933 review). Its value is judged as a
#: command, and an extraction carrying one is never archive-only.
_TAR_PROGRAM_LONG: Final[frozenset[str]] = frozenset(
    {"--to-command", "--use-compress-program", "--info-script", "--new-volume-script"}
    | {"--rsh-command", "--checkpoint-action"}
)
#: The ``--checkpoint-action`` value that runs a command: ``exec=<command>``.
_TAR_CHECKPOINT_EXEC: Final[str] = "exec="
_TAR_CHECKPOINT_ACTION: Final[str] = "--checkpoint-action"
#: Short options whose value is a program: ``-I`` (compressor), ``-F`` (info script).
_TAR_PROGRAM_LETTERS: Final[frozenset[str]] = frozenset("IF")
#: The shortest abbreviation of a long option GNU tar is credited with resolving here.
_TAR_ABBREVIATION_MIN: Final[int] = 4
#: Long options whose value may be the next word.
_TAR_LONG_VALUE_OPTIONS: Final[frozenset[str]] = (
    frozenset({"--file", "--directory"}) | _TAR_LIST_FILE_LONG
)
_GIT_DIFF_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"diff", "difftool"})
_GIT_NO_INDEX_FLAG: Final[str] = "--no-index"
_LONE_DASH: Final[str] = "-"
_PARENT: Final[str] = ".."
_LONG_OPTION_PREFIX: Final[str] = "--"


_CPIO: Final[str] = "cpio"
#: ``cpio`` modes that read the paths listed on stdin: copy-out and pass-through.
_CPIO_READING_LETTERS: Final[frozenset[str]] = frozenset("op")
_CPIO_READING_LONG: Final[frozenset[str]] = frozenset({"--create", "--pass-through"})
#: ``python -m <module> -c|--create`` archives every path it is handed, recursively.
_PYTHON: Final[re.Pattern[str]] = re.compile(r"python[0-9.]*")
_PYTHON_ARCHIVE_MODULES: Final[frozenset[str]] = frozenset({"zipfile", "tarfile"})
_PYTHON_ARCHIVE_CREATE: Final[frozenset[str]] = frozenset({"-c", "--create"})
_PYTHON_MODULE_OPTION: Final[str] = "-m"
_PAX: Final[str] = "pax"
_PAX_WRITE_LETTER: Final[str] = "w"
_JAR: Final[str] = "jar"
#: ``jar`` modes that add files: create and update, as a bundle (``cf``) or option.
_JAR_WRITING_LETTERS: Final[frozenset[str]] = frozenset("cu")
_JAR_WRITING_LONG: Final[frozenset[str]] = frozenset({"--create", "--update"})


def _short_letters(arguments: list[str]) -> set[str]:
    """Every letter of the short option clusters in ``arguments`` (``-ov`` gives o, v)."""
    return {
        letter
        for word in arguments
        if word.startswith("-") and not word.startswith(_LONG_OPTION_PREFIX)
        for letter in word[1:]
    }


def _cpio_reads_listed(words: list[str]) -> bool:
    """Is ``words`` a ``cpio`` in copy-out or pass-through mode (it reads what stdin lists)?"""
    arguments = words[1:]
    return bool(_short_letters(arguments) & _CPIO_READING_LETTERS) or any(
        word in _CPIO_READING_LONG for word in arguments
    )


def _python_archive_roots(arguments: list[str]) -> tuple[str, ...] | None:
    """The paths ``python -m zipfile|tarfile -c ARCHIVE PATH...`` reads, else None."""
    for index, word in enumerate(arguments):
        if word == _PYTHON_MODULE_OPTION and index + 1 < len(arguments):
            module, after = arguments[index + 1], arguments[index + 2 :]
        elif word.startswith(_PYTHON_MODULE_OPTION) and len(word) > len(_PYTHON_MODULE_OPTION):
            module, after = word[len(_PYTHON_MODULE_OPTION) :], arguments[index + 1 :]
        else:
            continue
        if module in _PYTHON_ARCHIVE_MODULES and any(w in _PYTHON_ARCHIVE_CREATE for w in after):
            return tuple(path_operands(after))
        return None
    return None


def _pax_roots(arguments: list[str]) -> tuple[str, ...] | None:
    """The paths ``pax -w`` (write mode) archives, else None."""
    if _PAX_WRITE_LETTER not in _short_letters(arguments):
        return None
    return tuple(path_operands(arguments))


def _jar_roots(arguments: list[str]) -> tuple[str, ...] | None:
    """The paths ``jar`` adds in create or update mode (``cf``, ``-c``, ``--create``), else None."""
    if not arguments:
        return None
    bundled = not arguments[0].startswith("-")
    letters = set(arguments[0]) if bundled else _short_letters(arguments)
    if not letters & _JAR_WRITING_LETTERS and not any(w in _JAR_WRITING_LONG for w in arguments):
        return None
    return tuple(path_operands(arguments[1:] if bundled else arguments))


def _runs_a_reader(command: list[str]) -> bool:
    """Does the command a ``find -exec`` or ``xargs`` runs possibly open what it is handed?

    An empty command runs nothing (``xargs`` alone runs ``echo``). A command made only of
    wrappers has no command word to prove harmless, so it counts.
    """
    if not command:
        return False
    _wrappers, start = peel_command_wrappers(command)
    if start >= len(command):
        return True
    if command[start] == TOOL_GIT:
        return not _git_opens_no_file(command[start + 1 :])
    return command[start] not in _CONTENT_FREE_COMMANDS


def _git_opens_no_file(arguments: list[str]) -> bool:
    """Does ``git`` with ``arguments`` take what it is handed as a name, never opening it?

    Any global option but ``-C`` and ``--no-pager`` counts as unknown: it may name a program.
    """
    position = 0
    while position < len(arguments) and arguments[position] in _GIT_PLAIN_OPTIONS:
        position += _GIT_PLAIN_OPTIONS[arguments[position]]
    return position < len(arguments) and arguments[position] in _GIT_NAME_COMMANDS


def _directory_reader_roots(words: list[str]) -> tuple[str, ...] | None:
    """The paths a directory-reading command is handed, or None when it is not one.

    Every path operand counts, whatever the flags: ``diff a b`` compares the files of two
    directories without ``-r``, and an archiver takes a directory whole. An option's value
    is counted too (it costs nothing when it names no directory with a protected file).
    ``git diff --no-index`` is the only ``git`` form here: without it the diff reads
    history and the index, which this module does not judge.
    """
    head = posixpath.basename(words[0])
    arguments = words[1:]
    if head in _DIFF_COMMANDS:
        # The value is a pattern of names to leave out, never a path that is read.
        excluded = _EXCLUDE_OPTION + "="
        return tuple(path_operands([word for word in arguments if not word.startswith(excluded)]))
    if head in _ARCHIVE_COMMANDS:
        return tuple(path_operands(arguments))
    if head in _TAR_COMMANDS:
        if _tar_reads_only_its_archive(arguments):
            return _tar_archive_only_roots(arguments)
        return _tar_roots(arguments)
    if head in _COPY_COMMANDS:
        return _copy_sources(head, arguments)
    if head == TOOL_GIT:
        return _git_no_index_roots(arguments)
    if _PYTHON.fullmatch(head):
        return _python_archive_roots(arguments)
    if head == _PAX:
        return _pax_roots(arguments)
    if head == _JAR:
        return _jar_roots(arguments)
    if head in _RECURSIVE_COMPRESSORS:
        return _recursive_compressor_roots(arguments)
    return None


#: Compressors whose ``-r``/``--recursive`` descends into every directory they are handed.
#: ``bzip2`` and ``xz`` take no recursive option, so they read only the files named.
_RECURSIVE_COMPRESSORS: Final[frozenset[str]] = frozenset(
    {"gzip", "gunzip", "pigz", "unpigz", "zstd", "unzstd", "zstdmt"}
)
_RECURSIVE_LETTER: Final[str] = "r"
_RECURSIVE_LONG: Final[str] = "--recursive"
#: The shortest abbreviation of ``--recursive`` GNU getopt is taken to accept (``--rec``).
_RECURSIVE_ABBREVIATION: Final[int] = len("--rec")


def _recursive_compressor_roots(arguments: list[str]) -> tuple[str, ...] | None:
    """The paths a compressor reads recursively (``gzip -r``, ``zstd -r -c``), else None."""
    recursive = _RECURSIVE_LETTER in _short_letters(arguments) or any(
        len(name := word.partition("=")[0]) >= _RECURSIVE_ABBREVIATION
        and _RECURSIVE_LONG.startswith(name)
        for word in arguments
    )
    return tuple(path_operands(arguments)) if recursive else None


def _handed_folder(
    program: str, value: str, bases: tuple[str, ...], moved_unknown: bool
) -> HandedFolder:
    """What the run of ``program`` is handed as ``value``, placed from each of ``bases``."""
    places = () if moved_unknown else tuple(_place(program, base) for base in bases)
    unlisted = _unplaced_reads.set(None)
    try:
        reads = tuple(_reads_from_each((value,), bases))
        return HandedFolder(places, value, reads, moved_unknown)
    except ReadRootDeadlineError:
        raise
    except UncertainReadRootError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an argument that cannot be placed is handed to the caller, which warns",
            level=logging.DEBUG,
        )
        return HandedFolder(places, value, None, moved_unknown)
    finally:
        _unplaced_reads.reset(unlisted)


def _program_operand_reads(operand: str, bases: tuple[str, ...]) -> list[Read]:
    """The trees one program operand may hand a script, or none when it is set aside (#988).

    An operand only the running shell can place (``"$D"``, a :class:`ShellPlacedRootError`)
    is recorded in the caller's list as a doubt rather than raised, so the run's other
    operands are still judged. Any other failure (an extended glob, a dot glob, a rebound
    tilde, a ``/proc/self`` view, the search deadline) raises as before.
    """
    # With no list for doubts bound, a word this module cannot model raises here.
    unlisted = _unplaced_reads.set(None)
    try:
        return list(_reads_from_each((operand,), bases))
    except ShellPlacedRootError:
        unplaced = _unplaced_program_operands.get()
        if unplaced is None:
            raise
        unplaced.append(operand)
        return []
    except ReadRootDeadlineError:
        raise
    except UncertainReadRootError as exc:
        raise UncertainProgramOperandError(exc.token, str(exc)) from exc
    finally:
        _unplaced_reads.reset(unlisted)


def _without_unread_redirections(arguments: list[str]) -> list[str]:
    """``arguments`` less each redirection that reads no file, with its word.

    That is an output redirection (``> f``, ``2>&1``, ``&>f``) and a here-string, whose word
    is text (GitHub #990). An input redirection (``<``, ``<&``, ``<>``) is kept: the file it
    names is read.
    """
    kept: list[str] = []
    index = 0
    while index < len(arguments):
        word = arguments[index]
        here_string = _HERE_STRING_WORD.match(word)
        if here_string is not None:
            index += 1 if here_string.end() < len(word) else 2
            continue
        if _BARE_REDIRECTION.fullmatch(word) and _is_output_redirection(word):
            index += 2
            continue
        if _REDIRECTION_WORD.fullmatch(word) and _is_output_redirection(word):
            index += 1
            continue
        kept.append(word)
        index += 1
    return kept


def _is_output_redirection(word: str) -> bool:
    """Does the redirection ``word`` only write (``>``, ``>>``, ``&>``, ``>&``), never read?"""
    operator = word.lstrip("0123456789")
    return operator.startswith((">", "&>"))


def path_operands(arguments: list[str]) -> list[str]:
    """The words of ``arguments`` that can be a path: operands, and values attached to ``--opt=``."""
    operands: list[str] = []
    options_ended = False
    for word in arguments:
        if options_ended:
            operands.append(word)
        elif word == _END_OF_OPTIONS:
            options_ended = True
        elif word.startswith(_LONG_OPTION_PREFIX):
            _option, equals, value = word.partition("=")
            if equals and value:
                operands.append(value)
        elif word != _LONE_DASH and not word.startswith("-"):
            operands.append(word)
    return operands


def _copy_sources(command: str, arguments: list[str]) -> tuple[str, ...]:
    """The operands of ``cp``/``rsync``/``scp`` that are read: all but the destination.

    The destination is the ``-t``/``--target-directory`` value of ``cp`` (for ``rsync``
    ``-t`` is ``--times``, which takes no value), else the last operand; a lone operand
    is judged (the command is malformed or reads it).
    """
    operands: list[str] = []
    destination_is_option = False
    skip_next = False
    for word in arguments:
        if skip_next:
            skip_next = False
            continue
        is_short_target = (
            command == _CP
            and word.startswith("-")
            and not word.startswith(_LONG_OPTION_PREFIX)
            and word.endswith("t")
        )
        if (word == _COPY_TARGET_DIRECTORY_OPTION and command == _CP) or is_short_target:
            destination_is_option = True
            skip_next = True
        elif command == _CP and word.startswith(_COPY_TARGET_DIRECTORY_OPTION + "="):
            destination_is_option = True
        else:
            operands.extend(path_operands([word]))
    if not destination_is_option and len(operands) > 1:
        operands = operands[:-1]
    return tuple(operands)


#: Option letters that make a copier descend into a directory it is handed.
_COPY_RECURSIVE_LETTERS: Final[dict[str, str]] = {"cp": "rRa", "rsync": "ra", "scp": "r"}
_COPY_RECURSIVE_LONG: Final[tuple[str, ...]] = ("--recursive", "--archive")
_TAR_FILE_LONG: Final[str] = "--file"


def _single_file_words(words: list[str]) -> frozenset[str]:
    """The words a directory reader takes as one file, never as a tree it descends.

    Every operand of ``cp``/``rsync``/``scp`` without a recursive option (a
    directory there is skipped, not read), the archive ``zip`` writes, and the
    archive ``tar`` names with ``f``. An option only known at run time may be the
    recursive one, so it proves nothing.
    """
    head = posixpath.basename(words[0])
    arguments = words[1:]
    letters = _COPY_RECURSIVE_LETTERS.get(head)
    if letters is not None:
        recursive = any(
            _EXPANSION_MARK.search(word)
            or (
                # GNU getopt takes any unambiguous abbreviation (`--rec`).
                len(word.partition("=")[0]) > 3
                and any(full.startswith(word.partition("=")[0]) for full in _COPY_RECURSIVE_LONG)
            )
            or (
                not word.startswith(_LONG_OPTION_PREFIX)
                and any(letter in word[1:] for letter in letters)
            )
            for word in arguments
            if word.startswith("-")
        )
        return frozenset() if recursive else frozenset(path_operands(arguments))
    if head in _ARCHIVE_COMMANDS:
        operands = path_operands(arguments)
        return frozenset(operands[:1])
    if head in _TAR_COMMANDS:
        return frozenset(_tar_archive_names(arguments))
    return frozenset()


def _tar_archive_names(arguments: list[str]) -> list[str]:
    """The archive names ``tar`` takes with ``f`` (``cf NAME``, ``-czf NAME``, ``--file=NAME``)."""
    names: list[str] = []
    for index, word in enumerate(arguments):
        following = arguments[index + 1] if index + 1 < len(arguments) else ""
        if word.startswith(_TAR_FILE_LONG + "="):
            names.append(word.partition("=")[2])
        elif word == _TAR_FILE_LONG or (
            (word.startswith("-") or index == 0)
            and not word.startswith(_LONG_OPTION_PREFIX)
            and word.endswith("f")
        ):
            names.append(following)
    return names


def _tar_modes(arguments: list[str]) -> set[str] | None:
    """The mode letters and long mode options ``tar`` is given; None when one is unknowable.

    The old-style leading bundle (``xzf``) is all letters. In a dash cluster the letters
    stop at one that takes a value (``-Cdest`` is ``C`` and its value). A word the shell
    expands at run time may be any mode, so it makes the mode unknowable.
    """
    modes: set[str] = set()
    words = arguments
    if arguments and not arguments[0].startswith("-"):
        if _EXPANSION_MARK.search(arguments[0]):
            return None
        modes |= set(arguments[0])
        words = arguments[1:]
    value_next = False
    for word in words:
        if value_next:
            # The value of the option before it (`-f "$OUT"`), whatever it expands to.
            value_next = False
            continue
        if _EXPANSION_MARK.search(word):
            # Any other word the shell expands may turn out to be a mode option.
            return None
        if not word.startswith("-") or word == _LONE_DASH:
            continue
        if word.startswith(_LONG_OPTION_PREFIX):
            name, equals, _value = word.partition("=")
            if name in _TAR_ARCHIVE_ONLY_LONG or name in _TAR_OTHER_MODE_LONG:
                modes.add(name)
            value_next = not equals and name in _TAR_LONG_VALUE_OPTIONS
            continue
        for position, letter in enumerate(word[1:], start=1):
            modes.add(letter)
            if letter in _TAR_VALUE_LETTERS:
                value_next = position == len(word) - 1
                break
    return modes


def _tar_program_option(word: str) -> str | None:
    """The program-running long option ``word`` names, abbreviations included, or None."""
    name = word.partition("=")[0]
    if name in _TAR_PROGRAM_LONG:
        return name
    if len(name) < _TAR_ABBREVIATION_MIN:
        return None
    matches = [full for full in _TAR_PROGRAM_LONG if full.startswith(name)]
    return matches[0] if len(matches) == 1 else None


def _tar_program_values(arguments: list[str]) -> list[str]:
    """The command of each program-running option ``tar`` is given (#933 review).

    ``--to-command``, ``-I``/``--use-compress-program``, ``-F``/``--info-script``,
    ``--new-volume-script``, ``--rsh-command`` and ``--checkpoint-action=exec=...`` each
    run their value. A program letter in an old-style leading bundle takes a value from a
    later word the bundle order decides, which is not paired here, so it raises.
    """
    if arguments and not arguments[0].startswith("-") and _TAR_PROGRAM_LETTERS & set(arguments[0]):
        raise UncertainReadRootError(
            arguments[0], "a tar bundle naming a program option, whose command is not paired"
        )
    values: list[str] = []
    index = 0
    while index < len(arguments):
        word = arguments[index]
        following = arguments[index + 1] if index + 1 < len(arguments) else None
        index += 1
        if word.startswith(_LONG_OPTION_PREFIX):
            option = _tar_program_option(word)
            if option is None:
                continue
            _name, equals, value = word.partition("=")
            if not equals:
                if following is None:
                    continue
                value, index = following, index + 1
            if option == _TAR_CHECKPOINT_ACTION:
                if not value.startswith(_TAR_CHECKPOINT_EXEC):
                    continue
                value = value[len(_TAR_CHECKPOINT_EXEC) :]
            values.append(value)
        elif word.startswith("-") and word != _LONE_DASH:
            for position, letter in enumerate(word[1:], start=1):
                if letter not in _TAR_VALUE_LETTERS:
                    continue
                rest = word[position + 1 :]
                if not rest and following is not None:
                    rest, index = following, index + 1
                if letter in _TAR_PROGRAM_LETTERS and rest:
                    values.append(rest)
                break
    return values


def _tar_reads_only_its_archive(arguments: list[str]) -> bool:
    """Is this ``tar`` an extraction or listing and nothing else (#927)?

    Only when every mode it is given is ``x``/``t`` (or ``--extract``/``--get``/``--list``)
    and none reads paths. No mode, two modes, a mode word only the shell knows, or an
    abbreviated long option the hook does not resolve all leave it judged as reading.
    """
    modes = _tar_modes(arguments)
    if modes is None or _tar_program_values(arguments):
        return False
    if any(_tar_program_option(word) for word in arguments if word.startswith("--")):
        # `--checkpoint-action` with no exec value, or a program option with no value.
        return False
    archive_only = modes & (_TAR_ARCHIVE_ONLY_MODES | _TAR_ARCHIVE_ONLY_LONG)
    reading = modes & (_TAR_PATH_READING_MODES | _TAR_OTHER_MODE_LONG)
    abbreviated = any(
        word.startswith(_LONG_OPTION_PREFIX)
        and word.partition("=")[0] not in (_TAR_ARCHIVE_ONLY_LONG | _TAR_OTHER_MODE_LONG)
        and any(
            full.startswith(word.partition("=")[0])
            for full in _TAR_ARCHIVE_ONLY_LONG | _TAR_OTHER_MODE_LONG
        )
        for word in arguments
    )
    return bool(archive_only) and not reading and not abbreviated


def _tar_archive_only_roots(arguments: list[str]) -> tuple[str, ...]:
    """What an extraction or listing reads: its archive and any member or exclude list file.

    The archive is opened from the working directory; ``-C`` moves only where members go.
    """
    roots: list[str] = []
    base: str | None = None
    archives = {name for name in _tar_archive_names(arguments) if name != _LONE_DASH}
    words = arguments[1:] if arguments and not arguments[0].startswith("-") else arguments
    index = 0
    while index < len(words):
        word = words[index]
        following = words[index + 1] if index + 1 < len(words) else None
        directory: str | None = None
        listed: str | None = None
        if word in _TAR_DIRECTORY_OPTIONS and following is not None:
            directory, index = following, index + 1
        elif word.startswith("--directory="):
            directory = word.partition("=")[2]
        elif word.startswith("-C") and len(word) > 2 and not word.startswith(_LONG_OPTION_PREFIX):
            directory = word[2:]
        elif word in _TAR_LIST_FILE_SHORT and following is not None:
            listed, index = following, index + 1
        elif word.partition("=")[0] in _TAR_LIST_FILE_LONG and "=" in word:
            listed = word.partition("=")[2]
        elif word in _TAR_LIST_FILE_LONG and following is not None:
            listed, index = following, index + 1
        if directory is not None:
            base = _under(base, directory)
        if listed:
            # Read from the cwd or, by some tars, from the `-C` directory: both count.
            roots.extend((listed, _under(base, listed)))
        index += 1
    roots.extend(archives)
    return tuple(dict.fromkeys(roots))


def _tar_roots(arguments: list[str]) -> tuple[str, ...]:
    """The paths ``tar`` reads, each placed under the ``-C`` directory in force where it stands.

    A leading bundle without a dash (``tar cf - deep``) is the mode, not a path.
    """
    roots: list[str] = []
    base: str | None = None
    words = arguments[1:] if arguments and not arguments[0].startswith("-") else arguments
    index = 0
    while index < len(words):
        word = words[index]
        directory: str | None = None
        if word in _TAR_DIRECTORY_OPTIONS and index + 1 < len(words):
            directory = words[index + 1]
            index += 1
        elif word.startswith("--directory="):
            directory = word.partition("=")[2]
        elif word.startswith("-C") and not word.startswith(_LONG_OPTION_PREFIX) and len(word) > 2:
            directory = word[2:]
        if directory is not None:
            base = _under(base, directory)
            roots.append(base)
        else:
            roots.extend(_under(base, operand) for operand in path_operands([word]))
        index += 1
    return tuple(roots)


def _git_no_index_roots(arguments: list[str]) -> tuple[str, ...] | None:
    """The two paths of ``git diff --no-index``, or None for any other ``git`` command."""
    base: str | None = None
    position = 0
    while position < len(arguments) and arguments[position].startswith("-"):
        option = arguments[position]
        if option == "-C" and position + 1 < len(arguments):
            base = _under(base, arguments[position + 1])
        position += 2 if option in _GIT_OPTIONS_TAKING_VALUE else 1
    if position >= len(arguments) or arguments[position] not in _GIT_DIFF_SUBCOMMANDS:
        return None
    rest = arguments[position + 1 :]
    if _GIT_NO_INDEX_FLAG not in rest:
        return None
    return tuple(_under(base, operand) for operand in path_operands(rest))


def _under(base: str | None, path: str) -> str:
    """``path`` read from ``base``: unchanged when absolute or when there is no base."""
    if base is None or posixpath.isabs(path):
        return path
    return posixpath.join(base, path)


def _place(
    root: str, cwd: str | None, *, unplaceable: re.Pattern[str] = _UNPLACEABLE_ROOT
) -> str | None:
    """The absolute, normalised form of ``root``, or None when it cannot be placed."""
    anchored = _anchored(root, cwd, unplaceable)
    return None if anchored is None else posixpath.normpath(anchored)


_TILDE: Final[str] = "~"
_TILDE_SHELL_STATE: Final[tuple[str, ...]] = ("+", "-")
#: A ``HOME`` that is not read as ``$HOME``/``${HOME}``: an assignment, ``export``,
#: ``declare``, ``read``, ``printf -v``, ``for``, ``unset``. A bare ``~`` then expands to
#: whatever the command set, which the hook cannot know.
_HOME_REBINDING: Final[re.Pattern[str]] = re.compile(r"(?<![\w$])(?<!\$\{)HOME\b")
#: Whether the command being read may reassign HOME: set by :func:`search_reads`.
_home_rebound: Final[contextvars.ContextVar[bool]] = contextvars.ContextVar(
    "home_rebound", default=False
)


def _home_tilde(word: str) -> bool:
    """Is ``word`` a bare ``~`` or ``~/...``, which expands from ``$HOME``?"""
    return word.partition("/")[0] == _TILDE


def expand_tilde(word: str) -> str | None:
    """``word`` with a ``~`` or ``~user`` prefix expanded; None when the hook cannot place it.

    Plan 00618 S-1 second review: ``Path('~+').expanduser()`` raises, reading
    ``+`` as a user name. Bash expands ``~+``, ``~-``, ``~N``, ``~+N`` and
    ``~-N`` from the shell's own state ($PWD, $OLDPWD, the directory stack),
    and an unknown ``~user`` is left as written: every one of them fails closed.
    """
    if not word.startswith(_TILDE):
        return word
    if _home_rebound.get() and _home_tilde(word):
        # The command may set HOME before the tilde expands: where it leads is unknown.
        return None
    name = word.partition("/")[0][1:]
    if name.startswith(_TILDE_SHELL_STATE) or name.isdigit():
        return None
    expanded = posixpath.expanduser(word)
    return None if expanded.startswith(_TILDE) else expanded


def unknown_tilde(word: str) -> bool:
    """Does ``word`` start with a tilde this hook cannot place (``~+``, ``~-``, ``~2``)?"""
    return expand_tilde(word) is None


def _settled_tilde(word: str, shell: str = ".") -> str:
    """The word a command really gets for a tilde whose place does not depend on the shell.

    ``~+`` is ``shell``, the directory the shell is in. A ``~user`` nobody has stays as
    written, so it names an entry of that directory.
    """
    name = word.partition("/")[0]
    if name == "~+":
        return f"{shell}{word[len(name) :]}"
    user = name[1:]
    names_a_user = name.startswith(_TILDE) and user and not user.isdigit()
    if names_a_user and not user.startswith(_TILDE_SHELL_STATE) and unknown_tilde(word):
        return f"./{word}"
    return word


def _anchored(root: str, cwd: str | None, unplaceable: re.Pattern[str]) -> str | None:
    """``root`` made absolute but not normalised (``a/link/..`` keeps its ``..``)."""
    if unplaceable.search(root):
        return None
    expanded = expand_tilde(root)
    if expanded is None:
        return None
    if not posixpath.isabs(expanded):
        if cwd is None or not posixpath.isabs(cwd):
            return None
        expanded = posixpath.join(cwd, expanded)
    return expanded


def _physical_root(root: str, cwd: str | None) -> str | None:
    """Where a root with a ``..`` really points once the links before it are followed.

    ``normpath`` removes ``link/..`` as if it were the link's parent; a command's own path
    lookup steps out of the link's TARGET. None when the root has no ``..`` (the lexical
    form is then the whole answer: a link as the root itself is resolved by the index).
    """
    if _PARENT not in root.split("/"):
        return None
    return _physical_place(root, cwd)


def _physical_place(root: str, cwd: str | None) -> str | None:
    """Where ``root`` lands when every link on the way is followed, as ``chdir`` follows them."""
    anchored = _anchored(root, cwd, _UNPLACEABLE_ROOT)
    return None if anchored is None else os.path.realpath(anchored)


def _parent_follows_wildcard(pattern: str) -> bool:
    """Does a ``..`` follow a wildcard component of ``pattern`` (``a/d*/..``)?

    Each match steps out of its own target, which no single resolved prefix
    describes: such a root cannot be placed.
    """
    seen_wildcard = False
    for part in pattern.split("/"):
        if part == _PARENT and seen_wildcard:
            return True
        seen_wildcard = seen_wildcard or any(char in part for char in _GLOB_CHARACTERS)
    return False


def _physical_glob(pattern: str) -> str | None:
    """``pattern`` with the literal directories before its first wildcard resolved physically.

    Bash expands a glob through the filesystem, so ``a/link/../*`` lists the
    directory beside the link's TARGET. None when the literal prefix carries no
    ``..``, or resolves to the place its lexical form names.
    """
    parts = pattern.split("/")
    first = next(
        index for index, part in enumerate(parts) if any(c in part for c in _GLOB_CHARACTERS)
    )
    if _PARENT not in parts[:first]:
        return None
    prefix = "/".join(parts[:first]) or "/"
    physical = os.path.realpath(prefix)
    if physical == posixpath.normpath(prefix):
        return None
    return posixpath.normpath(posixpath.join(physical, *parts[first:]))


def _placed(roots: tuple[str, ...], cwd: str | None) -> list[str]:
    """The distinct placeable roots, in order."""
    placed: list[str] = []
    for root in roots:
        absolute = _place(root, cwd)
        if absolute is not None and absolute not in placed:
            placed.append(absolute)
    return placed


def _place_directory_glob(root: str, cwd: str | None) -> str | None:
    """The absolute form of a glob root, or None when ``root`` is not one.

    A glob ending in ``/`` expands to directories only. One without it can expand to a
    directory too, and a recursive reader follows that, so both are placed the same way.
    A glob carrying a variable, a substitution or a brace is not placed, as for any
    other root.
    """
    if not _DIRECTORY_GLOB.search(root) or _EXPANSION_ROOT.search(root):
        return None
    placed = _place(root, cwd, unplaceable=_EXPANSION_ROOT)
    return None if placed is None else placed.rstrip("/") + "/"


def _view_for(rules: _Rules) -> TreeView:
    if rules.tracked_only:
        return TreeView.TRACKED
    return TreeView.UNIGNORED if rules.honour_ignore else TreeView.ALL


def _brace_spellings(roots: tuple[str, ...]) -> tuple[str, ...]:
    """``roots`` with each brace operand replaced by the words bash expands it to.

    The shell expands ``{conf,docs}`` before any search sees it, so the search
    reads each spelling: a file read judges them the same way. Raises
    :class:`TooManyToEnumerateError` when one cannot be listed.
    """
    spelled: dict[str, None] = {}
    for root in roots:
        if _BRACE_OPEN not in root:
            spelled[root] = None
            continue
        spelled.update(dict.fromkeys(expand_braces(root)))
    return tuple(spelled)


def _reads_of_roots(
    roots: tuple[str, ...],
    cwd: str | None,
    rules: _Rules = _NO_RULES,
    *,
    follows: LinkFollow = LinkFollow.ALL,
    single_files: frozenset[str] = frozenset(),
) -> Iterator[Read]:
    unlistable = False
    written = roots
    placed_literals: list[str] = []
    for root in written:
        _check_any_deadline(root)
        placed_literals.append(_quoted_literal(_pwd_placed(_settled_tilde(root))))
    roots = tuple(placed_literals)
    spelled_as = dict(zip(roots, written, strict=True))
    try:
        roots = _brace_spellings(roots)
    except TooManyToEnumerateError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a brace operand that cannot be listed (past the cap, or quoting that "
            "hides a group) is a doubt the caller warns on",
            level=logging.DEBUG,
        )
        unlistable = True
    if unlistable:
        _set_aside(UncertainReadRootError(" ".join(written), _UNKNOWN_BRACES))
        return
    roots = tuple(
        root for root in roots if _is_placeable_root(root, spelled_as.get(root, root), single_files)
    )
    for root in roots:
        if unknown_tilde(root):
            _set_aside(UncertainReadRootError(root, _UNKNOWN_TILDE))
    roots = tuple(root for root in roots if not unknown_tilde(root))
    for root in roots:
        _check_any_deadline(root)
        glob_root = _place_directory_glob(root, cwd)
        if glob_root is not None:
            # Answered from the index when judged: no directory is listed here. The shell
            # expands it to command-line operands, which every reader follows, so it is
            # judged as following every link below its literal directory.
            yield Read(glob_root, view=_view_for(rules), glob=True, rules=rules)
            yield from _physical_glob_reads(root, cwd, rules)
    placed = _placed(roots, cwd)
    for root in placed:
        yield Read(root, view=_view_for(rules), skip=rules.predicate(root), follows=follows)
    for root in roots:
        _check_any_deadline(root)
        physical = _physical_root(root, cwd)
        if physical is not None and physical not in placed:
            yield Read(
                physical,
                view=_view_for(rules),
                skip=rules.predicate(physical),
                follows=follows,
                physical=True,
            )


#: A root whose expansion is a plain variable, whatever stands around it.
_VARIABLE_ROOT: Final[re.Pattern[str]] = re.compile(r"\$(?:[A-Za-z_]|\{[A-Za-z_])")


def _is_placeable_root(root: str, spelled: str, single_files: frozenset[str]) -> bool:
    """Whether ``root`` can be placed; one that cannot is set aside where a list is bound."""
    _check_any_deadline(root)
    try:
        _require_placeable_root(root, spelled, single_files)
    except UncertainReadRootError as exc:
        _set_aside(exc)
        log_and_continue(
            logger,
            exc,
            reason="the caller warns on what it was handed; the roots beside it are still judged",
            level=logging.INFO,
        )
        return False
    return True


def _require_placeable_root(root: str, spelled: str, single_files: frozenset[str]) -> None:
    """Raise :class:`UncertainReadRootError` for a root whose spelling hides where it reads.

    An extended glob (``+(sub)``, ``@(a|b)``) names directories no plain glob lists.
    ANSI-C or locale quoting, an expansion or a substitution leaves a ``$`` or a
    backtick in the split word: beside a glob, an escape or a ``..`` the word the
    reader sees is not the one written (``$'..'``, ``$'s'*``, ``$PWD/a/../*``).

    Any other root still carrying an expansion, a substitution or a brace once
    ``$PWD``, brace groups and plain quoted literals are placed (``$d``,
    ``$OLDPWD``, ``$(pwd)/x``, a ``{}`` placeholder, a group the segment splitter
    cut open) names a directory only the running shell knows: it is denied too,
    never left out.

    ``spelled`` is the root as written, before ``$PWD`` was placed. A word in
    ``single_files`` is one the command takes as a single file, never as a tree
    (``cp`` without recursion, an archive's own name): an expansion there is no
    recursive read, and it is left to the mention scan.

    A word the segment holds only inside a process substitution is a piece of that
    command's text (a grep regex), not a root the reader is handed: it is placed,
    or left out, as any other word, and never raises here.
    """
    if root in _process_substitution_pieces.get():
        return
    if _home_tilde(root) and _home_rebound.get():
        raise UncertainReadRootError(root, "a tilde root after the command may reassign HOME")
    if any(opener in root for opener in EXTGLOB_OPENERS):
        raise UncertainReadRootError(root, "an extended glob root")
    if _EXPANSION_MARK.search(root) and _PATH_SIGNIFICANT.search(root):
        raise ShellPlacedRootError(root, "a quoted or expanded root beside a glob or `..`")
    if any(_matches_parent(part) for part in root.split("/")):
        raise UncertainReadRootError(root, "a dot glob that can match `..`")
    if _EXPANSION_ROOT.search(root) and spelled not in single_files:
        if _VARIABLE_ROOT.search(root):
            raise ShellPlacedRootError(root, "it is a variable root whose value is unknown")
        raise ShellPlacedRootError(root, "only the running shell can place it")


#: The raw text of the segment being judged, so a split word can be traced to its quoting.
_raw_segment: contextvars.ContextVar[str] = contextvars.ContextVar("_raw_segment", default="")
#: A quoted body that is its own literal: no expansion, escape, glob, brace or separator.
_PLAIN_QUOTED_BODY: Final[re.Pattern[str]] = re.compile(r"[^\s$`\\'\"*?\[\]{}()|&;<>]+")
#: How many segments' blank-split words are kept: the roots of one segment are placed together.
_SPLIT_CACHE_SIZE: Final[int] = 8


def _quoted_literal(root: str) -> str:
    """``root``, or the literal it names when it is a lone ``$'...'``/``$"..."`` word.

    The splitter keeps the ``$`` of ANSI-C and locale quoting (``$'c'`` becomes
    ``$c``), so the split word alone cannot tell it from a variable; the raw
    segment can. A quoted body with nothing the shell would change is exactly the
    literal the reader is handed, so it is placed as that literal.
    """
    if not root.startswith("$"):
        return root
    body = root[1:]
    if not _PLAIN_QUOTED_BODY.fullmatch(body):
        return root
    segment = _raw_segment.get()
    quoted = (f"$'{body}'", f'$"{body}"')
    if not any(form in _blank_split(segment) for form in quoted):
        return root
    if any(f"${form}" in segment for form in quoted):
        # `$$'c'c`: the PID beside the quoting; read as the variable, never as the literal.
        return root
    # The same name as a variable anywhere else in the segment: the split word may be it.
    # A quoted form holds neither `$NAME` nor `${NAME`, so the whole segment is searched.
    return root if f"${body}" in segment or f"${{{body}" in segment else body


@functools.lru_cache(maxsize=_SPLIT_CACHE_SIZE)
def _blank_split(segment: str) -> frozenset[str]:
    """The blank-separated words of ``segment``, split once however many roots ask."""
    return frozenset(segment.split())


#: The words of the segment being judged that occur only inside a ``<( )``/``>( )`` group.
_process_substitution_pieces: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar(
    "_process_substitution_pieces", default=frozenset()
)
_PROCESS_SUBSTITUTION_OPENERS: Final[tuple[str, ...]] = ("<(", ">(")
#: Unquoted text the scan does not model: a backtick, and a newline that may start a heredoc
#: body. A ``$`` before a quote (ANSI-C or locale quoting) is refused beside them.
_UNMODELLED_UNQUOTED: Final[str] = "`\n"
_BACKTICK_CHAR: Final[str] = "`"


def _pieces_of_process_substitutions(segment: str) -> frozenset[str]:
    """The words ``segment`` holds only inside an unquoted ``<( )``/``>( )`` group.

    ``diff <(grep "re" a) b`` splits into ``<(grep``, ``re``, ``a)``: the middle words
    are the inner command's text. Each group is found in the raw text, quotes
    respected, so a quoted ``'<('`` opens none. A word that also stands outside
    every group is left out, so it is still checked as a root. Text the scan does
    not model, or a group that never closes, exempts nothing.
    """
    spans = _process_substitution_spans(segment)
    if not spans:
        return frozenset()
    outer: list[str] = []
    inside: set[str] = set()
    last = 0
    try:
        for start, end in spans:
            outer.append(segment[last:start])
            inside.update(linear_shlex.split(segment[start:end]))
            last = end
        outer.append(segment[last:])
        outside = set(linear_shlex.split(" ".join(outer)))
    except ValueError:
        return frozenset()
    return frozenset(inside - outside)


def _process_substitution_spans(segment: str) -> list[tuple[int, int]]:
    """``(start, end)`` of each top-level unquoted ``<(...)``/``>(...)``, opener and closer kept.

    Empty when any group does not close, a comment starts, or the text holds
    quoting the scan does not model (a backtick, ``$'...'``, ``$"..."``, a newline
    outside quotes): a scan that may have lost its place exempts nothing.
    """
    return _scanned_process_substitutions(segment) or []


#: How many ``<(``/``>(`` openers an unmodelled text may hold before it is denied unread.
_UNMODELLED_OPENER_CAP: Final[int] = 64
#: The word a lifted ``<( )`` group leaves, so the outer command keeps its operand positions.
#: Relative and absent: an absolute place outside the project could not be vouched for.
_LIFTED_GROUP: Final[str] = ".lifted-process-substitution"


@dataclass(frozen=True)
class _LiftedGroups:
    """A command with its ``<( )`` groups lifted out (:func:`_lifted_process_substitutions`)."""

    command: str
    #: Every group's body, each judged as a command of its own.
    bodies: list[str]
    #: The groups whose OUTPUT a shell runs (``source <(...)``): the consumer and the body.
    run: list[tuple[str, str]]


#: Commands that run the script a file names in the current shell.
_SOURCING: Final[frozenset[str]] = frozenset({"source", "."})
#: Reserved words a command may follow in the same statement.
_GROUP_RESERVED_WORDS: Final[frozenset[str]] = frozenset(
    {"then", "do", "else", "elif", "if", "while", "until", "!", "time", "{"}
)
#: What ends the statement a ``<( )`` group stands in, looking back from the group.
_STATEMENT_START: Final[frozenset[str]] = frozenset(";&|(){}`\n")


def _group_consumer(line: str, start: int) -> str | None:
    """The ``source``/``.``/shell that runs the output of the group at ``line[start]``, or None.

    A shell given ``-c`` takes the group as an argument, not as its script. The
    text is read back from the group only to the nearest statement boundary (an
    earlier group's own ``)`` is one), so the groups of a line cost one pass.
    """
    begin = start
    while begin and line[begin - 1] not in _STATEMENT_START:
        begin -= 1
    words = line[begin:start].split()
    while words and words[0] in _GROUP_RESERVED_WORDS:
        # `then source <(...)`, `do bash <(...)`: the command follows the keyword.
        words = words[1:]
    redirected = bool(words) and words[-1] == _INPUT_REDIRECT
    if redirected:
        # `bash < <(...)`, `source /dev/stdin < <(...)`: the group is the command's stdin.
        words = words[:-1]
    # `builtin source`, `command source`, `sudo bash`, `env bash`: the command they run.
    words = _command_of(words)
    if not words:
        return None
    head = posixpath.basename(words[0])
    if head in _SOURCING:
        sourced_stdin = len(words) == 2 and words[1] in _STDIN_SCRIPTS
        return (
            head if (len(words) == 1 and not redirected) or (redirected and sourced_stdin) else None
        )
    if head in SHELL_NAMES and not any(
        word.startswith("-")
        and not word.startswith(_LONG_OPTION_PREFIX)
        and _SHELL_BODY_LETTER in word
        for word in words[1:]
    ):
        return head
    return None


def _lifted_process_substitutions(command: str) -> _LiftedGroups:
    """``command`` with each ``<( )``/``>( )`` group replaced, and the bodies it held.

    The segment splitter would cut a group at its inner ``&&``/``|`` and hand its
    words to the outer command (``diff <(cd a`` / ``grep -r x .) o``), so the
    groups are lifted out first and each body judged as a command of its own. A
    line holding a group the scan cannot model (a backtick, ANSI-C quoting, an
    unclosed group, a heredoc) is denied when the text after an opener could
    read a tree, or when a shell runs the group's output: a body that cannot be
    found cannot be judged.
    """
    if not any(opener in command for opener in _PROCESS_SUBSTITUTION_OPENERS):
        return _LiftedGroups(command, [], [])
    if _HEREDOC in command:
        _refuse_unmodelled_groups(command)
        return _LiftedGroups(command, [], [])
    lines: list[str] = []
    bodies: list[str] = []
    run: list[tuple[str, str]] = []
    for line in command.split("\n"):
        if not any(opener in line for opener in _PROCESS_SUBSTITUTION_OPENERS):
            lines.append(line)
            continue
        spans = _scanned_process_substitutions(line)
        if spans is None:
            _refuse_unmodelled_groups(line)
            lines.append(line)
            continue
        kept: list[str] = []
        last = 0
        for start, end in spans:
            kept.append(line[last:start])
            kept.append(f" {_LIFTED_GROUP} ")
            body = line[start + 2 : end - 1]
            bodies.append(body)
            consumer = _group_consumer(line, start)
            if consumer is not None:
                run.append((consumer, body))
            last = end
        kept.append(line[last:])
        lines.append("".join(kept))
    return _LiftedGroups("\n".join(lines), bodies, run)


def _refuse_unmodelled_groups(text: str) -> None:
    """Raise when a ``<(``/``>(`` the scan could not model is followed by text that could read.

    Each opener costs a read of the rest of the text; past
    :data:`_UNMODELLED_OPENER_CAP` of them the text is denied without looking.
    """
    if sum(text.count(opener) for opener in _PROCESS_SUBSTITUTION_OPENERS) > (
        _UNMODELLED_OPENER_CAP
    ):
        raise UncertainReadRootError("<(", "too many process substitutions to look into")
    for opener in _PROCESS_SUBSTITUTION_OPENERS:
        start = text.find(opener)
        while start != -1:
            _current_evaluation().check_deadline(opener)
            if _group_consumer(text, start) is not None or _could_read(text[start + len(opener) :]):
                raise UncertainReadRootError(
                    opener, "a process substitution whose command cannot be found"
                )
            start = text.find(opener, start + 1)


def _scanned_process_substitutions(segment: str) -> list[tuple[int, int]] | None:
    """The spans :func:`_process_substitution_spans` describes; None when the scan lost its place."""
    spans: list[tuple[int, int]] = []
    index = 0
    depth = 0
    start = 0
    length = len(segment)
    while index < length:
        char = segment[index]
        if char in _UNMODELLED_UNQUOTED or segment.startswith(("$'", '$"'), index):
            return None
        if char == "\\":
            index += 2
            continue
        if char in "'\"":
            close = _quote_end(segment, index)
            if close is None:
                return None
            index = close
            continue
        if char == "#" and (index == 0 or segment[index - 1] in " \t;&|("):
            # The rest of the line is a comment; inside a group it may hide the closer.
            return None if depth else spans
        if depth == 0 and segment.startswith(_PROCESS_SUBSTITUTION_OPENERS, index):
            start, depth, index = index, 1, index + 2
            continue
        if depth and char == "(":
            depth += 1
        elif depth and char == ")":
            depth -= 1
            if depth == 0:
                spans.append((start, index + 1))
        index += 1
    return None if depth else spans


def _quote_end(segment: str, index: int) -> int | None:
    """The index just past the quote opened at ``segment[index]``, else None.

    None too for a backtick inside double quotes, a substitution this scan does not model.
    """
    quote = segment[index]
    position = index + 1
    while position < len(segment):
        char = segment[position]
        if quote == '"' and char == _BACKTICK_CHAR:
            return None
        if quote == '"' and char == "\\":
            position += 2
            continue
        if char == quote:
            return position + 1
        position += 1
    return None


#: A component naming its leading dot literally, then a wildcard: only these can match `..`.
_DOT_GLOB: Final[re.Pattern[str]] = re.compile(r"\.[*?\[]")


def _matches_parent(part: str) -> bool:
    """Can the glob component ``part`` match ``..`` (``.*``, ``.?``, ``.[.]``, ``.[!a]``)?

    dash, and bash without ``globskipdots``, list ``..`` for such a component, which
    steps out of a link's target. A leading dot must be literal, so ``[.][.]`` and
    ``?.`` never match it. The shell negates a set with ``^`` as with ``!``; fnmatch
    reads only ``!``. A set holding a POSIX class, collating symbol or equivalence
    class (``[[:punct:]]``, ``[[.].]]``, ``[[=.=]]``) is one fnmatch cannot read, so
    it is taken to match.
    """
    if _DOT_GLOB.match(part) is None:
        return False
    if part.startswith(".[") and any(marker in part for marker in _BRACKET_CLASS_MARKERS):
        return True
    return fnmatch.fnmatchcase(_PARENT, part.replace("[^", "[!"))


#: Openers of a bracket expression's classes fnmatch does not model.
_BRACKET_CLASS_MARKERS: Final[tuple[str, ...]] = ("[:", "[.", "[=")


#: The hook cwd while no statement of the command may have moved the shell: ``$PWD``.
_unmoved_pwd: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_unmoved_pwd", default=None
)
#: Whether ``$PWD`` still names the directory the search is in once the shell has moved.
_pwd_followed: contextvars.ContextVar[bool] = contextvars.ContextVar("_pwd_followed", default=False)
#: What may give ``PWD`` a value of the command's own, or run a word somewhere else.
_PWD_REBINDERS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:env|sudo|chdir)\b|--chdir|(?<![${])\bPWD\b"
)
#: Any word that may move the shell or rebind ``PWD``: ``$PWD`` is then not placed.
_PWD_MOVERS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:cd|pushd|popd|chdir|env|sudo)\b|--chdir|(?<![${])\bPWD\b"
)
#: ``$PWD``/``${PWD}`` as a whole leading component.
_PWD_PREFIX: Final[re.Pattern[str]] = re.compile(r"\$(?:PWD|\{PWD\})(?=/|$)")
#: A cwd the shell would split or glob when ``$PWD`` is unquoted: not substituted.
_SHELL_SAFE_PATH: Final[re.Pattern[str]] = re.compile(r"[^\s*?\[\]{}$`\\'\"]+")


def _hook_pwd(command: str, cwd: str | None) -> str | None:
    """What ``$PWD`` holds for ``command``: ``cwd`` unless a move or rebinding may change it."""
    if cwd is None or not posixpath.isabs(cwd) or _PWD_MOVERS.search(command):
        return None
    return cwd if _SHELL_SAFE_PATH.fullmatch(cwd) else None


def _pwd_placed(root: str) -> str:
    """``root`` with a leading ``$PWD`` replaced: by the hook cwd, or by ``.`` after a move."""
    pwd = _unmoved_pwd.get()
    match = _PWD_PREFIX.match(root)
    if match is not None and pwd is None and _pwd_followed.get():
        return "." + root[match.end() :]
    if pwd is None or match is None:
        return root
    return pwd + root[match.end() :]


def _physical_glob_reads(root: str, cwd: str | None, rules: _Rules) -> Iterator[Read]:
    """The read of a glob root as bash expands it, when a ``..`` makes that differ.

    The lexical form (``normpath``) steps out of a link's spelling; bash steps out of
    its target. A ``..`` after a wildcard has no one place, so it is a doubt.
    """
    anchored = _anchored(root, cwd, _EXPANSION_ROOT)
    if anchored is None or _PARENT not in anchored.split("/"):
        return
    if _parent_follows_wildcard(anchored):
        _set_aside(UncertainReadRootError(root, _UNKNOWN_PARENT))
        return
    physical = _physical_glob(anchored)
    if physical is not None:
        yield Read(
            physical.rstrip("/") + "/",
            view=_view_for(rules),
            glob=True,
            rules=rules,
            physical=True,
        )


# --- Which links below its roots a reader follows (Plan 00613) -----------------------------------
#
# Every reader follows every link unless its own options prove otherwise: a miss here is a
# protected file read through a seeded link, so only the shapes below are proven not to.

#: Short options that make a grep-family tool follow every link it meets while recursing
#: (``S`` too for grep: BSD grep's ``-S`` follows every link under ``-r``).
_GREP_FOLLOW_SHORT: Final[dict[str, str]] = {
    "grep": "RS",
    "egrep": "RS",
    "fgrep": "RS",
    "zgrep": "RS",
    "ugrep": "RS",
    "ug": "RS",
    "rg": "L",
    "ag": "f",
}
#: Long options (and any abbreviation of them) that make one follow links.
_FOLLOW_LONG: Final[tuple[str, ...]] = (
    "--dereference-recursive",
    "--dereference-files",
    "--dereference",
    "--follow",
)
#: Words that let a command change what a later ``grep``/``rg`` word runs or reads.
_FOLLOW_STEERING: Final[re.Pattern[str]] = re.compile(
    r"GREP_OPTIONS|\(\s*\)|\bfunction\b|\balias\b"
)


def _search_link_follow(tool: str, arguments: list[str], scan: SearchArguments) -> LinkFollow:
    """Which links a grep-family search follows; ALL unless its words prove it follows none.

    ``grep -r``, ``rg`` and ``ag`` skip every link below their roots (a root named on
    the command line is resolved by :meth:`ProtectedFileIndex.find_under` itself).
    An option that could be a follow flag, an abbreviation of one, an uncertain parse,
    a ripgrep config, or a command that defines a function or alias proves nothing.
    """
    shorts = _GREP_FOLLOW_SHORT.get(tool)
    steered = _follow_steering_named.get()
    if shorts is None or scan.uncertain or steered or _rg_config_named.get():
        return LinkFollow.ALL
    for word in arguments:
        if word == _END_OF_OPTIONS:
            break
        if word.startswith("--"):
            name = word.partition("=")[0]
            if len(name) > 2 and any(
                full.startswith(name) or name.startswith(full) for full in _FOLLOW_LONG
            ):
                return LinkFollow.ALL
        elif word.startswith("-") and any(flag in word[1:] for flag in shorts):
            return LinkFollow.ALL
    return LinkFollow.NONE
