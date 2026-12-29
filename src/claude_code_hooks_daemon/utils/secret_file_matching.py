"""Matching core for the secret_file_guard handler (Plan 00272).

Three concerns, all pure functions so the handler stays orchestration-only:

- **Protected-pattern resolution** — shipped defaults merged with project
  config under the daemon's ``mode: additive | replace`` convention
  (``command_hints`` precedent; an unknown mode fails CLOSED toward more
  protection, i.e. behaves as ``additive``).
- **Path matching** — gitignore-style globs via the shared
  ``utils/path_exclusion`` dialect, plus realpath resolution so a symlink to a
  protected target (the ``worktree_create`` seeding case) is matched on BOTH
  spellings.
- **Bash path-mention detection** — deny-by-default in the ``sed_blocker``
  style: any shell token that names (or could glob-expand to) a protected
  path counts as a mention, whatever the surrounding command. The only
  exemptions are the ``secret-meta`` metadata helper and allowlisted
  consumers with the path strictly in flag position.

Honest limits (documented, not hand-waved): string-assembled paths
(``cat .vault-"pass"``), cross-invocation shell state, and pre-existing
scripts that open the file internally are NOT detectable at command-text
level — see the plan's RESEARCH-read-routes.md class-(d) rows.
"""

import bisect
import contextlib
import contextvars
import errno
import functools
import itertools
import logging
import os
import re
import stat
import time
import urllib.parse
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal

import yaml

from claude_code_hooks_daemon.utils import linear_shlex, link_index, shell_expansion
from claude_code_hooks_daemon.utils.awk_code import awk_code_offsets, without_choosing_bars
from claude_code_hooks_daemon.utils.bounded_walk import Bounded, finished, stopped
from claude_code_hooks_daemon.utils.command_evasion import (
    GIT_GLOBAL_OPTIONS_TAKING_SEPARATE_VALUE,
    REGEX_PATTERN_ATTACHED_PREFIXES,
    REGEXP_LONG_OPTION,
    GitGrepRole,
    git_grep_word_roles,
    git_subcommand_index,
    strip_transparent_reserved_words,
)
from claude_code_hooks_daemon.utils.compared_text import (
    searched_text_spans,
    unrunnable_text_spans,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.evaluation_clock import (
    check_evaluation_deadline,
    deadline_within,
    evaluation_deadline,
)
from claude_code_hooks_daemon.utils.expanded_variable_values import expanded_glob_words
from claude_code_hooks_daemon.utils.find_expression import (
    FIND_NAME_TESTS,
    find_regex_operand_indexes,
)
from claude_code_hooks_daemon.utils.go_test_patterns import GO_HEAD, go_test_pattern_indexes
from claude_code_hooks_daemon.utils.grep_option_grammar import (
    RG_CONFIG_ENV,
    Arity,
    grammar_for,
    parse_arguments,
)
from claude_code_hooks_daemon.utils.heredoc_operators import scan_heredocs
from claude_code_hooks_daemon.utils.leading_moves import after_leading_moves
from claude_code_hooks_daemon.utils.note_redirections import (
    note_body_spans,
    without_note_redirections,
)
from claude_code_hooks_daemon.utils.operand_rereads import (
    OperandRereads,
    names_earlier_text,
    reads_earlier_text,
)
from claude_code_hooks_daemon.utils.path_exclusion import (
    first_matching_glob,
    literal_screen,
    pattern_literal_requirements,
    resolve_project_root,
)
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir
from claude_code_hooks_daemon.utils.printed_loops import printed_again_spans
from claude_code_hooks_daemon.utils.printed_output import PrintedOutput
from claude_code_hooks_daemon.utils.printed_values import printed_value_spans
from claude_code_hooks_daemon.utils.process_search_pattern import (
    PROCESS_SEARCH_HEADS,
    process_pattern_index,
)
from claude_code_hooks_daemon.utils.program_constants import constant_uses
from claude_code_hooks_daemon.utils.program_glob_patterns import program_glob_patterns
from claude_code_hooks_daemon.utils.python_text_globs import (
    GROUP_OPENING,
    evident_code_offsets,
    groups_are_code,
    literal_glob_offsets,
    literal_group_offsets,
    without_kept_programs,
)
from claude_code_hooks_daemon.utils.quoted_groups import (
    letters_around,
    quoted_groups,
    with_known_values,
)
from claude_code_hooks_daemon.utils.realpath import resolve_checking_loop
from claude_code_hooks_daemon.utils.request_memo import request_memoised
from claude_code_hooks_daemon.utils.resolution_failure import (
    ComputedGroupError,
    IncompleteScanError,
    LinkUnresolvedError,
    ProcessViewRefusedError,
    ResolutionFailedError,
    UnscannedWithCauseError,
    UnscannedWordError,
    fails_closed,
    refuse_process_view,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    COMMAND_WRAPPERS,
    MESSAGE_BODY_PLACEHOLDER,
    UnplaceableSubstitutionError,
    double_quoted_end,
    mask_quoted,
    peel_command_wrappers,
    segment_command_chain,
    segment_command_word,
    shell_word_spans,
    split_unquoted_spans,
    strip_inert_spans,
    strip_never_run_heredoc_bodies,
    substitution_inner_spans,
)
from claude_code_hooks_daemon.utils.shell_snapshot import (
    default_glob_semantics,
    dot_names_hidden,
)
from claude_code_hooks_daemon.utils.string_pattern_spans import (
    arithmetic_spans,
    heredoc_program_spans,
    quoted_program_spans,
    string_pattern_spans,
)
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

if TYPE_CHECKING:
    # Typing only: the index imports git_repo, which imports this module.
    from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex

logger = logging.getLogger(__name__)


# ── Process-view words in the Bash mention scan (release review F2) ──────────
class ProcessViewMode(Enum):
    """How the mention scan treats a word through the calling process's own view.

    ``REFUSE`` (the default, and every caller but the guard's Bash route) lets
    :class:`ProcessViewRefusedError` propagate, so the caller denies. Under
    ``MENTION`` the word is a mention carrying :data:`PROCESS_VIEW_PATTERN`,
    so the same position exemptions a protected name gets apply to it.
    ``NAMES_ONLY`` judges such a word as naming nothing, and ``VIEWS_ONLY``
    yields nothing BUT such words: the guard runs the two as a pair over
    different spellings of one command, so between them every word is judged.
    """

    REFUSE = "refuse"
    MENTION = "mention"
    NAMES_ONLY = "names-only"
    VIEWS_ONLY = "views-only"


#: The pattern a process-view mention carries; it is no glob, and matches no file.
PROCESS_VIEW_PATTERN: Final[str] = "<process-view>"

_PROCESS_VIEW_MODE: contextvars.ContextVar[ProcessViewMode] = contextvars.ContextVar(
    "secret_file_matching_process_view_mode", default=ProcessViewMode.REFUSE
)


@contextlib.contextmanager
def process_view_mode(mode: ProcessViewMode) -> Iterator[None]:
    """Judge process-view words by ``mode`` for the duration of the block."""
    token = _PROCESS_VIEW_MODE.set(mode)
    try:
        yield
    finally:
        _PROCESS_VIEW_MODE.reset(token)


_CLOSED_FOLDERS_AS_WRITTEN: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "secret_file_matching_closed_folders_as_written", default=False
)


@contextlib.contextmanager
def closed_folders_as_written() -> Iterator[None]:
    """Judge a word in a folder this process may not look into by its spelling, for the block.

    Where a link in there leads stays unknown, so the caller must say so if nothing is found.
    """
    token = _CLOSED_FOLDERS_AS_WRITTEN.set(True)
    try:
        yield
    finally:
        _CLOSED_FOLDERS_AS_WRITTEN.reset(token)


# ── Config modes (additive/replace paradigm, mirrors command_hints) ──────────
MODE_ADDITIVE: Final[str] = "additive"
MODE_REPLACE: Final[str] = "replace"

# Shipped default protected globs (Plan 00272 Decision 7). Deliberately a
# SHORT conservative list: vault-password shapes, any name containing
# ``.secret`` (user directive — covers the daemon's own
# ``.claude/block-words.secret``), and the classic SSH private-key names.
# ``*.pem``/``*.key`` are deliberately absent: public certs share those
# extensions and blanket-protecting them would break real workflows — a human
# adds them per-project via ``protected_paths``.
DEFAULT_PROTECTED_PATTERNS: Final[tuple[str, ...]] = (
    "*.secret*",
    ".vault-pass*",
    "*.vault-password",
    "*vault_pass*",
    "id_rsa",
    "id_ed25519",
)

#: What each shipped default protects, so a deny names the CLASS and never the
#: glob itself (ledger 00474 N757 c): an echoed glob is repeated by the reader
#: in their next message, which is a mention of its own.
_SECRET_NAMED_CLASS: Final[str] = "a secret-named file"
_VAULT_PASSWORD_CLASS: Final[str] = "a vault password file"
_SSH_KEY_CLASS: Final[str] = "an SSH private key"
DEFAULT_PATTERN_CLASSES: Final[dict[str, str]] = dict(
    zip(
        DEFAULT_PROTECTED_PATTERNS,
        (
            _SECRET_NAMED_CLASS,
            _VAULT_PASSWORD_CLASS,
            _VAULT_PASSWORD_CLASS,
            _VAULT_PASSWORD_CLASS,
            _SSH_KEY_CLASS,
            _SSH_KEY_CLASS,
        ),
        strict=True,
    )
)
CONFIGURED_PATTERN_CLASS: Final[str] = "a project-configured protected path"

# Delimiters that end a shell WORD for mention-detection purposes. Quotes are
# included so `open('.vault-pass')` and `"$HOME/.vault-pass"` both yield a
# clean path token; `=` so `P=.vault-pass` yields the assigned value.
_TOKEN_DELIMITERS: Final[str] = " \t\n\"'`;|&<>()=$,"

# Known home-style prefixes stripped from a token before glob matching, so
# `~/.vault-pass` and `$HOME/.vault-pass` reduce to the protected name.
_HOME_PREFIXES: Final[tuple[str, ...]] = ("~/", "$HOME/", "${HOME}/", "$PWD/", "${PWD}/")

# Shell command separators: an exempt invocation must be a SINGLE command —
# a compound command gets no exemption even when one segment would qualify.
_COMMAND_SEPARATORS: Final[tuple[str, ...]] = (";", "&&", "||", "|", "\n")

# Process substitution hands the file's CONTENT to the outer command, so a
# path inside `<(...)` is never "flag position" (draft-review finding 3).
_PROCESS_SUBSTITUTION: Final[str] = "<("

_GLOB_CHARS: Final[tuple[str, ...]] = ("*", "?", "[")
# Wildcard-position detection (leading edge opens an arbitrary prefix,
# trailing edge an arbitrary suffix) lives in `_has_leading_wildcard` /
# `_has_trailing_wildcard` — a bracket only counts as a wildcard when it
# forms a COMPLETE expression (Plan 00305 Task 2.5), which a fixed char
# tuple cannot express.

# The metadata helper: the ONE universally-exempt way to mention a protected
# path in Bash. Recognised as `<anything>/hooks-daemon secret-meta ...` (or a
# bare `hooks-daemon`), so both the project wrapper and a PATH install work.
_HELPER_EXECUTABLE: Final[str] = "hooks-daemon"
SECRET_META_SUBCOMMAND: Final[str] = "secret-meta"

# `git rm --cached <path>` reads no content -- it only stops tracking a file
# (the exact hygiene `secret_file_hygiene_checker` recommends for a
# git-tracked protected path), so it is exempt the same way the secret-meta
# helper is (Plan 00306 Task 1.3). Plain `git rm` (no `--cached`) also
# deletes the working-tree file and stays denied -- it is a different,
# more destructive operation this exemption must not cover.
_GIT_EXECUTABLE: Final[str] = "git"
_GIT_RM_SUBCOMMAND: Final[str] = "rm"
_GIT_RM_CACHED_FLAG: Final[str] = "--cached"

# Plan 00311 Task 1.3 (N5) second-look finding: `--pathspec-from-file=<file>`
# makes `git rm` READ `<file>` and treat each line as a pathspec -- breaking
# the "reads no content" invariant the whole exemption above rests on.
# Empirically verified: a pathspec that matches nothing is echoed back
# VERBATIM in git's own error text (`fatal: pathspec '<line content>' did
# not match any files`), so `git rm --cached --pathspec-from-file=<protected>`
# discloses the protected file's content through stderr even though the
# command still "only" untracks -- exactly the shape this guard exists to
# stop. The flag is not in `_GIT_RM_GRAMMAR`, so it (and every
# abbreviation git would accept) voids the exemption, whatever it names.

_CONSUMER_KEY_COMMAND: Final[str] = "command"
_CONSUMER_KEY_PATH_FLAGS: Final[str] = "path_flags"
_CONSUMER_KEY_DENIED_SUBCOMMANDS: Final[str] = "denied_subcommands"

_ANSIBLE_VAULT_PASSWORD_FLAGS: Final[tuple[str, ...]] = (
    "--vault-password-file",
    "--vault-pass-file",
    "--vault-id",
)

# ``ansible-vault view|decrypt`` exist to PRINT decrypted secret material to
# stdout — allowlisting them would sanction the most direct disclosure path
# while denying `cat` (draft-review finding 3), so they are denied by name.
_ANSIBLE_VAULT_DENIED_SUBCOMMANDS: Final[tuple[str, ...]] = ("view", "decrypt")


@dataclass(frozen=True)
class ConsumerSpec:
    """An allowlisted consumer: may receive a protected path in flag position."""

    command: str
    path_flags: tuple[str, ...]
    denied_subcommands: tuple[str, ...] = field(default=())


DEFAULT_ALLOWED_CONSUMERS: Final[tuple[ConsumerSpec, ...]] = (
    ConsumerSpec(
        command="ansible-vault",
        path_flags=_ANSIBLE_VAULT_PASSWORD_FLAGS,
        denied_subcommands=_ANSIBLE_VAULT_DENIED_SUBCOMMANDS,
    ),
    ConsumerSpec(command="ansible-playbook", path_flags=_ANSIBLE_VAULT_PASSWORD_FLAGS),
    ConsumerSpec(command="ansible", path_flags=_ANSIBLE_VAULT_PASSWORD_FLAGS),
)


# Process-lifetime cache for the live secret_file_guard config (Plan 00272
# Task 4.5), mirroring ``secret_redaction._resolve_active_path``'s contract:
# other daemon-owned outputs (payload capture, lint diagnostics) need the
# SAME effective protected-path set without importing the handler directly,
# and config changes in this daemon are only ever picked up on restart, so
# re-deriving this on every hot-path call would be a real cost for no gain.
_CONFIGURED_PATTERNS_RESOLVED: bool = False
_CONFIGURED_PATTERNS: tuple[str, ...] = DEFAULT_PROTECTED_PATTERNS


def resolve_configured_patterns() -> tuple[str, ...]:
    """Effective protected globs from the live ``secret_file_guard`` config.

    Fails open to the SHIPPED DEFAULTS (never an empty tuple) when
    ``ProjectContext`` is not initialised or config cannot be loaded — this
    is a residual-route seam-closer (payload capture, lint diagnostics), not
    the guard itself, so a resolution failure must still protect the
    defaults rather than silently disabling protection.
    """
    global _CONFIGURED_PATTERNS_RESOLVED, _CONFIGURED_PATTERNS
    if _CONFIGURED_PATTERNS_RESOLVED:
        return _CONFIGURED_PATTERNS

    from claude_code_hooks_daemon.core.project_context import ProjectContext

    # Not latched before init: a call that precedes init returns the defaults
    # without caching them, so the configured extra paths are picked up later.
    if not ProjectContext.is_initialized():
        return _CONFIGURED_PATTERNS

    _CONFIGURED_PATTERNS_RESOLVED = True

    try:
        from claude_code_hooks_daemon.config.models import Config, handler_options

        config = Config.load_or_default(ProjectContext.config_path())
        options = handler_options(config.handlers.pre_tool_use.get("secret_file_guard"))
        mode = options.get("mode")
        project_patterns = options.get("protected_paths")
        _CONFIGURED_PATTERNS = resolve_protected_patterns(mode, project_patterns)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as exc:
        # OSError: unreadable config file. RuntimeError: ProjectContext-adjacent
        # failures. ValueError: Config.load's own "unsupported format" AND
        # pydantic's ValidationError (a ValueError subclass) for a
        # schema-invalid config. yaml.YAMLError: malformed YAML -- Config.load
        # calls yaml.safe_load directly and does not catch this itself. All
        # four leave the SHIPPED DEFAULTS already set above in place.
        log_and_continue(
            logger,
            exc,
            reason="an unresolvable secret_file_guard config keeps the already-set SHIPPED DEFAULT patterns, which still protect; config errors are reported by the config loader itself",
            level=logging.DEBUG,
        )
    return _CONFIGURED_PATTERNS


PROTECTED_PATHS_SNAPSHOT_NAME: Final[str] = ".protected-paths.snapshot"


def _snapshot_extra_globs() -> tuple[str, ...]:
    """Globs beyond ``secret_file_guard`` that ``init.sh`` must also deny.

    The project's extra ``quarantine_artefact_read_guard`` globs and the payload
    capture directory (anchored, absolute, both as configured and resolved).
    Empty when the config cannot be read; the shipped seed globs and the default
    capture directory are then still protected by ``init.sh`` itself.
    """
    from claude_code_hooks_daemon.config.models import Config, handler_options
    from claude_code_hooks_daemon.core.project_context import ProjectContext
    from claude_code_hooks_daemon.daemon.payload_capture import resolve_capture_dir

    if not ProjectContext.is_initialized():
        return ()
    try:
        config = Config.load_or_default(ProjectContext.config_path())
        guard = config.handlers.pre_tool_use.get("quarantine_artefact_read_guard")
        configured = handler_options(guard).get("quarantine_artefact_globs") or []
        capture_dir = resolve_capture_dir(
            config.daemon.payload_capture.dir, ProjectContext.daemon_untracked_dir()
        )
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="an unreadable config leaves the snapshot with the secret_file_guard globs only; init.sh still protects the seed globs and the default capture directory",
            level=logging.DEBUG,
        )
        return ()
    extras = [str(entry) for entry in configured if str(entry).strip()]
    for form in dict.fromkeys((capture_dir.absolute(), capture_dir.resolve())):
        extras.append(f"{form}/**")
    return tuple(extras)


def write_protected_paths_snapshot() -> Path:
    """Write the effective protected globs, one per line, for ``init.sh``.

    Besides the ``secret_file_guard`` globs this carries the extra quarantine
    globs and the payload capture directory (see ``_snapshot_extra_globs``).

    ``init.sh`` cannot load the daemon's config while the daemon is down, so it
    reads this file from the daemon untracked directory instead. The write is
    atomic (temp file then ``os.replace``). Raises ``OSError`` when the
    directory cannot be written; the caller decides whether that is fatal.
    """
    from claude_code_hooks_daemon.core.project_context import ProjectContext

    target = ProjectContext.daemon_untracked_dir() / PROTECTED_PATHS_SNAPSHOT_NAME
    temp = unique_temp_path(target)
    try:
        temp.write_text(
            "".join(
                f"{glob}\n" for glob in (*resolve_configured_patterns(), *_snapshot_extra_globs())
            )
        )
        temp.replace(target)
    except OSError:
        temp.unlink(missing_ok=True)
        raise
    return target


def reset_configured_patterns_cache() -> None:
    """Clear the process-lifetime resolved-patterns cache. Test-only escape hatch."""
    global _CONFIGURED_PATTERNS_RESOLVED, _CONFIGURED_PATTERNS
    _CONFIGURED_PATTERNS_RESOLVED = False
    _CONFIGURED_PATTERNS = DEFAULT_PROTECTED_PATTERNS


class ProtectedSetUnreadable(RuntimeError):
    """The effective protected set could not be determined from config.

    Raised by :func:`load_protected_patterns_strict`. The message names the
    failure only, never config content, which may itself spell a protected name.
    """


def load_protected_patterns_strict() -> tuple[str, ...]:
    """Effective protected globs from the live config, read freshly and STRICTLY.

    :func:`resolve_configured_patterns` falls back to the shipped defaults, which
    is right for a seam-closer that must still protect. A caller deciding
    whether to CREATE a copy of a file needs the opposite: a config it cannot
    read is an answer it cannot act on. Nothing is cached, and no file content
    other than the config itself is read.

    Raises:
        ProtectedSetUnreadable: the daemon's project context is not
            initialised, the config is missing, unreadable, malformed or
            schema-invalid, or the guard's ``mode`` / ``protected_paths``
            options have the wrong type.
    """
    from claude_code_hooks_daemon.config.models import Config, handler_options
    from claude_code_hooks_daemon.core.project_context import ProjectContext

    if not ProjectContext.is_initialized():
        raise ProtectedSetUnreadable("the daemon's project context is not initialised")
    try:
        config = Config.load(ProjectContext.config_path())
        options = handler_options(config.handlers.pre_tool_use.get("secret_file_guard"))
    except (OSError, RuntimeError, ValueError, yaml.YAMLError) as exc:
        raise ProtectedSetUnreadable(
            f"the daemon config could not be loaded ({type(exc).__name__})"
        ) from exc
    return protected_patterns_from_options(options)


def protected_patterns_from_options(options: object) -> tuple[str, ...]:
    """Effective protected globs from a ``secret_file_guard`` options mapping, STRICTLY.

    The type checks :func:`load_protected_patterns_strict` applies, for a caller
    that already holds the options (``check-worktree-seed`` reads them from the
    config file it was given). ``None`` means no options: the shipped defaults.

    Raises:
        ProtectedSetUnreadable: ``options`` is not a mapping, or its ``mode`` /
            ``protected_paths`` have the wrong type.
    """
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ProtectedSetUnreadable("secret_file_guard options are not a mapping")
    mode = options.get("mode")
    project_patterns = options.get("protected_paths")
    if mode is not None and not isinstance(mode, str):
        raise ProtectedSetUnreadable("secret_file_guard option 'mode' is not a string")
    if project_patterns is not None and not (
        isinstance(project_patterns, list) and all(isinstance(p, str) for p in project_patterns)
    ):
        raise ProtectedSetUnreadable(
            "secret_file_guard option 'protected_paths' is not a list of strings"
        )
    return resolve_protected_patterns(mode, project_patterns)


def resolve_protected_patterns(
    mode: str | None, project_patterns: list[str] | None
) -> tuple[str, ...]:
    """Effective protected globs under the additive/replace convention.

    ``additive`` (default, and any unrecognised mode — fail closed toward
    MORE protection) merges project patterns onto the shipped defaults;
    ``replace`` uses ONLY the project list.
    """
    project = tuple(p for p in (project_patterns or []) if p)
    if mode == MODE_REPLACE:
        return project
    merged: list[str] = list(DEFAULT_PROTECTED_PATTERNS)
    for pattern in project:
        if pattern not in merged:
            merged.append(pattern)
    return tuple(merged)


def merge_allowed_consumers(
    project_consumers: list[dict[str, Any]] | None,
) -> tuple[ConsumerSpec, ...]:
    """Shipped consumer allowlist plus project-configured entries (additive)."""
    merged: list[ConsumerSpec] = list(DEFAULT_ALLOWED_CONSUMERS)
    for entry in project_consumers or []:
        command = str(entry.get(_CONSUMER_KEY_COMMAND, "")).strip()
        if not command:
            continue
        merged.append(
            ConsumerSpec(
                command=command,
                path_flags=tuple(str(f) for f in entry.get(_CONSUMER_KEY_PATH_FLAGS, [])),
                denied_subcommands=tuple(
                    str(s) for s in entry.get(_CONSUMER_KEY_DENIED_SUBCOMMANDS, [])
                ),
            )
        )
    return tuple(merged)


def path_is_protected(file_path: str, patterns: tuple[str, ...]) -> bool:
    """True when ``file_path`` (or its realpath) matches a protected glob.

    The realpath check covers the symlink seeding case: the link path can be
    innocuous while the target is protected, and vice versa — both spellings
    must be guarded or the symlink is a one-call bypass.
    """
    return protecting_pattern(file_path, patterns) is not None


def protecting_pattern(file_path: str, patterns: tuple[str, ...]) -> str | None:
    """The first of ``patterns``, in order, protecting ``file_path`` or its realpath.

    :func:`path_is_protected` for a caller that must also name the glob. It
    resolves the realpath ONCE for the whole list: asked one pattern at a
    time, each call walked every component of the path again, which for a
    90 KB-deep ``file_path`` cost seconds (Plan 00466 N40 review 2 nit 4).
    Anchored globs are anchored at the daemon's own project root.
    """
    return protecting_pattern_under(file_path, patterns, resolve_project_root())


def protecting_pattern_under(
    file_path: str, patterns: tuple[str, ...], project_root: str | None
) -> str | None:
    """:func:`protecting_pattern`, with anchored globs anchored at ``project_root``.

    For a caller judging paths of a checkout that may not be the daemon's own
    project root (worktree seeding judges the MAIN checkout of whatever
    repository the session stands in), so a project-anchored glob still
    matches there. ``None`` matches unanchored globs only.
    """
    if not file_path or not patterns:
        return None
    try:
        real, looped = resolve_checking_loop(file_path)
    except (OSError, ValueError) as exc:
        # Plan 00466 N24 follow-up: a NUL-bearing path raises ValueError,
        # not OSError -- the OS itself cannot realpath it, so it cannot BE
        # a symlink to anything (nor a loop); nothing for this check to
        # discover. The spelled path is still matched, below. Logged without
        # the path, which may itself be a protected name.
        logger.debug("protecting_pattern: no realpath (%s); matched as spelled", type(exc).__name__)
        real, looped = file_path, False
    if looped:
        # Plan 00466 N24 review 4 (team-lead follow-up on R4-B1): once a
        # loop is hit, os.path.realpath's own answer for the rest of the
        # path is version-dependent, so the realpath comparison below cannot
        # be trusted to catch a protected file reached through one. Treat a
        # loop as protected by every pattern rather than let a version
        # difference decide whether a secret is guarded.
        return patterns[0]
    return _pattern_for_spellings(file_path, real, patterns, project_root)


def _pattern_for_spellings(
    file_path: str, real: str, patterns: tuple[str, ...], project_root: str | None
) -> str | None:
    """The first pattern protecting ``file_path`` as spelled or as resolved to ``real``."""
    matches = [first_matching_glob(file_path, patterns, project_root=project_root)]
    if real != file_path:
        matches.append(first_matching_glob(real, patterns, project_root=project_root))
    found = [pattern for pattern in matches if pattern is not None]
    return min(found, key=patterns.index) if found else None


def protected_among(paths: Iterable[str], patterns: tuple[str, ...]) -> list[str]:
    """The members of ``paths`` for which :func:`path_is_protected` is true, in order.

    A repository-wide sweep asks this of every file git knows, and walking each
    file's whole path through ``realpath`` was the dominant cost of the
    SessionStart sweeps (N289b). Here each DIRECTORY is resolved and listed
    once: a file that the listing shows is not a symlink has, as its real path,
    its resolved parent plus its name, which is what ``realpath`` would
    return. A path whose spelling and real path both lack every literal run of
    every pattern (:func:`literal_screen`) cannot be protected, so the glob
    matcher is not entered for it. Anything these shapes do not cover (a
    symlink, a missing file or parent, a relative path, a NUL byte) is
    answered by :func:`protecting_pattern` itself, so the result equals the
    per-path call on every input.
    """
    if not patterns:
        return []
    project_root = resolve_project_root()
    screen = literal_screen(patterns)
    parents: dict[str, _ListedDirectory | None] = {}
    protected: list[str] = []
    for path in paths:
        real = _resolve_through_parent(path, parents)
        if real is None:
            hit = protecting_pattern(path, patterns) is not None
        elif screen is not None and not screen(path) and (real == path or not screen(real)):
            hit = False
        else:
            hit = _pattern_for_spellings(path, real, patterns, project_root) is not None
        if hit:
            protected.append(path)
    return protected


@dataclass(frozen=True, slots=True)
class _ListedDirectory:
    """A directory resolved once: its real path and which entries are symlinks."""

    real: str
    is_symlink: dict[str, bool]


#: How many ancestors deep a directory is resolved through its parent's
#: listing before ``realpath`` is asked instead (bounds the recursion).
_MAX_LISTING_DEPTH: Final[int] = 64


def _list_directory(
    directory: str, listed: dict[str, _ListedDirectory | None], depth: int = 0
) -> _ListedDirectory | None:
    """``directory`` strictly resolved and listed, or ``None`` when it cannot be.

    A directory that its parent's listing shows is not a symlink resolves to
    the parent's real path plus its name, with no walk of its own; only a
    root, a symlink, or something deeper than ``_MAX_LISTING_DEPTH`` costs a
    ``realpath``. ``listed`` memoises every directory seen.
    """
    if directory in listed:
        return listed[directory]
    real: str | None = None
    parent, separator, name = directory.rpartition("/")
    if separator and name and name not in (".", "..") and "//" not in directory:
        if depth < _MAX_LISTING_DEPTH:
            above = _list_directory(parent, listed, depth + 1)
            if above is not None and above.is_symlink.get(name) is False:
                real = f"{above.real.rstrip('/')}/{name}"
    result: _ListedDirectory | None = None
    # One that cannot be stat-ed is not listed: its files are judged one by one.
    if real is not None or path_is_dir(directory or "/", unreadable_means=False):
        # `is_dir` is true only for a directory that resolves, so the strict
        # and non-strict `realpath` agree here.
        result = _scan_directory(real or os.path.realpath(directory or "/"))
    listed[directory] = result
    return result


def _scan_directory(real: str) -> _ListedDirectory | None:
    """``real`` listed with each entry's symlink status.

    An unreadable directory comes back with an EMPTY listing, which names no
    file as plain, so every file in it is judged one by one by the per-path
    check.
    """
    try:
        with os.scandir(real) as entries:
            return _ListedDirectory(real, {e.name: e.is_symlink() for e in entries})
    except OSError as exc:
        logger.warning(
            "protected_among: a directory could not be listed (%s); its files are "
            "judged one by one",
            type(exc).__name__,
        )
        return _ListedDirectory(real, {})


def _resolve_through_parent(path: str, parents: dict[str, _ListedDirectory | None]) -> str | None:
    """``realpath(path)`` for a plain existing file under a listable parent, else ``None``.

    ``parents`` memoises each directory's listing (``None`` records one that
    cannot be listed). ``None`` is "this shape is not covered here", never an
    answer about the path.
    """
    head, separator, name = path.rpartition("/")
    if not separator or not name or name in (".", "..") or "//" in path or "\0" in path:
        return None
    listed = _list_directory(head, parents)
    if listed is None or listed.is_symlink.get(name, True):
        return None
    return f"{listed.real.rstrip('/')}/{name}"


def _tokenise(command: str) -> list[str]:
    """Split a command string into candidate path WORDS.

    Deliberately crude: this is mention detection, not shell parsing. Every
    run of non-delimiter characters is a candidate token, so paths inside
    quotes, substitutions, assignments and interpreter one-liners all
    surface. False positives are acceptable (deny-by-default); false
    negatives are the enumerated class-(c)/(d) limits.
    """
    return [token for token, _start in _tokenise_with_offsets(command)]


def path_mention_words(text: str) -> list[str]:
    """Every path-shaped word the mention scan reads in ``text``, in each spelling it judges.

    The same crude split the protected-name scan uses: quotes, ``=``, ``<``,
    ``>``, parentheses and commas end a word, so a redirect operand, ``if=p``,
    an interpreter one-liner's literal and a ``file://`` URL's path all
    surface. A caller that PLACES paths (the made-link tracker in
    ``recursive_search``, re-review R4) uses it so it reads the same words a
    direct mention is judged on.
    """
    return [form for token in _tokenise(text) for form in _normalised_token_forms(token)]


def _tokenise_with_offsets(command: str) -> list[tuple[str, int]]:
    """:func:`_tokenise`'s tokens, each with its offset in ``command``."""
    tokens = [(match.group(), match.start()) for match in _TOKEN_PATTERN.finditer(command)]
    for word, base in _expansion_words(command):
        # The word of ``${NAME:=word}`` / ``${NAME:-word}`` ends at the closing brace, which a
        # token would otherwise carry (``secretlink}``): it is read, or bound, as ``word``. It is
        # judged as written and as the shell joins its quotes and escapes (``sec''ret``).
        for spelling in dict.fromkeys((word, shell_expansion.normalise_word(word))):
            tokens.extend(
                (match.group(), base + match.start()) for match in _TOKEN_PATTERN.finditer(spelling)
            )
    return sorted(tokens, key=lambda item: item[1])


@dataclass
class _OpenBrace:
    """A ``{`` the expansion-word scan has not yet seen closed.

    ``word_start`` is where an expansion's word begins, ``None`` for a brace
    that carries no word (``${NAME}``, ``${#NAME}``, a bare ``{`` in a word).
    ``pieces`` and ``cursor`` build the word's flattened spelling: each nested
    expansion replaced by the word it would expand to.
    """

    head_start: int
    word_start: int | None
    keeps_word: bool
    cursor: int
    pieces: list[str] = field(default_factory=list)


def _expansion_words(command: str) -> Iterator[tuple[str, int]]:
    """Each ``(word, offset)`` of a ``${NAME:=word}``-style expansion in ``command``.

    One pass over the braces: every ``{`` is paired with ITS OWN ``}`` through a
    stack, so a word holding a nested expansion (``${F:-${G:-.}/name}``) ends at
    its true closing brace and no closing brace serves two heads. Each word is
    also yielded flattened: a nested ``${G}`` dropped, a nested ``${G:-w}``
    replaced by ``w`` (``./name`` above). Nested words overlap their outer ones,
    so the total yielded length is bounded by :func:`_expansion_word_budget`; past
    it the scan raises :class:`IncompleteScanError`, which the guard denies.
    Quoting inside a word is not modelled (a quoted ``}`` closes it here).
    """
    budget = _expansion_word_budget(command)
    stack: list[_OpenBrace] = []
    for match in _BRACE_EVENT.finditer(command):
        kind = match.lastgroup
        if kind == "head":
            stack.append(
                _OpenBrace(match.start(), match.end(), match.group()[-1] != "?", match.end())
            )
        elif kind == "plain" or (kind == "bare" and stack):
            stack.append(_OpenBrace(match.start(), None, kind == "bare", match.end()))
        elif kind == "close" and stack:
            frame = stack.pop()
            close = match.start()
            replacement = ""
            if frame.keeps_word or frame.word_start is not None:
                flattened = "".join(frame.pieces) + command[frame.cursor : close]
                word = "" if frame.word_start is None else command[frame.word_start : close]
                budget -= len(word) + len(flattened)
                if budget < 0:
                    raise IncompleteScanError(
                        "the words of nested parameter expansions exceed the scan bound"
                    )
                if frame.word_start is not None:
                    yield word, frame.word_start
                    if flattened != word:
                        yield flattened, frame.word_start
                if frame.keeps_word:
                    replacement = flattened if frame.word_start is not None else f"{{{flattened}}}"
            if stack:
                parent = stack[-1]
                parent.pieces.append(command[parent.cursor : frame.head_start])
                parent.pieces.append(replacement)
                parent.cursor = match.end()


def _expansion_word_budget(command: str) -> int:
    """How many characters of expansion words the scan of ``command`` may yield.

    Linear in the command, so the scan is too; only nesting deeper than
    :data:`_EXPANSION_WORD_BUDGET_FACTOR` levels over most of the text exceeds it.
    """
    return _EXPANSION_WORD_BUDGET_FLOOR + _EXPANSION_WORD_BUDGET_FACTOR * len(command)


_TOKEN_PATTERN: Final[re.Pattern[str]] = re.compile(
    "[^" + re.escape(_TOKEN_DELIMITERS.replace("\n", "")) + "\\n]+"
)
#: The head of a parameter expansion carrying a word (``${NAME:-``, ``${!F=``, ``${A[0]:+``),
#: the same opening the brace reader in :mod:`shell_expansion` reads a word after.
_EXPANSION_HEAD: Final[re.Pattern[str]] = shell_expansion.DEFAULT_WORD_OPENER_RE
#: Every brace the expansion-word scan pairs: a head with a word, any other ``${``, a bare
#: ``{`` (counted only inside an expansion, as bash counts it) and a closing brace.
_BRACE_EVENT: Final[re.Pattern[str]] = re.compile(
    f"(?P<head>{_EXPANSION_HEAD.pattern})|(?P<plain>\\$\\{{)|(?P<bare>\\{{)|(?P<close>\\}})"
)
#: The expansion-word scan's bound: this many characters, plus this many per command character.
_EXPANSION_WORD_BUDGET_FLOOR: Final[int] = 65536
_EXPANSION_WORD_BUDGET_FACTOR: Final[int] = 4
#: The characters bash expands a word's pathname by.
_GLOB_CHARACTERS: Final[frozenset[str]] = frozenset("*?[")


#: A Python import statement's dotted MODULE path. Anchored per line, and the
#: grammar admits only identifier characters and dots -- notably no ``/``,
#: which is what makes the exemption below unable to hide a filesystem path.
_IMPORT_MODULE_RE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*(?:from|import)[ \t]+([A-Za-z_][A-Za-z0-9_.]*)", re.MULTILINE
)

#: The same import-statement shape, anchored at the START of a `python -c`
#: (or `python3 -c`) inline script instead of a physical line (Plan 00311
#: Task 1.2 residual). `python -c "import <module>"` puts the statement on
#: the SAME line as the interpreter invocation, so `_IMPORT_MODULE_RE`'s
#: line-start anchor never reaches it -- the dotted module path was denied
#: on the Bash surface even after the Write/Edit surface (the ``from``/
#: ``import`` statement case above) was fixed for the identical name.
#: Requiring the literal `-c` flag immediately before the opening quote (not
#: a bare quote-lookbehind) keeps this exemption scoped to genuine inline
#: Python source rather than any quoted prose that happens to start with the
#: word "import".
_IMPORT_MODULE_INLINE_RE: Final[re.Pattern[str]] = re.compile(
    r"-c[ \t]+[\"'][ \t]*(?:from|import)[ \t]+([A-Za-z_][A-Za-z0-9_.]*)"
)


#: The quoted script argument of a ``-c`` flag. Imports after the first
#: statement of that script (``import sys; import a.b``) are found inside it.
_DASH_C_SCRIPT_RE: Final[re.Pattern[str]] = re.compile(
    r"(-c[ \t]+)([\"'])(.*?)(?<!\\)\2", re.DOTALL
)

#: An import statement at the start of a ``-c`` script body, or after a ``;``
#: or newline inside it. Applied to the script body only, never the whole command.
_IMPORT_STATEMENT_IN_SCRIPT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?<=;)|^)[ \t]*(?:from|import)[ \t]+([A-Za-z_][A-Za-z0-9_.]*)", re.MULTILINE
)

#: ``python -m <module>``: the interpreter word, plain option clusters
#: (``-I``, ``-u``), then ``-m`` and the dotted module. An option that takes a
#: value (``-W ignore``) is not recognised, so that shape stays denied.
_PYTHON_DASH_M_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|(?<=[\s/]))(?:python|pypy)\d*(?:\.\d+)*(?:[ \t]+-[A-Za-z]+)*[ \t]+-m[ \t]+"
    r"([A-Za-z_][A-Za-z0-9_.]*)"
)


def _drop_dash_c_script_imports(match: re.Match[str]) -> str:
    """Drop the module path of each import statement inside one ``-c`` script."""
    body = _IMPORT_STATEMENT_IN_SCRIPT_RE.sub(_drop_module_path, match.group(3))
    return f"{match.group(1)}{match.group(2)}{body}{match.group(2)}"


def _drop_module_path(match: re.Match[str]) -> str:
    """Shared substitution callback for both import-statement regexes above.

    Keeps everything up to the start of the captured module-path group
    (the `import `/`from ` lead-in, and -- for the inline variant -- the
    `-c "` prefix before it), dropping only the module path itself, so
    `from a.b import X` still contributes its `X` token.
    """
    return match.group(0)[: match.start(1) - match.start(0)]


def _without_import_module_paths(command: str) -> str:
    """``command`` with the dotted module path of each import statement removed.

    A module path is not a filesystem path, and importing a module cannot
    read a file -- so a module whose dotted name happens to contain a
    protected stem is not a mention. The shipped ``*.secret*`` default
    substring-matches ``...pre_tool_use.secret_file_guard``, which made it
    impossible to add an import of this package's own guard module to any
    file that was not already on the handler's ``exclude_paths``. A client
    with a ``.secret``-containing module path hits the same wall and cannot
    be expected to enumerate its files.

    The exemption is POSITIONAL: it deletes the span the import statement
    occupies, so the token vanishes only where it was imported. Keying it on
    the token's STRING instead would exempt every later occurrence too, and
    a line of ``import <name>`` prepended to any command would delete that
    name from the matcher's view -- an escape hatch in a guard whose deny
    text states it has none, gating four DENY/suppress surfaces including
    payload capture. ``import`` is not a shell builtin, so such a line fails
    harmlessly while the real command after it runs. The inline
    (``python -c``) variant carries the same positional guarantee: it only
    ever deletes the module-path span sitting directly inside that one
    ``-c "..."`` argument, never a later, independent occurrence of the same
    text elsewhere in the command.

    A slash path still cannot be spelled as a module (the grammar admits no
    ``/``), so a genuine path is untouched by this either way. Nor can the
    inline variant be used to smuggle a real path past a real reader: the
    only way to make it match is to write the literal text ``import
    <name>`` immediately inside a ``-c "..."``/``-c '...'`` argument, and a
    shell argument carrying that literal prefix is no longer spelled
    identically to the bare protected name, so no command that actually
    reads ``<name>`` can be built this way.

    Applied only by :func:`find_protected_mention`, not the ``_strict``
    variant: strict serves the quarantine-artefact globs, whose hyphenated
    markers cannot collide with a Python module name in the first place, so
    changing it would be a fix for a problem it does not have.
    """
    without_line_anchored = _IMPORT_MODULE_RE.sub(_drop_module_path, command)
    without_inline = _IMPORT_MODULE_INLINE_RE.sub(_drop_module_path, without_line_anchored)
    without_script_imports = _DASH_C_SCRIPT_RE.sub(_drop_dash_c_script_imports, without_inline)
    return _PYTHON_DASH_M_RE.sub(_drop_module_path, without_script_imports)


def _normalised_token_forms(token: str) -> list[str]:
    """Spellings of a token to match against protected globs.

    A token that IS a home prefix and nothing else (``~/`` with no name
    after it) strips to the empty string. That candidate is dropped rather
    than appended (Ledger 00466 N44): every consumer of this list feeds each
    form to :func:`~utils.path_exclusion.path_matches_globs`, which computes
    ``os.path.relpath`` against a project root -- and ``os.path.relpath("",
    root)`` raises ``ValueError: no path specified``, a live daemon crash on
    a Bash command as ordinary as ``cp ~/ /tmp/x``. An empty string also
    never usefully matches a protected glob, so dropping it costs nothing.
    """
    forms: list[str] = []
    for candidate in (token, *_colon_path_parts(token)):
        for form in _home_and_dot_forms(candidate):
            if form not in forms:
                forms.append(form)
    return forms


#: How many leading colons a token is split at (the last colon is always
#: split too). Bounds the work a colon-stuffed token costs: each split yields
#: one more form to judge, and the real shapes (``:0:p``, ``HEAD:p``,
#: ``host:p``) carry at most two.
_MAX_COLON_SPLITS: Final[int] = 8


def _colon_path_parts(token: str) -> list[str]:
    """The path a ``prefix:path`` token names, one entry per split point.

    git's object syntax (``HEAD:p``, ``<sha>:p``, ``HEAD~2:p``, ``:p``,
    ``:0:p``, ``HEAD:./p``) and a remote path (``host:p``) both put the path
    after a ``:``. The whole token keeps its prefix, so an anchored pattern
    such as ``.vault-pass*`` never matches its basename at the repository
    root (ledger 00474 N283); judging the part after each ``:`` as well
    closes that. The whole token is still judged by the caller, so nothing it
    matched before stops matching.
    """
    positions = [i for i, char in enumerate(token) if char == ":"]
    if len(positions) > _MAX_COLON_SPLITS + 1:
        positions = [*positions[:_MAX_COLON_SPLITS], positions[-1]]
    parts = [token[i + 1 :] for i in positions]
    # A wildcard-only part (``**`` of ``2:**``) names no path: it is the tail of
    # prose such as bold markdown, and judged alone it would match any glob.
    return [part for part in parts if part.strip("*?")]


def _home_and_dot_forms(token: str) -> list[str]:
    """``token`` with a leading home prefix or ``./`` stripped, token first."""
    forms = [token]
    for prefix in _HOME_PREFIXES:
        if token.startswith(prefix):
            stripped_home = token[len(prefix) :]
            if stripped_home:
                forms.append(stripped_home)
    stripped = token.lstrip("./")
    if stripped and stripped != token and token.startswith("./"):
        forms.append(stripped)
    return forms


def _pattern_literal_stems(patterns: tuple[str, ...]) -> list[tuple[str, str]]:
    """Best-effort ``(stem, pattern)`` pairs, for glob-token checks.

    ``*.secret*`` -> ``.secret``; ``.vault-pass*`` -> ``.vault-pass``. Used to
    catch a GLOB-shaped command token (``cat .vault-p*``) that could expand to
    a protected name — the token-as-glob is matched against these stems.

    Built as PAIRS in one pass (review finding 5): a pattern whose stem is
    empty is dropped WITH its pattern, so the stem checked and the glob
    reported in the deny reason can never desynchronise.
    """
    pairs: list[tuple[str, str]] = []
    for pattern in patterns:
        stem = pattern
        for char in _GLOB_CHARS:
            stem = stem.replace(char, "")
        if stem:
            pairs.append((stem, pattern))
    return pairs


# `!?\]?` (Plan 00306 Task 2.3): the POSIX "literal `]` first" character
# class shape (`x[]]`, matching a literal `]`, optionally negated `x[!]]`) —
# a `]` immediately after `[` (or after `[!]`) is a MEMBER of the class, not
# its closer, so without this the regex closed on that first `]` and treated
# the expression as ending one character early.
_BRACKET_EXPRESSION_RE: Final[re.Pattern[str]] = re.compile(r"\[!?\]?[^\]]*\]")

# A finite bracket expression denotes a CHARACTER SET, not an open run
# (Plan 00356). The edge predicates below answer "could an arbitrary run
# follow/precede this?" and a complete bracket expression at an edge made
# them answer yes -- so an array subscript like `.foo.v[0]` was read as
# ".foo.v then anything", whose 2-char `.v` edge overlaps the
# `.vault-password` stem, and an ordinary jq path was denied. Expanding the
# set to its concrete members instead fixes the INPUT the existing gates see,
# rather than adding another gate to them.
#
# The cap bounds the combinatorial product across a token's expressions, and
# equally the width of any ONE range within them -- ``_bracket_expression_
# members`` applies it before materialising, so the guarantee is on the WORK
# done rather than only on the result kept. Beyond it -- and for every class
# that is not a finite list -- the token is left UNEXPANDED and judged exactly
# as it was before, so the fallback fails CLOSED.
_MAX_BRACKET_EXPANSIONS: Final[int] = 64

# `[[:alpha:]]`-style named classes are not character LISTS; expanding the raw
# body would build a wrong and too-NARROW set, which is the one error
# direction this guard cannot take.
_POSIX_NAMED_CLASS_MARKER: Final[str] = "[:"

# Bash reads BOTH spellings as negation. Python's `fnmatch` honours only `!`
# (it treats `^` as a literal member), but these tokens are SHELL words, so
# the shell's reading decides what the token can name. A negated class is the
# complement of a set -- not finitely enumerable in any useful sense -- so
# neither spelling is expanded.
_BRACKET_NEGATION_CHARS: Final[tuple[str, ...]] = ("!", "^")


def _bracket_expression_members(expression: str) -> tuple[str, ...] | None:
    """Characters ``expression`` can match, or ``None`` when not enumerable.

    ``expression`` is a COMPLETE bracket expression including its delimiters
    (``[0]``, ``[a-f]``, ``[]]``). ``None`` means "leave this token alone",
    i.e. keep the pre-Plan-00356 conservative treatment.

    A range WIDER than ``_MAX_BRACKET_EXPANSIONS`` is rejected here rather
    than built and handed to the product cap in
    :func:`_expand_bracket_expressions`. The verdict is the same either way --
    a range that wide already blows the product, so the token comes back
    unexpanded -- but the cost is not: this function is reached from
    ``find_protected_mention`` on Write/Edit CONTENT, and materialising a
    literal range spanning the code-point space cost 650 ms and 145 MB per
    token on a PreToolUse hot path.
    """
    body = expression[1:-1]
    if body[:1] in _BRACKET_NEGATION_CHARS:
        return None
    if _POSIX_NAMED_CLASS_MARKER in body:
        return None
    members: list[str] = []
    if body[:1] == "]":
        # POSIX: a `]` immediately after `[` is a MEMBER, not the closer.
        members.append("]")
        body = body[1:]
    index = 0
    while index < len(body):
        if index + 2 < len(body) and body[index + 1] == "-":
            start, end = body[index], body[index + 2]
            span = ord(end) - ord(start)
            # An inverted range names nothing; an over-wide one cannot survive
            # the product cap anyway. Both leave the token unexpanded, so
            # deciding here costs one subtraction instead of a full range.
            if span < 0 or span >= _MAX_BRACKET_EXPANSIONS:
                return None
            members.extend(chr(point) for point in range(ord(start), ord(end) + 1))
            index += 3
            continue
        members.append(body[index])
        index += 1
    return tuple(dict.fromkeys(members)) or None


def _expand_bracket_expressions(token: str) -> list[str]:
    """Concrete spellings of ``token``, one per member of each finite class.

    ``.foo.v[0]`` -> ``['.foo.v0']``; ``dummy.vault-[pq]*`` ->
    ``['dummy.vault-p*', 'dummy.vault-q*']`` (a real ``*`` survives expansion
    and each spelling is still analysed as a glob).

    A token with no complete bracket expression, one carrying a class that is
    not a finite list, or one whose expansion would exceed
    ``_MAX_BRACKET_EXPANSIONS`` is returned UNCHANGED as a single-element
    list — the caller can compare against ``[token]`` to detect that.
    """
    matches = list(_BRACKET_EXPRESSION_RE.finditer(token))
    if not matches:
        return [token]

    member_sets: list[tuple[str, ...]] = []
    combinations = 1
    for match in matches:
        members = _bracket_expression_members(match.group(0))
        if members is None:
            return [token]
        combinations *= len(members)
        if combinations > _MAX_BRACKET_EXPANSIONS:
            return [token]
        member_sets.append(members)

    spellings = [""]
    cursor = 0
    for match, members in zip(matches, member_sets, strict=True):
        literal = token[cursor : match.start()]
        spellings = [prefix + literal + member for prefix in spellings for member in members]
        cursor = match.end()
    tail = token[cursor:]
    return [spelling + tail for spelling in spellings]


# Plan 00272 live-probe gap (class-(c) glob truncation, G2): the minimum
# character overlap required at the boundary between a glob token's literal
# residue and a LEADING-WILDCARD protected pattern's literal stem before the
# token is treated as a possible truncation of a real protected basename.
# This overlap test is used ONLY for patterns starting with "*" — see the
# gate at its call site in ``find_protected_mention`` and Decision 12 in
# CLAUDE/Plan/00272-secret-file-read-blocker/PLAN.md for why an exact-filename
# or start-anchored pattern must never reach it (it would only add
# coincidental false positives there; the pre-existing substring+fnmatch
# check already catches every genuine truncation of those).
#
# Even restricted to leading-wildcard patterns, a single-character overlap
# is still coincidental far too often in ordinary project vocabulary — this
# project's own coordinator review caught a first cut of this fix flagging
# common tokens like "sample*"/"grid*"/"id*" purely from a 2-char edge match
# against the EXACT-filename "id_rsa" stem (fixed by the gate above, not by
# raising this threshold — those stems must not use overlap matching at
# all). Two characters is the smallest overlap a LEADING-wildcard shipped
# stem ever needs (".vault-password" truncated to "dummy.v*" needs exactly
# the 2-char ".v" overlap) — see TestBashMentionsProtectedPath in
# tests/unit/utils/test_secret_file_matching.py for the worked cases this
# threshold is tuned against, including the false-positive allowlist the
# coordinator's review added. A single-character generic glob like "d*" is
# accepted residual: it cannot reach this threshold against any shipped
# leading-wildcard stem, by construction, not by a special case.
_MIN_GLOB_OVERLAP_CHARS: Final[int] = 2


def _is_glob_shaped(token: str) -> bool:
    """True when ``token`` carries a genuine fnmatch metacharacter.

    ``*`` and ``?`` are always wildcards. ``[``/``]`` are wildcards only as a
    COMPLETE bracket expression (``_BRACKET_EXPRESSION_RE``) -- fnmatch itself
    treats a lone, unterminated ``[`` as a literal character, and Plan 00305
    Task 2.5 found this handler disagreeing: a Python list literal like
    ``[pass_result, fail_result]`` tokenises (on the comma) into
    ``[pass_result`` and ``fail_result]``, each carrying an unmatched
    bracket. Treating that as glob-shaped let the leading-wildcard overlap
    check compare ``pass_result``'s ``pass`` edge against the
    ``*vault_pass*`` stem and false-fire. Requiring a matched pair closes
    that gap while leaving real bracket expressions (``[Vv]ault_pass``)
    unaffected.
    """
    if "*" in token or "?" in token:
        return True
    return bool(_BRACKET_EXPRESSION_RE.search(token))


def _has_leading_wildcard(basename: str) -> bool:
    """True when ``basename``'s LEFT edge is open to an arbitrary prefix."""
    if basename[:1] in ("*", "?"):
        return True
    # `.match()` is already anchored at position 0 -- `match.start() == 0`
    # can never be False when `match` is not None, so it was dead code
    # (Plan 00306 Task 2.2).
    return _BRACKET_EXPRESSION_RE.match(basename) is not None


def _has_trailing_wildcard(basename: str) -> bool:
    """True when ``basename``'s RIGHT edge is open to an arbitrary suffix."""
    if basename[-1:] in ("*", "?"):
        return True
    return any(match.end() == len(basename) for match in _BRACKET_EXPRESSION_RE.finditer(basename))


def _has_wildcard_after_leading(basename: str) -> bool:
    """True when ``basename`` carries a genuine wildcard SOMEWHERE AFTER its
    own leading one (Plan 00466 review, minor m1).

    The N4 fix's stricter ``stem_basename.endswith(residue)`` requirement in
    ``_glob_token_overlaps_stem`` is only correct for the simple splat shape
    it was built for -- a token that is a leading wildcard followed by pure
    literal text (``*words[position``, ``*wordlist``), where fnmatch has
    nothing left to expand once the leading ``*`` is consumed. A token that
    carries ANOTHER wildcard too (``*rd*rd``, project-configured
    ``*on*.json``) is a different shape entirely: fnmatch expands the
    INTERNAL wildcard as well, so the token can glob-match a protected name
    without its residue being anywhere near a literal suffix of the stem
    (``*rd*rd`` matches ``rd.vault-password`` -- contains ``rd``, then later
    another ``rd``, with an arbitrary run in between). Applying the splat
    fix's stricter requirement to this shape silently dropped that
    detection; this predicate lets the caller skip the requirement instead
    for any token where it does not apply, restoring the pre-N4 overlap-only
    behaviour for genuinely multi-wildcard tokens.

    Only ``*``/``?`` after the leading marker count, matching
    ``_is_glob_shaped``'s own rule that a lone unmatched ``[`` is literal to
    fnmatch, not a wildcard.
    """
    if basename[:1] in ("*", "?"):
        rest = basename[1:]
    else:
        leading_bracket = _BRACKET_EXPRESSION_RE.match(basename)
        rest = basename[leading_bracket.end() :] if leading_bracket else basename
    return _is_glob_shaped(rest)


def _token_literal_residue(token: str) -> str:
    """The literal text left after removing glob syntax from ``token``.

    Bracket expressions are removed WHOLE (``[A-Za-z]`` contributes nothing),
    then ``*`` and ``?`` are stripped: ``.vault-p*`` -> ``.vault-p``;
    ``[A-Za-z]*`` -> ``''``. The residue is what the token literally asserts
    about a filename, so it is what must overlap a protected stem.

    Only ``*``/``?`` are stripped here, NOT a bare ``[`` (n466-n24 review 4
    addendum, M-1 fold-in a): a ``[`` that survives the bracket-expression
    removal above has no matching ``]`` in this token, and bash -- like
    ``fnmatch`` -- reads an UNTERMINATED bracket expression as a literal
    character, never a wildcard. A Python list/slice token such as
    ``*words[subcommand_index`` genuinely carries that shape (the review's
    own live finding): dropping its lone ``[`` shortens the residue by one
    character for no linguistic reason and can accidentally manufacture a
    longer coincidental overlap with a protected stem than the token's own
    text actually supports.
    """
    residue = _BRACKET_EXPRESSION_RE.sub("", token)
    for char in ("*", "?"):
        residue = residue.replace(char, "")
    return residue


def _class_aware_literal_residue(token: str) -> str:
    """:func:`_token_literal_residue` with each bracket removed as bash scans it.

    Ledger 00474 N720 item 2: :data:`_BRACKET_EXPRESSION_RE` closes a bracket
    at its first ``]``, so ``[x[:lower:]]d_rsa`` left ``]d_rsa``, which is no
    part of any stem. Here a class (``[:lower:]``, ``[=a=]``, ``[.a.]``) is one
    member, a ``]`` first is a member, and a backslash escapes the next
    character, as :func:`_bracket_end` reads it.

    A token past :func:`_bash_bracket_scan_fits` gets the old residue: it can
    name no file, and the scan is quadratic in its brackets.
    """
    if not _bash_bracket_scan_fits(token):
        return _token_literal_residue(token)
    kept: list[str] = []
    index = 0
    while index < len(token):
        if token[index] == "[":
            end = _bracket_end(token, index)
            if end is not None:
                index = end
                continue
        if token[index] not in "*?":
            kept.append(token[index])
        index += 1
    return "".join(kept)


#: Longest token, and most ``[``, the bash-aware bracket scan reads. A file name
#: is at most 255 bytes, so a longer token names none; the bounds keep the
#: scan's worst case (one pass per unclosed ``[``) small.
_BASH_BRACKET_SCAN_MAX_CHARS: Final[int] = 1024
_BASH_BRACKET_SCAN_MAX_OPENERS: Final[int] = 64


def _bash_bracket_scan_fits(token: str) -> bool:
    """Is ``token`` within the bounds :func:`_bracket_end` is run on?"""
    return (
        len(token) <= _BASH_BRACKET_SCAN_MAX_CHARS
        and token.count("[") <= _BASH_BRACKET_SCAN_MAX_OPENERS
    )


def _bracket_end(token: str, start: int) -> int | None:
    """Index just past the bracket opening at ``token[start]``; None when it never closes."""
    index = start + 1
    if index < len(token) and token[index] in _BRACKET_NEGATION_CHARS:
        index += 1
    first = True
    while index < len(token):
        char = token[index]
        if char == "]" and not first:
            return index + 1
        first = False
        kind = token[index + 1] if index + 1 < len(token) else ""
        if char == "[" and kind and kind in ":=.":
            close = token.find(kind + "]", index + 2)
            if close != -1:
                index = close + 2
                continue
        index += 2 if char == "\\" else 1
    return None


def _suffix_prefix_overlap_length(a: str, b: str) -> int:
    """Longest ``k`` such that ``a``'s last ``k`` characters equal ``b``'s
    first ``k`` characters (0 when no such ``k`` exists).

    This models exactly ONE wildcard site joining two literal edges directly
    — the shape of a real truncation (``dummy.vault-p*`` is a real filename
    ``dummy.vault-password`` with everything past ``p`` replaced by ``*``).
    It deliberately does NOT allow an arbitrary filler splice between two
    otherwise-unrelated literal fragments the way a full two-glob language
    intersection would — that weaker test is what a genuinely unrelated
    truncation like ``dummy.txt*`` would need to false-positive on
    ``*.vault-password`` (a hypothetical file ``dummy.txt.vault-password``
    satisfies both globs, but nothing about the token's own characters
    suggests that filename — the ``.txt`` and ``.vault-p...`` never touch).
    """
    max_k = min(len(a), len(b))
    for k in range(max_k, 0, -1):
        if a[-k:] == b[:k]:
            return k
    return 0


def _both_edges_residue_is_near_total_stem_match(residue: str, stem_basename: str) -> bool:
    """True when a both-edges-wildcard token's residue could plausibly
    glob-expand to the whole protected stem, rather than merely sharing a
    coincidental substring with it (Plan 00311 follow-up to Plan 00306; R1
    of the incremental re-review tightened this further).

    A both-edges token (``*word*``) asserts only "contains this text" — most
    of the time that is a plain-English "contains" search, not a truncation
    of one specific protected filename, and Plan 00306 correctly stopped
    treating every such token as a match (``*secret_file*matching*`` sharing
    ``secret`` with the ``.secret`` stem; ``*word*`` sharing ``word`` with the
    tail of ``.vault-password``). But an unconditional exclusion goes too
    far: a residue that genuinely spells out the stem, or an initial/final
    run of it, still glob-expands to the real protected file and must stay
    denied.

    **The discriminator, chosen after a length-difference rule (``<= 1``
    char) proved too narrow** (it restored the deny direction only for a
    residue exactly one character short of the stem, leaving every other
    genuine truncation/extension open — five distinct probe shapes against
    a synthetic pattern, live-verified): both ``residue`` and ``stem_basename``
    are reduced to their "core" by stripping a single leading boundary
    character (``.``, the common case for this project's dot-leading
    stems), then judged by which side is the anchor:

    - **Truncation** (``residue`` no longer than the stem core): denied when
      the residue is a literal PREFIX of the stem core (``ZQZ`` is a prefix
      of ``ZQZ-fshape``) — an arbitrary-length leading run of the real
      filename, however short, since the token's own trailing wildcard can
      absorb the rest. Deliberately NOT a suffix check in this direction —
      that is exactly the Plan 00306 false-positive shape (``word`` is a
      suffix of ``vault-password`` purely by English-word coincidence, not
      because anyone is truncating the real filename from the front).
    - **Extension** (``residue`` longer than the stem core): denied when the
      stem core is a literal SUFFIX of the residue (``dummy.ZQZ-fshape``
      ends with ``ZQZ-fshape``) — the token already contains a real matching
      filename verbatim, with arbitrary junk glued in front. Deliberately
      NOT a prefix check in this direction — that is the mirror-image false
      positive (``secret_filematching`` starts with ``secret`` purely
      because a source filename happens to start with that word, not
      because it truncates any protected name).

    Below ``_MIN_GLOB_OVERLAP_CHARS`` neither side is trusted, for the same
    reason the single-edge overlap check requires it (see that constant's
    docstring) — a one-character coincidental anchor is too generic. This
    swaps false-negative risk for false-positive risk on the rare ambiguous
    case (e.g. a token whose residue happens to be a genuine short prefix of
    ``secret``) — deliberately, since a rare over-block on a secret-adjacent
    guard is far cheaper than a silent leak.
    """
    if not residue or not stem_basename:
        return False
    stem_core = stem_basename.lstrip(".")
    residue_core = residue.lstrip(".")
    if len(residue_core) < _MIN_GLOB_OVERLAP_CHARS or not stem_core:
        return False
    if len(residue_core) <= len(stem_core):
        return stem_core.startswith(residue_core)
    return residue_core.endswith(stem_core)


def _glob_token_overlaps_stem(
    residue: str,
    stem_basename: str,
    *,
    leading_wildcard: bool,
    trailing_wildcard: bool,
    pattern_has_trailing_wildcard: bool,
    token_has_wildcard_after_leading: bool,
) -> bool:
    """True when ``residue``'s literal edge could directly join ``stem_basename``.

    Each direction models exactly one wildcard SITE and is gated on the token
    actually carrying a wildcard THERE — without that gate a token whose
    residue merely shares a coincidental edge with the stem is flagged even
    though it is no truncation of any protected name (observed live: ``assert.*``
    shares ``ass`` with the ``vault_pass`` stem, ``secret*.py`` shares
    ``secret`` with the ``.secret`` stem — neither has the wildcard at the
    edge that would make the overlap a real truncation):

    - A TRAILING-wildcard token (``dummy.vault-p*``) can be extended on the
      RIGHT, so its residue's SUFFIX must overlap the stem's PREFIX (forward).
      The TOKEN's own trailing wildcard supplies the flexibility needed to
      absorb whatever the pattern demands after the overlap, so this holds
      regardless of the pattern's own trailing shape.
    - A LEADING-wildcard token (``*passXXX``) can be preceded on the LEFT, so
      the stem's SUFFIX must overlap the residue's PREFIX (reverse) — but
      here the token supplies NO trailing flexibility of its own (a leading
      wildcard AND a trailing wildcard both being open is the BOTH-edges
      case above, handled first). Whatever follows the overlap in the
      residue (``position`` in ``*words[position``) can only be absorbed by
      the PATTERN's own trailing wildcard, if it has one. A pattern anchored
      at the end (``*.vault-password``, no trailing ``*``) admits no such
      leftover, so a genuine truncation needs the residue's FULL length to
      be a literal suffix of the stem — a partial boundary overlap is then
      coincidence, not truncation (observed live (N4, Plan 00466): the
      Python unpacking operator ``*words[position + 1 :]`` tokenises to
      ``*words[position``, whose residue ``wordsposition`` shares only its
      first 4 characters, ``word``, with the stem's tail ``...pass-word``,
      leaving ``sposition`` with nowhere to go). The pre-existing
      substring+fnmatch check above already denies every FULL-suffix case,
      so this branch is never the sole route to a genuine positive here —
      only to this false one. This stricter requirement is scoped to a token
      shaped ``*literal`` with NO further wildcard (m1, Plan 00466 review):
      a token that ALSO carries an internal wildcard (``*rd*rd``) is not the
      splat shape at all — fnmatch expands that wildcard too, so the token
      can still glob-match the stem without a literal-suffix residue — and
      for that shape the requirement is skipped, restoring the pre-N4
      overlap-only behaviour (see ``_has_wildcard_after_leading``).

    A token whose wildcard sits INTERNALLY (``assert.*x``, ``secret*.py``) has
    neither edge open, so neither direction applies. Gated at
    ``_MIN_GLOB_OVERLAP_CHARS`` — see its docstring.

    A token with a wildcard at BOTH edges (``*secret_file*matching*``) only
    counts as a match when the residue is a NEAR-TOTAL match of the stem
    (``_both_edges_residue_is_near_total_stem_match``, Plan 00311) rather than
    a coincidental short-edge overlap — see that helper's docstring for the
    false positive (Plan 00306) and the false negative (Plan 00311) this
    balances. A truncation with only ONE open edge still has a genuinely
    anchored other edge, so those keep using the overlap test as before.
    """
    if leading_wildcard and trailing_wildcard:
        return _both_edges_residue_is_near_total_stem_match(residue, stem_basename)
    if (
        trailing_wildcard
        and _suffix_prefix_overlap_length(residue, stem_basename) >= _MIN_GLOB_OVERLAP_CHARS
    ):
        return True
    if (
        leading_wildcard
        and _suffix_prefix_overlap_length(stem_basename, residue) >= _MIN_GLOB_OVERLAP_CHARS
        and (
            pattern_has_trailing_wildcard
            or token_has_wildcard_after_leading
            or stem_basename.endswith(residue)
        )
    ):
        return True
    return False


#: B1 (Plan 00466 guard-defects review 2): a run of consecutive ``*`` matches
#: exactly what a single ``*`` matches (zero or more of anything), so
#: collapsing one is language-preserving -- and it removes the dominant cost
#: driver the review measured directly: a 5000-``*`` token turned the DP's
#: O(len(a) * len(b)) grid into tens of millions of cells for no semantic
#: gain. Applied to BOTH operands, since either side can carry the run (a
#: project-configured pattern is just as capable of a long ``*`` run as a
#: token is).
_STAR_RUN_RE: Final[re.Pattern[str]] = re.compile(r"\*{2,}")

#: The DP is O(len(a) * len(b)); past this many cells the token is treated
#: as intersecting WITHOUT running it (fail closed), per the review's fix
#: direction: "no legitimate path glob is 500 characters of wildcards". A
#: few 10**4 keeps the worst case comfortably sub-millisecond in pure Python
#: while leaving every realistic glob (a few dozen characters at most, even
#: after bracket expansion) untouched -- the star-collapse above already
#: defeats the specific 5000-``*`` shape long before this cap would matter;
#: this is the backstop for any OTHER way to build a long operand.
_DP_MAX_CELLS: Final[int] = 20_000

#: M2b (Plan 00466 guard-defects review 2): the outer `[...]` of a POSIX
#: named class (`[[:alpha:]]`) matched WHOLE, ahead of the general
#: `_BRACKET_EXPRESSION_RE` below -- that regex's `[^\]]*\]` stops at the
#: class's OWN closing `]` (the one in `[:alpha:]`), one character short of
#: the real outer close, and substituting only that inner span would leave
#: the final `]` behind as a stray literal character.
_POSIX_NAMED_CLASS_RE: Final[re.Pattern[str]] = re.compile(r"\[\[:[a-z]+:\]\]")

#: Test seam (N123): counts DP grid cells ``_globs_can_intersect`` actually
#: visits, so a test can assert on WORK DONE instead of wall-clock time --
#: a fixed-second budget flakes under host contention (concurrent worktree
#: gates), independent of whether the cost bound itself holds. A
#: ``ContextVar`` rather than a module-level counter: no per-request state
#: leaks across concurrent calls, and production pays nothing beyond a
#: ``None`` check when no test has opened :func:`dp_cell_counter`.
_dp_cell_counter: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar(
    "_dp_cell_counter", default=None
)


@contextlib.contextmanager
def dp_cell_counter() -> Iterator[list[int]]:
    """Count DP grid cells ``_globs_can_intersect`` visits during the block.

    Returns a one-element list holding the running total, so it stays
    visible without a second read of the ``ContextVar``. Test-only seam
    (N123); production code never calls this.
    """
    counts = [0]
    token = _dp_cell_counter.set(counts)
    try:
        yield counts
    finally:
        _dp_cell_counter.reset(token)


@functools.lru_cache(maxsize=256)
def _wildcard_regex(glob: str) -> re.Pattern[str]:
    """``glob`` as a regex in which only ``*`` (any run) and ``?`` (any one
    character) are special -- the two wildcards ``_globs_can_intersect``
    understands. The cache is keyed on the pattern text alone (shipped
    patterns repeat for every token), so no per-request state is held."""
    return re.compile(
        "".join(".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in glob),
        re.DOTALL,
    )


def _globs_can_intersect(a: str, b: str) -> bool:
    """:func:`_globs_can_intersect_read` with brackets read by this module's reader, OR bash's.

    Ledger 00474 N720 item 2: the module's bracket regex closes a bracket at
    its first ``]``, so ``id[x[:punct:]]rsa`` left a stray ``]`` and never met
    ``id_rsa``. Each bracket bash would close (:func:`_bracket_end`) is also
    read as one ``?``; that reading is added, never put in place of the old.
    Like the old reading's own gate, it is only trusted when the token keeps
    :data:`_MIN_GLOB_OVERLAP_CHARS` literal characters once its brackets are
    gone: ``[[:alnum:]_]*`` asserts no name, and text alone cannot judge it.
    """
    if ("[" in a or "[" in b) and len(_class_aware_literal_residue(a)) >= _MIN_GLOB_OVERLAP_CHARS:
        bash_a, bash_b = _brackets_as_one_character(a), _brackets_as_one_character(b)
        if (bash_a, bash_b) != (a, b) and _globs_can_intersect_read(bash_a, bash_b):
            return True
    return _globs_can_intersect_read(a, b)


def _brackets_as_one_character(token: str) -> str:
    """``token`` with each bracket bash would close (:func:`_bracket_end`) replaced by ``?``.

    Unchanged past :func:`_bash_bracket_scan_fits`, which leaves the old reading alone.
    """
    if not _bash_bracket_scan_fits(token):
        return token
    kept: list[str] = []
    index = 0
    while index < len(token):
        if token[index] == "[":
            end = _bracket_end(token, index)
            if end is not None:
                kept.append("?")
                index = end
                continue
        kept.append(token[index])
        index += 1
    return "".join(kept)


def _globs_can_intersect_read(a: str, b: str) -> bool:
    """True when some single string could be matched by BOTH ``a`` and ``b``,
    each read as a ``*``/``?`` glob (N10, Plan 00466 review).

    A genuine two-glob language-intersection test, not another edge
    heuristic: the leading/trailing overlap checks above answer "is the
    wildcard at an EDGE", so a token whose wildcard sits in the MIDDLE
    (``.vault-pas?word``, ``prod.vault-passw*rd``) has neither edge open and
    is invisible to every check above it, even though it can glob-expand to
    a real protected filename. Standard sequence-alignment DP, O(len(a) *
    len(b)): ``dp[i][j]`` is True when the length-``i`` prefix of ``a`` and
    the length-``j`` prefix of ``b`` can produce an identical output prefix.
    A ``*`` matches zero or more characters, so it can either contribute
    nothing new (fall back to the shorter prefix on its own side) or absorb
    one more character the OTHER side is currently offering; a ``?`` or a
    literal must line up one-for-one with the other side's ``?``/matching
    literal. ``dp[len(a)][len(b)]`` is the answer for the full patterns.

    Callers are responsible for expanding any bracket expression first (see
    ``_expand_bracket_expressions``) -- this function only understands the
    two characters above, matching the scope ``fnmatch`` needs once a finite
    class has already been reduced to its concrete members.

    B1 (Plan 00466 guard-defects review 2): a crafted long operand made this
    an unbounded-cost call on a PreToolUse hot path, and a slow verdict is a
    BYPASS here, not just a nuisance -- the client's socket timeout on the
    30s budget is an ALLOW for the whole chain. ``*`` runs are collapsed
    first (language-preserving), and the DP itself is never run past
    ``_DP_MAX_CELLS`` -- past that, the pair is treated as intersecting
    (fail closed) without paying for the grid.
    """
    # M2b (Plan 00466 guard-defects review 2): an unexpanded bracket
    # expression (negated, a POSIX named class, or an over-cap range) was
    # read as LITERAL characters below -- so `id_r[!x]a` compared as the
    # literal text `id_r[!x]a`, never as a match for `id_rsa`, even though
    # `[!x]` really can expand to any character but `x`. A single `?` is the
    # narrowest wildcard that is still a SUPERSET of every finite class this
    # could denote, so substituting it stays fail-closed rather than
    # fail-open, the same direction `_expand_bracket_expressions` already
    # commits to for the cases it cannot enumerate. The POSIX form is
    # substituted FIRST and with its own regex: `_BRACKET_EXPRESSION_RE`'s
    # `[^\]]*\]` stops at the class's OWN closing `]` (`[:alpha:]`), one
    # character short of the outer bracket expression's real close, and
    # would otherwise leave that outer `]` behind as a stray literal.
    # Cut the constant factor (team-lead's 1 MB timing follow-up to review
    # 3): a regex `.sub()` call costs real overhead even on a NO-OP match --
    # for the common case of a short ordinary token, calling all three
    # substitutions unconditionally was paying that cost six times (three
    # per operand) for patterns that never contain a POSIX class, a bracket
    # expression, or a star run at all. A cheap substring/character check
    # first skips the regex engine entirely when there is nothing for it to
    # do -- semantically identical, since each `.sub()` is a no-op exactly
    # when its trigger character(s) are absent.
    if "[:" in a:
        a = _POSIX_NAMED_CLASS_RE.sub("?", a)
    if "[:" in b:
        b = _POSIX_NAMED_CLASS_RE.sub("?", b)
    if "[" in a:
        a = _BRACKET_EXPRESSION_RE.sub("?", a)
    if "[" in b:
        b = _BRACKET_EXPRESSION_RE.sub("?", b)
    if "**" in a:
        a = _STAR_RUN_RE.sub("*", a)
    if "**" in b:
        b = _STAR_RUN_RE.sub("*", b)
    len_a, len_b = len(a), len(b)
    if len_a * len_b > _DP_MAX_CELLS:
        return True
    # N265: a token with no wildcard of its own (the usual case once its
    # brackets are expanded) intersects a glob exactly when that glob matches
    # it, which one compiled-regex match answers without the grid.
    if "*" not in a and "?" not in a:
        return _wildcard_regex(b).fullmatch(a) is not None
    # Rolling two-row DP instead of a full (len_a+1) x (len_b+1) grid: the
    # transition for row `i` only ever reads row `i-1` and the CURRENT
    # row's own previous cell, so one full grid's worth of list-of-lists
    # allocation per call (the dominant constant-factor cost at these
    # problem sizes -- most tokens and patterns here are a few dozen
    # characters at most) is unnecessary. Semantically identical to the
    # grid version; `prev`/`curr` alternate which physical list plays which
    # role instead of copying.
    prev = [False] * (len_b + 1)
    curr = [False] * (len_b + 1)
    prev[0] = True
    for j in range(1, len_b + 1):
        prev[j] = b[j - 1] == "*" and prev[j - 1]
    cell_counter = _dp_cell_counter.get()
    for i in range(1, len_a + 1):
        char_a = a[i - 1]
        curr[0] = char_a == "*" and prev[0]
        if cell_counter is not None:
            cell_counter[0] += len_b
        for j in range(1, len_b + 1):
            char_b = b[j - 1]
            if char_a == "*":
                curr[j] = prev[j] or curr[j - 1]
            elif char_b == "*":
                curr[j] = curr[j - 1] or prev[j]
            elif char_a == "?" or char_b == "?" or char_a == char_b:
                curr[j] = prev[j - 1]
            else:
                curr[j] = False
        prev, curr = curr, prev
    return prev[len_b]


#: A backslash and its character (``\\n``): text of a program, never a letter of a file name.
_ESCAPED_LETTER: Final = re.compile(r"\\.")


def _glob_intersection_mention(
    expansions: list[str], stem_pairs: list[tuple[str, str]]
) -> str | None:
    """First protected pattern a glob-shaped token could glob-expand to,
    else ``None`` (N10, Plan 00466 review; M2a extends it past interior-only).

    A wildcard sitting in the MIDDLE of a token (``.vault-pas?word``,
    ``prod.vault-passw*rd``) has neither edge open, so the leading/trailing
    overlap check never sees it (that check is gated on an open edge by
    construction, exactly so it does not re-litigate the N4/m1 false
    positives) and the substring+fnmatch check needs the residue to already
    be a literal substring of the stem, which a truncation that drops an
    INTERIOR character never is. A token whose OWN wildcard sits at an edge
    (``*.vault-pas?word``) used to be excluded from here too, on the theory
    that the overlap heuristic already covered edge shapes -- but that
    heuristic was deliberately NARROWED by the N4/m1 fix and does not, in
    fact, cover every edge-open shape (M2a review 2 finding). The DP is an
    EXACT intersection test, so running it here for edge-open tokens as well
    closes that gap without reopening N4: ``*words[position`` (N4's own
    false-positive shape) still does not glob-intersect an end-anchored
    stem, because nothing in either glob can absorb the leftover residue.

    Run over ``expansions``, not gated on the individual form still being
    glob-shaped: a finite bracket expression (``.vault-pa[sz]word``) resolves
    to plain literals that no longer carry a wildcard of their own, yet one
    of those literals can still be exactly this shape of truncation. The
    caller gates the call itself on ``_is_glob_shaped(raw_form)`` so an
    ordinary non-glob word never reaches this at all -- once here, a fully
    literal expansion is simply the degenerate case of the same intersection
    test (no ``*``/``?`` on either side reduces it to plain equality).

    A pattern with wildcards on BOTH edges (``*.secret*``, ``*vault_pass*``)
    is INCLUDED here too (m-2, n466-n24 review 4 addendum) -- but only ever
    reaches a real DP call for a token carrying no ``*`` of its own (a
    ``?``-only or fully-literal-after-bracket-expansion token); see
    :func:`_dp_intersection_is_meaningful`'s both-edges branch for why a
    token WITH its own ``*`` must stay excluded (``report-[0-9]*.txt`` and
    ``secret*.py`` genuinely do glob-intersect ``*.secret*``, but neither is
    evidence of a protected file -- Plan 00306/00311's own false-positive
    class, still avoided). A genuine both-edges truncation/extension that
    DOES carry the token's own ``*`` is left to the filesystem-truth route
    (M2c, ``_both_edges_glob_mention``) instead, which can safely accept the
    wider class because it verifies against a real file rather than judging
    text alone.

    Each (token, pattern) pair is also gated by
    :func:`_dp_intersection_is_meaningful` before the DP runs at all -- see
    its docstring for the degenerate cases that gate exists to skip.

    A form's own residue must also clear ``_MIN_GLOB_OVERLAP_CHARS`` first
    (own live finding, own RED test): a single-character residue (a bare
    ``.`` from an HTML-regex-shaped ``.*?`` quantifier token, or one letter
    out of a ``[A-Za-z]*`` character-class expansion) trivially fnmatches
    almost anything -- ``i*`` glob-matches the literal ``id_rsa`` outright,
    with no truncation of any real filename involved at all. This is the
    identical floor the overlap heuristic above already enforces for the
    identical reason (see ``_MIN_GLOB_OVERLAP_CHARS``'s own docstring).
    """
    # m-2 (n466-n24 review 4 addendum): every pattern is now eligible --
    # `_dp_intersection_is_meaningful` is what keeps a both-edges pattern
    # from over-firing, not exclusion from this list.
    eligible_patterns = [pattern for _stem, pattern in stem_pairs]
    for form in expansions:
        basename = form.rsplit("/", maxsplit=1)[-1]
        if len(_token_literal_residue(basename)) < _MIN_GLOB_OVERLAP_CHARS:
            continue
        for pattern in eligible_patterns:
            if _dp_intersection_is_meaningful(basename, pattern) and _globs_can_intersect(
                basename, pattern
            ):
                return pattern
    return None


def _names_text_around_its_star(token_basename: str) -> bool:
    """Whether a token with a ``*`` inside has a piece of more than one character beside it.

    ``.*\\n`` meets ``.name*`` on its dot alone: the pattern's open end takes the rest,
    whatever it says (GitHub #842). A bare ``.*`` is below the same floor, and ``.*rest`` is
    not, since it names the end of a file. A protected file that ``.*\\n`` does reach is found
    by the index of files, not by comparing spellings.
    """
    if "*" not in token_basename or "?" in token_basename or "[" in token_basename:
        return True
    pieces = _ESCAPED_LETTER.sub("", token_basename).split("*")
    return any(len(piece) >= _MIN_GLOB_OVERLAP_CHARS for piece in pieces)


def _dp_intersection_is_meaningful(token_basename: str, pattern: str) -> bool:
    """False when a DP call for this pair is a DEGENERATE always-true case
    rather than a genuine constraint (M2a follow-up, own live finding: not
    in the review report, caught by this branch's own RED test for the N4
    shape reopening against a DIFFERENT shipped pattern).

    A both-edges PATTERN (``*.secret*``, ``*vault_pass*``) is handled FIRST
    and separately (m-2, n466-n24 review 4 addendum): it is meaningful only
    when ``token_basename`` carries no ``*`` of its own. A both-edges
    pattern's own two wildcards can absorb an arbitrary run on EITHER side
    of its fixed literal, so any token that also has a ``*`` can always
    satisfy it by inserting the pattern's own literal directly into that
    token's wildcard gap, wherever it sits -- ``report-[0-9]*.txt`` and
    ``secret*.py`` genuinely do glob-intersect ``*.secret*`` this way (a
    real ``report-0.secret.txt``/``secret.secret.py`` would satisfy both),
    but neither is evidence of a protected file (Plan 00306/00311's own
    false-positive class). A token using ONLY ``?`` (or nothing) has no such
    unbounded gap -- it can absorb at most one character per ``?`` -- so a
    genuine intersection there requires its fixed literal text to actually,
    closely resemble the stem (``demo.se?ret`` intersecting ``*.secret*``
    only because it is one character removed from spelling ``demo.secret``
    outright), which is a real signal worth running the DP for.

    A single-star glob with its open end on ONE side is, in effect, "any
    prefix, then this literal" (a leading wildcard) or "this literal, then
    any suffix" (a trailing wildcard). Two such globs intersect
    UNCONDITIONALLY -- for ANY pair of literals whatsoever -- whenever their
    open ends face OPPOSITE directions: concatenating the pattern's literal
    with the token's literal (or vice versa) always satisfies both at once
    (``"*words[position"`` needs a string ENDING in ``"words[position"``;
    ``".vault-pass*"`` needs one STARTING with ``".vault-pass"``; simply
    concatenate them). Since this holds regardless of what the literals
    actually say, running the DP there would deny essentially every
    leading-wildcard token in existence against every shipped
    trailing-wildcard pattern -- for example an ordinary ``*.py`` -- not
    just a genuine truncation of a protected name. The DP stays a real,
    literal-dependent test only when both open ends face the SAME
    direction (requiring the literals to actually share a compatible
    prefix/suffix), when the token is a BOTH-edges glob compared against a
    fully literal pattern (a "contains" test against one fixed string,
    which is meaningful), or whenever either side carries no wildcard at
    its edges at all (then the DP reduces to an ordinary single-glob
    match, always well-defined). A both-edges TOKEN against an
    edge-wildcard pattern is degenerate the same way (``"*L*"`` against
    ``"*S"``/``"P*"`` is always satisfiable by ``L + S``/``P + L``).
    """
    pattern_leading = _has_leading_wildcard(pattern)
    pattern_trailing = _has_trailing_wildcard(pattern)
    if pattern_leading and pattern_trailing:
        return "*" not in token_basename
    if not (pattern_leading or pattern_trailing):
        return True  # a fully literal pattern is never degenerate.
    token_leading = _has_leading_wildcard(token_basename)
    token_trailing = _has_trailing_wildcard(token_basename)
    if not (token_leading or token_trailing):
        return _names_text_around_its_star(token_basename)
    if token_leading and token_trailing:
        return False  # both-edges token vs any edge-open pattern: always intersects.
    return token_leading == pattern_leading


#: Which surface a mention scan is judging (n466-n24 review 4 addendum,
#: false-positive fold-in b). ``"bash"`` (the default, and every pre-existing
#: caller) is a real shell command: the AGGRESSIVE glob-shaped heuristics
#: (edge-overlap, full DP intersection, the both-edges residue/FS-truth
#: routes) all apply, because a real shell really does expand a glob-shaped
#: word. ``"content"`` is Write/Edit CONTENT -- arbitrary source code, not
#: shell text a shell will ever run -- where an ordinary code token that
#: merely LOOKS glob-shaped (Python unpacking-plus-subscript:
#: ``*words[subcommand_index``, from a real list-literal
#: ``[*words[:subcommand_index], ...]``) is not evidence of anything. Content
#: is judged on the LITERAL matcher only (an exact/glob-pattern comparison
#: against the raw token and its bracket-expansions, already unconditional
#: below): a quoted path string (``open(".vault-password")``) or a script's
#: own protected-name reference (``cat id_rsa`` in a ``.sh`` file, brace
#: sequences and quote/escape decoding still applied by the token streams
#: upstream) still denies through it -- only the HEURISTIC "could this
#: glob-shaped code token coincidentally expand to a protected name"
#: reasoning is switched off, because content is never expanded by a shell.
MentionContext = Literal["bash", "content"]


def find_protected_mention(
    command: str,
    patterns: tuple[str, ...],
    *,
    deadline: float | None = None,
    context: MentionContext = "bash",
    bash_tool_command: bool = False,
) -> str | None:
    """First protected glob a token of ``command`` mentions, else ``None``.

    A mention is a shell WORD that matches a protected glob (after `~`/`$HOME`
    normalisation and realpath resolution), or a glob-shaped word whose
    expansion could include a protected name. Prose containing the bare word
    ``secret`` never matches — only path-shaped tokens do.

    Thin wrapper over :func:`find_protected_mention_detail`, which also
    reports WHICH token matched. Kept as the primary entry point so the
    callers that only need the glob are unaffected. ``deadline`` (Plan 00466
    review 8 L1) is forwarded straight through -- see
    :func:`find_protected_mention_detail`'s own docstring. ``context`` -- see
    :data:`MentionContext` -- defaults to ``"bash"``, so every pre-existing
    caller keeps its exact prior behaviour unchanged. ``bash_tool_command``
    -- see :func:`_brace_expansion_tokens`.
    """
    detail = find_protected_mention_detail(
        command,
        patterns,
        deadline=deadline,
        context=context,
        bash_tool_command=bash_tool_command,
    )
    return None if detail is None else detail[0]


#: B1 (Plan 00466 guard-defects review 2): the per-call DP budget bounds a
#: single token's cost, but not the TOTAL cost of a scan over many ordinary
#: tokens (the review's 1 MB-of-"a*b"-tokens case: no single token is
#: pathological, the cost is volume). Comfortably under the client's 30s
#: PreToolUse budget, with headroom for every other handler sharing it.
#: Public (no leading underscore): ``secret_file_guard`` supplies this as
#: its scan deadline, so the value is shared rather than duplicated.
SCAN_DEADLINE_SECONDS: Final[float] = 5.0


def bash_route_word_stream(command: str, *, deadline: float | None = None) -> list[str] | None:
    """The single decoded word list safe to share between BOTH consumers on
    the Bash route: the ordinary mention scan (:func:`iter_protected_
    mentions`) and ``secret_file_guard``'s interpreter one-liner fallback
    (review 7 follow-up, team-lead's double-scan finding).

    The ordinary scan reads ``command`` with import-module-path stripping
    applied (:func:`_without_import_module_paths`); the one-liner fallback
    MUST read raw ``command`` (stripping a `-c "import ...` argument's own
    module name corrupts that argument's syntax before the one-liner
    scan's AST-based literal extraction ever runs -- proven RED by a real
    inline-import one-liner that stopped matching once fed stripped words).
    Decoding twice is only ACTUALLY necessary when stripping changes the
    text at all -- true for the overwhelming majority of commands, which
    contain no `import <module>` positioned where the stripper looks, so
    the two decodes would be identical anyway.

    Returns the ONE decode (safe for both consumers) when stripping made no
    difference, or ``None`` when it did -- signalling that each consumer
    must decode separately for correctness, exactly the pre-existing
    two-pass behaviour, kept only for this rare case.
    """
    if _without_import_module_paths(command) != command:
        return None
    return list(shell_expansion.iter_normalised_shell_words(command, deadline=deadline))


def find_protected_mention_detail(
    command: str,
    patterns: tuple[str, ...],
    *,
    deadline: float | None = None,
    cwd: str | None = None,
    context: MentionContext = "bash",
    normalised_words: list[str] | None = None,
    bash_tool_command: bool = False,
    cwds: tuple[str, ...] | None = None,
    index: "ProtectedFileIndex | None" = None,
    whole_command: bool = False,
    present_index: "ProtectedFileIndex | None" = None,
    index_unavailable: list[str] | None = None,
    names_no_file: list[str] | None = None,
) -> tuple[str, str] | None:
    """``(pattern, token)`` for the first protected mention, else ``None``.

    ``present_index``, ``index_unavailable`` and ``names_no_file`` -- see
    :func:`iter_protected_mentions`.

    ``whole_command`` -- see :func:`iter_protected_mentions`.

    The TOKEN is reported so a deny message can name the span it objected to
    (Plan 00356). Without it the only route to a diagnosis is bisecting the
    input across repeated denied writes — the glob alone does not say which
    of a file's many words tripped it. Echoing it discloses nothing: it is
    text the caller just supplied, never content read from a protected file.

    ``deadline`` (a ``time.monotonic()`` cutoff) is forwarded to
    :func:`iter_protected_mentions` -- see its docstring for why exceeding it
    raises rather than silently truncating the scan. ``cwd`` (M2c, Plan
    00466 review 2) is the HOOK's working directory, forwarded to the
    both-edges filesystem-truth route -- a caller with no hook cwd to hand
    simply omits it. ``context`` -- see :data:`MentionContext` -- defaults to
    ``"bash"``, unchanged from every pre-existing caller. ``normalised_words``
    (review 7 follow-up) is forwarded straight through -- see
    :func:`bash_route_word_stream`. ``bash_tool_command`` -- see
    :func:`_brace_expansion_tokens`.
    """
    # Review finding 6: a caller outside any guard's scope still shares one set of
    # glob reads across the command's words (a nested scope reuses the outer one).
    with link_scan_scope():
        return next(
            iter_protected_mentions(
                command,
                patterns,
                deadline=deadline,
                cwd=cwd,
                context=context,
                normalised_words=normalised_words,
                bash_tool_command=bash_tool_command,
                cwds=cwds,
                index=index,
                whole_command=whole_command,
                present_index=present_index,
                index_unavailable=index_unavailable,
                names_no_file=names_no_file,
            ),
            None,
        )


#: Command heads whose quoted arguments are text they only READ or PRINT, by
#: how the text is used. An ALLOWLIST: a missing head costs a false positive, a
#: wrong one costs the guard. Deliberately absent, because each globs or runs
#: text of its own: ``find``, ``ls``, ``python``, ``bash``/``sh -c``, ``xargs``.
_PRINTF_HEAD: Final[str] = "printf"
_ECHO_HEADS: Final[frozenset[str]] = frozenset({"echo", _PRINTF_HEAD})
_GREP_HEADS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep"})
_RG_HEAD: Final[str] = "rg"
_AWK_HEADS: Final[frozenset[str]] = frozenset({"awk", "gawk", "mawk"})
_GH_HEAD: Final[str] = "gh"
_TEXT_CONSUMER_HEADS: Final[frozenset[str]] = (
    _ECHO_HEADS | _GREP_HEADS | _AWK_HEADS | frozenset({_RG_HEAD, _GH_HEAD})
)
#: An assignment in front of a command that changes only how it compares and prints text;
#: any other (``PATH=``) may change which program its name is.
_LOCALE_ASSIGNMENT: Final = re.compile(r"\s*(?:LC_[A-Z]+|LANG|LANGUAGE)=[\w.@-]*\s+")
#: Text consumers whose quoted operand never reaches their output (it is the matched
#: content of the files read, or the processes found), the only ones relaxed inside a
#: substitution. Not ``rg`` (``-r`` prints its replacement text). ``awk`` prints its
#: string literals, so only :func:`_is_silent_awk_program` relaxes its program.
_SEARCH_HEADS: Final[frozenset[str]] = _GREP_HEADS | PROCESS_SEARCH_HEADS
#: ``gh`` flags whose value is prose published as written.
_GH_TEXT_FLAGS: Final[frozenset[str]] = frozenset(
    {"--body", "-b", "--title", "-t", "--notes", "-n"}
)
#: An awk program containing one of these can hand its text to a shell or read
#: a file it names, so it is not merely a pattern.
_AWK_RUNNING_MARKERS: Final[tuple[str, ...]] = ("system", "getline")
#: An awk program given by file, or one that includes or loads a file, is not shown.
_AWK_HIDDEN_PROGRAM: Final = re.compile(
    r"@[ \t]*[A-Za-z_]|(?:^|\s)(?:-[fiElD]|--(?:file|include|exec|load|debug))"
)
#: The name of an ``awk`` command, an option that may stand before its program (the value of
#: a ``-v`` stays a word that is judged on its own), and one piece of such an option's value.
_AWK_NAME: Final = re.compile(r"(?:^|[\s/(`])[gm]?awk(?=\s)")
_AWK_OPTION: Final = re.compile(r"\s+-[Fv]\s*(?=\S)")
_AWK_VALUE_PIECE: Final = re.compile(r"""'[^']*'|"[^"]*"|[^\s'"]+""")
_BLANK_END: Final = re.compile(r"\s+\Z")
#: A string of an ``awk`` program.
_AWK_STRING: Final = re.compile(r'"(?:[^"\\\n]|\\.)*"')
#: A rule of an ``awk`` program with its action, up to the action's opening brace.
_AWK_RULE_OPENING: Final = re.compile(r"[\s;]*[^\s;{}][^\n;{}]*\{|[\s;]*\{")
#: A program is looked for in no later quoted operand, so a long list costs little.
_AWK_LEADING_OPERANDS: Final = 3
#: The last word of an ``awk`` command that is looked at as its program, for the same reason.
_AWK_LAST_PROGRAM_PLACE: Final = 12
#: What lets an ``awk`` program print text it was given: a string, an argument, a typed regex.
_AWK_OWN_TEXT_MARKERS: Final[tuple[str, ...]] = ('"', "ARGV", "PROCINFO", "SYMTAB", "@")
#: Heads whose pattern operand is a regular expression, never a path.
_REGEX_PATTERN_HEADS: Final[frozenset[str]] = _GREP_HEADS | frozenset({_RG_HEAD})
_GIT_HEAD: Final[str] = "git"
_FIND_HEAD: Final[str] = "find"
#: The pipe stages that only read or count the names a ``find`` prints.
_PIPE_TEXT_CONSUMERS: Final[frozenset[str]] = (
    _GREP_HEADS
    | _AWK_HEADS
    | frozenset({_RG_HEAD, "wc", "sort", "head", "tail", "uniq", "cut", "tr"})
)
_GIT_GREP_SUBCOMMAND: Final[str] = "grep"
#: The roles ``git_grep_word_roles`` gives a regex pattern word.
_GIT_GREP_PATTERN_ROLES: Final[frozenset[GitGrepRole]] = frozenset(
    {GitGrepRole.PATTERN, GitGrepRole.PATTERN_ATTACHED}
)
_TEXT_OPERAND_PLACEHOLDER: Final[str] = "TEXT_OPERAND"
#: Shells whose ``-c`` program string is read as shell commands (not ``python -c``).
_SHELL_PROGRAM_HEADS: Final[frozenset[str]] = frozenset({"bash", "sh", "dash", "zsh", "ksh"})
#: How many ``bash -c '...'`` layers deep text operands are looked for.
_MAX_SHELL_PROGRAM_DEPTH: Final[int] = 3
_SEGMENT_SEPARATORS: Final[tuple[str, ...]] = ("&&", "||", ";", "|", "&", "\n")
#: Unquoted, any of these makes bash compute the word: a glob, a variable or
#: substitution, a brace list, a tilde.
_WORD_EXPANDING_CHARACTERS: Final[frozenset[str]] = frozenset("*?[$`{~")


def _awk_runs_or_reads(text: str) -> bool:
    """Whether an ``awk`` program in ``text`` may run a command or read a file it names.

    A ``|`` pipes only what a ``print`` before it gives, or into ``getline``; one before the
    first ``print`` separates the alternatives of a regular expression (GitHub #842).
    """
    prints = text.find("print")
    return any(marker in text for marker in _AWK_RUNNING_MARKERS) or (
        prints >= 0 and text.find("|", prints) >= 0
    )


def _is_literal_quoted_word(word: str) -> bool:
    """True for a word carrying quotes whose every glob character bash reads
    literally: nothing unquoted expands and no command substitution runs in
    it. ``mask_quoted`` blanks single quotes, ANSI-C strings and escapes, and
    with ``keep_double`` False the inside of double quotes too."""
    if "'" not in word and '"' not in word:
        return False
    unquoted = mask_quoted(word, keep_double=False).replace("$'", "'")
    if any(char in _WORD_EXPANDING_CHARACTERS for char in unquoted):
        return False
    substitutable = mask_quoted(word, keep_double=True)
    return "`" not in substitutable and "$(" not in substitutable


def _is_text_operand(word: str, previous: str, head: str) -> bool:
    """Whether ``word`` is a quoted argument ``head`` uses purely as text."""
    if not _is_literal_quoted_word(word):
        return False
    if head == _GH_HEAD:
        return previous in _GH_TEXT_FLAGS or word.partition("=")[0] in _GH_TEXT_FLAGS
    if head in _REGEX_PATTERN_HEADS:
        # The pattern given as an option's value is a regex like the positional
        # one: `--regexp=PAT`, `-ePAT`, and `--regexp PAT`.
        if word.startswith(REGEX_PATTERN_ATTACHED_PREFIXES):
            return True
        if previous == REGEXP_LONG_OPTION:
            return True
    if word.startswith("-"):
        return False
    if head in _ECHO_HEADS:
        return True
    # A long option's separate value may be a glob the tool applies itself
    # (`grep --include GLOB`), and `rg -g GLOB` does the same. A bare `--` takes none.
    if previous.startswith("--") and previous != "--" and "=" not in previous:
        return False
    if head == _RG_HEAD:
        return not (previous.startswith("-") and previous.endswith("g"))
    if head in _AWK_HEADS:
        return not _awk_runs_or_reads(word)
    return head in _GREP_HEADS


#: A quoted text without a blank, a glob or a command in it, and a ``.*`` glued behind it.
#: One set of characters, not a choice of parts: two ways to read a part take exponential time.
_NAME_BEFORE_A_GLOB: Final = re.compile(r"(?<![^\s;|&(=])\"(?P<name>[\w./${}-]+)\"(?=\.\*)")
_PLAIN_EXPANSION: Final = re.compile(r"\$\w+|\$\{\w+\}")
_EXPANSION_CHARACTERS: Final = frozenset("${}")


def _begun_names_unquoted(text: str) -> str:
    """``text`` with ``"$d/a$n".*`` written as ``$d/a$n.*``, the same word (GitHub #1203).

    The crude split ends a word at a quote, so ``.*`` would be read as a name of its own, which
    reaches any hidden file. Only where the quoted text begins the name with a plain character.
    """

    def unquoted(found: re.Match[str]) -> str:
        plain = _PLAIN_EXPANSION.sub("", found["name"])
        begun = plain.rpartition("/")[2]
        if not begun or begun.startswith(".") or not _EXPANSION_CHARACTERS.isdisjoint(plain):
            return found[0]
        return found["name"]

    return _NAME_BEFORE_A_GLOB.sub(unquoted, text)


def _without_text_operands(command: str, *, whole_command: bool = False) -> str:
    """``command`` with every quoted operand of a pure text consumer replaced
    by a placeholder: a ``grep``/``rg``/``awk`` pattern, ``echo``/``printf``
    arguments, a ``gh`` body or title, a ``-m`` message and the body of a
    quoted-delimiter heredoc fed to a data sink. Bash hands each of those on
    literally, so a glob character in one is not a glob. So is quoted text that no
    shell could run (:func:`unrunnable_text_spans`), whatever it is given to.

    What is left is what bash or a program can still expand. Unquoted words,
    tool glob options, and any quoted text given to a program that globs or
    runs it (``python -c``, ``bash -c``, ``find -name``) are untouched.

    The command text of each substitution (command, backtick, process) is a
    command of its own, so it is segmented and judged the same way as the top
    level (ledger 00474 N291), with one difference: a substitution's OUTPUT
    becomes words of the outer command, and an unquoted result is glob-expanded.
    ``echo``/``printf``/``gh`` operands ARE their output, so inside a
    substitution only the operands of ``grep`` (:data:`_SEARCH_HEADS`), whose
    output is matched content rather than the pattern, are relaxed. A
    text the scanner cannot place with certainty is judged at top level only.

    Only in a ``whole_command`` is text echoed into a note relaxed (GitHub #842): a
    statement cut out of one does not show what runs the note later.
    """
    if "'" not in command and '"' not in command and "<<" not in command:
        return command
    stripped = strip_inert_spans(command)
    # The mask of a message or its file is no pair of redirections.
    masked = stripped.replace(MESSAGE_BODY_PLACEHOLDER, _TEXT_OPERAND_PLACEHOLDER)
    text = stripped if MESSAGE_BODY_PLACEHOLDER in command else masked
    operands = _text_operand_spans(text, 0, 0, whole_command=whole_command).union(
        unrunnable_text_spans(text, _quoted_spans(text)),
        _searched_in_quoted_programs(text),
        printed_again_spans(text),
    )
    pieces: list[str] = []
    copied_to = 0
    for operand_start, operand_end in sorted(operands):
        if operand_start < copied_to:
            continue
        pieces.append(text[copied_to:operand_start])
        pieces.append(_TEXT_OPERAND_PLACEHOLDER)
        copied_to = operand_end
    pieces.append(text[copied_to:])
    return _begun_names_unquoted("".join(pieces))


def _awk_hands_text_on(command: str) -> bool:
    """Whether an ``awk`` command may run or write its text, or has a program that is not shown.

    Read over every word: the text may be in one (``-v s=TEXT``), what writes it in another.
    A ``>`` anywhere after the first ``print`` may name a file; one before it only compares.
    """
    command = without_choosing_bars(command).translate(_QUOTE_REMOVAL)
    prints = command.find("print")
    return (
        (prints >= 0 and command.find(">", prints) >= 0)
        or _awk_runs_or_reads(command)
        or _AWK_HIDDEN_PROGRAM.search(command) is not None
    )


def _awk_prints_nothing(quoted: str) -> bool:
    """Whether a quoted ``awk`` program has no ``print`` and no rule without an action.

    A rule without an action prints the record, which the program may have set. A ``/`` or
    ``#`` may begin a regular expression or a comment that hides a brace, and double quotes
    change the text on the way, so such a program is not read.
    """
    program = quoted[1:-1]
    if quoted[0] != "'" or "print" in program or "/" in program or "#" in program:
        return False
    code = _AWK_STRING.sub("s", program)
    if '"' in code:
        return False
    at = 0
    while code[at:].strip(" \t\r\n;"):
        opening = _AWK_RULE_OPENING.match(code, at)
        if opening is None:
            return False
        at, depth = opening.end(), 1
        while depth:
            if at >= len(code):
                return False
            depth += {"{": 1, "}": -1}.get(code[at], 0)
            at += 1
    return True


def _ends_before_an_awk_program(text: str) -> bool:
    """Whether ``text`` ends where the program of an ``awk`` command stands.

    Only ``-F`` and ``-v`` may be before it. They are read piece by piece and no place is read
    twice, so a long line costs no more than its length.
    """
    seen: set[int] = set()
    for name in _AWK_NAME.finditer(text):
        position = name.end()
        while position not in seen:
            seen.add(position)
            option = _AWK_OPTION.match(text, position)
            if option is None:
                if _BLANK_END.match(text, position) is not None:
                    return True
                break
            position = option.end()
            while piece := _AWK_VALUE_PIECE.match(text, position):
                position = piece.end()
    return False


def _is_silent_awk_program(segment: str, start: int, end: int) -> bool:
    """Whether ``segment[start:end]`` is an ``awk`` program that cannot print its own text.

    What it prints then comes from its input, so in a substitution the program is a
    pattern as ``grep``'s is (GitHub #842).
    """
    program = segment[start + 1 : end - 1]
    return (
        _ends_before_an_awk_program(segment[:start])
        and (
            _awk_prints_nothing(segment[start:end])
            or not any(marker in program for marker in _AWK_OWN_TEXT_MARKERS)
        )
        # A redirection behind the program is the shell's, and moves only what is printed.
        and not _awk_hands_text_on(segment[:end])
    )


def _text_operand_spans(
    text: str,
    offset: int,
    depth: int,
    *,
    never_reread: bool = False,
    handed_on: bool = False,
    whole_command: bool = False,
    silent_only: bool = False,
) -> set[tuple[int, int]]:
    """Absolute ``(start, end)`` of every text operand in ``text``, which begins
    at ``offset`` in the whole command.

    With ``never_reread`` only an operand whose text cannot come back as a word
    counts. ``echo`` and ``awk`` print theirs, so they count only at the top level,
    in no group and with no compound command piped on; ``printf`` never does
    (``-v`` assigns); and an operand of an outer command never reaches into a
    substitution, whose own commands are read on their own. An ``awk`` program that cannot
    print its text (:func:`_is_silent_awk_program`) counts in all these places, and with
    ``silent_only`` nothing else does.

    ``echo`` and ``printf`` operands never count where the text comes back as a word: what
    their group, loop or function prints is handed on (:class:`PrintedOutput`, GitHub #1129),
    or the whole program's output is (``handed_on``). Nor does any operand where ``$_`` may
    hold it.

    Covers the top level, each substitution (only :data:`_SEARCH_HEADS` operands and
    :func:`_is_silent_awk_program` there) and, up to :data:`_MAX_SHELL_PROGRAM_DEPTH` levels deep, the program
    string of a shell's single-quoted ``-c`` (ledger 00474 N356): that string is
    a command of its own, handed to a shell that reads its quotes as bash does.
    """
    if reads_earlier_text(mask_quoted(text, keep_double=True)):
        return set()
    placed = True
    try:
        inner_regions = substitution_inner_spans(text)
    except UnplaceableSubstitutionError as exc:
        # Nothing inside a substitution can be placed, so only the top level is relaxed.
        log_and_continue(
            logger,
            exc,
            reason="a substitution whose inner spans cannot be placed leaves no inner regions, so only the top level is relaxed; everything inside the substitution stays judged as a mention",
            level=logging.DEBUG,
        )
        inner_regions = []
        placed = False
    operands: dict[tuple[int, int], str] = {}
    programs: list[tuple[int, int, bool]] = []
    silent: set[tuple[int, int]] = set()
    rereads = OperandRereads(text, inner_regions)
    # What stands around the program of another shell is not shown here.
    may_page = depth > 0 or _names_a_pager(text)
    # GitHub #842: a note is no script.
    noted = without_note_redirections(text) if whole_command else text
    output: PrintedOutput | None = None
    for region_start, region_end in [(0, len(text)), *inner_regions]:
        region = text[region_start:region_end]
        writes_a_file = _redirects_to_a_file(noted[region_start:region_end])
        segments = split_unquoted_spans(region, _SEGMENT_SEPARATORS)
        shell_runs: _ShellRuns | None = None
        for position, (start, end) in enumerate(segments):
            segment = region[start:end]
            head, spans = _segment_text_operands(
                segment, offset + region_start + start, may_page=may_page
            )
            if head == _FIND_HEAD and not _only_text_consumers_follow(region, segments, position):
                spans = []
            # N757: echo/printf operands ARE their output, so piped to a shell or
            # written to a script (`echo 'cat d/*' | bash`) they may still be run.
            prints = never_reread and (head in _ECHO_HEADS or head in _AWK_HEADS)
            at = offset + region_start + start
            unprinted = [
                span
                for span in sorted(spans)[:_AWK_LEADING_OPERANDS]
                if never_reread
                and head in _AWK_HEADS
                and _is_silent_awk_program(segment, span[0] - at, span[1] - at)
                and rereads.never_reread(span[0] - offset, (region_start, region_end), prints=False)
            ]
            silent.update(unprinted)
            spans = [
                span
                for span in spans
                if not (never_reread and head == _PRINTF_HEAD)
                and rereads.never_reread(
                    span[0] - offset, (region_start, region_end), prints=prints
                )
            ]
            if never_reread and head in _AWK_HEADS and _awk_hands_text_on(segment):
                spans = []
            if (head in _ECHO_HEADS or (never_reread and head in _AWK_HEADS)) and (
                writes_a_file or not _only_sent_text_filters_follow(region, segments, position)
            ):
                spans = []
            if spans and head in _AWK_HEADS:
                shell_runs = shell_runs or _ShellRuns(region, segments)
                if shell_runs.take_output_of(position):
                    spans = []
            program = _shell_dash_c_program_span(segment, head)
            if (spans and head in _ECHO_HEADS) or program is not None:
                output = output or PrintedOutput(
                    text, inner_regions if placed else None, _SENT_TEXT_FILTERS
                )
                # A segment begins before the `{` or `(` that opens its group.
                printed_at = region_start + start + program[0] if program else spans[0][0] - offset
                goes_on = (
                    handed_on
                    or region_start > 0
                    or output.is_reused(printed_at)
                    or writes_a_file
                    or not _only_sent_text_filters_follow(region, segments, position)
                )
                if goes_on and head in _ECHO_HEADS:
                    spans = []
                if program is not None:
                    first, last = (region_start + start + edge for edge in program)
                    programs.append((first, last, goes_on))
            operands.update(dict.fromkeys([*spans, *unprinted], head))
            if region_start > 0 and head in _AWK_HEADS:
                silent.update(
                    span
                    for span in sorted(spans)[:_AWK_LEADING_OPERANDS]
                    if _is_silent_awk_program(segment, span[0] - at, span[1] - at)
                )
    found: set[tuple[int, int]] = set()
    for (operand_start, operand_end), head in operands.items():
        # By start offset: an outer-pass word can run on past the closing delimiter.
        inside_substitution = any(
            start <= operand_start - offset < end for start, end in inner_regions
        )
        operand = (operand_start, operand_end)
        if operand not in silent and (
            silent_only or (inside_substitution and head not in _SEARCH_HEADS)
        ):
            continue
        found.add(operand)
    if depth < _MAX_SHELL_PROGRAM_DEPTH:
        for program_start, program_end, program_handed_on in programs:
            found |= _text_operand_spans(
                text[program_start:program_end],
                offset + program_start,
                depth + 1,
                never_reread=never_reread,
                handed_on=program_handed_on,
                silent_only=silent_only,
            )
    return found


def _shell_dash_c_program_span(segment: str, head: str) -> tuple[int, int] | None:
    """``(start, end)`` within ``segment`` of the CONTENT of a single-quoted
    program given to a shell's ``-c`` (``bash -c '...'``, ``sh -lc '...'``), or
    ``None``. Single quotes pass their content on verbatim, so the span maps
    exactly onto the text the shell runs; a double-quoted program, whose
    escapes and expansions change it, is left to the ordinary scan."""
    if head not in _SHELL_PROGRAM_HEADS:
        return None
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    shell_index = next((i for i, word in enumerate(words) if word.rsplit("/", 1)[-1] == head), None)
    if shell_index is None:
        return None
    index = shell_index + 1
    while index < len(words) and words[index].startswith("-") and not words[index].startswith("--"):
        if "c" in words[index][1:]:
            if index + 1 >= len(words):
                return None
            program_start, program_end = spans[index + 1]
            word = words[index + 1]
            if len(word) >= 2 and word[0] == word[-1] == "'" and "'" not in word[1:-1]:
                return program_start + 1, program_end - 1
            return None
        index += 1
    return None


def _git_grep_pattern_spans(segment: str) -> list[tuple[int, int]]:
    """``(start, end)`` within ``segment`` of each regex pattern word of a
    ``git grep``, or none when the segment is another git command.

    The pattern is the first positional, or the value of ``-e``/``--regexp``
    (then every positional is a revision or pathspec, which is judged as a
    path). Everything after ``--`` is a pathspec."""
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    git_index = next(
        (index for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == _GIT_HEAD), None
    )
    if git_index is None:
        return []
    subcommand = git_subcommand_index(words, git_index)
    if subcommand is None or words[subcommand] != _GIT_GREP_SUBCOMMAND:
        return []
    roles = git_grep_word_roles(words, subcommand)
    return [
        spans[index]
        for index, role in sorted(roles.items())
        if role in _GIT_GREP_PATTERN_ROLES and _is_literal_quoted_word(words[index])
    ]


def _only_text_consumers_follow(
    region: str, segments: Sequence[tuple[int, int]], position: int
) -> bool:
    """Whether every pipe stage after ``segments[position]`` only reads the text
    it is handed (ledger 00474 N124). A ``find`` whose names reach anything else
    (``xargs``, a ``while read`` loop, ``parallel``, a shell) may open them, so
    its regex is not inert. An ALLOWLIST: a stage not named here, or one whose
    command word cannot be read, ends the answer at False."""
    for later in range(position + 1, len(segments)):
        separator = region[segments[later - 1][1] : segments[later][0]]
        if "|" not in separator or "||" in separator:
            return True
        stage = region[segments[later][0] : segments[later][1]]
        head = segment_command_word(stage)
        if head not in _PIPE_TEXT_CONSUMERS:
            return False
        if head in _AWK_HEADS and _awk_runs_or_reads(stage):
            return False
    return True


def _find_regex_spans(segment: str) -> list[tuple[int, int]]:
    """``(start, end)`` within ``segment`` of each literal-quoted ``-regex`` /
    ``-iregex`` operand of a ``find`` that runs nothing on what it finds (ledger
    00474 N124). The operand is a regular expression matched against paths,
    like a grep pattern, never a path. ``-name`` / ``-path`` operands are
    globs and stay judged as such, except one with a blank in it: it would be
    cut there and its pieces judged as words of their own (GitHub #1165)."""
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    find_index = next(
        (index for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == _FIND_HEAD), None
    )
    if find_index is None:
        return []
    found = words[find_index:]
    regexes = find_regex_operand_indexes(found)
    names = [
        index
        for index in find_regex_operand_indexes(found, FIND_NAME_TESTS)
        if any(char.isspace() for char in found[index])
    ]
    return [
        spans[find_index + index]
        for index in sorted({*regexes, *names})
        if _is_literal_quoted_word(found[index])
    ]


def _git_search_value_spans(segment: str) -> list[tuple[int, int]]:
    """``(start, end)`` within ``segment`` of each literal-quoted search value of a git
    history command: ``--grep="a b"``, ``'--grep=a b'``, ``-S 'a b'`` (GitHub #1165).

    git matches the value against messages, names or content and opens no file by it."""
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    found: list[tuple[int, int]] = []
    for index, (word, (start, end)) in enumerate(zip(words, spans, strict=True)):
        if not _is_literal_quoted_word(word):
            continue
        before = segment[:start]
        bare = word.lstrip("'\"")
        prefix = next((p for p in _GIT_SEARCH_ATTACHED_PREFIXES if bare.startswith(p)), None)
        if _ends_in_git_search_option(before, words[:index]) or (
            prefix is not None
            and _git_option_takes_search_value(
                before, words[:index], prefix.rstrip("="), separate=False
            )
        ):
            found.append((start, end))
    return found


def _names_a_pager(text: str) -> bool:
    """Whether ``text`` speaks of a pager, which may run what git prints."""
    return "pager" in text.replace("--no-pager", "").lower()


def _git_format_spans(segment: str) -> list[tuple[int, int]]:
    """``(start, end)`` within ``segment`` of each literal-quoted format with a blank and a glob.

    git prints it (``git log --format='* %s'``) and opens no file by it (GitHub #1125).
    Nothing counts where git writes to a file of its own.
    """
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    chain = segment_command_chain(segment)
    found = _git_subcommand_after(words)
    if (
        found is None
        or found[1] not in _GIT_FORMAT_SUBCOMMANDS
        or not chain
        or chain[-1].rsplit("/", 1)[-1] != _GIT_HEAD
        or any(_dequoted_word(word).startswith(_GIT_OUTPUT_PREFIX) for word in words)
    ):
        return []
    formats: list[tuple[int, int]] = []
    for index in range(found[0] + 1, len(words)):
        word = words[index]
        if word in _GIT_END_OF_OPTIONS:
            break
        if (
            (
                _dequoted_word(word).startswith(_GIT_FORMAT_PREFIXES)
                or words[index - 1] == "--format"
            )
            and any(char.isspace() for char in word)
            and any(char in _GLOB_CHARACTERS for char in word)
            and _is_literal_quoted_word(word)
        ):
            formats.append(spans[index])
    return formats


def _process_pattern_spans(segment: str, head: str) -> list[tuple[int, int]]:
    """``(start, end)`` within ``segment`` of the literal-quoted pattern of ``pgrep``/``pkill``.

    It is compared with processes and opens no file; any other word stays judged (GitHub #1181).
    """
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    first = next(
        (index + 1 for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == head),
        len(words),
    )
    pattern = process_pattern_index(words[first:])
    if pattern is None or not _is_literal_quoted_word(words[first + pattern]):
        return []
    return [spans[first + pattern]]


def _go_test_pattern_spans(segment: str) -> list[tuple[int, int]]:
    """``(start, end)`` within ``segment`` of each literal-quoted test name pattern of ``go test``.

    It is compared with the names of tests and opens no file; any other word stays judged.
    """
    spans = shell_word_spans(segment)
    words = [segment[start:end] for start, end in spans]
    first = next(
        (index + 1 for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == GO_HEAD),
        len(words),
    )
    return [
        spans[first + index]
        for index in go_test_pattern_indexes(words[first:])
        if _is_literal_quoted_word(words[first + index])
    ]


def _behind_the_locale(segment: str) -> str:
    """``segment`` without the :data:`_LOCALE_ASSIGNMENT` words it begins with."""
    command_start = 0
    while assignment := _LOCALE_ASSIGNMENT.match(segment, command_start):
        command_start = assignment.end()
    return segment[command_start:]


def _awk_operand(segment: str, index: int, start: int, end: int) -> str:
    """The word ``segment[start:end]`` of an ``awk`` command, its ``index`` counted from the name.

    In a program, a bar of an expression that chooses a rule is left out: it is no pipe.
    """
    word = segment[start:end]
    if index > _AWK_LAST_PROGRAM_PLACE or not _ends_before_an_awk_program(segment[:start]):
        return word
    return without_choosing_bars(word)


def _segment_text_operands(
    segment: str, offset: int, *, may_page: bool
) -> tuple[str, list[tuple[int, int]]]:
    """The segment's command word and the absolute ``(start, end)`` of each
    text operand in it; ``segment`` begins at ``offset`` in the command. No
    operands unless the command word is a pure text consumer. With ``may_page``
    a pager the text names may run what git prints."""
    head = segment_command_word(segment) or ""
    command = _behind_the_locale(segment)
    if command != segment:
        behind = segment_command_word(command) or ""
        head = behind if behind in _TEXT_CONSUMER_HEADS else head
    if head == _GIT_HEAD:
        git_grep_spans = _git_grep_pattern_spans(segment) or _git_search_value_spans(segment)
        if printed := [] if may_page else _git_format_spans(segment):
            # Such a format is what git prints, so all its texts are judged as those of echo.
            return _ECHO_HEAD, [(offset + s, offset + e) for s, e in (*git_grep_spans, *printed)]
        # git grep prints matched content, like grep, so it is judged as grep.
        return (_GIT_GREP_SUBCOMMAND, [(offset + s, offset + e) for s, e in git_grep_spans])
    if head == _FIND_HEAD:
        return head, [(offset + s, offset + e) for s, e in _find_regex_spans(segment)]
    if head in PROCESS_SEARCH_HEADS:
        return head, [(offset + s, offset + e) for s, e in _process_pattern_spans(segment, head)]
    if head == GO_HEAD:
        return head, [(offset + s, offset + e) for s, e in _go_test_pattern_spans(segment)]
    if head not in _TEXT_CONSUMER_HEADS:
        return head, []
    spans = shell_word_spans(segment)
    return head, [
        (offset + word_start, offset + word_end)
        for index, (word_start, word_end) in enumerate(spans)
        if _is_text_operand(
            (
                _awk_operand(segment, index, word_start, word_end)
                if head in _AWK_HEADS
                else segment[word_start:word_end]
            ),
            segment[spans[index - 1][0] : spans[index - 1][1]] if index else "",
            head,
        )
    ]


#: The N757 exemption, shrunk by the PR 291 reviews to the reported false
#: positives: ONE statement that is ``echo`` with no option, ``git commit`` with
#: one ``-m`` message, or ``gh issue|pr create`` with a body and/or title. Left
#: out on purpose: ``printf`` (``-v`` assigns, and an array subscript in the
#: name runs a command), ``teamchat`` (its message verbs read the text from
#: stdin, so no argument of one is message text, and ``teamchat run`` runs a
#: program), ``git tag|merge`` (each takes a positional), pipes and chains.
_ECHO_HEAD: Final[str] = "echo"
_GIT_COMMIT: Final[str] = "commit"
_GH_CREATE: Final[str] = "create"
_GH_CREATE_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"issue", "pr"})
_GIT_MESSAGE_FLAG: Final[str] = "-m"
_GH_BODY_FLAG: Final[str] = "--body"
_GH_TITLE_FLAG: Final[str] = "--title"
#: Each spelling of a text flag, to the one flag it is: a flag given twice voids.
_GIT_COMMIT_TEXT_FLAGS: Final[dict[str, str]] = {
    "-m": _GIT_MESSAGE_FLAG,
    "--message": _GIT_MESSAGE_FLAG,
    "-am": _GIT_MESSAGE_FLAG,
}
_GH_CREATE_TEXT_FLAGS: Final[dict[str, str]] = {
    "--body": _GH_BODY_FLAG,
    "-b": _GH_BODY_FLAG,
    "--title": _GH_TITLE_FLAG,
    "-t": _GH_TITLE_FLAG,
}
#: Value-less ``git commit`` options a sent message may sit beside; any other word voids.
_GIT_COMMIT_PLAIN_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-a", "--all", "-q", "--quiet", "-s", "--signoff", "-n", "--no-verify", "--allow-empty"}
)
#: Unquoted, any of these voids the exemption: a separator, pipe or background
#: job, a redirection or process substitution, a subshell, group or definition,
#: an expansion, an escape.
_SENT_TEXT_VOIDING_CHARS: Final[frozenset[str]] = frozenset("<>(){}`$|;&\n\\")
#: The printable ASCII range: an unquoted character outside it voids the exemption.
_PRINTABLE_FIRST: Final[str] = " "
_PRINTABLE_LAST: Final[str] = "~"
#: Unquoted, any of these in an ``echo`` word that is not one literal quoted
#: word voids it: a glob, a tilde, or quoting mixed with bare text.
_ECHO_BARE_WORD_VOIDING_CHARS: Final[frozenset[str]] = frozenset("*?[~'\"")
_QUOTE_REMOVAL: Final[dict[int, int | None]] = str.maketrans("", "", "'\"\\")
#: Redirections that write no file: a descriptor duplicate, the null device, and a file or
#: process substitution that is only read (not ``<>``, nor a here-document or here-string).
_INERT_REDIRECTION: Final[re.Pattern[str]] = re.compile(
    r"\d*[<>]&\d+|\d*>>?\s*/dev/null\b|(?<!<)<(?![<>&])"
)
_REDIRECTION_CHARS: Final[str] = "<>"
#: Filters sent text may be piped through: none takes an output file or runs its input
#: (not ``sort -o``, ``uniq IN OUT``, ``tee``, ``awk`` or ``rg --pre``).
_SENT_TEXT_FILTERS: Final[frozenset[str]] = _GREP_HEADS | frozenset(
    {"head", "tail", "cut", "tr", "wc"}
)
#: ``sort``, ``uniq`` or ``cat`` with only unquoted short options that write no file and run
#: no program (never ``-o``, ``-T`` or a long option) and with no file operand.
_PLAIN_SORT_STAGE: Final[re.Pattern[str]] = re.compile(
    r"sort(?:[ ]+-(?:[bdfghiMnRrsuVz]+|[bdfghiMnRrsuVz]*k[ ]?[0-9][0-9.,bdfghiMnRrV]*|t[,:;.]))*"
    r"|uniq(?:[ ]+-[cdiuz]+)*"
    r"|cat(?:[ ]+-[AbEensTtuv]+)*"
)
_SENT_TEXT_PLACEHOLDER: Final[str] = "SENT_TEXT"


def _dequoted_word(word: str) -> str:
    """``word`` with its quotes and backslashes removed, as an option parser reads it."""
    return word.translate(_QUOTE_REMOVAL)


def _is_sent_value(word: str) -> bool:
    """A literal quoted word that is not an option once its quotes are removed."""
    return _is_literal_quoted_word(word) and not _dequoted_word(word).startswith("-")


def _echo_text_indexes(words: Sequence[str]) -> list[int] | None:
    """Indexes of the literal quoted words of an option-less ``echo``, or None when it voids."""
    found: list[int] = []
    for index in range(1, len(words)):
        word = words[index]
        if _dequoted_word(word).startswith("-"):
            return None
        if _is_literal_quoted_word(word):
            found.append(index)
        elif any(char in word for char in _ECHO_BARE_WORD_VOIDING_CHARS):
            return None
    return found


def _flag_value_indexes(
    words: Sequence[str], first: int, flags: dict[str, str], plain: frozenset[str]
) -> list[int] | None:
    """Indexes of each text flag's value from ``first`` on, or None when the statement voids.

    Every word must be a text flag followed by a :func:`_is_sent_value`, or a
    value-less option in ``plain``. A flag given twice, a positional, an
    attached ``--flag=value`` or any other option voids it.
    """
    found: list[int] = []
    seen: set[str] = set()
    index = first
    while index < len(words):
        option = _dequoted_word(words[index])
        flag = flags.get(option)
        if flag is None:
            if option not in plain:
                return None
            index += 1
            continue
        if flag in seen or index + 1 >= len(words) or not _is_sent_value(words[index + 1]):
            return None
        seen.add(flag)
        found.append(index + 1)
        index += 2
    return found or None


def _redirects_to_a_file(text: str) -> bool:
    """Whether ``text`` holds an unquoted redirection not in :data:`_INERT_REDIRECTION`.

    Read over the WHOLE text, never one segment: the segment splitter cuts at
    ``&``, so ``2>&1 > run.sh`` would leave the file redirect in a later piece.
    """
    unquoted = _INERT_REDIRECTION.sub(" ", mask_quoted(text, keep_double=False))
    return any(char in unquoted for char in _REDIRECTION_CHARS)


#: The first words of a command that runs a text as shell code: ``.``, ``source``, a shell.
_RUNS_SHELL_CODE: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:\.|source|(?:/[^\s'\"]*/)?(?:ba|da|k|z)?sh)(?=\s|$)"
)
#: An output redirection, and the file it names when that is written out.
_WRITES: Final[re.Pattern[str]] = re.compile(r"(?<![0-9<>&])1?>{1,2}\|?[ \t]*")
_WRITTEN_FILE: Final[re.Pattern[str]] = re.compile(r"[\"']?([\w./-]+)")


def _file_run(word: str) -> str:
    """The file ``word`` names, without quotes and without the folder it stands in."""
    return word.strip("'\"").removeprefix("./")


class _ShellRuns:
    """Which commands of one text print something that a shell of the same text runs.

    A shell runs it from the pipe, or from the file it is written to, when a later command hands
    that file to a shell or is it. Every statement is looked at once, for texts of many.
    """

    def __init__(self, region: str, segments: Sequence[tuple[int, int]]) -> None:
        self._region = region
        self._segments = segments
        #: The last command that runs shell code, and the last one that runs each file.
        self._last = -1
        self._runs: dict[str, int] = {}
        for position, (start, end) in enumerate(segments):
            words = [_file_run(word) for word in region[start:end].split()]
            runs = self._is_shell(position)
            if runs:
                self._last = position
            self._runs.update(dict.fromkeys(words if runs else words[:1], position))
        #: Whether a shell stands behind each command in its pipe, or behind its braces.
        self._piped = [False] * len(segments)
        groups: list[bool] = []
        for position in range(len(segments) - 1, -1, -1):
            text = region[slice(*segments[position])].strip()
            piped = self._before_a_shell(position) or (bool(groups) and groups[-1])
            if text.startswith("}"):
                groups.append(piped)
            elif groups and text.startswith("{"):
                groups.pop()
            self._piped[position] = piped

    def _before_a_shell(self, position: int) -> bool:
        """Whether the pipe behind the command at ``position`` leads to a shell."""
        if position + 1 == len(self._segments):
            return False
        separator = self._region[self._segments[position][1] : self._segments[position + 1][0]]
        return (
            "|" in separator
            and "||" not in separator
            and (self._is_shell(position + 1) or self._piped[position + 1])
        )

    def _is_shell(self, position: int) -> bool:
        start, end = self._segments[position]
        return (
            _RUNS_SHELL_CODE.match(self._region, start, end) is not None
            or segment_command_word(self._region[start:end]) in _SHELL_PROGRAM_HEADS
        )

    def take_output_of(self, position: int) -> bool:
        """Whether a shell runs what the ``awk`` command at ``position`` prints.

        A program that writes files of its own may have written any that a shell runs.
        """
        if self._piped[position]:
            return True
        start, end = self._segments[position]
        segment = self._region[start:end]
        files = [
            _WRITTEN_FILE.match(segment, found.end())
            for found in _WRITES.finditer(mask_quoted(segment, keep_double=False))
        ]
        if any(self._runs.get(_file_run(name[1]), -1) > position for name in files if name):
            return True
        programs = " ".join(segment[first:last] for first, last in _quoted_spans(segment))
        return self._last > position and _awk_hands_text_on(programs)


def _runs_what_awk_prints(command: str) -> bool:
    """Whether a shell runs the output of an ``awk`` anywhere in ``command``."""
    segments = split_unquoted_spans(command, _SEGMENT_SEPARATORS)
    runs = _ShellRuns(command, segments)
    return any(
        segment_command_word(command[start:end]) in _AWK_HEADS and runs.take_output_of(position)
        for position, (start, end) in enumerate(segments)
    )


def _only_sent_text_filters_follow(
    region: str, segments: Sequence[tuple[int, int]], position: int
) -> bool:
    """Whether every pipe stage after ``segments[position]`` only passes text on.

    Such a stage is a :data:`_SENT_TEXT_FILTERS` head or a :data:`_PLAIN_SORT_STAGE`, also
    behind a locale.
    """
    for later in range(position + 1, len(segments)):
        separator = region[segments[later - 1][1] : segments[later][0]]
        if "|" not in separator or "||" in separator:
            return True
        stage = _behind_the_locale(region[segments[later][0] : segments[later][1]])
        if (
            segment_command_word(stage) not in _SENT_TEXT_FILTERS
            and _PLAIN_SORT_STAGE.fullmatch(stage.strip()) is None
        ):
            return False
    return True


def _sent_text_spans(command: str) -> list[tuple[int, int]]:
    """Spans of the quoted text a SINGLE sender statement only prints or posts (N757).

    Closed by construction (PR 291 reviews): the whole command must be one
    statement holding none of :data:`_SENT_TEXT_VOIDING_CHARS` unquoted, whose
    first word is its command word (no assignment, wrapper, ``eval`` or
    ``command`` before it), and every word of which the statement's grammar
    accounts for. Anything else relaxes nothing and is judged as before.
    """
    # A backslash anywhere, or an unquoted character outside printable ASCII
    # (a tab, carriage return, NUL, a Unicode separator or look-alike), voids it:
    # how a shell and this reader split such text is not proven to agree.
    if "\\" in command or any(
        char in _SENT_TEXT_VOIDING_CHARS or not _PRINTABLE_FIRST <= char <= _PRINTABLE_LAST
        for char in mask_quoted(command, keep_double=False)
    ):
        return []
    spans = shell_word_spans(command)
    words = [command[start:end] for start, end in spans]
    if not words or segment_command_word(command) != words[0]:
        return []
    indexes: list[int] | None = None
    if words[0] == _ECHO_HEAD:
        indexes = _echo_text_indexes(words)
    elif words[0] == _GIT_HEAD and len(words) > 1 and words[1] == _GIT_COMMIT:
        indexes = _flag_value_indexes(words, 2, _GIT_COMMIT_TEXT_FLAGS, _GIT_COMMIT_PLAIN_OPTIONS)
    elif (
        words[0] == _GH_HEAD
        and len(words) > 2
        and words[1] in _GH_CREATE_SUBCOMMANDS
        and words[2] == _GH_CREATE
    ):
        indexes = _flag_value_indexes(words, 3, _GH_CREATE_TEXT_FLAGS, frozenset())
    return [spans[index] for index in indexes or ()]


def _without_sent_text(command: str) -> str:
    """``command`` with every span :func:`_sent_text_spans` finds replaced by a placeholder."""
    if "'" not in command and '"' not in command:
        return command
    pieces: list[str] = []
    copied_to = 0
    for span_start, span_end in sorted(_sent_text_spans(command)):
        if span_start < copied_to:
            continue
        pieces.append(command[copied_to:span_start])
        pieces.append(_SENT_TEXT_PLACEHOLDER)
        copied_to = span_end
    pieces.append(command[copied_to:])
    return "".join(pieces)


class _GlobExpansionGate:
    """Whether a token's text is something bash can glob-expand.

    Built once per scan and queried only for a glob-shaped token. A command
    with nothing to mask answers True for every token without another pass. Any
    other command is re-tokenised once with its text operands blanked
    (:func:`_without_text_operands`); a token is then expandable only if it
    still occurs there, so text that also appears unquoted elsewhere stays
    judged. ``expanded_words`` are the words a variable hands to an unquoted
    use: they are expanded there, however they are spelled in the command.
    """

    def __init__(
        self,
        command: str,
        tokenise: Callable[[str], Iterable[str]],
        expanded_words: frozenset[str] = frozenset(),
        whole_command: bool = False,
    ) -> None:
        self._command = command
        self._whole_command = whole_command
        self._tokenise = tokenise
        self._expanded_words = expanded_words
        self._expandable: set[str] | None = None
        self._resolved = False
        self._unsent: set[str] | None = None
        self._sent_resolved = False
        # The command's words with quoted text, then with literal glob characters,
        # masked: each built once, since a long command asks about every word.
        self._unquoted: set[str] | None = None
        self._globs_expanded: set[str] | None = None
        self._globs_resolved = False
        self._doubly_masked: set[str] | None = None

    def is_sent_text(self, token: str) -> bool:
        """True only when ``token`` occurs solely inside text a sender prints or posts (N757).

        Such text is not opened, expanded or run, so a glob's own spelling there
        names no file. A token also present outside that text stays judged.
        """
        if token in self._expanded_words:
            return False
        if not self._sent_resolved:
            view = _without_sent_text(self._command)
            if view != self._command:
                self._unsent = set(self._tokenise(view))
            self._sent_resolved = True
        return self._unsent is not None and token not in self._unsent

    def expands(self, token: str) -> bool:
        """False only when ``token`` occurs solely inside text operands."""
        if token in self._expanded_words:
            return True
        if not self._resolved:
            view = _without_text_operands(self._command, whole_command=self._whole_command)
            if view != self._command:
                self._expandable = set(self._tokenise(view))
            self._resolved = True
        return self._expandable is None or token in self._expandable

    def is_quoted_literal(self, token: str) -> bool:
        """True when bash expands no glob character of any occurrence of ``token``.

        A whole quoted word (``cat 'dir/*'``) is passed on as written. So is a glob
        character inside quotes in part of a word (``--format='%G?'``), an escaped
        one, and the ``?`` of a special parameter (``$?``): GitHub #938.

        Occurrences may be literal for different reasons, a ``case`` arm beside a quoted
        heredoc: neither mask alone hides the word then, both together do (GitHub #842).
        """
        if token in self._expanded_words:
            return False
        if f"'{token}'" in self._command or f'"{token}"' in self._command:
            if self._unquoted is None:
                self._unquoted = set(
                    self._tokenise(
                        _text_a_shell_reads_unquoted(
                            self._command, whole_command=self._whole_command
                        )
                    )
                )
            if token not in self._unquoted:
                return True
        if not self._globs_resolved:
            view = unexpanded_globs_masked(self._command, whole_command=self._whole_command)
            if view != self._command:
                self._globs_expanded = set(self._tokenise(view))
            self._globs_resolved = True
        if self._globs_expanded is None:
            return False
        if token not in self._globs_expanded:
            return True
        if self._doubly_masked is None:
            both = _without_text_operands(
                unexpanded_globs_masked(self._command, whole_command=self._whole_command)
            )
            self._doubly_masked = set(self._tokenise(both))
        return token not in self._doubly_masked


#: A special parameter whose name is a glob character (``$?``, ``$*``): never a pathname glob.
_GLOB_SPECIAL_PARAMETER: Final = re.compile(r"\$[?*]")
#: What a glob character bash never expands is replaced with in :func:`unexpanded_globs_masked`.
_UNEXPANDED_GLOB_STAND_IN: Final = "_"
#: A word naming a program that hands text to a second shell to read again. Matched
#: as a whole word or the last component of an absolute path (``/bin/sh``), so
#: ``run.sh`` and ``tools/bash`` are not one; naming too many only judges a glob main
#: judged as well. A script's shebang line is not searched (:func:`_names_a_second_shell`).
_SECOND_SHELL: Final = re.compile(
    r"(?:^|[\s;|&(`'\"])(?:/[^\s;|&()`'\"]*/)?"
    r"(?:(?:a|ba|da|k|ok|mk|z|fi|c|tc|r|yash|busybox)?sh|\$\{?SHELL\}?"
    r"|eval|watch|ssh|sg|at|su|runuser|script|flock|xargs|parallel|tmux|screen)"
    r"(?=[\s;|&)`'\"]|$)"
)
#: A script's interpreter line: it names the shell running the script, not a second one.
_SHEBANG_LINE: Final = re.compile(r"^#!.*$", re.MULTILINE)


def _names_a_second_shell(command: str, *, whole_command: bool = False) -> bool:
    """Whether ``command`` names a program that reads text again as a shell (``eval``, ``sh``).

    A word in the text of a Python program that keeps its text names none (GitHub #1107); for
    ``whole_command`` see :func:`unexpanded_globs_masked`.
    """
    if _SECOND_SHELL.search(_SHEBANG_LINE.sub("", command)) is None:
        return False
    outside = without_kept_programs(command, whole_command=whole_command)
    return outside == command or _SECOND_SHELL.search(_SHEBANG_LINE.sub("", outside)) is not None


#: How many shells deep a quoted text is read as a program (``bash -c "sh -c '…'"``).
_PROGRAM_DEPTH: Final = 3
#: A quoted text holding none of these is one word, not a command with an operand.
_PROGRAM_BREAKS: Final = frozenset(" \t\n<>;|&(`")


def _text_a_shell_reads_unquoted(command: str, *, whole_command: bool = False) -> str:
    """``command`` with its quoted text masked, then each program a second shell may read.

    To a second shell a quoted text is a command with quotes of its own, so a pattern bare in
    it is expanded, wherever else the same word stands quoted (GitHub #1162).
    """
    unquoted = [_quoted_text_masked(command)]
    if not _names_a_second_shell(command, whole_command=whole_command):
        return unquoted[0]
    texts = [command]
    for _ in range(_PROGRAM_DEPTH):
        texts = [
            (
                text[start + 1 : end].replace('\\"', '"')
                if text[start] == '"'
                else text[start + 1 : end]
            )
            for text in texts
            for start, end in _quoted_spans(text)
        ]
        # A text of one word is an argument, and what is asked about is that very word.
        texts = [text for text in texts if any(char in _PROGRAM_BREAKS for char in text)]
        unquoted.extend(_quoted_text_masked(text) for text in texts)
    return "\n".join(unquoted)


def _globs_of_shell_texts(command: str) -> Iterator[str]:
    """Each pattern a shell expands in a text that a Python program puts together (GitHub #1248)."""
    for shell_text in constant_uses(command).shell_texts:
        text = shell_text.with_arguments()
        masked = _quoted_text_masked(unexpanded_globs_masked(text))
        for start, end in shell_word_spans(text):
            if not _GLOB_CHARACTERS.isdisjoint(masked[start:end]):
                yield shell_expansion.normalise_word(text[start:end])


def _quoted_text_masked(text: str) -> str:
    """``text`` without its quoted text, but with the end word of each here-document, which
    may be quoted: without it nothing says where the here-document ends."""
    masked = mask_quoted(text, keep_double=False)
    if _HEREDOC_OPERATOR not in text:
        return masked
    shown = list(masked)
    for heredoc in scan_heredocs(text).heredocs:
        operator = slice(heredoc.operator.start, heredoc.operator.end)
        shown[operator] = text[operator]
    return "".join(shown)


def unexpanded_globs_masked(command: str, *, whole_command: bool = False) -> str:
    """``command`` with each glob character bash never expands as a pathname replaced.

    Offsets are kept, and every other character is left as written, so the words
    tokenised from it differ from the command's own only where a glob character
    was literal. A word whose every glob character is literal is then absent
    from this view's words (GitHub #938). Literal here is: escaped outside
    quotes, the name of a special parameter (``$?``, ``$*``), or inside a quoted
    span glued to the word before it that holds no whitespace, separator or
    substitution (``--format='%G?'``). A quoted span that could be a body some
    shell runs (``bash -c 'cat d/*'``, ``echo 'cat d/*' | bash``) is left as
    written, so a glob in it is still judged.

    An escape or a quote keeps a glob from one shell only. When the command names
    a program that hands text to a second shell to read again (``watch``,
    ``eval``, ``ssh``, ``sh -c``, ``| sh``: :data:`_SECOND_SHELL`), that shell
    expands it, so only the special parameters are masked (guard-branch review).

    A ``case`` item and the words inside ``[[ ]]`` are matched against a string by
    whichever shell reads them (GitHub #842), so they are masked in either case.
    A quoted value the command only prints or compares (:func:`printed_value_spans`)
    is text while no second shell is named, and so is what only Python reads in a
    Python program (:func:`literal_glob_offsets`) and an operator of an ``awk`` program
    (:func:`awk_code_offsets`). Only in a ``whole_command`` may such a
    program write its text into a note: a statement cut out of one does not show what runs it.
    """
    out = list(command)
    if not _names_a_second_shell(command, whole_command=whole_command):
        quoted: set[int] = set()
        for start, end in _quoted_spans(command):
            quoted.update(range(start, end + 1))
            if _is_glued_option_text(command, start, end):
                for position in range(start + 1, end):
                    if command[position] in _GLOB_CHARACTERS:
                        out[position] = _UNEXPANDED_GLOB_STAND_IN
        for position, char in enumerate(command):
            if (
                char in _GLOB_CHARACTERS
                and position not in quoted
                and _is_escaped(command, position)
            ):
                out[position] = _UNEXPANDED_GLOB_STAND_IN
        for start, end in printed_value_spans(command):
            for position in range(start, end):
                if command[position] in _GLOB_CHARACTERS:
                    out[position] = _UNEXPANDED_GLOB_STAND_IN
        for position in literal_glob_offsets(command, whole_command=whole_command):
            out[position] = _UNEXPANDED_GLOB_STAND_IN
        for position in awk_code_offsets(command):
            out[position] = _UNEXPANDED_GLOB_STAND_IN
    for parameter in _GLOB_SPECIAL_PARAMETER.finditer(command):
        # In any quoting, a shell body included. Behind an escaped dollar it is a glob only for a
        # name that holds a dollar sign, or a parameter of the script written (GitHub #1190).
        out[parameter.end() - 1] = _UNEXPANDED_GLOB_STAND_IN
    for start, end in (
        *string_pattern_spans(command),
        *arithmetic_spans(command),
        *quoted_program_spans(command, _quoted_whole_programs(command, _STRING_PATTERN_OPENERS)),
        *_searched_in_quoted_programs(command),
        *heredoc_program_spans(command),
    ):
        for position in range(start, end):
            if command[position] in _GLOB_CHARACTERS:
                out[position] = _UNEXPANDED_GLOB_STAND_IN
    for position in evident_code_offsets(command):
        out[position] = _UNEXPANDED_GLOB_STAND_IN
    return "".join(out)


#: Characters whose presence in a quoted span means some shell may run it as commands.
_RUNNABLE_TEXT_CHARACTERS: Final = frozenset(" \t\n;|&<>()`$")


#: What may stand on either side of a word, the ends of the text included.
_AROUND_A_WORD: Final = frozenset(("", " ", "\t", "\n", ";", "|", "&", "(", ")"))
_BEFORE_A_VALUE: Final = _AROUND_A_WORD | {"="}


def _quoted_spans(command: str) -> list[tuple[int, int]]:
    """``(open, close)`` offsets of each closed single- or double-quoted span in ``command``.

    An escaped quote closes no ``"..."`` and no ``$'...'``.
    """
    spans: list[tuple[int, int]] = []
    quote = ""
    escapes = False
    opened = 0
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            if char == _BACKSLASH and escapes:
                index += 1
            elif char == quote:
                spans.append((opened, index))
                quote = ""
        elif char == _BACKSLASH:
            index += 1
        elif char in "'\"":
            quote, opened = char, index
            escapes = char == '"' or command.startswith("$'", index - 1)
        index += 1
    return spans


#: What a quoted shell text must hold to be asked for the patterns in it.
_STRING_PATTERN_OPENERS: Final = ("[[", "case", "((")
#: The same for what a search in it looks for.
_SEARCH_OPENERS: Final = ("grep",)
#: ``bash -c`` reads its operand as one program, so no other word is joined to it.
_BASH_PROGRAM_OPTION: Final = re.compile(
    r"(?:^|(?<=[\s;|&(]))(?:/[^\s;|&()]*/)?bash(?:[ \t]+-\w+)*[ \t]+-\w*c(?=\s)"
)
#: ``ssh`` joins its words, but a text that is quoted inside the program stays quoted there.
_SSH_COMMAND: Final = re.compile(r"(?:^|(?<=[\s;|&(]))ssh(?=[ \t])")
#: A pipe at the end of a line, whose reader stands on the next one.
_PIPE_AT_LINE_END: Final = re.compile(r"\|[ \t]*\n")


#: An interpreter that reads a program in a language of its own, not as a shell.
_OTHER_INTERPRETER: Final = re.compile(
    r"(?:^|(?<=[\s/;|&(]))(?:python|pypy|perl|ruby|node|nodejs|deno|bun|php|lua|tclsh|expect"
    r"|osascript|Rscript)[\d.]*(?=[\s;|&)]|$)"
)
_AWK: Final = re.compile(r"(?:^|(?<=[\s/]))[gmn]?awk(?=\s|$)")
#: A text that is printed, sent as a here-string or put in a variable may reach a program that
#: stands elsewhere.
_HANDS_TEXT_ON: Final = re.compile(r"(?:^|\s)(?:echo|printf)\s|<<<|=$")
#: A text behind an option (``-c '…'``, ``--eval='…'``) is a program for whatever stands before.
_ENDS_IN_AN_OPTION: Final = re.compile(r"(?:^|(?<=\s))-\S*\s*$")
#: A command of plain words that takes the text as an argument with ``-a``. No interpreter reads
#: its program behind that option, and none of these words starts another program with the text.
_TAKES_AN_ARGUMENT: Final = re.compile(
    r"(?!.*\b(?:xargs|find|parallel)\b)[ \t]*[A-Za-z_][\w.-]*(?:[ \t]+[\w./:@,-]+)*[ \t]+-a[ \t]+"
)
#: What puts more into an argument than is written there, so it is no plain one.
_EXPANDS: Final = re.compile(r"[$`]")
#: What may stand in front of a command: nothing, a line end, ``;``, ``&&``, ``||`` or ``$(``.
_IN_FRONT_OF_A_COMMAND: Final = re.compile(r"(?:|.?[\n;]|&&|\|\||\$\()", re.DOTALL)
_LIST_OPENER: Final = "=("
_STATEMENT_BREAK: Final = re.compile(r"[;|&()\n]")


def _searched_in_quoted_programs(command: str) -> list[tuple[int, int]]:
    """What each ``grep`` in a quoted program of ``command`` searches for (GitHub #1202).

    The shell that reads the program sees that text quoted, so it expands no glob in it. Not in
    a program that names a further shell, which may read the text once more, and not in one that
    no shell reads.
    """
    programs = _quoted_whole_programs(command, _SEARCH_OPENERS)
    not_for_a_shell = _programs_not_for_a_shell(command, programs)
    return [
        (opened + 1 + start, opened + 1 + end)
        for opened, closed in programs
        if opened not in not_for_a_shell and not _names_a_second_shell(command[opened + 1 : closed])
        for start, end in searched_text_spans(command[opened + 1 : closed])
    ]


def _is_a_plain_argument(
    command: str, shown: str, statement: str, opened: int, closed: int
) -> bool:
    """Whether the quoted text from ``opened`` to ``closed`` is an argument that runs nowhere.

    ``statement`` is what ``shown``, the command with its quoted text blanked, holds in front of
    the text. The name of the program is only known where the command is seen from its beginning:
    none of it is blanked, and in front of it stands what ends another command. A line of a list
    may follow the name of a program, and one of a here-document is read by whatever takes it.
    """
    begins = opened - len(statement)
    if (
        _TAKES_AN_ARGUMENT.fullmatch(statement) is None
        or _EXPANDS.search(command, opened, closed) is not None
        or not command.startswith(statement, begins)
        or _IN_FRONT_OF_A_COMMAND.fullmatch(shown[max(0, begins - 2) : begins]) is None
    ):
        return False
    list_opens = shown.rfind(_LIST_OPENER, 0, begins)
    from_the_list = shown[list_opens:begins] if list_opens >= 0 else ""
    if from_the_list.count("(") > from_the_list.count(")"):
        return False
    scan = scan_heredocs(command)
    return scan.stopped_at is None and not any(
        heredoc.body_start <= begins < heredoc.closer_end for heredoc in scan.heredocs
    )


def _programs_not_for_a_shell(command: str, programs: list[tuple[int, int]]) -> set[int]:
    """Where each of ``programs`` opens that its statement gives to another interpreter.

    That is one behind the name of such an interpreter, or behind an option of anything but
    ``bash -c`` and of a plain argument (:func:`_is_a_plain_argument`), and one that is
    handed on (:data:`_HANDS_TEXT_ON`) where ``command`` names such an interpreter
    anywhere. A name that says nothing (a function that runs its text on a host) is a shell.
    """
    if not programs:
        return set()
    shown = mask_quoted(command, keep_double=False)
    interpreter_elsewhere = _OTHER_INTERPRETER.search(shown) is not None
    found: set[int] = set()
    named = False
    read_up_to = 0
    for opened, closed in programs:
        # Each part is read once, however many programs one statement holds.
        *earlier, statement = _STATEMENT_BREAK.split(shown[read_up_to:opened])
        read_up_to = opened
        named = (
            (named and not earlier)
            or _OTHER_INTERPRETER.search(statement) is not None
            or _AWK.search(statement) is not None
            or (interpreter_elsewhere and _HANDS_TEXT_ON.search(statement) is not None)
        )
        if named or (
            _ENDS_IN_AN_OPTION.search(_BASH_PROGRAM_OPTION.sub("", statement))
            and not _is_a_plain_argument(command, shown, statement, opened, closed)
        ):
            found.add(opened)
    return found


def _quoted_whole_programs(command: str, openers: tuple[str, ...]) -> list[tuple[int, int]]:
    """The quotes in ``command`` whose content reaches any shell only as one whole text.

    Only those that hold one of ``openers``.

    That is a word, or the value of an assignment, that is one quote and nothing else, on a
    line where no second shell joins it with other words (``eval cat '…'``, ``ssh``). In
    double quotes the text is the shell's own only without an escape or a backtick.
    """
    if not any(opener in command for opener in openers):
        return []
    lines = _PIPE_AT_LINE_END.sub(
        lambda pipe: " " * len(pipe[0]), mask_quoted(command, keep_double=False)
    )
    joined: dict[int, bool] = {}
    programs: list[tuple[int, int]] = []
    for start, end in _quoted_spans(command):
        text = command[start + 1 : end]
        if (
            not any(opener in text for opener in openers)
            or (command[start] == '"' and (_BACKSLASH in text or "`" in text))
            or command[end + 1 : end + 2] not in _AROUND_A_WORD
            or command[max(0, start - 1) : start] not in _BEFORE_A_VALUE
        ):
            continue
        line = lines.rfind("\n", 0, start) + 1
        if line not in joined:
            stop = lines.find("\n", line)
            statement = lines[line : stop if stop >= 0 else len(lines)]
            statement = _BASH_PROGRAM_OPTION.sub("", statement)
            if openers == _SEARCH_OPENERS:
                statement = _SSH_COMMAND.sub("", statement)
            joined[line] = _names_a_second_shell(statement)
        if not joined[line]:
            programs.append((start, end))
    return programs


def _is_escaped(command: str, position: int) -> bool:
    """Whether ``command[position]`` follows an odd run of backslashes."""
    run = 0
    while position - run - 1 >= 0 and command[position - run - 1] == _BACKSLASH:
        run += 1
    return run % 2 == 1


def _is_glued_option_text(command: str, start: int, end: int) -> bool:
    """Whether the quoted span ``command[start:end + 1]`` is glued text no shell runs.

    It must follow word text directly (``--format='...'``, ``x='...'``), and hold
    no whitespace, separator, redirect, substitution or expansion character.
    """
    if start == 0 or command[start - 1] in _AFTER_WORD_CHARS or command[start - 1] in "'\"":
        return False
    return not any(char in _RUNNABLE_TEXT_CHARACTERS for char in command[start + 1 : end])


# ── Bare dotted tokens (#145, #143) ──────────────────────────────────────────
# A word such as ``vpn.secrets`` (a setting key) or ``pkg.secret_x`` (a module
# path) matches ``*.secret*`` without naming a file. It still counts when it is
# path-like (kept out of this gate by its shape), exists or is indexed, or is
# the operand of a file-opening command or call; every other occurrence is
# allowed. Anything this gate cannot place with certainty counts.
_BARE_DOTTED_TOKEN: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)+")
_COMMAND_SEPARATOR_CHARS: Final = ";|&\n`("
_AFTER_WORD_CHARS: Final = " \t\n;|&"
_REDIRECT_TAIL: Final = re.compile(r"[<>]\s*$")
_SUBSTITUTION_OPENERS_IN_QUOTES: Final = ("$(", "`", "<(", ">(")
# Commands that open, execute, copy, parse or create their operands.
_FILE_OPENING_COMMANDS: Final = frozenset(
    [
        "cat",
        "tac",
        "nl",
        "less",
        "more",
        "head",
        "tail",
        "bat",
        "view",
        "vi",
        "vim",
        "nvim",
        "nano",
        "emacs",
        "ed",
        "cp",
        "mv",
        "ln",
        "install",
        "rsync",
        "scp",
        "dd",
        "tee",
        "source",
        ".",
        "bash",
        "sh",
        "zsh",
        "dash",
        "ksh",
        "perl",
        "ruby",
        "node",
        "php",
        "lua",
        "awk",
        "gawk",
        "mawk",
        "sed",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ag",
        "ack",
        "find",
        "xargs",
        "sort",
        "uniq",
        "cut",
        "paste",
        "join",
        "comm",
        "diff",
        "cmp",
        "wc",
        "od",
        "xxd",
        "hexdump",
        "strings",
        "base64",
        "file",
        "stat",
        "tar",
        "zip",
        "unzip",
        "gzip",
        "gunzip",
        "zcat",
        "bzip2",
        "xz",
        "7z",
        "curl",
        "wget",
        "jq",
        "yq",
        "openssl",
        "gpg",
        "ssh-add",
        "ssh-keygen",
        "touch",
        "rm",
        "chmod",
        "chown",
        "tr",
        "rev",
        "fold",
        "fmt",
        "split",
        "shuf",
        "truncate",
        "md5sum",
        "sha1sum",
        "sha256sum",
        "sha512sum",
        "cksum",
        "b2sum",
    ]
)
_FILE_OPENING_PREFIXES: Final = ("python", "ansible")
# ``ug`` reads a config of its own, so its grammar never proves a pattern operand.
_PATTERN_FIRST_COMMANDS: Final = frozenset(
    {"grep", "egrep", "fgrep", "zgrep", "ugrep", "ug", "rg", "ag", "ack"}
)
# Separators that end the segment a bare name sits in (``&`` stays inside it:
# ``2>&1`` carries one, and reading on past it only judges more words).
_SEGMENT_END_SEPARATORS: Final = ("||", "&&", ";", "|", "\n")
_ASSIGNMENT_WORD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# ``NAME=value`` words in front of a command whose value holds nothing but plain characters.
# The value and its trailing blanks are read possessively. The two classes share no
# character, so giving one back could never find a match; reading them possessively
# says so to the engine and leaves no ambiguous backtracking path.
_PLAIN_LEADING_ASSIGNMENTS: Final = re.compile(
    r"""\A\s*(?:[A-Za-z_][A-Za-z0-9_]*=[^\s"'$`\\]*+\s++)+"""
)
# Stands for a closed ``$(...)`` in a rebuilt segment: a word bash expands, so it names no command.
_SUBSTITUTION_WORD: Final = "$SUBSTITUTION"
# Stands for the bare name while the words around it are read as one command line.
_TOKEN_WORD: Final = "token"
# A module-name API whose first argument is a dotted module path, not a file.
_MODULE_API_BEFORE_STRING: Final = re.compile(
    r"\b(?:import_module|find_spec|run_module|patch|getLogger)\(\s*$"
)
_MODULE_SHAPED: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_QUOTE_CHARS: Final = "'\"`"
_TOKEN_PUNCTUATION: Final = ",;:()'\"`"
_CONTENT_PATH_PRECEDERS: Final = "/\\~$:=@"
_LITERAL_BRACKETS: Final = "[]{}"
#: An identifier label, then an opening bracket, then an id holding no bracket or path
#: separator: ``error[<tool>.<rule>]`` once the closing bracket is stripped (GitHub #969).
_DIAGNOSTIC_LABEL: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\[(?P<inner>[^\[\]/\\]+)")


_DOTTED_WORD_ANYWHERE: Final = re.compile(r"[A-Za-z0-9_]\.[A-Za-z0-9_]")


def has_bare_dotted_word(text: str) -> bool:
    """Whether ``text`` holds anything shaped like a bare dotted word."""
    return _DOTTED_WORD_ANYWHERE.search(text) is not None


def _is_bare_dotted(token: str) -> bool:
    """True for a plain dotted word: no path, glob, variable or option shape."""
    return _BARE_DOTTED_TOKEN.fullmatch(token) is not None


def _is_spaced_word(token: str) -> bool:
    """True for a multi-word string with no path separator in it."""
    return len(token.split()) > 1 and "/" not in token and "\\" not in token


def _shell_state_at(command: str, end: int) -> tuple[int, int | None]:
    """``(segment_start, open_quote_index)`` at ``command[end]``, from what stands before it.

    ``segment_start`` follows the last unquoted command separator;
    ``open_quote_index`` is where the quote still open there began.
    """
    places, states = _shell_states(command)
    return states[bisect.bisect_left(places, end)]


@request_memoised()
def _shell_states(command: str) -> tuple[tuple[int, ...], tuple[tuple[int, int | None], ...]]:
    """Every place that changes the state :func:`_shell_state_at` reads, and the states.

    ``states[0]`` holds up to ``places[0]``, ``states[n]`` from after ``places[n - 1]``. One
    reading serves every name in the command.
    """
    places: list[int] = []
    states: list[tuple[int, int | None]] = [(0, None)]
    segment_start = 0
    quote_index: int | None = None
    quote_char = ""
    index = 0
    while index < len(command):
        char = command[index]
        place = index
        if quote_index is not None:
            if char == "\\" and quote_char == '"':
                index += 1
            elif char == quote_char:
                quote_index = None
        elif char == "\\":
            index += 1
        elif char in "'\"":
            quote_index, quote_char = index, char
        elif char in _COMMAND_SEPARATOR_CHARS:
            segment_start = index + 1
        index += 1
        if (segment_start, quote_index) != states[-1]:
            places.append(place)
            states.append((segment_start, quote_index))
    return tuple(places), tuple(states)


#: git options whose value is a search string (a commit-message regex, a pickaxe
#: string, an identity), never a path. Attached spellings: ``-Sx``, ``--grep=x``.
_GIT_SEARCH_VALUE_OPTIONS: Final = frozenset(
    {"-S", "-G", "--grep", "--author", "--committer", "--grep-reflog"}
)
_GIT_SEARCH_ATTACHED_PREFIXES: Final = frozenset(
    {"-S", "-G", *(f"{option}=" for option in _GIT_SEARCH_VALUE_OPTIONS if option[1] == "-")}
)


#: The subcommands that print each entry in the form ``--format`` gives, and its spellings.
_GIT_FORMAT_SUBCOMMANDS: Final = frozenset(
    {
        "log",
        "show",
        "whatchanged",
        "reflog",
        "rev-list",
        "for-each-ref",
        "branch",
        "tag",
        "stash",
    }
)
_GIT_FORMAT_PREFIXES: Final = ("--format=", "--pretty=")
#: ``--output``, also cut short: git writes what it prints to that file.
_GIT_OUTPUT_PREFIX: Final = "--ou"
#: The subcommands on which each option takes a search VALUE, probed against git
#: 2.47. Elsewhere the same letters read a file (``git blame -S <revs-file>``),
#: take no value (``git grep -G``) or mean something else (``git commit -S``).
_GIT_PICKAXE_SUBCOMMANDS: Final = frozenset(
    {"log", "show", "whatchanged", "diff", "diff-tree", "diff-index", "format-patch"}
)
_GIT_COMMIT_FILTER_SUBCOMMANDS: Final = frozenset(
    {"log", "show", "whatchanged", "rev-list", "format-patch"}
)
_GIT_SEARCH_VALUE_SUBCOMMANDS: Final[dict[str, frozenset[str]]] = {
    "-S": _GIT_PICKAXE_SUBCOMMANDS,
    "-G": _GIT_PICKAXE_SUBCOMMANDS,
    **{
        option: _GIT_COMMIT_FILTER_SUBCOMMANDS
        for option in _GIT_SEARCH_VALUE_OPTIONS
        if option.startswith("--")
    },
}
#: git global options that take no value. Any other option word before the
#: subcommand might consume the next word, so the subcommand is not trusted.
_GIT_VALUELESS_GLOBAL_OPTIONS: Final = frozenset(
    {
        "-p",
        "--paginate",
        "-P",
        "--no-pager",
        "--no-replace-objects",
        "--no-lazy-fetch",
        "--no-optional-locks",
        "--no-advice",
        "--bare",
        "--literal-pathspecs",
        "--glob-pathspecs",
        "--noglob-pathspecs",
        "--icase-pathspecs",
    }
)
_GIT_GLOBAL_OPTIONS_WITH_VALUE: Final = GIT_GLOBAL_OPTIONS_TAKING_SEPARATE_VALUE | {"--attr-source"}
#: After either word every argument is a revision or pathspec, never an option.
_GIT_END_OF_OPTIONS: Final = frozenset({"--", "--end-of-options"})
#: log/diff option words that cannot consume the word after them as a value.
_GIT_WORD_TAKES_NO_VALUE: Final = re.compile(
    r"(?:-\d+|-n\d+|--[^=]+=.*|-[pusimcE]|--(?:patch|oneline|all|stat|raw|"
    r"name-only|name-status|no-merges|merges|reverse|graph|first-parent|"
    r"full-history|pickaxe-all|pickaxe-regex|regexp-ignore-case|all-match|"
    r"invert-grep|extended-regexp|fixed-strings|no-patch|summary|shortstat|"
    r"numstat|source|abbrev-commit|no-color|color|decorate|no-index|cached|"
    r"staged|no-pager))"
)


def _git_subcommand_after(words: list[str]) -> tuple[int, str] | None:
    """``(index, name)`` of the subcommand of the segment's first ``git`` word.

    None when there is no git word, or a word before the subcommand is an
    option this parser cannot vouch for (its value might be the "subcommand").
    """
    names = [word.rsplit("/", 1)[-1] for word in words]
    if "git" not in names:
        return None
    index = names.index("git") + 1
    while index < len(words):
        word = words[index]
        if not word.startswith("-"):
            return index, word
        if (word.startswith("--") and "=" in word) or word in _GIT_VALUELESS_GLOBAL_OPTIONS:
            index += 1
        elif word in _GIT_GLOBAL_OPTIONS_WITH_VALUE:
            index += 2
        else:
            return None
    return None


def _git_option_takes_search_value(
    segment: str, words: list[str], option: str, *, separate: bool
) -> bool:
    """Whether ``option``, placed after ``words`` (the split ``segment``), takes a search value.

    Fails closed: the segment's command must be git, its subcommand one on
    which the option takes a value, no end-of-options marker may precede the
    option, and (separate spelling) the word before must not be an option that
    could take ``option`` itself as its value (``--until -S <file>``).
    """
    chain = segment_command_chain(segment)
    if not chain or chain[-1].rsplit("/", 1)[-1] != "git":
        return False
    found = _git_subcommand_after(words)
    if found is None:
        return False
    sub_index, subcommand = found
    if subcommand not in _GIT_SEARCH_VALUE_SUBCOMMANDS.get(option, frozenset()):
        return False
    after = words[sub_index + 1 :]
    if any(word in _GIT_END_OF_OPTIONS for word in after):
        return False
    if separate and after and after[-1].startswith("-"):
        return _GIT_WORD_TAKES_NO_VALUE.fullmatch(after[-1]) is not None
    return True


def _ends_in_git_search_option(segment: str, words: list[str]) -> bool:
    """Whether the split ``segment`` ends in a git search option awaiting its value (``-S``)."""
    return (
        bool(words)
        and words[-1] in _GIT_SEARCH_VALUE_OPTIONS
        and _git_option_takes_search_value(segment, words[:-1], words[-1], separate=True)
    )


def _git_search_value_prefix_before(command: str, word_start: int, segment_start: int) -> bool:
    """Whether the text attached just before ``word_start`` is ``-S``/``--grep=``... on git."""
    start = word_start
    while start > segment_start and not command[start - 1].isspace():
        start -= 1
    prefix = command[start:word_start]
    if prefix not in _GIT_SEARCH_ATTACHED_PREFIXES:
        return False
    segment = command[segment_start:start]
    try:
        words = linear_shlex.split(segment)
    except ValueError:
        return False
    return _git_option_takes_search_value(segment, words, prefix.rstrip("="), separate=False)


def _is_git_search_word(word: str, command: str) -> bool:
    """Whether every occurrence of ``word`` is an attached git search option (``-Sx``)."""
    prefix = next(
        (p for p in sorted(_GIT_SEARCH_ATTACHED_PREFIXES) if word.startswith(p) and word != p),
        None,
    )
    if prefix is None:
        return False
    occurrences = [m.start() for m in re.finditer(re.escape(word), command)]
    return bool(occurrences) and all(
        _git_search_value_prefix_before(
            command, start + len(prefix), _shell_state_at(command, start)[0]
        )
        for start in occurrences
    )


#: A jq program is text jq compiles, never a file it opens (GitHub #400). Two
#: hosts carry one: ``gh --jq <F>`` (also ``-q``, ``--jq=<F>``) and the first
#: operand of ``jq``. Every file either reads stays a path: jq's other operands,
#: ``-f``/``--from-file``, ``--slurpfile``/``--rawfile``, ``gh --input`` and
#: ``gh -F field=@file``.
_JQ_COMMAND: Final = "jq"
_GH_COMMAND: Final = "gh"
_GH_JQ_OPTIONS: Final = frozenset({"--jq", "-q"})
_GH_JQ_ATTACHED_PREFIX: Final = "--jq="
_GH_API_SUBCOMMAND: Final = "api"
#: jq keywords and builtins that load a module file named by the filter (any
#: occurrence, even in a string literal, voids the exemption).
_JQ_MODULE_KEYWORD: Final = re.compile(r"\b(?:import|include|modulemeta)\b")
#: Every option ``gh api`` knows. Any other option word anywhere in the command
#: voids the exemption, so the jq value is only ever the value of a real option.
_GH_API_VALUELESS_OPTIONS: Final = frozenset(
    {"--paginate", "--silent", "--include", "-i", "--verbose", "--slurp"}
)
_GH_API_VALUE_OPTIONS: Final = frozenset(
    {
        "--input",
        "-F",
        "--field",
        "-f",
        "--raw-field",
        "-H",
        "--header",
        "-X",
        "--method",
        "--hostname",
        "--cache",
        "-t",
        "--template",
        "-p",
        "--preview",
        *_GH_JQ_OPTIONS,
    }
)
#: jq options that take no value; a short cluster may join them (``-nr``). The
#: letters ``f`` (filter from a file) and ``L`` (library path) are not among them.
_JQ_VALUELESS_SHORT_CLUSTER: Final = re.compile(r"-[nrjaCMSsceRV]+")
_JQ_VALUELESS_LONG_OPTIONS: Final = frozenset(
    {
        "--null-input",
        "--raw-input",
        "--slurp",
        "--raw-output",
        "--raw-output0",
        "--join-output",
        "--ascii-output",
        "--compact-output",
        "--color-output",
        "--monochrome-output",
        "--sort-keys",
        "--tab",
        "--exit-status",
        "--seq",
        "--stream",
        "--stream-errors",
        "--unbuffered",
        "--binary",
        "--args",
        "--jsonargs",
    }
)
#: jq options that take values, and how many words they consume.
_JQ_OPTION_VALUE_COUNT: Final[dict[str, int]] = {
    "--indent": 1,
    "--arg": 2,
    "--argjson": 2,
    "--slurpfile": 2,
    "--rawfile": 2,
}
_REDIRECT_CHARS: Final = "<>"


def _jq_filter_index(args: list[str]) -> int | None:
    """Index in ``args`` (the words after ``jq``) of its filter operand.

    Every argument is walked to the end. Each option word anywhere must be one
    this reading knows (a valueless long option, a short group of safe letters,
    or a value-taking option whose values are skipped); ``-f``, ``-L`` and any
    unknown option anywhere return None, since jq then reads a file the filter
    position does not name. The filter is the first non-option operand.
    """
    filter_index: int | None = None
    options_ended = False
    index = 0
    while index < len(args):
        arg = args[index]
        step = 1
        if options_ended or not arg.startswith("-") or arg == "-":
            filter_index = index if filter_index is None else filter_index
        elif arg == _END_OF_OPTIONS:
            options_ended = True
        elif arg in _JQ_OPTION_VALUE_COUNT:
            step += _JQ_OPTION_VALUE_COUNT[arg]
        elif not (arg in _JQ_VALUELESS_LONG_OPTIONS or _JQ_VALUELESS_SHORT_CLUSTER.fullmatch(arg)):
            return None
        index += step
    return filter_index


def _gh_api_jq_value_index(args: list[str], target: int) -> bool:
    """Whether ``args[target]`` is the value of a real ``--jq``/``-q`` of ``gh api``.

    Fails closed: ``args`` must start with ``api`` and every option word after
    it, wherever it sits, must be a known ``gh api`` option (a value-taking one
    skips its value); any other option word means the words cannot be placed.
    """
    if not args or args[0] != _GH_API_SUBCOMMAND:
        return False
    found = False
    index = 1
    while index < len(args):
        arg = args[index]
        if arg.startswith(_GH_JQ_ATTACHED_PREFIX):
            found = found or index == target
        elif arg in _GH_API_VALUE_OPTIONS:
            index += 1
            if index >= len(args):
                return False
            found = found or (arg in _GH_JQ_OPTIONS and index == target)
        elif arg.startswith("-") and arg not in _GH_API_VALUELESS_OPTIONS:
            return False
        index += 1
    return found


def _occurrence_is_jq_program(command: str, start: int, end: int) -> bool:
    """Whether the occurrence at ``command[start:end]`` sits in a word that is a jq program.

    A ``$(`` substitution and a leading compound-command keyword are placed.
    Fails closed: a backtick, ``(`` or ``<(`` substitution, a double-quoted
    substitution, a redirect, a wrapper, an unreadable word or an option this
    reading cannot place leaves the word judged as a path.
    """
    segment_start, _ = _shell_state_at(command, start)
    if (
        segment_start > 0
        and command[segment_start - 1] in "(`"
        and not command[:segment_start].endswith(_COMMAND_SUBSTITUTION_OPENER)
    ):
        return False
    # GitHub #961: the tail is read from the segment's start, never from inside the word,
    # so a `|` quoted in the program is not taken for the end of the command.
    segment = command[segment_start : segment_start + len(_segment_tail(command, segment_start))]
    unquoted = segment.translate(_WITHOUT_QUOTING)
    if not any(host in unquoted for host in _JQ_PROGRAM_HOSTS):
        return False
    spans = shell_word_spans(segment)
    if not spans or spans[-1][1] != len(segment.rstrip()):
        return False
    target = next(
        (
            i
            for i, (first, last) in enumerate(spans)
            if first <= start - segment_start and end - segment_start <= last
        ),
        None,
    )
    if target is None:
        return False
    try:
        split_words = [linear_shlex.split(segment[first:last]) for first, last in spans]
    except ValueError:
        return False
    if any(len(parts) != 1 for parts in split_words):
        return False
    words = [parts[0] for parts in split_words]
    host = next(
        (i for i, word in enumerate(words) if word.rsplit("/", 1)[-1] in _JQ_PROGRAM_HOSTS),
        None,
    )
    if host is None or host >= target:
        return False
    if not _jq_host_prefix_is_placed(words[:host]):
        return False
    args = words[host + 1 :]
    position = target - host - 1
    if any(char in arg for arg in args[: position + 1] for char in _REDIRECT_CHARS):
        return False
    if _JQ_MODULE_KEYWORD.search(words[target]):
        # ``import "x" as $d`` and ``include "x"`` open files the filter names.
        return False
    if words[host].rsplit("/", 1)[-1] == _GH_COMMAND:
        return _gh_api_jq_value_index(args, position)
    return _jq_filter_index(args) == position


def _jq_host_prefix_is_placed(words: list[str]) -> bool:
    """Whether the words before ``gh``/``jq`` hand it its arguments unchanged.

    Assignments, compound-command keywords and a ``timeout`` whose options this
    reading knows (GitHub #961). Anything else (another wrapper, an unknown
    ``timeout`` option, a duration that is not one) leaves the program judged.
    """
    index = 0
    while index < len(words):
        word = words[index]
        if _ASSIGNMENT_WORD.match(word) or word in _JQ_COMPOUND_COMMAND_KEYWORDS:
            index += 1
        elif word == _TIMEOUT_COMMAND:
            after = _after_timeout_arguments(words, index + 1)
            if after is None:
                return False
            index = after
        else:
            return False
    return True


def _after_timeout_arguments(words: list[str], index: int) -> int | None:
    """The index after ``timeout``'s options and duration, from ``index``; None if unread."""
    while index < len(words) and words[index].startswith("-"):
        word = words[index]
        if word in _TIMEOUT_VALUE_OPTIONS:
            index += 2
        elif word in _TIMEOUT_VALUELESS_OPTIONS or word.startswith(_TIMEOUT_ATTACHED_PREFIXES):
            index += 1
        else:
            return None
    if index >= len(words) or not _TIMEOUT_DURATION.fullmatch(words[index]):
        return None
    return index + 1


_TIMEOUT_COMMAND: Final = "timeout"
_TIMEOUT_VALUE_OPTIONS: Final = frozenset({"-s", "-k", "--signal", "--kill-after"})
_TIMEOUT_VALUELESS_OPTIONS: Final = frozenset(
    {"--preserve-status", "--foreground", "-v", "--verbose"}
)
_TIMEOUT_ATTACHED_PREFIXES: Final = ("--signal=", "--kill-after=")
_TIMEOUT_DURATION: Final = re.compile(r"\d+(?:\.\d+)?[smhd]?")
_JQ_PROGRAM_HOSTS: Final = frozenset({_JQ_COMMAND, _GH_COMMAND})
#: Drops the characters that can stand inside a word without being part of it (``j"q"``).
_WITHOUT_QUOTING: Final = str.maketrans("", "", "'\"\\\n")
#: ``$(`` opens a command substitution whose first word is a command like any other.
_COMMAND_SUBSTITUTION_OPENER: Final = "$("
#: Words that may stand before a command inside a compound command (``do jq ...``)
#: without changing what that command's operands mean. ``eval`` is deliberately
#: absent: it re-parses its words, so a program after it is shell text again.
_JQ_COMPOUND_COMMAND_KEYWORDS: Final = frozenset(
    {"!", "if", "then", "else", "elif", "do", "while", "until", "time"}
)


def _is_jq_program_word(word: str, command: str) -> bool:
    """Whether every occurrence of ``word`` sits in a word that is a jq program."""
    # The token of ``--jq='F'`` is the resolved ``--jq=F``, which the command spells with quotes.
    text = word.removeprefix(_GH_JQ_ATTACHED_PREFIX)
    if not text:
        return False
    occurrences = [m.start() for m in re.finditer(re.escape(text), command)]
    return bool(occurrences) and all(
        _occurrence_is_jq_program(command, start, start + len(text)) for start in occurrences
    )


#: grep/rg options whose attached value is a file NAME filter, applied to the
#: files found under the searched paths, never a path read from the cwd.
_FILTER_VALUE_PREFIXES: Final = (
    "--include=",
    "--exclude=",
    "--exclude-dir=",
    "--glob=",
    "--iglob=",
)
#: grep/rg flags that make the search follow symlinks out of the named roots.
#: grep -R is the dereferencing spelling of -r; rg spells it -L. (grep -L is
#: --files-without-match and follows nothing.)
_LINK_FOLLOWING_LONG_OPTIONS: Final = frozenset({"--dereference-recursive", "--follow"})
_SEARCH_PATH_COMMANDS: Final = frozenset({"grep", "egrep", "fgrep", "rg"})


def _searched_paths_hold_no_protected_file(
    segment_words: list[str],
    index: "ProtectedFileIndex",
    cwds: tuple[str, ...],
    *,
    rg_config: bool = False,
) -> bool:
    """Whether a grep/rg segment names searched paths and none holds a protected file.

    Fails closed: no path operand (the cwd or stdin is searched), a pattern read
    from a file, or an operand that is a glob, variable or ``~`` is not judged clean.
    """
    names = [word.rsplit("/", 1)[-1] for word in segment_words]
    command = next((i for i, name in enumerate(names) if name in _SEARCH_PATH_COMMANDS), None)
    if command is None:
        return False
    rest = segment_words[command + 1 :]
    parsed = parse_arguments(grammar_for(names[command], rg_config=rg_config), rest)
    if parsed.uncertain or _END_OF_OPTIONS in rest:
        # An option the grammar cannot place, or ``--`` (a dash-led path after it):
        # which operands are searched paths is not known, so judge nothing clean.
        return False
    if any(_follows_links(word, names[command]) for word in rest):
        return False
    # With the pattern given by option (or none at all) the first operand is a path too.
    searched = parsed.operands if parsed.pattern_supplied else parsed.operands[1:]
    paths = [rest[position] for position in searched]
    if not paths or any(char in _WORD_EXPANDING_CHARACTERS for p in paths for char in p):
        return False
    bases = [cwd for cwd in cwds if cwd]
    for path in paths:
        # A relative root is anchored at the REAL cwd: a cwd that is itself a link
        # leading out of the project must not pass as an in-project directory.
        roots = (
            [path]
            if path.startswith("/")
            else [str(Path(os.path.realpath(base)) / path) for base in bases]
        )
        if not roots:
            return False
        for root in roots:
            # The index only lists the project tree, so it cannot vouch for a root
            # outside it, or one a link leads out of.
            if not _is_inside(os.path.realpath(root), os.path.realpath(index.project_root)):
                return False
            if index.find_under(root) is not None:
                return False
    return True


def _follows_links(word: str, tool: str) -> bool:
    """Whether a grep/rg option word makes the search follow symlinks."""
    if word in _LINK_FOLLOWING_LONG_OPTIONS:
        return True
    if not word.startswith("-") or word.startswith("--"):
        return False
    return "R" in word or (tool == "rg" and "L" in word)


def _is_inside(path: str, root: str) -> bool:
    """Whether ``path`` is ``root`` or lies under it (both already resolved)."""
    return path == root or path.startswith(root.rstrip("/") + "/")


#: The same filters spelled with the value as the next word (``-g '*'``).
_FILTER_SEPARATE_OPTIONS: Final = frozenset(
    {"-g", "--glob", "--iglob", "--include", "--exclude", "--exclude-dir"}
)


#: Characters a double-quoted word still expands or escapes, so it is no plain literal.
_DOUBLE_QUOTE_ACTIVE_CHARS: Final = frozenset('"$`\\')


def _is_one_quoted_literal(word: str) -> bool:
    """Whether the shell ``word`` is wholly one quoted literal (``'*'``, ``"*.txt"``).

    Anything outside the quotes (``''*``, ``'*'*``) is unquoted text bash still
    glob-expands, and a double-quoted ``$`` or backtick still expands.
    """
    if len(word) < 2 or word[0] not in "'\"" or word[-1] != word[0]:
        return False
    body = word[1:-1]
    if word[0] == "'":
        return "'" not in body
    return not any(char in _DOUBLE_QUOTE_ACTIVE_CHARS for char in body)


def _quoted_separate_filter_values(command: str) -> frozenset[tuple[int, str]]:
    """``(offset, value)`` of every separate filter value that is one whole quoted word.

    Decided from whole shell words: bash passes ``-g '*'`` on literally, but
    expands ``-g *``, ``-g ''*`` or ``-g '*'*`` into the cwd's file names, so a
    protected file would become a search operand. The offset is that of the
    value's first character, just inside its opening quote.
    """
    spans = shell_word_spans(command)
    return frozenset(
        (start + 1, command[start + 1 : end - 1])
        for (option_start, option_end), (start, end) in itertools.pairwise(spans)
        if command[option_start:option_end] in _FILTER_SEPARATE_OPTIONS
        and _is_one_quoted_literal(command[start:end])
    )


def _is_separate_filter_value(word: str, command: str) -> bool:
    """Whether every occurrence of ``word`` is the whole quoted value of a filter option."""
    quoted = _quoted_separate_filter_values(command)
    starts = [m.start() for m in re.finditer(re.escape(word), command)]
    return bool(starts) and all((start, word) in quoted for start in starts)


def _is_wildcard_filter_over_foreign_cwd(
    word: str, command: str, cwds: tuple[str, ...], index: "ProtectedFileIndex"
) -> bool:
    """Whether ``word`` is a wildcard grep/rg filter and a cwd really lies outside the project.

    Covers the attached ``--include=*`` and the quoted separate ``-g '*'``
    spellings. A cwd that is a link leading out of the project holds files the
    index never listed, so the wildcard filter over a relative root cannot be
    vouched for.
    """
    prefix = next((p for p in _FILTER_VALUE_PREFIXES if word.startswith(p)), "")
    value = word[len(prefix) :]
    if not value or value.strip("*") != "":
        return False
    if not prefix and not _is_separate_filter_value(word, command):
        return False
    project = os.path.realpath(index.project_root)
    return any(not _is_inside(os.path.realpath(cwd), project) for cwd in cwds if cwd)


#: A quoted part, an escaped character or a redirect's sign, passed over whole, or a separator.
_QUOTED_OR_SEPARATOR: Final[re.Pattern[str]] = re.compile(
    r"'[^']*'|\"(?:[^\"\\]|\\.)*\"|\\.|>\||[<>]&|&>|(?P<separator>[;|&\n])", re.DOTALL
)


def _first_segment(text: str) -> str:
    """``text`` up to its first command separator that is neither quoted nor escaped."""
    for match in _QUOTED_OR_SEPARATOR.finditer(text):
        if match.group("separator"):
            return text[: match.start()]
    return text


def _is_scoped_filter_value(
    word: str, command: str, index: "ProtectedFileIndex | None", cwds: tuple[str, ...]
) -> bool:
    """Whether every occurrence of ``word`` is an attached grep/rg filter over clean paths.

    ``--include=*`` filters the file names found under the searched paths; it
    reads nothing from the cwd. It is judged by those paths: a filter over a
    directory holding a protected file is still a mention.
    """
    if index is None:
        return False
    prefix = next((p for p in _FILTER_VALUE_PREFIXES if word.startswith(p)), "")
    value = word[len(prefix) :]
    if not value:
        return False
    starts = [m.start() for m in re.finditer(re.escape(value), command)]
    if not starts:
        return False
    quoted = _quoted_separate_filter_values(command)
    for start in starts:
        before = command[:start]
        if not (before.endswith(_FILTER_VALUE_PREFIXES) or (start, value) in quoted):
            return False
        segment_start = _shell_state_at(command, start)[0]
        segment = _first_segment(command[segment_start:])
        try:
            words = linear_shlex.split(segment)
        except ValueError:
            return False
        if not _searched_paths_hold_no_protected_file(
            words, index, cwds, rg_config=RG_CONFIG_ENV in command
        ):
            return False
    return True


def _opens_files(segment: str, tail: str, *, rg_config: bool = False) -> bool:
    """Whether the command in ``segment`` may open the bare name that follows it.

    ``segment`` is the command text before the name and ``tail`` the rest of its
    segment after it: a pattern option can come after the name. Fails closed: an
    unreadable segment, or one with no command word (the name IS the command),
    opens files.
    """
    segment = _PLAIN_LEADING_ASSIGNMENTS.sub(" ", segment)
    chain = segment_command_chain(segment)
    if not chain or any(_ASSIGNMENT_WORD.match(word) for word in chain):
        # No command word, or an assignment with a value this reading cannot skip.
        return True
    try:
        words = linear_shlex.split(segment)
    except ValueError:
        return True
    names = [word.rsplit("/", 1)[-1] for word in words]
    for name in (chain_word.rsplit("/", 1)[-1] for chain_word in chain):
        if name == "eval":
            # eval runs its words as a command line of its own, which no reading here follows.
            return True
        if name == "git":
            rest = names[names.index("git") + 1 :] if "git" in names else []
            first = next((word for word in rest if not word.startswith("-")), "")
            if first == "config" or _ends_in_git_search_option(segment, words):
                continue
            return True
        elif name in _PATTERN_FIRST_COMMANDS:
            before = words[names.index(name) + 1 :] if name in names else []
            try:
                after = linear_shlex.split(tail)
            except ValueError:
                return True
            if _token_is_pattern_operand(name, before, after, rg_config=rg_config):
                continue
            return True
        elif name in _FILE_OPENING_COMMANDS or name.startswith(_FILE_OPENING_PREFIXES):
            return True
    return False


def _token_is_pattern_operand(
    command: str, before: list[str], after: list[str], *, rg_config: bool = False
) -> bool:
    """Whether a bare name between ``before`` and ``after`` is, provably, the pattern operand.

    The words of the whole command line are read with the option grammar. Only
    when it places every option (none unknown, none ambiguous), none of them
    supplies the pattern, and the name is the first operand, is the name the
    pattern grep searches for rather than a file it opens.
    """
    grammar = grammar_for(command, rg_config=rg_config)
    parsed = parse_arguments(grammar, [*before, _TOKEN_WORD, *after])
    return (
        not parsed.uncertain
        and not parsed.pattern_supplied
        and bool(parsed.operands)
        and parsed.operands[0] == len(before)
    )


#: An apostrophe in a single-quoted text: the quote closes, an escaped one, it opens again.
_SPLICED_APOSTROPHE: Final[re.Pattern[str]] = re.compile(r"'\\''")


@request_memoised()
def _spliced_text_starts(command: str) -> Mapping[int, int]:
    """Where the text begins that each quote opened behind a spliced apostrophe goes on with.

    ``'It'\\''s done'`` is one word: its last quote maps to its first (GitHub #1216). One
    reading serves every name in the command.
    """
    begins: dict[int, int] = {}
    for splice in _SPLICED_APOSTROPHE.finditer(command):
        opened = _shell_state_at(command, splice.start())[1]
        if opened is not None and command[opened] == "'":
            begins[splice.end() - 1] = begins.get(opened, opened)
    return MappingProxyType(begins)


def _bash_occurrence_counts(command: str, start: int, end: int) -> bool:
    """Whether the occurrence at ``command[start:end]`` may be an opened file."""
    segment_start, quote_index = _shell_state_at(command, start)
    if quote_index is None:
        word_start, word_end = start, end
    else:
        quote_char = command[quote_index]
        inside = command[quote_index + 1 : start]
        if any(opener in inside for opener in _SUBSTITUTION_OPENERS_IN_QUOTES):
            return True
        whole = quote_index + 1 == start and command[end : end + 1] == quote_char
        if whole:
            word_start, word_end = quote_index, end + 1
        else:
            before_ok = start == quote_index + 1 or command[start - 1].isspace()
            after = command[end : end + 1]
            if not (before_ok and (after == "" or after.isspace() or after == quote_char)):
                return True
            # The last word of a quoted string is left counted: it may end a
            # spaced file NAME (`pr 'add x.secret.key'`), which only the whole
            # quoted word spells (Ledger 00474 N744/N760 review, blocker 1).
            word_start, word_end = quote_index, end
            if start > quote_index + 1:
                word_start = _spliced_text_starts(command).get(quote_index, quote_index)
    before = command[word_start - 1] if word_start > 0 else ""
    after_char = command[word_end] if word_end < len(command) else ""
    if before and not before.isspace() and before not in _COMMAND_SEPARATOR_CHARS:
        return not _git_search_value_prefix_before(command, word_start, segment_start)
    if after_char and after_char not in _AFTER_WORD_CHARS:
        return True
    segment = _outside_substitutions(command, segment_start, command[segment_start:word_start])
    if segment is None or _REDIRECT_TAIL.search(segment):
        return True
    return _opens_files(
        segment, _segment_tail(command, word_end), rg_config=RG_CONFIG_ENV in command
    )


#: Commands that take a bare dotted word as text, a setting or a pattern, never as a file.
_NAME_IS_TEXT_COMMANDS: Final[frozenset[str]] = (
    frozenset({"git", "gh", "teamchat", "echo", "printf", "export", "local", "declare"})
    | _PATTERN_FIRST_COMMANDS
)
#: Where a command may change directory: ``cd``, ``pushd``, or a script read into the shell.
_MOVE_WORD: Final[re.Pattern[str]] = re.compile(r"\b(?:cd|pushd|source)\b|(?:^|[\s;&|(])\.\s")


def name_read_after_a_move(command: str, names: Iterable[str]) -> str | None:
    """The first of ``names`` a command may open as a file after a directory change, or None.

    GitHub #1184. For names :func:`iter_protected_mentions` let through because they
    are no file where the command is seen to run. A name inside longer quoted text, or
    given to a command that takes it as text, is none of these.
    """
    moved = _MOVE_WORD.search(command)
    if moved is None:
        return None
    for name in names:
        for found in re.finditer(re.escape(name), command):
            if found.start() > moved.end() and _may_be_operand(command, *found.span()):
                return name
    return None


def _may_be_operand(command: str, start: int, end: int) -> bool:
    """Whether the name at ``command[start:end]`` is a whole word of a command that may open it."""
    segment_start, quote_index = _shell_state_at(command, start)
    if quote_index is not None:
        if quote_index + 1 != start or command[end : end + 1] != command[quote_index]:
            return False
        start = quote_index
    segment = _outside_substitutions(command, segment_start, command[segment_start:start])
    if segment is None:
        return True
    chain = segment_command_chain(_PLAIN_LEADING_ASSIGNMENTS.sub(" ", segment)) or ()
    return not any(word.rsplit("/", 1)[-1] in _NAME_IS_TEXT_COMMANDS for word in chain)


def _unquoted_close_paren(text: str) -> int:
    """Index of the first ``)`` of ``text`` that sits outside quotes, else -1."""
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\" and quote == '"':
                index += 1
            elif char == quote:
                quote = ""
        elif char == "\\":
            index += 1
        elif char in "'\"":
            quote = char
        elif char == ")":
            return index
        index += 1
    return -1


def _outside_substitutions(command: str, segment_start: int, segment: str) -> str | None:
    """``segment`` as the command that really precedes the name, past closed substitutions.

    A segment starts after the ``(`` of ``$(...)``, so in ``$(echo cat) name`` it
    reads ``echo cat) `` and names ``echo``, while the command that runs is
    whatever the substitution prints. Each closed substitution is replaced by a
    word bash would expand (``$SUBSTITUTION``), which names no command, and the
    segment is rebuilt from the text around it. None when a ``)`` closes
    something this reading cannot place.
    """
    while (close := _unquoted_close_paren(segment)) >= 0:
        if segment_start == 0 or command[segment_start - 1] != "(":
            return None
        outer_end = segment_start - 1
        if command[:outer_end].endswith("$"):
            outer_end -= 1
        outer_start = _shell_state_at(command, outer_end)[0]
        segment = f"{command[outer_start:outer_end]} {_SUBSTITUTION_WORD} {segment[close + 1 :]}"
        segment_start = outer_start
    return segment


def _segment_tail(command: str, word_end: int) -> str:
    """The text after ``word_end`` up to the next unquoted command separator."""
    rest = command[word_end:]
    spans = split_unquoted_spans(rest, _SEGMENT_END_SEPARATORS, first_only=True)
    return rest[: spans[0][1]] if spans else ""


def _is_quote(char: str) -> bool:
    """Whether ``char`` is one quote character (an empty string is not)."""
    return len(char) == 1 and char in _QUOTE_CHARS


def _content_occurrence_counts(command: str, start: int, end: int) -> bool:
    """Whether the occurrence in non-shell source may name a file."""
    before = command[start - 1] if start > 0 else ""
    after = command[end] if end < len(command) else ""
    quoted = _is_quote(before) or _is_quote(after)
    if not quoted:
        if before != "" and before in _CONTENT_PATH_PRECEDERS:
            return True
        # Shell-looking text (a comment, a docstring, a heredoc line): the word
        # before it is a command that opens its operand.
        line_words = command[command.rfind("\n", 0, start) + 1 : start].split()
        previous = line_words[-1].rsplit("/", 1)[-1] if line_words else ""
        return previous in _FILE_OPENING_COMMANDS or previous.startswith(_FILE_OPENING_PREFIXES)
    token = command[start:end]
    if before != after or _MODULE_SHAPED.fullmatch(token) is None:
        return True
    return _MODULE_API_BEFORE_STRING.search(command[: start - 1]) is None


_SOURCE_DOTTED_IDENTIFIER: Final = re.compile(
    r"[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)+"
)
# A word ending in letters or digits is a longer word; `_` or `-` keeps a file-name shape.
_IDENTIFIER_CONTINUATION: Final = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
)
# A dotted token with one of these as a part after the protected word is a file name
# (`app.secrets.json`, `app.secrets.yaml.bak`), not an id. Matched as written in lower
# case or in ALL CAPS (`YAML`); a mixed-case part (`cfg.secrets.Env`) is member access.
_CONFIG_DATA_EXTENSIONS: Final = frozenset(
    {
        "json",
        "yaml",
        "yml",
        "toml",
        "ini",
        "env",
        "conf",
        "cfg",
        "txt",
        "properties",
        "key",
        "pem",
        "jsonc",
        "json5",
        "xml",
        "tfvars",
        "hcl",
        "sops",
    }
)


def _is_config_extension(part: str) -> bool:
    """Whether a dot part names a config, data or key file type, in lower case or ALL CAPS."""
    return part in _CONFIG_DATA_EXTENSIONS or (
        part.isupper() and part.lower() in _CONFIG_DATA_EXTENSIONS
    )


# What precedes a string literal that is a path: the opening of a file-open or
# path-building call (any earlier arguments on the line allowed), a `"./" +`
# prefix, or a `/` path join. Common call shapes only; obfuscation is not chased.
_PATH_CALL_NAME: Final = re.compile(
    r"(?:"
    r"(?:(?<![\w.])|\b(?:io|gzip|codecs)\.)open"
    r"|\bos\.(?:Open|OpenFile|ReadFile|WriteFile|Create|Stat|Lstat|Remove|Mkdir)"
    r"|\bioutil\.(?:ReadFile|WriteFile)|\b(?:Pure(?:Posix|Windows)?)?(?:Posix|Windows)?Path"
    r"|\b(?:os\.path|posixpath|ntpath|filepath|path)\.[Jj]oin|\bpath\.resolve|\.joinpath"
    r"|\b(?:read|write|append)File(?:Sync)?|\bcreate(?:Read|Write)Stream"
    r"|\b(?:exists|stat|lstat|unlink|readdir|mkdir|rm|access)Sync"
    r"|\bFile(?:InputStream|OutputStream|Reader|Writer)?"
    r")\s*$"
)
# A `"./" +` prefix or a `/` join right before the literal.
_PATH_JOIN_BEFORE_LITERAL: Final = re.compile(r"(?:[\"'`]\./[\"'`]\s*\+|/)\s*$")
# A string prefix letter (`f`, `r`, `b`, `u`, two together) between the opener and the quote.
_STRING_PREFIX: Final = re.compile(r"(?<![\w])[rRbBfFuU]{1,2}$")
_CLOSERS: Final = frozenset(")]}")
_OPENERS: Final = frozenset("([{")
# How far back from a literal the wrapping call is looked for. The walk runs for
# every literal on every authored line, so an unbounded one is quadratic on a
# long generated line; a call opened further back than this is not read.
_CALL_WINDOW: Final = 400


def _enclosing_call_head(before: str) -> str | None:
    """The text before the innermost unclosed ``(`` that contains the end of ``before``.

    None when there is no unclosed bracket, or the innermost one is not a ``(``.
    """
    depth = 0
    for index in range(len(before) - 1, -1, -1):
        char = before[index]
        if char in _CLOSERS:
            depth += 1
        elif char in _OPENERS:
            if depth == 0:
                return before[:index] if char == "(" else None
            depth -= 1
    return None


def _is_path_call_argument(command: str, token: str) -> bool:
    """Whether ``token`` is a whole string literal handed to a file-open or path-building call."""
    for match in re.finditer(re.escape(token), command):
        start, end = match.span()
        if (
            start == 0
            or not _is_quote(command[start - 1])
            or command[end : end + 1] != command[start - 1]
        ):
            continue
        line_start = command.rfind("\n", max(0, start - 1 - _CALL_WINDOW), start) + 1
        before = command[max(line_start, start - 1 - _CALL_WINDOW) : start - 1]
        before = _STRING_PREFIX.sub("", before)
        if _PATH_JOIN_BEFORE_LITERAL.search(before) is not None:
            return True
        head = _enclosing_call_head(before)
        if head is not None and _PATH_CALL_NAME.search(head) is not None:
            return True
    return False


def _is_source_identifier(token: str, pattern: str) -> bool:
    """Whether ``token``, matched by ``pattern`` in authored source, is a dotted identifier.

    A dotted id (``a.<word>s.local``) or member access (``cfg.<word>sPath``)
    is no file name when it has no slash, every dot part is identifier-like, and
    each occurrence of the pattern's literal stem runs on into a longer
    identifier. Only a pattern whose literal stem begins with a dot (the
    ``*.<word>*`` shape) is judged so; any other stem keeps its mention. A token that ends in the stem, or has a dot right after it, is
    the file name the pattern describes and stays a mention (GitHub #969).
    """
    if _SOURCE_DOTTED_IDENTIFIER.fullmatch(token) is None:
        return False
    stems = _pattern_literal_stems((pattern,))
    if not stems:
        return False
    stem = stems[0][0]
    if not stem.startswith("."):
        return False
    starts = [m.start() for m in re.finditer(re.escape(stem), token)]
    if not starts:
        return False
    # Any config, data or key extension after the protected word makes it a file name.
    if any(_is_config_extension(part) for part in token[starts[0] + len(stem) :].split(".")[1:]):
        return False
    return all(
        start + len(stem) < len(token) and token[start + len(stem)] in _IDENTIFIER_CONTINUATION
        for start in starts
    )


def _default_globs_for(command: str) -> Callable[[], bool]:
    """A memoised, lazy answer to whether ``command`` runs under bash's default globbing (#142)."""
    return functools.cache(lambda: default_glob_semantics(command))


def _is_indexed_name(token: str, index: "ProtectedFileIndex", cwds: tuple[str, ...]) -> bool:
    """Whether ``token`` names an indexed protected file, here or by its file name."""
    if index.glob_matches(token, cwds) is not None:
        return True
    return any(entry.relpath.rsplit("/", 1)[-1] == token for entry in index.files)


def _names_a_present_file(
    token: str,
    *,
    index: "ProtectedFileIndex | None",
    cwds: tuple[str, ...],
    cwd: str | None,
    project_root: str | None,
) -> bool:
    """Whether ``token`` names a file under any base the command may run in, or an indexed one."""
    bases = {base for base in (*cwds, cwd, project_root) if base}
    if any(os.path.lexists(Path(base) / token) for base in bases):
        return True
    return index is not None and _is_indexed_name(token, index, cwds)


def _bare_dotted_counts(
    token: str,
    command: str,
    *,
    context: MentionContext,
    index: "ProtectedFileIndex | None",
    cwds: tuple[str, ...],
    cwd: str | None,
    project_root: str | None,
) -> bool:
    """Whether a bare dotted ``token`` that matched a pattern is a real mention."""
    if _names_a_present_file(token, index=index, cwds=cwds, cwd=cwd, project_root=project_root):
        return True
    check = _bash_occurrence_counts if context == "bash" else _content_occurrence_counts
    occurrences = [m.span() for m in re.finditer(re.escape(token), command)]
    if not occurrences:
        return True
    # The text of a note is opened and run by nothing, wherever in a line the name stands.
    notes = note_body_spans(command) if context == "bash" else ()
    return any(
        check(command, start, end)
        for start, end in occurrences
        if not any(first <= start < last for first, last in notes)
    )


def iter_protected_mentions(
    command: str,
    patterns: tuple[str, ...],
    *,
    deadline: float | None = None,
    cwd: str | None = None,
    context: MentionContext = "bash",
    normalised_words: list[str] | None = None,
    bash_tool_command: bool = False,
    cwds: tuple[str, ...] | None = None,
    index: "ProtectedFileIndex | None" = None,
    whole_command: bool = False,
    present_index: "ProtectedFileIndex | None" = None,
    index_unavailable: list[str] | None = None,
    names_no_file: list[str] | None = None,
) -> Iterator[tuple[str, str]]:
    """``(pattern, token)`` for EVERY protected mention in ``command``, in order.

    ``present_index`` is the project's protected-file index, read only by a
    ``"content"`` scan to tell a dotted identifier from the name of a protected
    file that exists anywhere in the project (GitHub #969). With none, only the
    scanned file's directory, the cwd and the project root are checked for a file
    of that name, and each identifier exempted on that thinner check is appended
    to ``index_unavailable`` (when given) so the caller can say it was not fully judged.

    Each bare dotted word that matched a pattern, and was let through because it
    names no file here, is appended to ``names_no_file`` (when given).

    ``whole_command`` (PR 291 review) is True only when ``command`` is the WHOLE
    Bash tool command the guard judges. Never for authored Write/Edit content: an
    Edit is a fragment of a file, and a script is RUN, not sent. Only then is a glob inside text a
    sender merely prints or posts relaxed (:func:`_sent_text_spans`). A caller
    judging a FRAGMENT leaves it False: ``echo '<glob>'`` cut out of
    ``alias echo=cat; echo '<glob>'`` would otherwise pass the whole-command
    test it fails in place.

    ``index`` is the protected-file index (:mod:`protected_file_index`): a
    glob-shaped word is also a mention when it matches a protected file that
    exists, read from each of the ``cwds``. With no index only the literal and
    stem checks judge a glob.

    ``cwds`` are the directories a relative word may be read from (see
    :func:`effective_cwds`); ``None`` derives them from ``command`` and ``cwd``.
    A caller judging a fragment of a longer command passes the whole
    command's. A ``"content"`` scan never reads them (:func:`_token_mention`
    anchors and index-matches only in ``"bash"``), so none are derived for it.

    One entry per mentioning token, carrying the first glob it trips. The
    encrypted-target exemption (Plan 00459) needs them all: a command is let
    through only when each one is confirmed, and stopping at the first would
    confirm an encrypted file while a plaintext one sat later in the line.

    ``deadline`` (B1, Plan 00466 guard-defects review 2) is an optional
    ``time.monotonic()`` cutoff, checked once per token -- a whole-scan
    backstop for the per-token DP budget in :func:`_globs_can_intersect`,
    which bounds one token's cost but not the total across many ordinary
    ones. Past the deadline this RAISES ``TimeoutError`` rather than
    stopping and answering "no mention": a socket timeout on the client's
    30s budget is an ALLOW for the whole PreToolUse chain, so silently
    truncating here would silently skip whatever mention sat past the cutoff
    -- the same bypass shape B1 found, moved one layer up. Raising lets
    ``secret_file_guard``'s fail-closed wrapper (N11) turn it into a deny;
    callers that do not pass a deadline are unaffected (default ``None``
    never checks the clock).

    ``cwd`` (M2c, Plan 00466 review 2) is the HOOK's working directory,
    forwarded to :func:`_token_mention`'s both-edges filesystem-truth route.

    The token stream is the ordinary tokenisation PLUS every raw brace word
    (M2d) -- ``_tokenise`` splits on ``,``, which tears a real brace
    alternation like ``{s,}`` apart before it can be recognised as one word,
    so brace words are found and expanded straight from the untokenised text
    instead (see :func:`_brace_expansion_tokens`).

    B1-R3 (Plan 00466 review 3): the brace half of the token stream is now a
    LAZY generator chained onto the ordinary tokens, not an eagerly-built
    list -- review 2's own B1 fix passed a ``deadline``, but only checked it
    once per token in THIS loop, after ``tokens`` had already been fully
    materialised (including every brace spelling). An exponential
    ``{a,b}``x22 word built its full expansion before the loop -- and
    therefore the deadline check -- ever ran once. Chaining lazily means
    pulling the NEXT token (which may be where an over-cap brace word raises
    ``TooManyToEnumerateError``, itself fail-closed the same way a deadline
    breach is) only happens after THIS token has already passed the check
    below, so construction is now bounded by the very same per-token gate
    that bounds consumption.

    M-1 (n466-n24 review 4): a THIRD stream, :func:`_normalised_word_tokens`,
    adds every shell WORD with quotes/escapes/ANSI-C decoded and any
    statically-unresolvable substitution (``$VAR``, ``$(...)``, a backtick,
    ``$((...))``) collapsed to a single ``*`` -- ``_tokenise``'s crude
    delimiter split treats a quote character, `` ` ``, and ``$`` as plain
    separators, so ``cat id_rs$x`` never produces a token resembling a
    protected name at all, not even a mangled one, and ``cat id_"rs"a``
    produces three USELESS fragments instead of the one real word a shell
    would read. Lazily chained for the identical reason the brace stream is.
    An ordinary word with nothing to decode normalises back to the exact
    same text ``_tokenise`` already produced for it, so the per-token dedup
    below (keyed on token TEXT, not stream) is what keeps that overlap from
    doubling every ordinary mention.

    ``context`` (n466-n24 review 4 addendum, false-positive fold-in b) is
    forwarded to :func:`_token_mention` -- see :data:`MentionContext` for
    why a ``"content"`` scan skips the aggressive glob-shaped heuristics
    that a ``"bash"`` scan still runs.

    Review 7 follow-up (team-lead's double-scan finding): the normalised-
    word and ``file:`` URL streams below BOTH need the decoded word list
    (the second one scans each word's own text for a `file:` URL), and used
    to call :func:`shell_expansion.iter_normalised_shell_words` separately
    -- a full second decode pass over the same text. They now share ONE
    underlying generator via :func:`itertools.tee` when ``normalised_words``
    is not supplied: still lazy relative to ``_tokenise``/
    ``_brace_expansion_tokens`` above (the shared generator is never even
    created if one of those two already answers the call), but each word is
    decoded once and read by both consumers, not decoded twice.

    ``normalised_words`` (review 7 follow-up): the Bash route in
    ``secret_file_guard`` can go further still, in the common case where a
    single decode is provably safe to share with its OWN interpreter
    one-liner fallback too -- see :func:`bash_route_word_stream` for the
    safety condition. When given, both streams below read this list
    directly instead of tee-ing a fresh decode.
    """
    if not command or not patterns:
        return
    project_root = resolve_project_root()
    if cwds is not None:
        effective = cwds
    elif context == "bash":
        effective = effective_cwds(command, cwd)
    else:
        effective = ()
    # GitHub #1170: after a first `cd` that succeeds, a wildcard opens nothing of the folder
    # the command started in. A plain name is still judged from there too.
    moved = after_leading_moves(command, cwd) if whole_command and context == "bash" else None
    glob_bases = effective if moved is None else effective_cwds(moved[1], moved[0])
    stem_pairs = _pattern_literal_stems(patterns)
    tokens = _mention_token_stream(
        command,
        deadline=deadline,
        bash_tool_command=bash_tool_command,
        source_code=context == "content",
        normalised_words=normalised_words,
    )
    # GitHub #842: a glob quoted into a variable is expanded where the variable is unquoted.
    # GitHub #1160: one a program hands to its own glob is expanded by the program.
    expanded_values = ""
    if context == "bash":
        nested = _names_a_second_shell(command, whole_command=whole_command)
        run_text = strip_never_run_heredoc_bodies(command) if "<<" in command else command
        expanded_values = " ".join(
            [
                *expanded_glob_words(command, second_shell=nested),
                *program_glob_patterns(run_text),
                *_globs_of_shell_texts(run_text),
            ]
        )
    expanded_words: frozenset[str] = frozenset()
    if expanded_values:
        expanded_words = frozenset(
            _mention_token_stream(
                expanded_values,
                deadline=deadline,
                bash_tool_command=bash_tool_command,
                source_code=False,
                normalised_words=None,
            )
        )
        tokens = itertools.chain(tokens, sorted(expanded_words))
    glob_gate = _GlobExpansionGate(
        command,
        lambda view: _mention_token_stream(
            view,
            deadline=deadline,
            bash_tool_command=bash_tool_command,
            source_code=False,
            normalised_words=None,
        ),
        expanded_words,
        whole_command=whole_command,
    )
    # Own live finding (team-lead's 1 MB timing follow-up to review 3): real
    # content is full of REPEATED short tokens (log lines, minified code,
    # boilerplate) -- every one of `patterns`/`stem_pairs`/`project_root`/
    # `cwd`/`index` is fixed for the WHOLE
    # call, so the verdict for a given token text can never differ between
    # two occurrences of it in the same command. Caching by token text turns
    # a scan that redid the full DP/bracket/filesystem work for every
    # occurrence into one that pays for each DISTINCT token once.
    #
    # M-1 (n466-n24 review 4): the SAME cache doubles as the yield-dedup --
    # an ordinary word with nothing for `_normalised_word_tokens` to decode
    # is the identical string `_tokenise` already produced, so without this
    # every plain mention would be reported twice, once per stream that
    # happened to find it. `_mention_is_encrypted` (the one caller that
    # consumes every yielded mention) is a pure function of token text, so
    # collapsing repeats -- whether from stream overlap or the command
    # genuinely repeating a word -- changes no verdict it computes.
    mention_cache: dict[str, str | None] = {}
    yielded_tokens: set[str] = set()
    default_globs = _default_globs_for(command)
    dots_hidden = functools.cache(lambda: dot_names_hidden(command))
    views_only = _PROCESS_VIEW_MODE.get() is ProcessViewMode.VIEWS_ONLY

    def judge(word: str) -> str | None:
        """The pattern ``word`` mentions once the bare-dotted gate has judged it."""
        # N757: a GLOB in text a sender only prints or posts is not a mention.
        # A literal name there still is (Plan 00272 Decision 9 c).
        if (
            whole_command
            and context == "bash"
            and _is_glob_shaped(word)
            and glob_gate.is_sent_text(word)
        ):
            return None
        found = _token_mention(
            word,
            patterns,
            stem_pairs,
            project_root,
            context=context,
            expands_globs=functools.partial(glob_gate.expands, word),
            is_quoted_literal=functools.partial(glob_gate.is_quoted_literal, word),
            effective_cwds=glob_bases if _is_glob_shaped(word) else effective,
            index=index,
            default_globs=default_globs,
            dots_hidden=dots_hidden,
        )
        core = word.strip(_TOKEN_PUNCTUATION)
        # The token as an id in source: a table row or list attaches its opening
        # bracket to the quoted literal, and an id prefix ends in a dot (GitHub #969).
        literal = core.strip(_LITERAL_BRACKETS)
        # A compiler-style diagnostic label wraps the id: ``error[<tool>.<rule>]``.
        label = _DIAGNOSTIC_LABEL.fullmatch(literal)
        ident = (label.group("inner") if label else literal).rstrip(".")
        if (
            found is None
            and index is not None
            and _is_wildcard_filter_over_foreign_cwd(word, command, effective, index)
        ):
            # The index lists only the project, so it cannot say what a wildcard
            # filter reads when the real cwd lies outside it: not judged clean.
            return patterns[0]
        if (
            found is None
            and index is not None
            and glob_gate.is_quoted_literal(word)
            and _is_separate_filter_value(word, command)
        ):
            # A quoted filter value is no path for bash, but rg/grep still apply it to
            # what they find under the searched roots: judge it as the attached form.
            found = _token_mention(
                word,
                patterns,
                stem_pairs,
                project_root,
                context=context,
                effective_cwds=effective,
                index=index,
                default_globs=default_globs,
                dots_hidden=dots_hidden,
            )
            if found is not None and _is_scoped_filter_value(word, command, index, effective):
                return None
            return found
        if found is not None and (
            _is_git_search_word(word, command)
            or _is_jq_program_word(word, command)
            or _is_scoped_filter_value(word, command, index, effective)
        ):
            return None
        if (
            found is not None
            and context == "content"
            and _is_source_identifier(ident, found)
            and not _is_path_call_argument(command, literal)
            and not _names_a_present_file(
                ident, index=present_index, cwds=effective, cwd=cwd, project_root=project_root
            )
        ):
            if present_index is None and index_unavailable is not None:
                index_unavailable.append(ident)
            return None
        if (
            found is not None
            and _is_bare_dotted(core)
            and not _bare_dotted_counts(
                core,
                command,
                context=context,
                index=index,
                cwds=effective,
                cwd=cwd,
                project_root=project_root,
            )
        ):
            if names_no_file is not None:
                names_no_file.append(core)
            return None
        return found

    def judge_extglob(word: str) -> str | None:
        """The pattern extglob ``word`` reaches, through a link or past the directory cap."""
        found = _glob_link_mention(
            word, effective, patterns, project_root, default_semantics=default_globs()
        )
        if found is None:
            # GitHub #394: past the directory cap the word is resolved from every
            # directory it may meet a link in, like any other word; the ordinary
            # stream only sees the pieces the word splits into at `(`.
            found = _overflow_mention(word, effective, patterns, project_root)
        return found

    @functools.cache
    def quoted_group_words() -> dict[str | None, list[str]]:
        """The computed groups of each quoted value nothing expands (GitHub #1133).

        Keyed by the assignment as the token stream spells it; None holds those that stand
        nowhere else in the command.
        """
        if _names_a_second_shell(command, whole_command=whole_command):
            return {}
        quoted = quoted_groups(command)
        found: dict[str | None, list[str]] = {
            f"{q.name}={command[q.start : q.end]}": _extglob_words(command[q.start - 1 : q.end + 1])
            for q in quoted
        }
        shown = _without_quoted_extglob_text(command, whole_command=whole_command)
        outside = _extglob_words(_blanked(shown, [(q.start, q.end) for q in quoted]))
        inside = [word for words in found.values() for word in words if word not in outside]
        return {**found, None: inside}

    @functools.cache
    def words_beside_quoted_groups() -> frozenset[str] | None:
        """The words of the command without its quoted groups; None when it has none."""
        if _names_a_second_shell(command, whole_command=whole_command):
            return None
        quoted = quoted_groups(command, computed=False)
        if not quoted:
            return None
        beside = _blanked(command, [(q.start, q.end) for q in quoted])
        return frozenset(
            _mention_token_stream(
                beside,
                deadline=deadline,
                bash_tool_command=bash_tool_command,
                source_code=False,
                normalised_words=None,
            )
        ).union(expanded_words)

    @functools.cache
    def python_programs_with_groups() -> frozenset[str]:
        """The programs only Python reads that hold a product spelled like a group (#842)."""
        if _names_a_second_shell(command, whole_command=whole_command) or names_earlier_text(
            command
        ):
            return frozenset()
        return frozenset(program for _, _, program in _python_programs_with_groups(command))

    def names_a_protected_file(word: str) -> bool:
        """Whether what is known of the computed group ``word`` names a protected file."""
        filled = with_known_values(word, command)
        if filled is not None:
            return any(judge_extglob(each) is not None for each in filled)
        around = letters_around(word)
        return bool(around) and (
            _token_mention(
                around,
                patterns,
                stem_pairs,
                project_root,
                context=context,
                effective_cwds=effective,
                index=index,
                default_globs=default_globs,
                dots_hidden=dots_hidden,
            )
            is not None
        )

    def computed_group_doubt(words: list[str]) -> ComputedGroupError | None:
        """The warning for a finding on the groups ``words``; None when it stays a finding.

        It stays one when the text the command shows, or the letters around a group, name a
        protected file.
        """
        try:
            if any(names_a_protected_file(word) for word in words):
                return None
        except LinkUnresolvedError as exc:
            log_and_continue(
                logger, exc, reason="a group that cannot be placed stays the finding it was"
            )
            return None
        if not words:
            return None
        return ComputedGroupError(
            words[0], "a group in a quoted value holds computed text", _COMPUTED_GROUP
        )

    # GitHub #394: the first word that cannot be resolved through a link is held
    # back, so a later real match is reported by its class; it is raised (and
    # denied) only when the scan finds nothing else.
    unresolved: LinkUnresolvedError | None = None
    if context == "bash":
        # Ledger 00474 N720 item 4: judged BEFORE the token streams, whose brace
        # stream can stop at a size limit first; a `b?n` word in the ordinary
        # stream is judged before that limit, and an extglob word is too.
        extglob_words = _extglob_words(command)
        if extglob_words:
            extglob_words = _extglob_words(
                _without_quoted_extglob_text(command, whole_command=whole_command)
            )
        for word in extglob_words:
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError("secret_file_guard mention scan exceeded its deadline")
            try:
                pattern = judge_extglob(word)
            except LinkUnresolvedError as exc:
                unresolved = _graver_unresolved(unresolved, exc)
                continue
            if pattern is not None and word in quoted_group_words().get(None, ()):
                doubt = computed_group_doubt([word])
                if doubt is not None:
                    unresolved = _graver_unresolved(unresolved, doubt)
                    continue
            if pattern is not None and word not in yielded_tokens:
                yielded_tokens.add(word)
                yield (pattern, word)
    # GitHub #464: the operand of a file test (`[ -f x ]`) is a metadata check, not a read.
    # A name is exempt only when the guard's own token streams, run over the command with
    # every such operand blanked, never produce it: any other spelling of it is a read.
    without_operands = without_file_test_operands(command)
    read_elsewhere: set[str] | None = None
    if without_operands is not None:
        read_elsewhere = set(
            _mention_token_stream(
                without_operands,
                deadline=deadline,
                bash_tool_command=bash_tool_command,
                source_code=context == "content",
                normalised_words=None,
            )
        ).union(expanded_words)
    lettered, option_letters = (
        _without_option_letters(command) if context == "bash" else (command, frozenset[str]())
    )

    @functools.cache
    def words_beside_options() -> frozenset[str]:
        """The command's words without the letters of its search options."""
        words = _mention_token_stream(
            lettered,
            deadline=deadline,
            bash_tool_command=bash_tool_command,
            source_code=False,
            normalised_words=None,
        )
        return frozenset(words).union(expanded_words)

    for token in tokens:
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("secret_file_guard mention scan exceeded its deadline")
        if read_elsewhere is not None and token not in read_elsewhere:
            continue
        if token in option_letters and token not in words_beside_options():
            continue
        if token in mention_cache:
            pattern = mention_cache[token]
        else:
            try:
                pattern = judge(token)
                if pattern is not None and token in python_programs_with_groups():
                    pattern = judge(GROUP_OPENING.sub(_UNEXPANDED_GLOB_STAND_IN, token))
                if pattern is not None and _is_spaced_word(token):
                    # A quoted multi-word argument: its words are judged one by one
                    # (the ordinary stream yields them too), so one that names no
                    # file does not make the whole string a mention -- unless the
                    # whole string itself names a file that is there or indexed
                    # (Ledger 00474 N744/N760 review, blocker 1: `pr 'mid x.secret.key dle'`).
                    whole = pattern
                    pattern = next((p for p in map(judge, token.split()) if p is not None), None)
                    if pattern is None and _names_a_present_file(
                        token, index=index, cwds=effective, cwd=cwd, project_root=project_root
                    ):
                        pattern = whole
            except LinkUnresolvedError as exc:
                unresolved = _graver_unresolved(unresolved, exc)
                pattern = None
            mention_cache[token] = pattern
        if views_only and pattern != PROCESS_VIEW_PATTERN:
            continue
        if pattern not in (None, PROCESS_VIEW_PATTERN) and context == "bash":
            if not token.strip(_GROUP_OPENERS):
                # The stream cuts `x)?(b` at its parentheses; the group is judged whole.
                beside = words_beside_quoted_groups()
                if beside is not None and token not in beside:
                    continue
            # The whole assignment is a word of this stream too (GitHub #1133).
            doubt = computed_group_doubt(quoted_group_words().get(token, []))
            if doubt is not None:
                unresolved = _graver_unresolved(unresolved, doubt)
                continue
        if pattern is not None and token not in yielded_tokens:
            yielded_tokens.add(token)
            yield (pattern, token)
    if unresolved is not None:
        raise unresolved


def _graver_unresolved(
    held: LinkUnresolvedError | None, new: LinkUnresolvedError
) -> LinkUnresolvedError:
    """The unresolved word to raise once the scan ends: the first, unless only a warning.

    GitHub #958: an :class:`UnscannedWithCauseError` is allowed with an advisory,
    so a later word the guard denies takes its place rather than being lost.
    """
    if held is None or (
        isinstance(held, UnscannedWithCauseError) and not isinstance(new, UnscannedWithCauseError)
    ):
        return new
    return held


#: What ends an unquoted shell word outside an extglob group.
_WORD_BREAKS: Final[frozenset[str]] = frozenset(" \t\n;&|<>()")
#: Characters that open an extglob group when an unquoted ``(`` follows.
_EXTGLOB_OPERATORS: Final[frozenset[str]] = frozenset("?*+@!")
#: Backslash escapes bash removes inside double quotes.
_DOUBLE_QUOTE_ESCAPABLE: Final[frozenset[str]] = frozenset('"\\$`\n')


#: What gives the name ``awk`` another meaning.
_DEFINES_AWK: Final = re.compile(r"\b[gm]?awk[ \t]*\([ \t]*\)|\bfunction[ \t]+[gm]?awk\b|\balias\b")


def _quotes_close(script: str) -> bool:
    """Whether every quote of ``script`` is closed, so that what is quoted is certain."""
    closed = True
    try:
        linear_shlex.split(script)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a text whose quotes do not close stays judged as it is",
            level=logging.DEBUG,
        )
        closed = False
    return closed


def _without_quoted_extglob_text(
    command: str, *, whole_command: bool = False, is_body: bool = False
) -> str:
    """``command`` with the text operands no shell reads blanked, for the extglob scan (#1125).

    ``!(a)`` in an awk program and ``.*(b|c)`` in a grep pattern are spelled like
    extended globs, but a quoted operand reaches awk, grep or echo as written.
    Nothing is blanked where something may pick the text up again: a here-string (``awk``
    and ``grep`` print it), or ``$_``. Beside a second shell only an ``awk`` program is that
    cannot print its text, unless the command says what ``awk`` is. A heredoc body is hidden
    while operands are looked for: an apostrophe in it opens no quote. The body of a quoted
    delimiter is then read as a script of its own (``is_body``), in which only such an
    ``awk`` program is blanked; every other body is left as it is, so it stays judged.
    """
    if "<<<" in command or names_earlier_text(command):
        return command
    second_shell = is_body or _names_a_second_shell(command, whole_command=whole_command)
    defines_awk = _DEFINES_AWK.search(command) is not None
    if second_shell and defines_awk:
        return command
    scan = scan_heredocs(command)
    if scan.stopped_at is not None:
        return command
    shown = list(command)
    for heredoc in scan.heredocs:
        start, end = heredoc.body_start, heredoc.closer_end
        shown[start:end] = _UNEXPANDED_GLOB_STAND_IN * (end - start)
    out = list(command)
    for start, end in _text_operand_spans(
        "".join(shown), 0, 0, never_reread=True, silent_only=second_shell
    ):
        out[start:end] = _UNEXPANDED_GLOB_STAND_IN * (end - start)
    if not is_body and not defines_awk:
        for heredoc in scan.heredocs:
            start, end = heredoc.body_start, heredoc.closer_start
            body = command[start:end]
            if heredoc.terminated and heredoc.operator.quoted and _quotes_close(body):
                out[start:end] = _without_quoted_extglob_text(body, is_body=True)
    if second_shell:
        return "".join(out)
    for offset in literal_group_offsets(command, whole_command=whole_command):
        out[offset] = _UNEXPANDED_GLOB_STAND_IN
    for offset, word, _ in _python_programs_with_groups("".join(shown)):
        for opening in GROUP_OPENING.finditer(word):
            out[offset + opening.start()] = _UNEXPANDED_GLOB_STAND_IN
    return "".join(out)


#: The interpreter of a ``python3 -c`` program, bare or with a path before it.
_PYTHON_HEAD: Final = re.compile(r"(?:.*/)?python[0-9.]*")
#: The options of ``python`` that take the next word as their value.
_PYTHON_VALUE_OPTIONS: Final = frozenset({"-W", "-X"})
_DASH_C: Final = "-c"


def _python_programs_with_groups(text: str) -> Iterator[tuple[int, str, str]]:
    """``(offset, quoted word, program)`` of each ``python -c`` program whose ``*(`` is all code.

    ``100*(d[1])`` is a product there, not bash's ``*( )`` (GitHub #842).
    """
    if _DASH_C not in text or "python" not in text or GROUP_OPENING.search(text) is None:
        return
    regions = [(0, len(text))]
    try:
        regions.extend(substitution_inner_spans(text))
    except UnplaceableSubstitutionError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a program inside a substitution that cannot be placed stays judged as shell text",
            level=logging.DEBUG,
        )
    for region_start, region_end in regions:
        in_python = False
        program_next = value_next = False
        for start, end in shell_word_spans(text[region_start:region_end]):
            begin, finish = region_start + start, region_start + end
            word = text[begin:finish]
            if program_next:
                program = _program_with_code_groups(word)
                if program is not None:
                    yield begin, word, program
                in_python = program_next = False
            elif value_next:
                value_next = False
            elif _PYTHON_HEAD.fullmatch(word):
                in_python = True
            elif in_python:
                program_next = word == _DASH_C
                value_next = word in _PYTHON_VALUE_OPTIONS
                in_python = word.startswith("-")


def _program_with_code_groups(word: str) -> str | None:
    """The program of the quoted ``word`` when it holds a ``*(`` and each is Python's own code."""
    # Bash expands a variable inside double quotes, so that program is not shown whole.
    if not _is_literal_quoted_word(word) or "$" in mask_quoted(word, keep_double=True):
        return None
    try:
        parts = linear_shlex.split(word)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a word whose quotes do not close is no program, so it stays judged",
            level=logging.DEBUG,
        )
        parts = []
    if len(parts) != 1 or GROUP_OPENING.search(parts[0]) is None:
        return None
    return parts[0] if groups_are_code(parts[0]) else None


#: The characters before the parenthesis of an extglob group.
_GROUP_OPENERS: Final = "?*+@!"
#: Why a computed group in a quoted value was not judged (GitHub #1133).
_COMPUTED_GROUP: Final = "the text of the group is only known when it runs"


def _blanked(text: str, spans: Iterable[tuple[int, int]]) -> str:
    """``text`` with each of ``spans`` replaced by a character no glob holds."""
    out = list(text)
    for start, end in spans:
        out[start:end] = _UNEXPANDED_GLOB_STAND_IN * (end - start)
    return "".join(out)


def _extglob_words(command: str) -> list[str]:
    """Each word of ``command`` holding an extglob group, dequoted (Ledger 00474 N710, N716).

    Bash reads ``kit/@(bin|zz)/late`` as one word once ``extglob`` is on; the
    ordinary stream splits it at ``(`` and ``|``. The word is taken whole, as
    bash splits it: a quote or escape earlier in it, a quoted alternative and a
    nested group stay inside, and quotes are removed. Every quoted string and
    command substitution is read again as a command of its own (a ``bash -c``
    or ``eval`` body), since the guard cannot tell which one a shell runs. An
    opener whose group never closes (a comment, a heredoc line) is read as a
    literal and the scan goes on, so a later word is still taken.

    The scan is linear in each text it reads. Rereading nested bodies is
    bounded at :data:`EXTGLOB_SCAN_DEPTH` times the command's length; past
    that it raises :class:`IncompleteScanError`, which the guard denies.
    """
    if "(" not in command:
        return []
    found: dict[str, None] = {}
    pending = [command]
    budget = len(command) * EXTGLOB_SCAN_DEPTH
    scanned = 0
    for text in pending:  # bodies are appended while iterating; each is shorter than its text
        scanned += len(text)
        if scanned > budget:
            raise IncompleteScanError("the extglob scan of nested quoted bodies passed its bound")
        for word in _scan_extglob_words(text, pending):
            found[word] = None
    return list(found)


#: How many times over its own length a command's nested bodies may be reread for extglob words.
EXTGLOB_SCAN_DEPTH: int = 16


def _scan_extglob_words(text: str, bodies: list[str]) -> list[str]:
    """The dequoted extglob words of ``text``; each quoted or substituted body holding ``(`` goes to ``bodies``."""
    quotes = _DoubleQuotes(text)
    closes = _paren_closes(text, quotes)
    words: list[str] = []
    current: list[str] = []
    grouped = False
    quoted_pieces = 0
    index = 0
    while index <= len(text):
        char = text[index] if index < len(text) else " "
        if char in _WORD_BREAKS:
            if grouped and current:
                words.append("".join(current))
            if quoted_pieces > 1 and "(" in "".join(current):
                # `'a'"'"'b'` is ONE word: a `bash -c` body is the pieces joined,
                # not each piece alone, so a group can span a quote seam.
                bodies.append("".join(current))
            current, grouped, quoted_pieces = [], False, 0
            index += 1
            continue
        end = closes.get(index + 1) if char in _EXTGLOB_OPERATORS else None
        if end is not None:
            current.append(_dequoted(text, index, end))
            grouped = True
            index = end
            continue
        piece, body, index = _word_piece(text, index, closes, quotes)
        current.append(piece)
        if body is not None:
            quoted_pieces += 1
            if "(" in body:
                bodies.append(body)
    return words


#: How many strings of one text may fail to be placed before the rest are read simply.
_UNPLACED_QUOTES: Final = 8


class _DoubleQuotes:
    """Where each double-quoted string of ``text`` closes, each looked for once.

    Quotes inside a substitution pair on their own (GitHub #1125). A string that cannot be
    placed that way ends at the next quote, and past :data:`_UNPLACED_QUOTES` of them every
    other does, so the scan stays linear.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        self._ends: dict[int, int] = {}
        self._unplaced = 0

    def end(self, index: int) -> int:
        """Index of the quote closing the string that opens at ``index``."""
        known = self._ends.get(index)
        if known is None:
            known = self._ends[index] = self._find(index)
        return known

    def _find(self, index: int) -> int:
        end = _quote_end(self._text, index + 1, '"', escapes=True)
        if self._unplaced >= _UNPLACED_QUOTES or self._text.find("$(", index, end) == -1:
            return end
        try:
            end = double_quoted_end(self._text, index)
        except UnplaceableSubstitutionError as exc:
            self._unplaced += 1
            log_and_continue(
                logger,
                exc,
                reason="a string whose substitution cannot be placed ends at the next quote",
                level=logging.DEBUG,
            )
        return end


def _paren_closes(text: str, quotes: _DoubleQuotes) -> dict[int, int]:
    """For each ``(`` of ``text`` that closes, the index just past its ``)``; quotes honoured.

    One pass, so finding every group of a text costs no more than reading it.
    """
    closes: dict[int, int] = {}
    opened: list[int] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            index = quotes.end(index) + 1
            continue
        if char in "'`":
            index = _quote_end(text, index + 1, char, escapes=char != "'") + 1
            continue
        if char == "(":
            opened.append(index)
        elif char == ")" and opened:
            closes[opened.pop()] = index + 1
        index += 1
    return closes


def _word_piece(
    text: str, index: int, closes: dict[int, int], quotes: _DoubleQuotes
) -> tuple[str, str | None, int]:
    """The dequoted piece of a word starting at ``text[index]``, any body it quotes, and where it ends."""
    char = text[index]
    if char == "\\":
        return text[index + 1 : index + 2], None, index + 2
    if char == "'" or text.startswith("$'", index):
        start = text.index("'", index) + 1
        close = _quote_end(text, start, "'", escapes=char == "$")
        body = text[start:close]
        return body, body, close + 1
    if char == '"':
        close = quotes.end(index)
        body = _double_quoted(text[index + 1 : close])
        return body, body, close + 1
    if char == "`":
        close = _quote_end(text, index + 1, "`", escapes=True) + 1
        return text[index:close], text[index + 1 : close - 1], close
    if text.startswith("$(", index):
        close = closes.get(index + 1, len(text))
        return text[index:close], text[index + 2 : close - 1], close
    return char, None, index + 1


def _quote_end(text: str, start: int, quote: str, *, escapes: bool) -> int:
    """Index of the ``quote`` closing a string opened before ``start``; the end when none does."""
    index = start
    while index < len(text):
        if escapes and text[index] == "\\":
            index += 2
            continue
        if text[index] == quote:
            return index
        index += 1
    return len(text)


def _double_quoted(raw: str) -> str:
    """The text a double-quoted string ``raw`` holds once bash removes its escapes."""
    out: list[str] = []
    index = 0
    while index < len(raw):
        if raw[index] == "\\" and raw[index + 1 : index + 2] in _DOUBLE_QUOTE_ESCAPABLE:
            out.append(raw[index + 1])
            index += 2
            continue
        out.append(raw[index])
        index += 1
    return "".join(out)


#: A literal character the glob scanners would otherwise read as syntax: it is
#: written with a backslash in a group's canonical form.
_STRUCTURAL_LITERALS: Final[frozenset[str]] = frozenset("\\()|[]'\"$`")
#: Written for text the tokeniser does not model (an expansion, an unbalanced
#: quote); a literal ``$`` is ``\$``, so a bare one always means "unknown".
_UNMODELLED: Final[str] = "$"
_DOUBLE_QUOTE_ESCAPES: Final[str] = '$`"\\\n'


def _canonical_group(raw: str) -> str:
    """The raw text of an extglob group in canonical form: one tokeniser pass.

    Each character is either syntax (written as is) or literal (written with
    a backslash when it is one the glob scanners read as syntax), so every
    later scan skips ``\\c`` and nothing else decides what a paren or a ``|``
    is. Models unquoted text and backslash escapes, ``'...'``, ``$'...'`` (a
    body with a backslash is unmodelled) and ``"..."`` (where only ``\\$``,
    ``\\```, ``\\"``, ``\\\\`` and backslash-newline are escapes). An expansion
    (``$``, a backtick) or an unbalanced quote is written as
    :data:`_UNMODELLED`, which widens the component to any name.
    """
    out: list[str] = []

    def literal(char: str) -> None:
        out.append("\\" + char if char in _STRUCTURAL_LITERALS else char)

    index = 0
    while index < len(raw):
        char = raw[index]
        if char == "\\":
            if raw[index + 1 : index + 2] != "\n":
                literal(raw[index + 1 : index + 2] or "\\")
            index += 2
        elif char == "'":
            end = raw.find("'", index + 1)
            if end == -1:
                out.append(_UNMODELLED)
                break
            for inner in raw[index + 1 : end]:
                literal(inner)
            index = end + 1
        elif char == '"':
            index += 1
            while index < len(raw) and raw[index] != '"':
                if raw[index] in "$`":
                    out.append(_UNMODELLED)
                elif raw[index] == "\\" and raw[index + 1 : index + 2] in tuple(
                    _DOUBLE_QUOTE_ESCAPES
                ):
                    if raw[index + 1] != "\n":
                        literal(raw[index + 1])
                    index += 1
                else:
                    literal(raw[index])
                index += 1
            if index >= len(raw):
                out.append(_UNMODELLED)
            index += 1
        elif raw.startswith("$'", index):
            end = raw.find("'", index + 2)
            body = raw[index + 2 : end]
            if end == -1:
                out.append(_UNMODELLED)
                break
            if "\\" in body:
                out.append(_UNMODELLED)
            else:
                for inner in body:
                    literal(inner)
            index = end + 1
        elif char in "$`":
            out.append(_UNMODELLED)
            index += 1
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _dequoted(text: str, start: int, end: int) -> str:
    """The extglob group ``text[start:end]`` in canonical form (see :func:`_canonical_group`)."""
    return _canonical_group(text[start:end])


def _with_option_value_forms(tokens: Iterable[str]) -> Iterator[str]:
    """Each token, then the path it may carry after a leading ``@`` (``curl -d
    @FILE``) or a short option's attached value (``-fFILE``, ``-e@FILE``).

    Plan 00483 owner ruling A4 (N229): only these two prefixes, no parser.
    A form is yielded only when stripping changed the token.
    """
    for token in tokens:
        yield token
        value = token
        if len(value) > 2 and value[0] == "-" and value[1] != "-":
            value = value[2:]
            yield value
        if value.startswith("@") and len(value) > 1:
            yield value[1:]


#: A short option word of two or more letters: ``-nl``, or ``-fFILE``.
_OPTION_LETTERS: Final[re.Pattern[str]] = re.compile(
    r"(?<!\S)-(?P<first>[A-Za-z0-9])(?P<rest>[A-Za-z0-9]+)(?![^\s;|&)])"
)
#: The longest text before an option word that is read for its command.
_OPTION_HEAD_LIMIT: Final = 4096


def _without_option_letters(command: str) -> tuple[str, frozenset[str]]:
    """``command`` with each search option word cut to its first letter, and the letters cut.

    Only a word of ``grep`` and its kin, or of ``git grep``, in which no letter takes a value:
    ``l`` in ``grep -nl`` is an option, in ``grep -fl`` a file.
    """
    pieces: list[str] = []
    letters: set[str] = set()
    copied_to = 0
    for option in _OPTION_LETTERS.finditer(command):
        letters_of_word = option["first"] + option["rest"]
        if _all_letters_are_flags(command, option.start(), letters_of_word):
            pieces.append(command[copied_to : option.start("rest")])
            copied_to = option.end("rest")
            letters.add(option["rest"])
    pieces.append(command[copied_to:])
    return "".join(pieces), frozenset(letters)


#: A file of patterns given behind other letters of one option word: ``-nfFILE``.
_PATTERN_FILE_BEHIND_LETTERS: Final[re.Pattern[str]] = re.compile(
    r"(?<!\S)['\"\\]?-(?P<letters>[A-Za-eg-z0-9'\"\\]+)f(?P<file>[^\s;|&()<>]+)"
)
#: What ``find`` runs on the files it finds begins behind one of these.
_FIND_RUNS: Final[re.Pattern[str]] = re.compile(r"(?<!\S)-(?:exec|ok)(?:dir)?\s+")
_QUOTING: Final = str.maketrans("", "", "'\"\\")


def _pattern_files_behind_letters(command: str) -> Iterator[str]:
    """The file of each ``-nfFILE`` that a search command of ``command`` is given."""
    for option in _PATTERN_FILE_BEHIND_LETTERS.finditer(command):
        letters = option["letters"].translate(_QUOTING)
        if _all_letters_are_flags(command, option.start(), letters, run_by_find=True):
            yield option["file"].translate(_QUOTING)


def _all_letters_are_flags(
    command: str, start: int, letters: str, *, run_by_find: bool = False
) -> bool:
    """Whether the option word at ``start`` is a search command's, and no letter takes a value.

    With ``run_by_find`` the search may also be the command of a ``find``.
    """
    segment_start, quote_index = _shell_state_at(command, start)
    if quote_index is not None or start - segment_start > _OPTION_HEAD_LIMIT:
        return False
    before = command[segment_start:start]
    segment = _outside_substitutions(command, segment_start, before)
    chain = segment_command_chain(segment) if segment is not None else None
    if run_by_find and segment is not None and chain and chain[-1].endswith(_FIND_HEAD):
        segment = _FIND_RUNS.split(segment)[-1]
        chain = segment_command_chain(segment)
    if segment is None or not chain:
        return False
    name = chain[-1].rsplit("/", 1)[-1]
    if name == _GIT_HEAD:
        try:
            found = _git_subcommand_after(linear_shlex.split(segment))
        except ValueError:
            return False
        if found is None or found[1] != "grep":
            return False
    elif name not in _PATTERN_FIRST_COMMANDS:
        return False
    grammar = grammar_for(name, git_grep=name == _GIT_HEAD)
    return all(grammar.short(letter) is Arity.FLAG for letter in letters)


def _mention_token_stream(
    command: str,
    *,
    deadline: float | None,
    bash_tool_command: bool,
    source_code: bool,
    normalised_words: list[str] | None,
) -> Iterator[str]:
    """The five lazily chained token streams :func:`iter_protected_mentions`
    judges: the crude tokenisation, every raw brace word, every decoded shell
    word, every ``file:`` URL path, and every pattern file behind option
    letters. See that function for why each exists
    and why none is built ahead of the loop that consumes it."""
    # The import-module-path exemption is applied ONCE, up front, and every
    # stream reads the same stripped text -- an import statement's dotted
    # module path is not a filesystem path regardless of which stream would
    # otherwise re-discover it (M-1, n466-n24 review 4: the brace and
    # normalised-word streams read raw `command` before this fix, so an
    # `import <name>` line naming a protected stem in its own module path
    # was exempted for `_tokenise` only, and still flagged by the other two).
    import_stripped = _without_import_module_paths(command)
    words_for_normalised_stream: Iterable[str]
    words_for_file_url_stream: Iterable[str]
    if normalised_words is not None:
        words_for_normalised_stream = normalised_words
        words_for_file_url_stream = normalised_words
    else:
        words_for_normalised_stream, words_for_file_url_stream = itertools.tee(
            shell_expansion.iter_normalised_shell_words(import_stripped, deadline=deadline)
        )
    return itertools.chain(
        _with_option_value_forms(_tokenise(_without_parameter_lead_text(import_stripped))),
        _brace_expansion_tokens(
            _without_parameter_lead_text(command),
            bash_tool_command=bash_tool_command,
            source_code=source_code,
        ),
        _normalised_word_tokens(
            import_stripped, deadline=deadline, words=words_for_normalised_stream
        ),
        _file_url_path_tokens(import_stripped, deadline=deadline, words=words_for_file_url_stream),
        _pattern_files_behind_letters(command) if bash_tool_command else (),
    )


def _brace_expansion_tokens(
    command: str, *, bash_tool_command: bool = False, source_code: bool = False
) -> Iterator[str]:
    """Lazily yield every concrete spelling of every raw brace-expansion word
    in ``command`` (B1-R3, Plan 00466 review 3).

    One word at a time, via the shared bounded primitives in
    ``utils/shell_expansion`` -- word discovery (:func:`shell_expansion.
    iter_brace_words`) is itself bounded and non-backtracking, and each
    word's own expansion (:func:`shell_expansion.expand_braces`) is capped
    on total spellings AND recursion depth, raising ``TooManyToEnumerateError``
    (a plain ``Exception``, caught the same way ``TimeoutError`` already is
    by ``secret_file_guard``'s fail-closed wrapper) rather than ever
    materialising an exponential blow-up. Superseded this module's own prior
    ``_expand_braces``/``_brace_expanded_tokens`` -- see
    ``iter_protected_mentions``'s docstring for why this must also be LAZY,
    not just capped.

    Each concrete spelling is then quote/escape-normalised (n466-n24 review
    4, M-1): a brace ALTERNATIVE can itself carry a quote (``{'a',x}``), so
    a shell reads ``id_rs{'a',x}`` as EITHER ``id_rsa`` or ``id_rsx`` -- the
    quote strips only once the alternative is chosen, not from the group
    template beforehand. Run over the EXPANDED spelling, matching that
    order.

    Plan 00466 N101: when ``bash_tool_command`` is set, the brace words come
    from :func:`shell_expansion.brace_expansion_view`, which neutralises the
    CODE braces (dict and set displays, comprehensions, f-string fields) of
    a standalone `python3` program no shell reads the output of -- text no
    shell expands, whose enumeration modelled nothing and failed the guard
    closed on ordinary Python programs. Every string literal and comment of
    that program is enumerated on its own, with the same caps, and so is
    every brace word not wholly inside one. Everything else is enumerated
    exactly as before, caps and fail-closed included.

    Plan 00466 N107: each source's words are also found by
    :func:`shell_expansion.iter_shell_brace_words`, which splits them as
    bash does, so a group holding quoted whitespace reaches the expander
    whole; and :func:`shell_expansion.expand_braces` reads a quoted or
    escaped brace or comma as text, as bash does.

    Only a caller judging the Bash tool's own, whole command line sets it
    (the guard's Bash route, payload capture): the view's safety argument
    is that the line's top-level stdout reaches the model, not a shell. An
    authored script, Makefile recipe or CI step (``context="bash"`` on the
    Write/Edit route), a segment of a command, and ``"content"`` are all
    enumerated whole, as on main (round 3, D-RULE B2): a script's output
    goes to whoever runs it later.

    ``command`` is the RAW command: the view parses the Python program
    itself, which deleting import module paths would break (`import `
    alone does not parse). The deletion is applied to the view's text
    instead, which neutralising braces never touches.

    ``source_code`` marks authored source in a non-shell language (the
    ``"content"`` scan, ledger 00466 N238). No shell reads that text, so
    where it parses as Python only its string literals and comments are
    enumerated (:func:`shell_expansion.python_string_literals`), which is
    all a shell can be handed from it: a dict or set display in code is not
    a brace group, however many commas it holds. Text that does not parse
    as Python is enumerated whole.
    """
    literals = shell_expansion.python_string_literals(command) if source_code else None
    if bash_tool_command:
        view = shell_expansion.brace_expansion_view(command)
        sources: tuple[str, ...] = (_without_import_module_paths(view.text), *view.literals)
        code_words = view.code_words
        code_shell_words = view.shell_words
    elif literals is not None:
        sources = literals
        code_words = ()
        code_shell_words = ()
    else:
        sources = (_without_import_module_paths(command),)
        code_words = ()
        code_shell_words = ()
    for word in itertools.chain(
        *(shell_expansion.iter_brace_words(source) for source in sources), code_words
    ):
        for spelling in shell_expansion.expand_braces(word):
            yield shell_expansion.normalise_word(spelling)
    for word in itertools.chain(
        *(shell_expansion.iter_shell_brace_words(source) for source in sources), code_shell_words
    ):
        yield from shell_expansion.shell_word_spellings(word)


def _normalised_word_tokens(
    command: str, *, deadline: float | None = None, words: Iterable[str] | None = None
) -> Iterator[str]:
    """Lazily yield every shell WORD in ``command``, quote/escape/ANSI-C
    decoded, with any statically-unresolvable substitution collapsed to a
    single ``*`` (n466-n24 review 4, M-1).

    A thin pass-through to :func:`shell_expansion.iter_normalised_shell_words`
    -- the bounded, non-backtracking word scanner lives there so it stays
    the one place shared with any other caller that needs the same class of
    normalisation, the same reason brace expansion and the recursive glob
    walk live there. A resulting word that now carries a ``*`` (from an
    unresolved ``$VAR``/``$(...)``/backtick/``$((...))``) is not treated
    specially here -- it reaches :func:`_token_mention` exactly like any
    other glob-shaped token, where the EXISTING interior-wildcard DP
    intersection (:func:`_globs_can_intersect`) decides whether it could
    reach a protected path, denying only when a match is genuinely
    possible.

    ``deadline`` (review 7 follow-up) is forwarded straight through -- flat
    word decoding is no longer bounded by a word COUNT (that capped
    ordinary large content, not just adversarial input), so THIS deadline,
    the same one ``iter_protected_mentions`` already checks per token, is
    now the only volume backstop for this stream too.

    ``words`` (review 7 follow-up, team-lead's double-scan finding): when
    given, yields THIS pre-decoded stream instead of calling
    :func:`shell_expansion.iter_normalised_shell_words` again --
    ``iter_protected_mentions`` passes one branch of an
    :func:`itertools.tee` split shared with :func:`_file_url_path_tokens`,
    so the underlying decode runs once for both streams.
    """
    if words is not None:
        yield from words
        return
    yield from shell_expansion.iter_normalised_shell_words(command, deadline=deadline)


#: `file:///path`, `file://localhost/path`, or the rarer single-slash
#: `file:/path` -- the scheme and an optional empty/`localhost` host are
#: consumed, leaving the absolute filesystem path as the capture group.
#: `\b` anchors the scheme so an unrelated word ending in "...file:" (rare,
#: but cheap to exclude) does not false-trigger. Case-INSENSITIVE (review 7
#: MAJOR-4): URL schemes are case-insensitive per RFC 3986, and curl itself
#: accepts `FILE://`/`File://` exactly like `file://` -- the review-6 fix
#: only matched the lowercase spelling.
_FILE_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"\bfile:(?:/{2})?(?:localhost)?(/[^\s'\"<>|;&)]*)", re.IGNORECASE
)


def _file_url_path_tokens(
    command: str, *, deadline: float | None = None, words: Iterable[str] | None = None
) -> Iterator[str]:
    """Lazily yield the percent-decoded filesystem PATH named by every
    ``file:`` URL in ``command`` (review 7: guard-defects review 6's own
    probe found `curl -s file:///root/.ssh/id_r%73a` invisible to every
    other stream -- a real, literal local-file READ route, in a DIFFERENT
    spelling than a plain bash token, reachable from `curl`, `wget`, a
    Python ``urllib`` one-liner, ``git clone file://...``, or anything else
    that accepts a URL argument).

    Percent-decoding (``urllib.parse.unquote``) happens BEFORE the result is
    handed to :func:`_token_mention`, so ``id_r%73a`` is judged as the
    literal path ``id_rsa`` it names, exactly like any other path mention --
    no separate matching logic, just a different way to PRODUCE a candidate
    token.

    Run over TWO sources (review 7 MAJOR-4): ``command``'s raw text, and
    every word :func:`shell_expansion.iter_normalised_shell_words` produces
    after quote removal -- a URL split by shell quoting
    (``curl 'file:///root/.ssh/id_r'%73a``, ``curl file:///root/.ssh/id_r
    "%73"a``) never appears as one contiguous ``file:...`` span in the raw
    text at all; only the DECODED word (quotes stripped, adjacent pieces
    concatenated into one shell word) reassembles it. The raw-text pass
    stays first so an ordinary, unquoted URL costs nothing beyond the
    existing regex scan.

    ``words`` (review 7 follow-up, team-lead's double-scan finding): when
    given, the second pass reads THIS pre-decoded stream instead of calling
    :func:`shell_expansion.iter_normalised_shell_words` again --
    ``iter_protected_mentions`` passes the other branch of the same
    :func:`itertools.tee` split fed to :func:`_normalised_word_tokens`.
    """
    for match in _FILE_URL_RE.finditer(command):
        yield urllib.parse.unquote(match.group(1))
    word_stream = (
        words
        if words is not None
        else shell_expansion.iter_normalised_shell_words(command, deadline=deadline)
    )
    for word in word_stream:
        for match in _FILE_URL_RE.finditer(word):
            yield urllib.parse.unquote(match.group(1))


def _token_mention(
    token: str,
    patterns: tuple[str, ...],
    stem_pairs: list[tuple[str, str]],
    project_root: str | None,
    *,
    context: MentionContext = "bash",
    realpath_cache: dict[str, tuple[str, ...]] | None = None,
    expands_globs: Callable[[], bool] = lambda: True,
    effective_cwds: tuple[str, ...] = (),
    is_quoted_literal: Callable[[], bool] = lambda: False,
    index: "ProtectedFileIndex | None" = None,
    default_globs: Callable[[], bool] = lambda: False,
    dots_hidden: Callable[[], bool] = lambda: False,
) -> str | None:
    """:func:`_token_mention_judged`, with a process-view word judged by the active mode.

    Under :attr:`ProcessViewMode.REFUSE` the refusal propagates. Otherwise the
    word is a mention carrying :data:`PROCESS_VIEW_PATTERN`, or, under
    ``NAMES_ONLY``, names nothing.
    """
    mode = _PROCESS_VIEW_MODE.get()
    try:
        return _token_mention_judged(
            token,
            patterns,
            stem_pairs,
            project_root,
            context=context,
            realpath_cache=realpath_cache,
            expands_globs=expands_globs,
            effective_cwds=effective_cwds,
            is_quoted_literal=is_quoted_literal,
            index=index,
            default_globs=default_globs,
            dots_hidden=dots_hidden,
        )
    except ProcessViewRefusedError:
        if mode is ProcessViewMode.REFUSE:
            raise
        return None if mode is ProcessViewMode.NAMES_ONLY else PROCESS_VIEW_PATTERN


def _token_mention_judged(
    token: str,
    patterns: tuple[str, ...],
    stem_pairs: list[tuple[str, str]],
    project_root: str | None,
    *,
    context: MentionContext = "bash",
    realpath_cache: dict[str, tuple[str, ...]] | None = None,
    expands_globs: Callable[[], bool] = lambda: True,
    effective_cwds: tuple[str, ...] = (),
    is_quoted_literal: Callable[[], bool] = lambda: False,
    index: "ProtectedFileIndex | None" = None,
    default_globs: Callable[[], bool] = lambda: False,
    dots_hidden: Callable[[], bool] = lambda: False,
) -> str | None:
    """The first protected glob ``token`` names (or could glob-expand to), else None.

    ``default_globs`` answers whether the shell expands by bash's defaults
    (:func:`shell_snapshot.default_glob_semantics`); it is asked only when an
    index lookup is about to be made. ``dots_hidden`` answers whether a
    wildcard skips dot names (:func:`shell_snapshot.dot_names_hidden`).

    ``effective_cwds`` (:func:`effective_cwds`) are the directories a relative
    ``token`` may be read from: a directory or absolute-path pattern is matched
    against the path the word reaches there too, not only as spelled, and a
    glob-shaped token is matched against ``index`` (the protected files that
    exist) from each of them.

    ``expands_globs`` answers, only when ``token`` is glob-shaped, whether the
    word can be glob-expanded at all (:class:`_GlobExpansionGate`). ``False``
    leaves the literal check as the only judge of the token.

    ``context`` (n466-n24 review 4 addendum, false-positive fold-in b) --
    see :data:`MentionContext`. The LITERAL check just below (an exact/glob-
    pattern comparison of the raw token and its bracket-expansions against
    every configured pattern) runs unconditionally in both contexts; only
    the AGGRESSIVE glob-shaped heuristics further down -- edge-overlap
    fnmatch, the full DP intersection, and the both-edges residue/FS-truth
    routes -- are skipped for ``"content"``. A live example that must stay
    ALLOWED for content: the Python unpacking-plus-subscript shape
    ``*words[subcommand_index`` (from a real list literal
    ``[*words[:subcommand_index], ...]``) is glob-shaped by the crude
    tokeniser's own delimiter split, but it names no real path and a shell
    will never expand it -- it is not a Bash word at all.

    ``realpath_cache`` (review 7 follow-up, team-lead's memoisation cut):
    an optional dict, LOCAL to one caller's scan (never module-level --
    per-request state on a shared object is exactly what N23 forbids),
    memoising the ``os.path.realpath`` syscall the symlink-alias check
    below makes. ``iter_protected_mentions`` already dedups repeated
    TOKENS before ever reaching this function (its own ``mention_cache``),
    so this only helps a caller that invokes ``_token_mention`` directly,
    outside that loop, for a genuinely repeated token (e.g.
    ``is_grep_pattern_only_mention`` checking several file-target words).
    ``None`` (the default) skips the cache entirely -- identical behaviour
    to before this parameter existed.
    """
    for raw_form in _normalised_token_forms(token):
        # A token whose bracket expressions are all finite denotes exactly
        # the set of its expansions, so that set -- not the bracketed
        # spelling -- is what the glob heuristics must judge (Plan 00356).
        expansions = _expand_bracket_expressions(raw_form)
        # The UNEXPANDED spelling still faces the LITERAL check: a shell
        # passes an unmatched glob through verbatim, so a file literally
        # named `x[0].secret` is reachable under that exact name. This is
        # the "literal matcher" content scanning relies on exclusively.
        literal_forms = [raw_form] if expansions == [raw_form] else [raw_form, *expansions]
        for form in literal_forms:
            matched = first_matching_glob(form, patterns, project_root=project_root)
            if matched is not None:
                return matched
            anchor_cwds = (
                _screened_cwds(form, effective_cwds, patterns) if context == "bash" else ()
            )
            for anchored in _anchored_spellings(form, anchor_cwds):
                matched = first_matching_glob(anchored, patterns, project_root=project_root)
                if matched is not None:
                    return matched
        if context != "bash":
            continue
        matched = _case_blind_expansion_mention(
            raw_form, expansions, patterns, project_root, default_globs, expands_globs
        )
        if matched is not None:
            return matched
        # Everything below judges a word bash would glob-expand. Text that a
        # pure text consumer takes quoted is literal to bash, so it is only
        # ever matched by the literal check above (ledger 00474 N269).
        if any(_is_glob_shaped(form) for form in (raw_form, *expansions)) and not expands_globs():
            continue
        for form in expansions:
            if not _is_glob_shaped(form):
                continue
            basename = form.rsplit("/", maxsplit=1)[-1]
            residue = _token_literal_residue(basename)
            # Ledger 00474 N720 item 2: the bracket-aware residue is a second
            # candidate, never a replacement, so no word judged before is lost.
            residues = tuple(dict.fromkeys((residue, _class_aware_literal_residue(basename))))
            if not any(residues):
                continue
            # Where the token's wildcard sits decides which overlap
            # direction is a plausible truncation (see the helper).
            has_leading_wildcard = _has_leading_wildcard(basename)
            has_trailing_wildcard = _has_trailing_wildcard(basename)
            for stem, pattern in stem_pairs:
                stem_basename = stem.rsplit("/", maxsplit=1)[-1]
                # Original fnmatch check (v3.55.0 release code review): a
                # POSIX character class is a regex, not a path glob —
                # fnmatch('vault_pass', '[A-Za-z]*') is True, so without
                # the residue gate every stem matched any bracketed
                # token. The token must share literal text with the stem
                # (residue is a substring of the stem) before its fnmatch
                # result counts. This only catches a token whose residue
                # is a PREFIX-compatible spelling of an anchored-start
                # stem (e.g. ".vault-p*" vs stem ".vault-pass").
                #
                # Plan 00284 live dogfooding find: a residue below
                # ``_MIN_GLOB_OVERLAP_CHARS`` is too generic to trust —
                # a bare ``.`` (the residue of a ``.*?`` regex
                # quantifier token, isolated whenever it sits between
                # ``<``/``>`` delimiters) is a substring of every
                # dot-leading stem, and used raw as the fnmatch pattern
                # it absorbs the rest via its own ``*``/``?``. Reusing
                # the overlap check's threshold here (not a separate
                # constant) because both gates encode the identical
                # concept: how many literal characters are needed
                # before a partial glob match is trusted as a genuine
                # truncation rather than coincidence.
                # Gated on both-edges-wildcard via the NEAR-TOTAL-MATCH
                # test, not a flat exclusion (Plan 00311 follow-up to
                # Plan 00306): with a wildcard on BOTH sides,
                # `fnmatch(stem, basename)` succeeds whenever the residue
                # occurs ANYWHERE inside the stem, not just as a real
                # prefix/suffix truncation -- an ordinary "*word*"
                # contains-glob (or prose emphasis) coincidentally
                # matching a stem that merely contains that substring
                # elsewhere (e.g. ``*word*`` against ``.vault-password``,
                # which ends "...s-s-w-o-r-d") is not evidence of a real
                # protected filename. But a both-edges token whose residue
                # effectively SPELLS the stem (``*zzz-passwd*`` against a
                # ``*.zzz-passwd`` stem) really does glob-expand to the
                # protected file and must still deny -- see
                # ``_both_edges_residue_is_near_total_stem_match``.
                # Ledger 00474 N716: case-blind unless bash's defaults (no nocaseglob) are certain.
                if any(
                    len(candidate) >= _MIN_GLOB_OVERLAP_CHARS
                    and _residue_in_stem(candidate, stem_basename, default_globs)
                    and (
                        not (has_leading_wildcard and has_trailing_wildcard)
                        or _both_edges_residue_is_near_total_stem_match(candidate, stem_basename)
                    )
                    and _component_spells(basename, stem_basename, ignore_case=not default_globs())
                    for candidate in residues
                ):
                    return pattern
                # Plan 00272 gap fix (G2), GATED to leading-wildcard
                # patterns only (over-blocking regression fix, same
                # plan): a trailing-wildcard TRUNCATION of a real
                # protected basename can carry an arbitrary prefix
                # belonging to the pattern's own LEADING wildcard (e.g.
                # "dummy.vault-p*" truncates the real file
                # "dummy.vault-password", matched by "*.vault-password"
                # whose fixed stem ".vault-password" has no "dummy"
                # prefix to compare against). The overlap check exists
                # ONLY for that shape: an exact-filename pattern
                # ("id_rsa") or a pattern anchored at the START
                # (".vault-pass*") has NO arbitrary-prefix wildcard for
                # a token to hide behind, so a genuine truncation of
                # THOSE patterns is already a literal PREFIX of the stem
                # and is caught by the fnmatch check above — the overlap
                # test adds nothing there but false positives (a token
                # like "sample*" or "id*" sharing a coincidental 2-char
                # edge with "id_rsa" was denied before this gate).
                if (
                    residue
                    and pattern.startswith("*")
                    and _glob_token_overlaps_stem(
                        residue,
                        stem_basename,
                        leading_wildcard=has_leading_wildcard,
                        trailing_wildcard=has_trailing_wildcard,
                        pattern_has_trailing_wildcard=_has_trailing_wildcard(pattern),
                        token_has_wildcard_after_leading=_has_wildcard_after_leading(basename),
                    )
                ):
                    return pattern
        if _is_glob_shaped(raw_form):
            match = _glob_intersection_mention(expansions, stem_pairs)
            if match is not None:
                return match
            if index is not None and not is_quoted_literal():
                for form in expansions:
                    if _is_glob_shaped(form):
                        match = index.glob_matches(
                            form, effective_cwds, default_expansion=default_globs()
                        )
                        if match is not None:
                            return match
    # Own live finding (team-lead's 1 MB timing follow-up to review 3): the
    # symlink-alias check exists for the `worktree_create` seeding case --
    # an innocuous LINK name pointing at a protected TARGET -- which is
    # only a plausible shape for a token that could itself BE a literal
    # filename. A glob-shaped token (`a*b`, `id[0-9]`) would need a real
    # on-disk symlink literally named with an unescaped `*`/`?`/bracket
    # expression to matter here -- legal on most filesystems but not a
    # shape any genuine alias uses, and skipping the `os.stat` syscall for
    # it is the single biggest per-token cost this scan pays at volume (a
    # 1 MB command built of ordinary glob-shaped tokens did one real
    # syscall per token for no security benefit). A glob-shaped token is
    # instead EXPANDED below, and each match that passes through a link is
    # judged (Ledger 00474 N710): realpath-ing its spelling met "no such
    # file" and judged a glob in a later part as no link at all.
    if not _is_glob_shaped(token):
        if realpath_cache is not None and token in realpath_cache:
            reals = realpath_cache[token]
        else:
            reals = _link_targets(token, effective_cwds)
            if realpath_cache is not None:
                realpath_cache[token] = reals
        found = _link_mention(token, effective_cwds, patterns, project_root, reals)
        if (
            found is None
            and context == "bash"
            and _EXTGLOB_OPENER.search(token) is not None
            and not is_quoted_literal()
        ):
            # An extglob (`@(a|b)`) holds none of `*?[`, yet expands once extglob is on.
            found = _glob_link_mention(
                token, effective_cwds, patterns, project_root, default_semantics=default_globs()
            )
        return found
    if expands_globs():
        # Plan 00623 final review: a finite bracket glob (`zz/[l]ate`) is exactly its
        # expansions, and bash reads each through any link on its path.
        for raw_form in _normalised_token_forms(token):
            for form in _expand_bracket_expressions(raw_form):
                if form != raw_form and not _is_glob_shaped(form):
                    found = _link_mention(form, effective_cwds, patterns, project_root)
                    if found is not None:
                        return found
        if context == "bash" and not is_quoted_literal():
            # Ledger 00474 N710: a glob in ANY part is expanded and each match
            # judged like the literal word naming it; one that cannot be
            # expanded in full raises, and is denied. A quoted glob is a
            # literal, already judged by its spelling.
            found = _glob_link_mention(
                token,
                effective_cwds,
                patterns,
                project_root,
                default_semantics=default_globs(),
            )
            if found is not None:
                return found
            found = _outside_glob_mention(
                token,
                effective_cwds,
                patterns,
                project_root,
                default_semantics=default_globs(),
                dots_hidden=dots_hidden(),
            )
            if found is not None:
                return found
        # The word of `$*/a` arrives here as `*/a`: no glob, yet a path through a variable.
        if "/" in token or not is_quoted_literal():
            return _overflow_mention(token, effective_cwds, patterns, project_root)
    return None


def _names_no_place(form: str, components: list[str]) -> bool:
    """Does globbed ``form`` name no file: directories only, or wildcards alone then more?

    The index's own rule (:meth:`ProtectedFileIndex.glob_matches`): a word
    ending in ``/`` expands to directories, and a relative glob that starts
    with a wildcard-only part and goes deeper (``*/*``, ``**/*``) names no place.
    """
    if form.endswith("/"):
        return True
    return (
        not form.startswith("/")
        and len(components) > 1
        and bool(components[0])
        and set(components[0]) <= {"*", "?"}
    )


def _outside_glob_mention(
    token: str,
    cwds: tuple[str, ...],
    patterns: tuple[str, ...],
    project_root: str | None,
    *,
    default_semantics: bool,
    dots_hidden: bool,
) -> str | None:
    """The protected glob a match of globbed ``token`` that lies outside the project reaches.

    The protected-file index lists only the project, so a glob that may leave
    it (absolute, holding ``..``, or read from a directory outside it) is
    expanded from each cwd and every match outside the project is judged by
    its real path and its spelling. A match inside is left to the index, and a
    glob naming no place (:func:`_names_no_place`) is not judged, as there.
    Matches are read as bash reads them: a wildcard skips dot names only when
    ``dots_hidden`` (``dotglob`` cannot be on), and ``**`` descends unless
    bash's defaults are known; a walk that cannot finish is a finding (fail
    closed).
    """
    root = os.path.realpath(project_root) if project_root else None
    for form in _normalised_token_forms(token):
        if "\0" in form or form.startswith("~") or not _is_glob_shaped(form):
            continue
        components = _glob_components(form)
        if not components or _names_no_place(form, components):
            continue
        bases = ["/"] if form.startswith("/") else [cwd for cwd in cwds if _is_directory(cwd)]
        for base in bases:
            literal = "/".join(
                [
                    base,
                    *itertools.takewhile(lambda part: not _component_is_pattern(part), components),
                ]
            )
            leaves = (
                _PARENT in components
                or root is None
                or not _is_inside(os.path.realpath(literal), root)
            )
            if not leaves:
                continue
            every = _every_glob_match(
                base,
                components,
                bash_reading=True,
                default_semantics=default_semantics,
                hide_dots=dots_hidden,
            )
            if every is None:
                return patterns[0]
            for match in every:
                real = os.path.realpath(match)
                if root is not None and _is_inside(real, root):
                    continue
                for spelling in (real, os.path.normpath(match)):
                    matched = first_matching_glob(spelling, patterns, project_root=project_root)
                    if matched is not None:
                        return matched
    return None


def _case_blind_expansion_mention(
    raw_form: str,
    expansions: list[str],
    patterns: tuple[str, ...],
    project_root: str | None,
    default_globs: Callable[[], bool],
    expands_globs: Callable[[], bool],
) -> str | None:
    """The protected glob a finite bracket's expansion names under ``nocaseglob``, else None.

    Ledger 00474 N720 item 1: ``[I]D_RSA`` expands to a literal spelling that
    the literal check compares case-exactly, while bash with ``nocaseglob``
    matches the bracketed word case-blind. Unless bash's defaults are certain,
    each expansion is compared with every pattern with both case-folded.
    """
    if expansions == [raw_form] or not expands_globs() or default_globs():
        return None
    folded = [pattern.casefold() for pattern in patterns]
    for form in expansions:
        matched = first_matching_glob(form.casefold(), folded, project_root=project_root)
        if matched is not None:
            return patterns[folded.index(matched)]
    return None


def _residue_in_stem(residue: str, stem: str, default_globs: Callable[[], bool]) -> bool:
    """Does literal ``residue`` occur in ``stem``; in any case unless bash's defaults are certain."""
    if residue in stem:
        return True
    return not default_globs() and residue.casefold() in stem.casefold()


def has_name_agnostic_glob(command: str) -> bool:
    """Does ``command`` carry an unquoted glob whose file name says almost nothing?

    ``*``, ``.*``, ``?`` and ``[a-z]*`` name no file family of their own: the
    text checks have nothing to compare against a protected name (a residue
    under ``_MIN_GLOB_OVERLAP_CHARS``), so only the index of protected files
    can say whether one is reached. A caller with no index uses this to tell
    the agent the glob went unjudged. A glob that asserts real name text
    (``report-*.txt``) was judged by the text checks and is not reported.
    Only a glob bash would expand counts: one quoted or escaped is a literal.
    """
    unquoted = mask_quoted(command, keep_double=False)
    for token, start in _tokenise_with_offsets(command):
        if not any(char in _GLOB_CHARACTERS for char in unquoted[start : start + len(token)]):
            continue
        for form in _normalised_token_forms(token):
            for expansion in _expand_bracket_expressions(form):
                basename = expansion.rsplit("/", maxsplit=1)[-1]
                if (
                    _is_glob_shaped(expansion)
                    and len(_token_literal_residue(basename)) < _MIN_GLOB_OVERLAP_CHARS
                ):
                    return True
    return False


def find_protected_mention_strict(
    command: str,
    patterns: tuple[str, ...],
    cwd: str | None = None,
    index: "ProtectedFileIndex | None" = None,
    *,
    deadline: float | None = None,
) -> str | None:
    """First protected glob a token of ``command`` mentions, requiring a REAL
    match in ``index`` (the protected files that exist) for any glob-shaped
    token, else ``None``. Without an ``index`` a glob-shaped token never counts.

    The rest of this docstring describes the on-disk-truth rationale.

    ``find_protected_mention`` treats a glob-shaped token (``.vault-p*``) as a
    possible mention purely from its literal SPELLING, on purpose: for a
    secret, a false positive is cheap and a false negative is not, so
    ``secret_file_guard`` accepts over-blocking (see that function's
    docstring). That trade-off does not hold for every consumer — a quarantine
    artefact glob defaulting to ``*-opus-security-DETAIL*``/``*-opus-security-
    DETAIL.md`` caused an ordinary ``grep -c pattern docs/*.md`` to be denied
    with no DETAIL file anywhere on disk, because the token ``*.md`` fnmatches
    the second seed pattern's literal stem regardless of what actually exists
    (canary-php-qa-ci-upgrade-26-08-30.md, Finding 6). This variant keeps
    literal-token matching identical, but for a GLOB-shaped token it expands
    the glob against the filesystem (project root, then the hook's ``cwd``)
    and only counts it as a mention when at least one resulting path is
    itself protected.

    Only a token with a glob character bash would expand is expanded (ledger
    00466 N238): one inside quotes or escaped is a literal, which bash
    hands on as written (``jq '.files["a"]'``, ``rg -g '**/*.md'``).

    ``deadline`` (a ``time.monotonic()`` reading) bounds the check: past it a
    :class:`TimeoutError` is raised, never an answer from a check that did not
    finish.
    """
    found = find_protected_mention_strict_detail(command, patterns, cwd, index, deadline=deadline)
    return None if found is None else found[0]


def find_protected_mention_strict_detail(
    command: str,
    patterns: tuple[str, ...],
    cwd: str | None = None,
    index: "ProtectedFileIndex | None" = None,
    *,
    deadline: float | None = None,
) -> tuple[str, str] | None:
    """:func:`find_protected_mention_strict`, with the word of ``command`` that matched."""
    if not command or not patterns:
        return None
    if deadline is None:
        return _find_protected_mention_strict(command, patterns, cwd, index)
    with evaluation_deadline(deadline):
        return _find_protected_mention_strict(command, patterns, cwd, index)


def _quoted_texts_never_reread(command: str) -> list[tuple[int, int]]:
    """Where ``command`` quotes a pattern or a text that cannot come back as a word (#1125).

    None where another shell may read it, or beside a here-document, whose text may hold a
    quote. A here-string is left out: ``grep`` and ``awk`` print it.
    """
    if _names_a_second_shell(command) or names_earlier_text(command):
        return []
    scan = scan_heredocs(command)
    if scan.stopped_at is not None or scan.heredocs:
        return []
    return [
        (start, end)
        for start, end in _text_operand_spans(command, 0, 0, never_reread=True)
        if not command[:start].rstrip().endswith("<<<")
    ]


def _find_protected_mention_strict(
    command: str,
    patterns: tuple[str, ...],
    cwd: str | None,
    index: "ProtectedFileIndex | None",
) -> tuple[str, str] | None:
    """:func:`find_protected_mention_strict` within whatever deadline is bound."""
    check_evaluation_deadline()
    project_root = resolve_project_root()
    tokens = _tokenise_with_offsets(command)
    # Spelling first, over every word: this is the second opinion on a scan that
    # gave up, so no filesystem failure it shares may hide a name (review 614b).
    for token, _start in tokens:
        check_evaluation_deadline()
        for form in _normalised_token_forms(token):
            matched = first_matching_glob(form, patterns, project_root=project_root)
            if matched is not None:
                return matched, token
    # GitHub #1133: `?` cut out of a quoted `(x)?(y)` is no word a link's name could match.
    quoted = [] if _names_a_second_shell(command) else quoted_groups(command, computed=False)
    patterns_kept = _quoted_texts_never_reread(command)
    tokens = [
        (token, start)
        for token, start in tokens
        if (token.strip(_GROUP_OPENERS) or not any(q.start <= start < q.end for q in quoted))
        and not any(first <= start < last for first, last in patterns_kept)
    ]
    # Review finding 6: this second opinion shares one set of reads across its words too.
    with link_scan_scope():
        return _strict_link_mention(command, tokens, patterns, project_root, cwd, index)


def _strict_link_mention(
    command: str,
    tokens: list[tuple[str, int]],
    patterns: tuple[str, ...],
    project_root: str | None,
    cwd: str | None,
    index: "ProtectedFileIndex | None",
) -> tuple[str, str] | None:
    """:func:`find_protected_mention_strict` past the spellings: what each word reaches."""
    unquoted = mask_quoted(command, keep_double=False)
    expandable = unexpanded_globs_masked(command)
    bases = effective_cwds(command, cwd)
    default_globs = _default_globs_for(command)
    for token, start in tokens:
        check_evaluation_deadline()
        word = unquoted[start : start + len(token)]
        has_glob_character = any(
            char in _GLOB_CHARACTERS for char in expandable[start : start + len(token)]
        )
        # Ledger 00474 N720 item 4: an extglob word holds none of `*?[` and still expands.
        globbed = has_glob_character or holds_extglob_opener(word)
        for form in _normalised_token_forms(token):
            if index is not None and has_glob_character and _is_glob_shaped(form):
                match = index.glob_matches(form, bases, default_expansion=default_globs())
                if match is not None:
                    return match, token
        matched = _link_mention(token, bases, patterns, project_root)
        if matched is None and globbed:
            # Ledger 00474 N710: a glob in any part reaches what each match reaches.
            matched = _glob_link_mention(
                token, bases, patterns, project_root, default_semantics=default_globs()
            )
        if matched is not None:
            return matched, token
    return None


_DIRECTORY_CHANGE_COMMANDS: Final[frozenset[str]] = frozenset({"cd", "pushd"})
_COMMAND_SEGMENT_SEPARATORS: Final[re.Pattern[str]] = re.compile(r"&&|\|\||[;|&\n]")

#: The only characters POSIX shlex removes from inside a word: quotes and the
#: escape. With them deleted, a segment whose first word is ``cd``/``pushd``
#: holds that name as a substring (ledger 00474 N465).
_SHLEX_REMOVED_CHARS: Final[dict[int, int | None]] = str.maketrans("", "", "'\"\\")


#: Commands with an option that moves where they, or the command they run, work:
#: ``name -> (short option, long option)``. Review 614b R3 added tar and sudo.
_CHDIR_OPTIONS: Final[dict[str, tuple[str, str | None]]] = {
    "env": ("-C", "--chdir"),
    "git": ("-C", None),
    "tar": ("-C", "--directory"),
    "sudo": ("-D", "--chdir"),
}
#: A short-option cluster holding each command's chdir letter (``-iC``, ``-nD``).
_CLUSTER_HOLDING: Final[dict[str, re.Pattern[str]]] = {
    name: re.compile(rf"(?<!\S)-[^\s-]*{re.escape(short[1:])}")
    for name, (short, _long) in _CHDIR_OPTIONS.items()
}
#: Words bash reads past to the command they run; ``command`` and ``exec`` may carry
#: options (review D4: ``exec env -C d`` runs env).
_BUILTIN_PREFIXES: Final[frozenset[str]] = frozenset({"builtin", "command", "exec"})
#: Options of those words that take the next word as their value (``exec -a NAME``).
_PREFIX_OPTIONS_WITH_VALUE: Final[frozenset[str]] = frozenset({"-a"})
#: A move to the work tree's top level, an ancestor of where the command is: placed
#: exactly, so the common idiom needs no project-wide link scan.
_TOPLEVEL_MOVES: Final[frozenset[str]] = frozenset(
    {
        "$(git rev-parse --show-toplevel)",
        "`git rev-parse --show-toplevel`",
        # As the text walker splits it, operators apart.
        "$ ( git rev-parse --show-toplevel )",
        "` git rev-parse --show-toplevel `",
    }
)
_TOPLEVEL_MOVE_LENGTHS: Final[tuple[int, ...]] = (1, 3, 5, 6)
#: Text that may move git's top level away from the command's own directory, or
#: make ``git`` another program: a ``GIT_`` variable, ``core.worktree``, a function,
#: an alias or a ``PATH`` change.
_TOPLEVEL_UNTRUSTED_MARKERS: Final[tuple[str, ...]] = (
    "GIT_",
    "core.worktree",
    "()",
    "function",
    "alias",
    "PATH",
)


def toplevel_move_length(words: Sequence[str], command: str) -> int:
    """How many of ``words`` spell a move to git's top level (0: none).

    Quoted, the substitution is one word; unquoted, it is split into several.
    A command holding any of :data:`_TOPLEVEL_UNTRUSTED_MARKERS` may relocate
    the top level or replace ``git``, so it is not read this way.
    """
    if any(marker in command for marker in _TOPLEVEL_UNTRUSTED_MARKERS):
        return 0
    for length in _TOPLEVEL_MOVE_LENGTHS:
        if " ".join(words[:length]) in _TOPLEVEL_MOVES:
            return length
    return 0


def directory_ancestors(directory: str, root: str | None) -> list[str]:
    """``directory`` and every directory above it, nearest first, stopping at ``root``.

    git's top level is the work tree holding the command's directory: inside
    the project that is the project root or a checkout nested in it, so the
    climb stops there. Outside the project it is not bounded.
    """
    path = Path(os.path.normpath(directory))
    found = [str(path)]
    stop = os.path.normpath(root) if root else None
    if stop is not None and not (found[0] == stop or found[0].startswith(stop.rstrip("/") + "/")):
        stop = None
    for parent in path.parents:
        if stop is not None and found[-1] == stop:
            break
        found.append(str(parent))
    return found


#: Environment variables that move where git's top level is (N667).
_GIT_RELOCATING_ENVIRONMENT: Final[tuple[str, ...]] = ("GIT_WORK_TREE", "GIT_DIR", "GIT_CONFIG")
#: Environment variables that carry config entries themselves (``-c``, ``GIT_CONFIG_KEY_n``).
_GIT_INLINE_CONFIG_PREFIXES: Final[tuple[str, ...]] = (
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_KEY_",
    "GIT_CONFIG_VALUE_",
)
#: Inline config text (``-c``, ``GIT_CONFIG_KEY_n``) that may move the top level.
_GIT_RELOCATING_CONFIG: Final[str] = "worktree"
#: A ``worktree`` key in a config file, in any section (a value such as a branch
#: route named ``worktree_create`` is not one). A section header may share its line.
_GIT_WORKTREE_KEY: Final[re.Pattern[str]] = re.compile(r"(?im)(?:^|\])\s*worktree\s*=")
#: A ``path = ...`` line: in an ``[include]``/``[includeIf]`` section it names another config file.
_GIT_INCLUDE_PATH: Final[re.Pattern[str]] = re.compile(r"(?im)^\s*path\s*=\s*(.+?)\s*$")
#: How many config files (with includes) are read before the top level counts as relocated.
_MAX_GIT_CONFIG_FILES: Final[int] = 16
_GIT_FILE_PREFIX: Final[str] = "gitdir:"


def _git_config_files(base: str) -> list[Path]:
    """The repository config files git reads for ``base``, and the global and system ones."""
    files: list[Path] = []
    for directory in directory_ancestors(base, None):
        dot_git = Path(directory) / _GIT_DIRECTORY
        if not os.path.lexists(dot_git):
            continue
        git_dir = dot_git
        if not dot_git.is_dir():
            # A worktree or submodule: `.git` is a file naming the real git directory.
            text = dot_git.read_text(errors="replace").strip()
            git_dir = Path(directory) / text.removeprefix(_GIT_FILE_PREFIX).strip()
            common = git_dir / "commondir"
            if common.exists():
                files.append(git_dir / common.read_text().strip() / "config")
        files.extend([git_dir / "config", git_dir / "config.worktree"])
        break
    # The global and system files, redirected as git redirects them.
    home = Path(os.environ.get("HOME", "/"))
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    global_file = os.environ.get("GIT_CONFIG_GLOBAL")
    files.extend(
        [Path(global_file)] if global_file else [home / ".gitconfig", xdg / "git" / "config"]
    )
    if not os.environ.get("GIT_CONFIG_NOSYSTEM"):
        files.append(Path(os.environ.get("GIT_CONFIG_SYSTEM") or "/etc/gitconfig"))
    return files


def toplevel_relocated(bases: Sequence[str]) -> bool:
    """Could git's top level from any of ``bases`` be somewhere other than an ancestor (N667)?

    Read at decision time, not from the command: ``core.worktree`` persisted by an
    earlier call, or a ``GIT_`` variable in the daemon's environment, moves it.
    Included files (``path =`` lines) are read too, up to
    :data:`_MAX_GIT_CONFIG_FILES`. Fail closed: any config that names a worktree,
    more included files than that, or a file that exists and cannot be read,
    counts. The shell's own environment is not visible here (ledger N669).
    """
    if any(name in os.environ for name in _GIT_RELOCATING_ENVIRONMENT):
        return True
    if any(
        name.startswith(_GIT_INLINE_CONFIG_PREFIXES) and _GIT_RELOCATING_CONFIG in value.lower()
        for name, value in os.environ.items()
    ):
        return True
    for base in bases:
        try:
            queue = _git_config_files(base)
            read = 0
            while queue:
                config = queue.pop(0)
                # A `path =` that names a directory (not an include) is no config git reads.
                if not config.exists() or config.is_dir():
                    continue
                read += 1
                if read > _MAX_GIT_CONFIG_FILES:
                    return True
                text = config.read_text(errors="replace")
                if _GIT_WORKTREE_KEY.search(text):
                    return True
                queue.extend(
                    config.parent / Path(found.strip().strip('"')).expanduser()
                    for found in _GIT_INCLUDE_PATH.findall(text)
                )
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="git config that cannot be read may relocate the top level (fail closed)",
                level=logging.DEBUG,
            )
            return True
    return False


#: Variables whose value the daemon shares with the shell, as a move may name them (Plan 00623).
_PLACEABLE_MOVE: Final[re.Pattern[str]] = re.compile(
    r"(?:~|\$(HOME|TMPDIR)|\$\{(HOME|TMPDIR)\})((?:/[^\s$`{}*?\[~\\\"']*)?)"
)
_HOME_VARIABLE: Final[str] = "HOME"
_TILDE: Final[str] = "~"
#: A builtin in command position that can set a variable it does not spell out.
_INDIRECT_SETTER: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[;&|(){}\n!]|\b(?:then|do|else|elif|if|while|until)\b)\s*"
    r"(?:(?:builtin|command)\s+)?"
    r"(?:source|\.|eval|declare|typeset|export|local|readonly|read|mapfile|readarray|unset"
    r"|printf\s+-v)(?=\s|$)"
)
#: The quoting state :func:`_quoting_at` reports.
_UNQUOTED: Final[str] = "unquoted"
_SINGLE_QUOTED: Final[str] = "single"
_DOUBLE_QUOTED: Final[str] = "double"
_ESCAPED: Final[str] = "escaped"


def _quoting_at(command: str, index: int) -> str:
    """How bash quotes the character at ``index`` of ``command``."""
    single = double = escaped = False
    for char in command[:index]:
        if escaped:
            escaped = False
        elif char == "\\" and not single:
            escaped = True
        elif char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
    if escaped:
        return _ESCAPED
    if single:
        return _SINGLE_QUOTED
    return _DOUBLE_QUOTED if double else _UNQUOTED


def _expanded_as_written(name: str, command: str) -> bool:
    """Does bash expand the one spelling of ``~`` or ``$name`` in ``command``?

    A quoted or escaped ``~`` and a single-quoted or escaped ``$`` are literal
    text: ``cd "~"`` moves to a directory named ``~``.
    """
    if name == _TILDE:
        return all(
            _quoting_at(command, index) == _UNQUOTED
            for index, char in enumerate(command)
            if char == _TILDE
        )
    at = command.index(name)
    if command[at - 1 : at] == "$":
        dollar = at - 1
    elif command[at - 2 : at] == "${":
        dollar = at - 2
    else:
        return False
    return _quoting_at(command, dollar) in (_UNQUOTED, _DOUBLE_QUOTED)


def place_outside_project(target: str, command: str) -> tuple[str, ...]:
    """Where a move to ``~``, ``$HOME`` or ``$TMPDIR`` lands, when that is outside the project.

    Plan 00623: such a move is computed, and judging it as one denied it past
    the link scan's cap. It is placed only when the daemon's value is absolute,
    bash expands the spelling (it is not quoted), the command never names the
    variable anywhere else and runs no builtin that sets one by an indirect name
    (``source``, ``eval``, ``declare``, ``read``, ...), and the place is outside
    the project however it is resolved: logically, physically from the spelled
    path (``cd -P``), and through the project root's own links. Both the spelled
    and the physical places are returned.
    The shell's value can differ from the daemon's (``getopts``, ``let`` and
    arithmetic set a computed name; a link can be made at the place by the same
    command), so the place only ADDS bases: callers still judge the move as
    computed and deny when the link scan stopped.
    """
    match = _PLACEABLE_MOVE.fullmatch(target)
    if match is None:
        return ()
    name = match.group(1) or match.group(2) or _HOME_VARIABLE
    named = command.count(name)
    tilde = target.startswith(_TILDE)
    if named != (0 if tilde else 1) or _INDIRECT_SETTER.search(command):
        return ()
    if not _expanded_as_written(_TILDE if tilde else name, command):
        return ()
    value = os.environ.get(name, "")
    root = resolve_project_root()
    if not value.startswith("/") or not root:
        return ()
    spelled = value + match.group(3)
    lexical = os.path.normpath(spelled)
    physical = os.path.realpath(lexical)
    roots = {os.path.normpath(root), os.path.realpath(root)}
    for place in (lexical, physical, os.path.realpath(spelled)):
        if any(place == top or place.startswith(top.rstrip("/") + "/") for top in roots):
            return ()
    return tuple(dict.fromkeys((lexical, physical)))


#: Words after which bash reads the next word as a command name (``eval cd x`` runs cd).
_COMMAND_START_WORDS: Final[frozenset[str]] = frozenset(
    {"(", "{", "}", "!", "if", "then", "else", "elif", "do", "while", "until", "time", "eval"}
)
#: The openers of bash's extended globs: a ``cd`` operand holding one is computed (review 614c N3).
EXTGLOB_OPENERS: Final[tuple[str, ...]] = ("@(", "+(", "!(", "*(", "?(")
#: The variable that makes bash look a relative ``cd`` operand up in other directories.
CDPATH_VARIABLE: Final[str] = "CDPATH"
#: A CDPATH assignment (a prefix, a plain assignment, an ``export``/``declare``) and its value.
_CDPATH_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(r"(?<![\w$])CDPATH=(\S*)")


def cdpath_entries(command: str) -> list[str | None]:
    """Each distinct directory a CDPATH assignment in ``command`` lists; None: only bash expands it.

    A CDPATH named any other way (``read CDPATH``, inherited) lists places this
    cannot see: that is reported as one unplaceable entry.
    """
    entries: list[str | None] = []
    assigned = _CDPATH_ASSIGNMENT.findall(command)
    if command.count(CDPATH_VARIABLE) > len(assigned):
        entries.append(None)
    for value in assigned:
        text = value.strip("'\"")
        for entry in text.split(":"):
            if any(char in entry for char in "$`\\'\"*?[{~"):
                entries.append(None)
            elif entry:
                entries.append(entry)
    # A CDPATH assigned on every one of many `cd`s lists each directory once.
    return list(dict.fromkeys(entries))


#: A command substitution's opener, glued to the word that starts its body.
_SUBSTITUTION_OPENERS: Final[tuple[str, ...]] = ("$(", "`")
#: The operator that opens a heredoc; a command without it has no body to blank.
_HEREDOC_OPERATOR: Final[str] = "<<"
#: Nested ``bash -c`` / quoted ``$( )`` bodies are walked this deep, no further.
_MAX_DIRECTORY_CHANGE_DEPTH: Final[int] = 4
#: How many existing directories a relative word is resolved from (review F5).
LINK_DIRECTORY_CAP: Final[int] = 16
#: Characters that make a ``cd`` target computed rather than literal or globbed.
_COMPUTED_CHARACTERS: Final[frozenset[str]] = frozenset("$`{~")
#: ``$NAME`` or ``${NAME}``, as a literal assignment in the command can supply.
_VARIABLE_REFERENCE: Final[re.Pattern[str]] = re.compile(
    r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))"
)
#: A segment that only assigns: ``D=x``, ``export D="x"`` (quotes kept, removed later).
_ASSIGNMENT_SEGMENT: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:(?:export|local|declare|readonly|typeset)\s+)?"
    r"([A-Za-z_][A-Za-z0-9_]*)=(\"[^\"]*\"|'[^']*'|[^\s\"']*)\s*"
)
#: The project directories a computed ``cd`` is judged from are found by a scan this wide.
LINK_SCAN_DIRECTORY_CAP: Final[int] = 512
#: Past LINK_SCAN_DIRECTORY_CAP, the index's directory links stay real bases up to this many.
INDEXED_DIRECTORY_LINK_CAP: Final[int] = 512
#: Past LINK_SCAN_DIRECTORY_CAP, at most this many link paths are judged by name.
INDEXED_LINK_CAP: Final[int] = 65_536
#: Past INDEXED_DIRECTORY_LINK_CAP, at most this many directory links are resolved to show
#: they stay inside the project, so a word can still be judged by name (GitHub #607).
INDEXED_INSIDE_CHECK_CAP: Final[int] = 4096
#: Ledger 00474 N710: the most distinct directories one command's globbed words list or
#: probe, shared by every word (a read already made is reused, not counted again).
#: Measured: a listing costs about 40 us and a probe about 14 us warm, so the cap is
#: about 0.2 s of reads; it is 8x the 527 plan folders an ordinary glob here walks.
GLOB_LISTING_CAP: Final[int] = 4096
#: Ledger 00474 N710: the most paths one step of one globbed word keeps (each is read next).
GLOB_WORD_FRONTIER_CAP: Final[int] = 4096
#: Ledger 00474 N710: the most matches of one globbed word that pass through a link.
GLOB_WORD_MATCH_CAP: Final[int] = 4096
_GIT_DIRECTORY: Final[str] = ".git"
_PARENT: Final[str] = ".."
#: GitHub #394: a word holding this is not resolved by name; only a pure brace expansion is.
_PARAMETER_EXPANSION: Final[str] = "$"
_ESCAPE: Final[str] = "\\"
#: The body of a brace sequence bash expands: ``{1..3}``, ``{a..e..2}``.
_BRACE_SEQUENCE_BODY: Final[re.Pattern[str]] = re.compile(
    r"(?:-?\d+\.\.-?\d+|[A-Za-z]\.\.[A-Za-z])(?:\.\.-?\d+)?"
)
#: The allow-list of GitHub #394: a whole word (outer double quotes allowed) that is exactly
#: ``${NAME}/REST`` or ``$NAME/REST``, REST being ``/``-separated segments of plain
#: literal characters. Nothing else (a quote, backslash, ``$``, backtick, brace, glob or
#: bracket in REST, a second reference, an empty segment) is a lead.
_PLAIN_SEGMENT: Final[str] = r"[A-Za-z0-9._+@%,=-]+"
_PARAMETER_LEAD_WORD: Final[re.Pattern[str]] = re.compile(
    r"(?<![^\s;&|(<>])(?P<quote>\"?)\$(?:\{[A-Za-z_][A-Za-z0-9_]*\}|[A-Za-z_][A-Za-z0-9_]*)/"
    r"(?P<rest>" + _PLAIN_SEGMENT + r"(?:/" + _PLAIN_SEGMENT + r")*)(?P=quote)(?![^\s;&|)<>])"
)
#: The one other word the allow-list admits: the whole word ``${BASH_SOURCE[N]}``, the path of
#: the running script (``cd "$(dirname "${BASH_SOURCE[0]}")"``). It is judged as ``BASH_SOURCE``.
_STANDALONE_REFERENCE: Final[re.Pattern[str]] = re.compile(
    r"(?<![^\s;&|(<>])(?P<quote>\"?)\$\{(?P<name>BASH_SOURCE)\[[0-9]+\]\}"
    r"(?P=quote)(?![^\s;&|)<>])"
)
#: A whole word or assigned value that only trims a variable: ``${wt##*/}``, ``"${f%.md}"``.
#: What it gives is as unknown as ``$wt``. An ending is kept, as it may spell a name.
_TRIMMED_REFERENCE: Final[re.Pattern[str]] = re.compile(
    r"(?<![^\s;&|(<>=])(?P<quote>\"?)\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?:##?|%%?)"
    r"(?:[*?/._:@-]*|(?P<ending>\.[A-Za-z0-9._-]+))\}(?P=quote)(?![^\s;&|)<>])"
)


def _without_parameter_lead_text(command: str) -> str:
    """``command`` with the lead removed from each word the allow-list admits.

    GitHub #394: ``${script_dir}/playbooks/dev/play.yml`` after a computed
    ``cd`` reads ``playbooks/dev/play.yml`` from the directory the variable
    names, so it is judged as a relative word against the computed directories.
    Every other word is left exactly as written and judged as it always was.
    """

    def rest_of(found: re.Match[str]) -> str:
        rest = found.group("rest")
        if _PARENT in rest.split("/"):
            return found.group(0)
        return rest

    def untrimmed(found: re.Match[str]) -> str:
        return " ".join(filter(None, (found.group("name"), found.group("ending"))))

    return _STANDALONE_REFERENCE.sub(
        lambda found: found.group("name"),
        _TRIMMED_REFERENCE.sub(untrimmed, _PARAMETER_LEAD_WORD.sub(rest_of, command)),
    )


def _holds_unexpanded_braces(word: str) -> bool:
    """Does ``word`` hold a ``{`` or ``}`` that is not part of a brace expansion bash makes?

    GitHub #394: the tokeniser splits at ``$``, so ``${X:-creds}`` arrives as
    ``{X:-creds}``; read literally it names nothing, though the shell reads
    ``creds``. A group with no top-level comma that is not a sequence, or a
    brace left unpaired, is such a remnant (fail closed).
    """
    opened: list[tuple[int, bool]] = []
    for position, char in enumerate(word):
        if char == "{":
            opened.append((position, False))
        elif char == "," and opened:
            opened[-1] = (opened[-1][0], True)
        elif char == "}":
            if not opened:
                return True
            start, has_comma = opened.pop()
            body = word[start + 1 : position]
            if not has_comma and not _BRACE_SEQUENCE_BODY.fullmatch(body):
                return True
    return bool(opened)


def _resolvable_by_name(word: str) -> bool:
    """Can ``word`` be expanded as written? Not with a ``$``, a backslash or an unexpanded brace.

    A backslash escapes a character the shell reads literally; expanding the text
    as written would not unescape it (``*/\\zork`` would match nothing).
    """
    return (
        _PARAMETER_EXPANSION not in word
        and _ESCAPE not in word
        and not _holds_unexpanded_braces(word)
        and not ("{" in word and any(char in _GLOB_CHARACTERS for char in word))
    )


#: A component holding one of these is matched as any name (extglob, brace, escape).
_UNREADABLE_PATTERN_CHARACTERS: Final[frozenset[str]] = frozenset("({\\")


class LinkNames:
    """Every link path in the project, judged by name (Plan 00623, N669/N670).

    Past :data:`LINK_SCAN_DIRECTORY_CAP` link-holding directories the walkers
    cannot judge a word from each one. A computed move lands in some project
    directory ``X``, and a word ``w`` read there passes through a link only if
    some leading part ``p`` of ``w`` makes ``X/p`` a link path. Then ``p``'s
    components are the trailing components of that path, whatever ``X`` is.
    So a word reaches a link when any leading part of it spells the tail of
    one; a ``..`` anywhere is not followed and counts as reaching.
    """

    def __init__(self, links: Iterable[str]) -> None:
        self._tails: dict[str, list[tuple[str, ...]]] = {}
        for link in links:
            parts = tuple(part for part in link.split("/") if part)
            if parts:
                self._tails.setdefault(parts[-1], []).append(parts[:-1])
        self._components: frozenset[str] | None = None

    def names(self, word: str) -> bool:
        """Is ``word`` the name of a link, or of a directory on the way to one (GitHub #607)?

        Every component of every indexed link path counts, so a word naming a
        directory a recursive read descends into towards a link counts too.
        """
        if self._components is None:
            self._components = frozenset(
                part for parents in self._tails.values() for path in parents for part in path
            ) | frozenset(self._tails)
        return word in self._components

    def link_names(self) -> Iterable[str]:
        """Every name :meth:`names` knows."""
        self.names("")
        return self._components or frozenset()

    @staticmethod
    def _component_matches(name: str, component: str) -> bool:
        if component == name:
            return True
        if any(
            char in _UNREADABLE_PATTERN_CHARACTERS
            for char in component
            if char in _UNOPENED_PATTERN_CHARACTERS
        ):
            return True
        if _BACKSLASH in component:
            # GitHub #607: an escape is read both ways, as the backslash a quoted word
            # keeps and as the character it escapes (wider: that one may be a wildcard).
            unescaped = component.replace(_BACKSLASH, "")
            return unescaped == name or (
                _component_is_pattern(unescaped) and _component_spells(unescaped, name)
            )
        # Read as bash reads it ([^z] negates, POSIX classes widen), not as fnmatch does.
        return _component_is_pattern(component) and _component_spells(component, name)

    def reaches(self, token: str) -> bool:
        """Could relative ``token``, read from any project directory, pass through a link?"""
        components = [part for part in token.split("/") if part not in ("", ".")]
        if _PARENT in components:
            return True
        return bool(self.bases(components))

    def bases(self, components: Sequence[str]) -> list[str]:
        """Every directory a word of ``components`` passes through an indexed link from.

        GitHub #394: a word reaching a link by name is resolved from these, never
        denied by name alone. The first link a word read from ``X`` meets is some
        ``X/<leading parts>``, a link path the index holds, so ``X`` is that
        path with the spelled parts removed. ``components`` holds no ``..``:
        the caller fails closed on one, as it is not followed by name.
        """
        found: list[str] = []
        for depth, component in enumerate(components):
            if any(
                char in _GLOB_CHARACTERS or char in _UNREADABLE_PATTERN_CHARACTERS
                for char in component
            ):
                names: Iterable[str] = [
                    name for name in self._tails if self._component_matches(name, component)
                ]
            elif component in self._tails:
                names = (component,)
            else:
                continue
            leading = components[:depth]
            for name in names:
                for parents in self._tails[name]:
                    hung_from = len(parents) - len(leading)
                    if hung_from >= 0 and all(
                        self._component_matches(parent, spelled)
                        for parent, spelled in zip(parents[hung_from:], leading, strict=True)
                    ):
                        found.append("/" + "/".join(parents[:hung_from]))
        return list(dict.fromkeys(found))


@dataclass(frozen=True)
class LinkScan:
    """What :func:`scan_project_links` found.

    Whether the scan looked everywhere is the :class:`Bounded` around it: what
    an unfinished scan did not reach is unknown, never harmless.
    """

    directories: tuple[str, ...]
    #: The links among ``directories`` that lead to a directory.
    directory_links: tuple[str, ...] = ()
    #: Past the cap: the index's link paths, judged by name instead of from each directory.
    named: LinkNames | None = None


#: The scans made during one tool call (:func:`link_scan_scope`); None outside one.
_link_scan_scope: contextvars.ContextVar[dict[str, Bounded[LinkScan]] | None] = (
    contextvars.ContextVar("link_scan_scope", default=None)
)


@contextlib.contextmanager
def link_scan_scope() -> Iterator[None]:
    """Reuse a project's link scan for the rest of one tool call, and no longer.

    Independent review D5: a scan kept for a wall-clock window missed a link
    made by the previous call. Inside the scope one command's many computed
    moves cost one scan; outside any scope nothing is reused.
    """
    if _link_scan_scope.get() is not None:
        # Already inside one call's scope: its scans are reused.
        yield
        return
    token = _link_scan_scope.set({})
    # Review finding 6: one listing per directory for all of this call's globbed words.
    listings_token = _glob_listings_scope.set(_GlobListings())
    try:
        yield
    finally:
        _glob_listings_scope.reset(listings_token)
        _link_scan_scope.reset(token)


def reset_link_scans() -> None:
    """Forget the scans and listings held by the current scope (for tests that change the tree)."""
    held = _link_scan_scope.get()
    if held is not None:
        held.clear()
    if _glob_listings_scope.get() is not None:
        _glob_listings_scope.set(_GlobListings())


class _LinkKind(Enum):
    """Where a link leads, as far as a stat can tell."""

    DIRECTORY = "directory"
    OTHER = "other"
    UNKNOWN = "unknown"


def _link_kind(entry: os.DirEntry[str]) -> _LinkKind:
    """Does link ``entry`` lead to a directory; UNKNOWN when that cannot be told.

    A link loop leads nowhere a ``cd`` can land, so it is no directory. Any
    other refusal (a target under an unsearchable directory) leaves it unknown.
    """
    try:
        return _LinkKind.DIRECTORY if entry.is_dir() else _LinkKind.OTHER
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return _LinkKind.OTHER
        log_and_continue(
            logger,
            exc,
            reason="a link whose target cannot be stat-ed may lead to a directory, so the scan is incomplete (fail closed)",
            level=logging.DEBUG,
        )
        return _LinkKind.UNKNOWN


def _entry_may_be_directory(entry: os.DirEntry[str]) -> bool:
    """Is non-link ``entry`` a directory: True when that cannot be told, so it is listed."""
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an entry that cannot be classified may be a directory, so the scan lists it (fail closed)",
            level=logging.DEBUG,
        )
        return True


#: Why :func:`expand_directory_glob` stopped.
_GLOB_TOO_WIDE: Final[str] = "a globbed directory change matches more than the walk follows"
_GLOB_UNCLASSIFIED: Final[str] = (
    "a globbed directory change matches an entry that cannot be classified"
)


def expand_directory_glob(base: str, pattern: str) -> Bounded[list[str]]:
    """The directories ``pattern`` matches from ``base``, component by component.

    Read as bash reads it by default: ``**`` is ``*``, and a wildcard skips dot
    names unless the component starts with a dot. At most
    :data:`LINK_SCAN_DIRECTORY_CAP` directories are listed, so a glob that
    matches nothing is never followed through the whole tree, and more than
    :data:`LINK_DIRECTORY_CAP` matches stops the walk too (review 614c X1):
    bash refuses a ``cd`` with several, and every match kept costs each later
    word. A stopped walk is never read as "no match": callers judge the move
    as computed instead.
    """
    current = ["/"] if pattern.startswith("/") else [base]
    listed = 0
    components = _glob_components(pattern)
    for depth, component in enumerate(components):
        if component == "**":
            component = "*"
        last = depth == len(components) - 1
        limit = LINK_DIRECTORY_CAP if last else LINK_SCAN_DIRECTORY_CAP - listed - len(current)
        following: list[str] = []
        for directory in current:
            # Every listing and every probe counts, so the walk is bounded however deep.
            listed += 1
            if listed > LINK_SCAN_DIRECTORY_CAP:
                return stopped([], _GLOB_TOO_WIDE)
            if not any(char in _GLOB_CHARACTERS for char in component):
                joined = f"{directory.rstrip('/')}/{component}"
                if path_is_dir(joined, unreadable_means=True):
                    following.append(os.path.normpath(joined))
                continue
            try:
                with os.scandir(directory) as entries:
                    # The listing's own type answers, so a match costs no further stat.
                    candidates = [
                        entry
                        for entry in entries
                        if (not entry.name.startswith(".") or component.startswith("."))
                        and _component_spells(component, entry.name)
                    ]
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a directory the shell cannot list expands no glob in it",
                    level=logging.DEBUG,
                )
                continue
            names: list[str] = []
            for entry in candidates:
                # Review D1: one entry that cannot be classified never drops its siblings.
                kind = (
                    _link_kind(entry)
                    if entry.is_symlink()
                    else (
                        _LinkKind.DIRECTORY if _entry_may_be_directory(entry) else _LinkKind.OTHER
                    )
                )
                if kind is _LinkKind.UNKNOWN:
                    # A match that may be a directory cannot be placed: a computed move.
                    return stopped([], _GLOB_UNCLASSIFIED)
                if kind is _LinkKind.DIRECTORY:
                    names.append(entry.name)
            following.extend(os.path.normpath(f"{directory.rstrip('/')}/{name}") for name in names)
            # Each directory kept is listed or probed next, or is a match: stop as soon as
            # either cap is certain to be passed, before the list grows any further.
            if len(following) > limit:
                return stopped([], _GLOB_TOO_WIDE)
        if len(following) > limit:
            return stopped([], _GLOB_TOO_WIDE)
        current = following
        if not current:
            return finished([])
    return finished(current)


#: Why :func:`expand_word_glob` stopped.
_WORD_GLOB_TOO_WIDE: Final[str] = "a globbed word matches more than the guard follows"
_WORD_GLOB_UNREADABLE: Final[str] = (
    "a globbed word passes a directory or an entry that cannot be read"
)
#: What a stat or listing may answer for a path that is simply not there; a name
#: past NAME_MAX or PATH_MAX names nothing the shell could open either (N117).
_ABSENT_ERRNOS: Final[frozenset[int]] = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ENAMETOOLONG})
_GLOBSTAR: Final[str] = "**"
_WORD_GLOB_UNREADABLE_PATTERN: Final[str] = "a globbed word holds a pattern the guard cannot read"
#: An extglob operator (``?( *( +( @( !(``), live once ``shopt -s extglob`` is on.
_EXTGLOB_OPENER: Final[re.Pattern[str]] = re.compile(r"[?*+@!]\(")


class _WordGlobStopped(Exception):
    """:func:`expand_word_glob` cannot finish; the message says why."""


@dataclass(frozen=True)
class _Reached:
    """A path a globbed word reaches so far, and whether a link lies on it."""

    path: str
    via_link: bool


@dataclass
class _ListedEntry:
    """One entry of a directory listing, its directory question answered at most once."""

    name: str
    is_link: bool
    entry: os.DirEntry[str]
    leads_to_directory: bool | None = None


#: What a probe of a spelled path found: absent, or (is a link, is a directory or None if
#: that could not be told).
_Probe = tuple[bool, bool | None] | None
#: A step's result, keyed by (path, via a link, component, last component, default semantics).
_StepKey = tuple[str, bool, str, bool, bool]


@dataclass
class _GlobListings:
    """The reads every globbed word of one command shares (review finding 6).

    Each directory is listed, and each spelled path probed, once per command;
    only those first reads count against :data:`GLOB_LISTING_CAP`, so the cap
    counts distinct directories, not words. A read that failed is kept as its
    failure, and every later word that meets it stops too, never reading it as
    an empty listing. A spent budget stays spent for the rest of the command.
    """

    listings: dict[str, list[_ListedEntry] | _WordGlobStopped] = field(default_factory=dict)
    probes: dict[str, _Probe | _WordGlobStopped] = field(default_factory=dict)
    links: dict[str, list[_ListedEntry]] = field(default_factory=dict)
    steps: dict[_StepKey, list[_Reached]] = field(default_factory=dict)
    linked_starts: dict[str, bool] = field(default_factory=dict)
    charged: int = 0
    exhausted: bool = False

    def charge(self) -> None:
        """Count one more distinct listing or probe; stop past the cap, and for good."""
        if not self.exhausted:
            self.charged += 1
            self.exhausted = self.charged > GLOB_LISTING_CAP
        if self.exhausted:
            raise _WordGlobStopped(_WORD_GLOB_TOO_WIDE)

    def entries(self, directory: str) -> list[_ListedEntry]:
        """The entries of ``directory``, listed once; none when it is not there."""
        if directory not in self.listings:
            self.listings[directory] = self._list(directory)
        held = self.listings[directory]
        if isinstance(held, _WordGlobStopped):
            raise held
        return held

    def link_entries(self, directory: str) -> list[_ListedEntry]:
        """The links among the entries of ``directory``, picked out once."""
        held = self.links.get(directory)
        if held is None:
            held = [listed for listed in self.entries(directory) if listed.is_link]
            self.links[directory] = held
        return held

    def _list(self, directory: str) -> list[_ListedEntry] | _WordGlobStopped:
        self.charge()
        try:
            with os.scandir(directory) as listing:
                return [_ListedEntry(entry.name, entry.is_symlink(), entry) for entry in listing]
        except OSError as exc:
            if exc.errno in _ABSENT_ERRNOS:
                return []
            log_and_continue(
                logger,
                exc,
                reason="a directory a globbed word passes cannot be listed (fail closed)",
                level=logging.DEBUG,
            )
            return _WordGlobStopped(_WORD_GLOB_UNREADABLE)

    def probe(self, joined: str) -> _Probe:
        """Is spelled path ``joined`` there, a link, a directory; probed once."""
        if joined not in self.probes:
            self.probes[joined] = self._probe(joined)
        held = self.probes[joined]
        if isinstance(held, _WordGlobStopped):
            raise held
        return held

    def _probe(self, joined: str) -> _Probe | _WordGlobStopped:
        self.charge()
        try:
            is_link = stat.S_ISLNK(os.lstat(joined).st_mode)
        except OSError as exc:
            if exc.errno in _ABSENT_ERRNOS or exc.errno == errno.ELOOP:
                return None
            log_and_continue(
                logger,
                exc,
                reason="a path a globbed word spells cannot be read (fail closed)",
                level=logging.DEBUG,
            )
            return _WordGlobStopped(_WORD_GLOB_UNREADABLE)
        try:
            is_directory: bool | None = stat.S_ISDIR(Path(joined).stat().st_mode)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a spelled path whose target cannot be stat-ed is no directory when dangling, "
                "else unknown, and a word that must pass through it stops (fail closed)",
                level=logging.DEBUG,
            )
            is_directory = (
                False if exc.errno in _ABSENT_ERRNOS or exc.errno == errno.ELOOP else None
            )
        return is_link, is_directory

    def starts_through_link(self, start: str) -> bool:
        """Is relative base ``start`` reached through a link; resolved once."""
        held = self.linked_starts.get(start)
        if held is None:
            held = os.path.realpath(start) != os.path.normpath(start)
            self.linked_starts[start] = held
        return held


#: The current tool call's shared glob reads (:func:`link_scan_scope`); None outside one.
_glob_listings_scope: contextvars.ContextVar[_GlobListings | None] = contextvars.ContextVar(
    "glob_listings_scope", default=None
)


def _glob_listings() -> _GlobListings:
    """The current scope's shared reads; outside any scope, a fresh set for one expansion."""
    held = _glob_listings_scope.get()
    return held if held is not None else _GlobListings()


def glob_listings_charged() -> int:
    """How many distinct listings and probes the current scope's globbed words have made."""
    held = _glob_listings_scope.get()
    return held.charged if held is not None else 0


@dataclass
class _WordGlobWalk:
    """One bounded expansion of a globbed word (Ledger 00474 N710)."""

    default_semantics: bool
    listings: _GlobListings = field(default_factory=_GlobListings)
    linked_matches: int = 0
    #: :meth:`_links_only` for the component last asked about (one word asks about one at a time).
    _links_only_component: str = ""
    _links_only_answer: bool = False

    def count_match(self, reached: _Reached) -> None:
        """Count a match on a link; plain matches resolve to their spelling and cost nothing."""
        if reached.via_link:
            self.linked_matches += 1
            if self.linked_matches > GLOB_WORD_MATCH_CAP:
                raise _WordGlobStopped(_WORD_GLOB_TOO_WIDE)

    def step(self, reached: _Reached, component: str, last: bool) -> list[_Reached]:
        """What ``component`` matches under ``reached``: every entry when ``last``, else directories.

        The same step met again in this command (another word, another base)
        reuses its answer; only a step that finished is kept. A last step
        under a path reached through no link returns only the links it
        matches: a plain match there resolves to its own spelling, which
        :func:`expand_word_glob` never returns, so the rest are not matched.
        """
        if last and not reached.via_link and self._links_only(component):
            return self._linked_matches(reached, component)
        if last:
            return self._step(reached, component, last)
        key = (reached.path, reached.via_link, component, last, self.default_semantics)
        held = self.listings.steps.get(key)
        if held is None:
            held = self._step(reached, component, last)
            self.listings.steps[key] = held
        return held

    def _step(self, reached: _Reached, component: str, last: bool) -> list[_Reached]:
        if component == _GLOBSTAR and not self.default_semantics:
            return self._globstar(reached, last)
        if not _component_is_pattern(component):
            return self._literal(reached, component, last)
        pattern = _component_regex(component, not self.default_semantics)
        if pattern is None:
            raise _WordGlobStopped(_WORD_GLOB_UNREADABLE_PATTERN)
        hidden = component.startswith(".") or not self.default_semantics
        return [
            found
            for listed in self.listings.entries(reached.path)
            if (hidden or not listed.name.startswith("."))
            and pattern.match(listed.name) is not None
            for found in self._keep(reached, listed, last)
        ]

    def _links_only(self, component: str) -> bool:
        """Can last ``component`` be matched against a directory's links alone (a non-globstar pattern)?"""
        if component != self._links_only_component:
            self._links_only_component = component
            self._links_only_answer = _component_is_pattern(component) and not (
                component == _GLOBSTAR and not self.default_semantics
            )
        return self._links_only_answer

    def _linked_matches(self, reached: _Reached, component: str) -> list[_Reached]:
        """The links in ``reached`` that last pattern ``component`` matches."""
        links = self.listings.link_entries(reached.path)
        if not links:
            return []
        pattern = _component_regex(component, not self.default_semantics)
        if pattern is None:
            raise _WordGlobStopped(_WORD_GLOB_UNREADABLE_PATTERN)
        hidden = component.startswith(".") or not self.default_semantics
        return [
            _Reached(f"{reached.path.rstrip('/')}/{listed.name}", True)
            for listed in links
            if (hidden or not listed.name.startswith("."))
            and pattern.match(listed.name) is not None
        ]

    def _literal(self, reached: _Reached, component: str, last: bool) -> list[_Reached]:
        """``component`` spelled out: one probe, physical ``..`` kept as written."""
        joined = f"{reached.path.rstrip('/')}/{component}"
        probed = self.listings.probe(joined)
        if probed is None:
            return []
        is_link, is_directory = probed
        if not last:
            if is_directory is None:
                raise _WordGlobStopped(_WORD_GLOB_UNREADABLE)
            if not is_directory:
                return []
        return [_Reached(joined, reached.via_link or (is_link and component != _PARENT))]

    def _keep(self, reached: _Reached, listed: _ListedEntry, last: bool) -> list[_Reached]:
        """The match ``listed`` makes: any entry when ``last``, else only a directory."""
        found = _Reached(
            f"{reached.path.rstrip('/')}/{listed.name}", reached.via_link or listed.is_link
        )
        if not last and not _leads_to_directory(listed):
            return []
        return [found]

    def _globstar(self, reached: _Reached, last: bool) -> list[_Reached]:
        """``**`` with globstar on: ``reached`` and everything below it, never through a link."""
        found = [reached]
        pending = [reached]
        while pending:
            directory = pending.pop()
            for listed in self.listings.entries(directory.path):
                child = _Reached(
                    f"{directory.path.rstrip('/')}/{listed.name}",
                    directory.via_link or listed.is_link,
                )
                is_directory = _leads_to_directory(listed)
                if last or is_directory:
                    found.append(child)
                if is_directory and not listed.is_link:
                    pending.append(child)
            if len(found) > GLOB_WORD_FRONTIER_CAP:
                raise _WordGlobStopped(_WORD_GLOB_TOO_WIDE)
        return found


def _leads_to_directory(listed: _ListedEntry) -> bool:
    """Does ``listed`` lead to a directory (through a link too); a loop does not.

    The answer is kept on the entry; an entry whose answer cannot be read is
    asked again, and stops the expansion, each time it is met.
    """
    if listed.leads_to_directory is None:
        try:
            listed.leads_to_directory = listed.entry.is_dir()
        except OSError as exc:
            if exc.errno != errno.ELOOP and exc.errno not in _ABSENT_ERRNOS:
                raise _WordGlobStopped(_WORD_GLOB_UNREADABLE) from exc
            listed.leads_to_directory = False
    return listed.leads_to_directory


def holds_extglob_opener(text: str) -> bool:
    """Does ``text`` hold an extglob opener (``@(``, ``!(``...), a glob with none of ``*?[``?"""
    return _EXTGLOB_OPENER.search(text) is not None


def _component_is_pattern(component: str) -> bool:
    """Is ``component`` a pattern bash may expand: a wildcard, a bracket or an extglob."""
    return (
        any(char in _GLOB_CHARACTERS for char in component)
        or _EXTGLOB_OPENER.search(component) is not None
    )


#: What each extglob operator makes of its (already translated) alternatives;
#: ``!(...)`` is read as anything, the superset of what it matches.
_EXTGLOB_REGEX: Final[dict[str, str]] = {
    "?": "(?:{})?",
    "*": "(?:{})*",
    "+": "(?:{})+",
    "@": "(?:{})",
    "!": ".*",
}
_ANY_NAME_REGEX: Final[str] = ".*"


#: What an extglob group with no option left reads as: it matches the empty
#: name for ``?(`` and ``*(``, any name for ``!(``, and nothing for ``@(``/``+(``.
_EMPTY_GROUP_REGEX: Final[dict[str, str]] = {"?": "", "*": "", "!": ".*", "@": "(?!)", "+": "(?!)"}


def _glob_components(word: str) -> list[str]:
    """``word`` split at each ``/`` outside an extglob group, empty and ``.`` parts dropped.

    Bash reads an extglob group that holds a ``/`` (``@(/|*)``) as ONE path
    component, so the ``/`` is not a split point. The word is in the canonical
    form of :func:`_canonical_group`: a backslash escape and, inside a group,
    a bracket expression are literal text, so a ``\\)`` or ``[)]`` does not
    close it. A group that never closes keeps the rest of the word as one
    component, which :func:`_component_regex` reads as unreadable.
    """
    components: list[str] = []
    start = 0
    depth = 0
    index = 0
    while index < len(word):
        char = word[index]
        # Outside a group an escaped slash still separates path components.
        slash_escape = char == "\\" and word[index + 1 : index + 2] == "/" and not depth
        if (
            not slash_escape
            and (depth or char == "\\")
            and (span_end := _literal_span_end(word, index)) is not None
        ):
            index = span_end
            continue
        if _EXTGLOB_OPENER.match(word, index) is not None:
            depth += 1
            index += 2
            continue
        if depth and char == "(":
            depth += 1
        elif depth and char == ")":
            depth -= 1
        elif char == "/" and not depth:
            components.append(word[start:index])
            start = index + 1
        index += 1
    components.append(word[start:])
    return [part for part in components if part not in ("", ".")]


def _literal_span_end(text: str, index: int) -> int | None:
    """Where the escape or bracket expression at ``text[index]`` ends, else None.

    Inside an extglob group each is literal text as far as the group's own
    parens go: ``\\)`` and ``[)]`` do not close it. A ``[`` with no ``]`` is
    a plain character. Quotes never reach here: the canonical form has none.
    """
    char = text[index]
    if char == "\\":
        return min(index + 2, len(text))
    if char == "[":
        start = index + 1
        if text[start : start + 1] in tuple(_BRACKET_NEGATORS):
            start += 1
        if text[start : start + 1] == "]":
            start += 1
        close = text.find("]", start)
        return None if close == -1 else close + 1
    return None


def _group_close(component: str, start: int) -> int:
    """Index of the ``)`` that closes the extglob group whose body begins at ``start``; -1 if none."""
    index = start
    while index < len(component):
        span_end = _literal_span_end(component, index)
        if span_end is not None:
            index = span_end
        elif component[index] == ")":
            return index
        else:
            index += 1
    return -1


def _extglob_regex(component: str) -> str | None:
    """Regex for a component holding extglob groups; None when a group does not close.

    The component is in canonical form (:func:`_canonical_group`), so ``\\c`` is
    a literal ``c`` and every other paren, ``|`` and ``/`` is syntax. No name
    holds a ``/``, so an option that does can never match: it is dropped and
    the rest compiled, a literal character escaped in the regex. A group left
    with no option reads by :data:`_EMPTY_GROUP_REGEX` (the jq ``+(.b//"")``
    matches nothing). A group that does not close anywhere in the word is a
    bash syntax error (None, so the caller fails closed). Anything not
    modelled (an expansion, a nested group, a bracket expression) widens the
    component to any name.
    """
    if _has_unescaped(component, _UNMODELLED):
        return _ANY_NAME_REGEX
    parts: list[str] = []
    widened = False
    index = 0
    while index < len(component):
        opener = _EXTGLOB_OPENER.match(component, index)
        if opener is None:
            widened = widened or component[index] in _UNTRANSLATED_IN_EXTGLOB
            parts.append(_shell_glob_regex(component[index]))
            index += 1
            continue
        close = _group_close(component, opener.end())
        if close == -1:
            return None
        body = component[opener.end() : close]
        if _has_unescaped(body, "("):
            return _ANY_NAME_REGEX
        alternatives: list[str] = []
        for option in _split_options(body):
            regex = _option_regex(option)
            if regex is None:
                widened = True
            elif "/" not in option:
                alternatives.append(regex)
        operator = component[index]
        if not alternatives:
            parts.append(_EMPTY_GROUP_REGEX[operator])
        else:
            parts.append(_EXTGLOB_REGEX[operator].format("|".join(alternatives)))
        index = close + 1
    return _ANY_NAME_REGEX if widened else "".join(parts)


def _has_unescaped(text: str, chars: str) -> bool:
    """Does ``text`` hold any of ``chars`` outside a ``\\c`` escape?"""
    index = 0
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] in chars:
            return True
        else:
            index += 1
    return False


def _split_options(body: str) -> list[str]:
    """``body`` split at each ``|`` that is not escaped."""
    options: list[str] = []
    start = 0
    index = 0
    while index < len(body):
        if body[index] == "\\":
            index += 2
        else:
            if body[index] == "|":
                options.append(body[start:index])
                start = index + 1
            index += 1
    options.append(body[start:])
    return options


def _option_regex(option: str) -> str | None:
    """Regex for one canonical group option; None when it holds a bracket expression.

    A bracket expression is not read here (the caller widens), and an option
    holding a ``/`` is returned as is: the caller drops it, since no name
    holds one.
    """
    if _has_unescaped(option, _UNTRANSLATED_IN_EXTGLOB):
        return None
    parts: list[str] = []
    run: list[str] = []
    index = 0
    while index < len(option):
        if option[index] == "\\":
            parts.append(_shell_glob_regex("".join(run)))
            run = []
            parts.append(re.escape(option[index + 1 : index + 2]))
            index += 2
        else:
            run.append(option[index])
            index += 1
    parts.append(_shell_glob_regex("".join(run)))
    return "".join(parts)


#: Distinct word components whose translation is kept; a command repeats few of them.
_COMPONENT_REGEX_CACHE_SIZE: Final[int] = 4096


@functools.lru_cache(maxsize=_COMPONENT_REGEX_CACHE_SIZE)
def _component_regex(component: str, ignore_case: bool = True) -> re.Pattern[str] | None:
    """``component`` as a whole-name regex matching at least what bash would; None if unreadable.

    Every shell pattern this module matches is read here (Ledger 00474 N716):
    a plain glob by :func:`_shell_glob_regex`, an extglob (``@(a|b)``) by
    :func:`_extglob_regex`; one whose group does not close in the component
    cannot be read: None. ``ignore_case`` is for a caller that cannot rule
    ``nocaseglob`` in or out: a name matches under EITHER reading, since a
    case-blind negated bracket (``[!b]``) excludes ``B``, which bash's default matches.
    """
    if _EXTGLOB_OPENER.search(component) is not None:
        translated = _extglob_regex(component)
        if translated is None:
            return None
    else:
        translated = _shell_glob_regex(component)
    either = f"(?:{translated})|(?i:{translated})" if ignore_case else translated
    try:
        return re.compile(f"(?s:{either})\\Z")
    except re.error as error:
        # A bracket regex cannot spell (a reversed range): read as anything (fail closed).
        log_and_continue(
            logger, error, reason="a glob the regex engine refuses is read as any name"
        )
        return re.compile(f"(?s:{_ANY_NAME_REGEX})\\Z")


def _shell_glob_regex(pattern: str) -> str:
    """Regex source for plain glob ``pattern`` (``*``, ``?``, brackets), at least as wide as bash.

    A backslash may be an escape or, in a word already dequoted, a literal
    character: it becomes an optional literal backslash and the next character
    keeps its glob meaning, which covers both readings. The two readings of a
    bracket with a backslash in it or right before it can close in different
    places, so from there to the last ``]`` anything matches; what follows holds
    no bracket and is read as usual (GitHub #842). A bracket holding a collating
    symbol makes the whole component anything; any other bracket is read exactly by :func:`_bracket_regex`, and
    one that does not close is a literal ``[``.
    """
    parts: list[str] = []
    last_close = pattern.rfind("]")
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "[" and index < last_close:
            bracket = _bracket_regex(pattern, index)
            end = len(pattern) if bracket is None else bracket[1]
            if "\\" in pattern[max(index - 1, 0) : end]:
                parts.append(_ANY_NAME_REGEX)
                index = last_close + 1
                continue
            if bracket is not None:
                regex, index = bracket
                if regex == _ANY_NAME_REGEX:
                    return _ANY_NAME_REGEX
                parts.append(regex)
                continue
        parts.append(_GLOB_CHARACTER_REGEX.get(char) or re.escape(char))
        index += 1
    return "".join(parts)


#: What a glob character outside a bracket reads as.
_GLOB_CHARACTER_REGEX: Final[dict[str, str]] = {"*": ".*", "?": ".", "\\": "\\\\?"}
#: Openers of a POSIX class (``[:alpha:]``), equivalence class or collating symbol in a bracket.
_BRACKET_CLASS_KINDS: Final[str] = ":=."
#: The class kind that may stand for more than one character (``[.ch.]``).
_BRACKET_COLLATING: Final[str] = "."
#: What a bracket is read as when its members are not told apart: any one character.
_ANY_CHARACTER_REGEX: Final[str] = "[^/]"
#: Characters that negate a bracket when they come first: bash takes ``^`` as well as ``!``.
_BRACKET_NEGATORS: Final[str] = "!^"
#: Characters :func:`_extglob_regex` does not translate beside a group.
_UNTRANSLATED_IN_EXTGLOB: Final[str] = "[\\\"'"


def _bracket_regex(pattern: str, start: int) -> tuple[str, int] | None:
    """The bracket opening at ``pattern[start]`` as regex source, and the index after it.

    Read as bash reads it: ``!`` or ``^`` negates only right after the opening
    ``[``; a ``]`` right after that (or after the negator) is a member; a ``[``
    inside is a member; ``a-z`` is a range. A reversed range, which the locale's order
    may fill, and a named class (``[:alpha:]``) make it any ONE character (GitHub #1192).
    A collating symbol, or a class that does not close, answers
    :data:`_ANY_NAME_REGEX` for the whole component. None when the bracket does
    not close: bash reads its ``[`` literally.
    """
    index = start + 1
    negated = index < len(pattern) and pattern[index] in _BRACKET_NEGATORS
    if negated:
        index += 1
    members: list[str] = []
    first = True
    any_character = False
    while index < len(pattern):
        char = pattern[index]
        if char == "]" and not first:
            if any_character:
                return _ANY_CHARACTER_REGEX, index + 1
            prefix = "^" if negated else ""
            return f"[{prefix}{''.join(members)}]", index + 1
        first = False
        following = pattern[index + 1] if index + 1 < len(pattern) else ""
        if char == "[" and following and following in _BRACKET_CLASS_KINDS:
            closed = pattern.find(f"{following}]", index + 2)
            if following == _BRACKET_COLLATING or closed < 0:
                return _ANY_NAME_REGEX, len(pattern)
            any_character = True
            index = closed + 2
            continue
        if following == "-" and index + 2 < len(pattern) and pattern[index + 2] != "]":
            if pattern[index + 2] < char:
                any_character = True
                index += 3
                continue
            members.append(f"{re.escape(char)}-{re.escape(pattern[index + 2])}")
            index += 3
            continue
        members.append(re.escape(char))
        index += 1
    return None


def _component_spells(spelling: str, name: str, *, ignore_case: bool = True) -> bool:
    """Could word component ``spelling`` (a glob or not) name the entry ``name``?

    A pattern is read case-blind unless the caller knows ``nocaseglob`` is off;
    a literal component is compared exactly, as bash compares it.
    """
    if not _component_is_pattern(spelling):
        return spelling == name
    pattern = _component_regex(spelling, ignore_case)
    return pattern is None or pattern.match(name) is not None


def expand_word_glob(
    base: str, pattern: str, *, default_semantics: bool = False
) -> Bounded[list[str]]:
    """Each path globbed word ``pattern`` matches from ``base`` that passes through a link.

    Ledger 00474 N710: a glob in ANY part of a word is expanded, not only its
    first, so a link it reaches is judged like the literal word reaching it.
    A match on no link (and from a ``base`` reached through none) resolves to
    its own spelling, which the spelling checks already judged, so it is
    neither returned nor counted against :data:`GLOB_WORD_MATCH_CAP`.

    ``default_semantics`` is bash's default globbing (no ``dotglob``, no
    ``globstar``); anything else is read as the wider of the two, so a dot name
    matches a wildcard and ``**`` descends. Reads are shared with every other
    word of the command (:func:`link_scan_scope`): at most
    :data:`GLOB_LISTING_CAP` distinct directories are listed or probed in all,
    and one step keeps at most :data:`GLOB_WORD_FRONTIER_CAP` paths. An
    expansion that cannot finish (past a cap, a directory that cannot be
    listed, an entry that cannot be classified) is a stopped walk, never "no
    match": callers fail closed on it.
    """
    absolute = pattern.startswith("/")
    start = "/" if absolute else base
    walk = _WordGlobWalk(default_semantics=default_semantics, listings=_glob_listings())
    components = _glob_components(pattern)
    try:
        if walk.listings.exhausted:
            # Spent is spent: a later word is not judged on what the budget happened to cover.
            raise _WordGlobStopped(_WORD_GLOB_TOO_WIDE)
        linked_base = not absolute and walk.listings.starts_through_link(start)
        current = [_Reached(start, linked_base)]
        for depth, component in enumerate(components):
            last = depth == len(components) - 1
            # One entry per path: a path met through a link on any route keeps that mark.
            following: dict[str, bool] = {}
            for reached in current:
                for found in walk.step(reached, component, last):
                    following[found.path] = following.get(found.path, False) or found.via_link
                if not last and len(following) > GLOB_WORD_FRONTIER_CAP:
                    raise _WordGlobStopped(_WORD_GLOB_TOO_WIDE)
            current = [_Reached(path, via_link) for path, via_link in following.items()]
            if not current:
                return finished([])
        for reached in current:
            walk.count_match(reached)
    except _WordGlobStopped as stop:
        log_and_continue(
            logger,
            stop,
            reason="a globbed word whose expansion cannot finish is judged as reaching a link (fail closed)",
            level=logging.DEBUG,
        )
        return stopped([], f"{stop} (`{pattern}`)")
    return finished([reached.path for reached in current if reached.via_link])


def _glob_bases(form: str, cwds: tuple[str, ...]) -> list[str]:
    """Where relative globbed ``form`` is expanded from: the cwds a link can be met in."""
    if form.startswith("/"):
        return ["/"]
    bases: list[str] = list(cwds)
    if isinstance(cwds, CwdSet):
        bases = [*cwds.link_dirs, *cwds.bases_above_scanned(form)]
    if not bases:
        bases = [str(Path.cwd())]
    return list(dict.fromkeys(base for base in bases if base))


def _glob_link_mention(
    token: str,
    cwds: tuple[str, ...],
    patterns: tuple[str, ...],
    project_root: str | None,
    *,
    default_semantics: bool,
) -> str | None:
    """The protected glob a match of globbed ``token`` reaches through a link (N710).

    Each match is judged by :func:`_link_mention`, exactly as the literal word
    naming it would be. An expansion that cannot finish raises
    :class:`IncompleteScanError`, which the guard denies. An extglob, which the
    protected-file index does not read, also has every match judged by its own
    spelling (:func:`_glob_spelling_mention`).
    """
    for form in _normalised_token_forms(token):
        if "\0" in form or form.startswith("~"):
            continue
        extglob = _EXTGLOB_OPENER.search(form) is not None
        if not _is_glob_shaped(form) and not extglob:
            continue
        for base in _glob_bases(form, cwds):
            if extglob:
                components = _glob_components(form)
                found = _glob_spelling_mention(base, components, patterns, project_root, form)
                if found is not None:
                    return found
            expanded = expand_word_glob(base, form, default_semantics=default_semantics)
            for match in expanded.required():
                found = _link_mention(match, cwds, patterns, project_root)
                if found is not None:
                    return found
    return None


#: Why :func:`scan_project_links` stopped.
_SCAN_PAST_CAP: Final[str] = "the project link scan stopped at its directory cap"
_SCAN_UNCLASSIFIED: Final[str] = "the project link scan met a link whose target cannot be told"
_SCAN_UNLISTED: Final[str] = "the project link scan met a directory it cannot list"
#: Why a walk marked itself unscanned without a scan stopping.
_MOVES_PAST_CAP: Final[str] = "the directories a move could land in passed their cap"
_CDPATH_UNEXPANDED: Final[str] = "a CDPATH entry is only known to the shell"
#: The unscanned causes that are only time or size (GitHub #958).
_BUDGET_SCAN_STOPS: Final[frozenset[str]] = link_index.BUDGET_STOP_REASONS | {
    _SCAN_PAST_CAP,
    _MOVES_PAST_CAP,
}
#: Why a word past the directory cap cannot be placed when a directory refuses its listing.
_DIRECTORY_UNLISTED: Final[str] = "the directory `{directory}` cannot be listed"


def scan_project_links(root: str) -> Bounded[LinkScan]:
    """Where a computed ``cd`` could leave a relative word dangerous, and whether that is all.

    Two kinds of directory under ``root``, breadth first:

    - Review 614b R4: each directory that holds a link. A link is read through
      only from the directory holding it.
    - Review 614c N1: each link whose target is a directory. A computed ``cd``
      can land INSIDE it, and a relative glob read there (``cat .e*``) is read
      from the link's target, which may be outside the project.

    ``.git`` is entered (bash can move into it) and links are not followed. A directory that cannot
    be listed is counted as holding a link and stops the scan, since what lies
    under it is unknown (fail closed). An entry the scan
    cannot classify does not end the listing (independent review D1). The scan
    is incomplete when it stops after :data:`LINK_SCAN_DIRECTORY_CAP`
    directories, finds more directory links than that, or meets a link whose
    target cannot be told (independent review D2): a caller then denies.
    Reused only within one :func:`link_scan_scope`.
    """
    held_scans = _link_scan_scope.get()
    if held_scans is not None and root in held_scans:
        return held_scans[root]
    scan = _scan_from_index(root)
    if scan is None:
        scan = _walk_project_links(root)
    if held_scans is not None:
        held_scans[root] = scan
    return scan


def _scan_from_index(root: str) -> Bounded[LinkScan] | None:
    """The scan read from the verified link index (Plan 00623); None while it is not built.

    Up to :data:`LINK_SCAN_DIRECTORY_CAP` directories, each is a real base the
    walkers judge a word from. Past it (N669/N670: ``node_modules/.bin`` in
    every package) only the directory links stay bases, bounded by
    :data:`INDEXED_DIRECTORY_LINK_CAP` since each is a place a ``cd`` can land
    outside the index; every link path, bounded by :data:`INDEXED_LINK_CAP`,
    judges a word by name (:class:`LinkNames`). Past either bound the scan stops;
    past only the directory-link bound it still carries every link path's name
    (GitHub #607), so a word after a computed move is judged by name.
    """
    indexed = link_index.link_scan_for(root)
    if indexed is None:
        return None
    links = indexed.value.directory_links
    found = LinkScan(
        directories=tuple(dict.fromkeys((*indexed.value.holding, *links))),
        directory_links=links,
    )
    if not indexed.complete:
        return stopped(found, indexed.reason)
    if len(found.directories) <= LINK_SCAN_DIRECTORY_CAP:
        return finished(found)
    if len(indexed.value.links) > INDEXED_LINK_CAP:
        return stopped(found, _SCAN_PAST_CAP)
    if len(links) > INDEXED_DIRECTORY_LINK_CAP:
        if not _directory_links_stay_inside(root, links):
            # Each one out is a place a `cd` can land outside the index, holding links
            # no name in it accounts for.
            return stopped(found, _SCAN_PAST_CAP)
        # GitHub #607: every link path a `cd` can land among is still known, so a word
        # is judged by name (:func:`_unscanned_word_may_reach`); the scan stays
        # stopped, as the directory links past their bound are no bases.
        return stopped(
            LinkScan(
                directories=found.directories,
                directory_links=links,
                named=LinkNames(indexed.value.links),
            ),
            _SCAN_PAST_CAP,
        )
    return finished(
        LinkScan(directories=links, directory_links=links, named=LinkNames(indexed.value.links))
    )


def _directory_links_stay_inside(root: str, links: Sequence[str]) -> bool:
    """Does each of ``links`` lead to a directory inside ``root``, whose links the index holds?

    Bounded by :data:`INDEXED_INSIDE_CHECK_CAP`; past it, or for a link that
    does not resolve, the answer is no (fail closed).
    """
    if len(links) > INDEXED_INSIDE_CHECK_CAP:
        return False
    real_root = os.path.realpath(root)
    for link in links:
        try:
            real = os.path.realpath(link, strict=True)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a directory link that does not resolve may lead outside the index (fail closed)",
                level=logging.DEBUG,
            )
            return False
        if real != real_root and not real.startswith(real_root.rstrip("/") + "/"):
            return False
    return True


def _walk_project_links(root: str) -> Bounded[LinkScan]:
    """The bounded per-call walk, used until the link index is built."""
    holding: list[str] = []
    directory_links: list[str] = []
    queue = [os.path.normpath(root)]
    visited = 0
    unclassified = False
    unlisted: str | None = None
    while queue and visited < LINK_SCAN_DIRECTORY_CAP:
        directory = queue.pop(0)
        visited += 1
        has_link = False
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        has_link = True
                        kind = _link_kind(entry)
                        if kind is _LinkKind.UNKNOWN:
                            unclassified = True
                        elif kind is _LinkKind.DIRECTORY:
                            directory_links.append(entry.path)
                    elif _entry_may_be_directory(entry):
                        queue.append(entry.path)
        except (FileNotFoundError, NotADirectoryError) as exc:
            # GitHub #994: removed (or replaced by a file) since it was queued; it holds
            # no link and no `cd` lands in it, so the scan is not stopped by it.
            log_and_continue(
                logger,
                exc,
                reason="a directory removed while the link scan walked it holds no link",
                level=logging.DEBUG,
            )
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a directory that cannot be listed may hold a link, so it is judged as one that does (fail closed)",
                level=logging.DEBUG,
            )
            has_link = True
            # What lies under it is unknown too: bash can move through a directory
            # it cannot list, so the scan did not reach everything (Plan 00623 review).
            unlisted = unlisted or directory
        if has_link:
            holding.append(directory)
    kept_links = tuple(directory_links[:LINK_SCAN_DIRECTORY_CAP])
    found = LinkScan(
        directories=tuple(dict.fromkeys((*holding, *kept_links))),
        directory_links=kept_links,
    )
    if queue or len(directory_links) > LINK_SCAN_DIRECTORY_CAP:
        return stopped(found, _SCAN_PAST_CAP)
    if unlisted is not None:
        return stopped(found, f"{_SCAN_UNLISTED}: `{unlisted}`")
    if unclassified:
        return stopped(found, _SCAN_UNCLASSIFIED)
    return finished(found)


def _may_change_directory(segment: str) -> bool:
    """Could ``segment`` change directory: ``cd``/``pushd``, or a :data:`_CHDIR_OPTIONS` option?

    The cheap, sound gate in front of :func:`_shell_words`: a False here is
    a segment the walker would also have found no directory change in.
    """
    unquoted = segment.translate(_SHLEX_REMOVED_CHARS)
    if any(name in unquoted for name in _DIRECTORY_CHANGE_COMMANDS):
        return True
    # Review D3: the option may sit in a cluster (`-iC`) or be abbreviated (`--chd`).
    return any(
        name in unquoted
        and (
            short in unquoted
            or (name != _GIT_EXECUTABLE and _CLUSTER_HOLDING[name].search(unquoted) is not None)
            or (long is not None and long[: len("--") + 1] in unquoted)
        )
        for name, (short, long) in _CHDIR_OPTIONS.items()
    )


def _may_be_relative_path(token: str) -> bool:
    """Could ``token`` be a relative path a link could lie on (not absolute, an option or computed)?"""
    if not token or token.startswith(("/", "~", "-")) or "\0" in token or "$" in token:
        return False
    return any(part not in ("", ".") for part in token.split("/"))


def _listed_kind(entry: os.DirEntry[str]) -> tuple[bool, bool]:
    """``(is a link, is a directory)`` for one entry; an unclassifiable entry costs only itself.

    Ledger 00474 N709: one pair of links pointing at each other made the whole
    directory unlistable, and so every relative word after a computed move a
    finding. A link loop leads nowhere a word can open (as in :func:`_link_kind`);
    any other entry that cannot be classified is counted as a link to a
    directory, so a word naming it is still a finding (fail closed).
    """
    try:
        is_link = entry.is_symlink()
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="an entry that cannot be classified may be a link, so a word naming it is a finding (fail closed)",
            level=logging.DEBUG,
        )
        return (True, True)
    if not is_link:
        return (False, _entry_may_be_directory(entry))
    kind = _link_kind(entry)
    return (True, kind is not _LinkKind.OTHER)


class CwdSet(tuple[str, ...]):
    """The directories a command may run in, and which of them really exist.

    The tuple itself is every directory, placed lexically (Ledger 00474 N221),
    and is what a spelling or glob is matched from. ``link_dirs`` are the first
    :data:`LINK_DIRECTORY_CAP` that exist: a link can only be met in a directory
    that exists, so only these cost a filesystem call per word. ``overflowed``
    says more existed than that; a relative word that :meth:`could_be_link`
    in one of the rest is then a finding rather than an unchecked word.
    """

    link_dirs: tuple[str, ...]
    overflowed: bool
    unscanned: bool
    #: A cause of ``unscanned``, one that is not only time or size if there is any: the guard
    #: warns, naming it (GitHub #958, #965).
    scan_stop: str | None
    named: LinkNames | None
    #: Words every occurrence of which is a command's name or a ``cd`` operand
    #: (GitHub #406): neither is a path the shell reads, so an unfinished scan
    #: does not make them a finding.
    not_read: frozenset[str]
    #: Words every occurrence of which is the operand of a ``cd`` (GitHub #464): a ``cd``
    #: operand (the `..` of a walk-up loop, or any other directory) is a move, so it is no
    #: read even past the directory cap.
    moved_only: frozenset[str]
    #: Some move leads to a place only the running shell knows (GitHub #1184).
    unplaced_move: bool
    _by_name: dict[str, list[str]]
    _existing: tuple[str, ...]
    _listings: dict[str, dict[str, tuple[bool, bool]] | None]

    def __new__(
        cls,
        lexical: Iterable[str],
        existing: Sequence[str],
        *,
        unscanned: bool = False,
        scanned: Sequence[str] = (),
        named: LinkNames | None = None,
        not_read: frozenset[str] = frozenset(),
        moved_only: frozenset[str] = frozenset(),
        unscanned_causes: Sequence[str] = (),
        unplaced_move: bool = False,
    ) -> "CwdSet":
        instance = super().__new__(cls, tuple(dict.fromkeys(lexical)))
        instance.not_read = not_read
        instance.moved_only = moved_only
        instance.unplaced_move = unplaced_move
        instance.link_dirs = tuple(existing[:LINK_DIRECTORY_CAP])
        # Past the scan cap the holding directories are judged by name, never one by
        # one, so the set is past LINK_DIRECTORY_CAP whatever ``existing`` holds.
        instance.overflowed = len(existing) > LINK_DIRECTORY_CAP or named is not None
        instance.named = named
        # A computed move's link scan did not finish (review D2).
        instance.unscanned = unscanned
        causes = sorted(unscanned_causes if unscanned else (), key=_BUDGET_SCAN_STOPS.__contains__)
        instance.scan_stop = causes[0] if causes else None
        instance._by_name = {}
        for directory in scanned:
            instance._by_name.setdefault(Path(directory).name, []).append(directory)
        instance._existing = tuple(existing)
        instance._listings = {}
        return instance

    def names_link(self, word: str) -> bool:
        """Is ``word`` the name of a scanned link-holding directory, a directory link or an indexed link?

        GitHub #607: past an unfinished scan these are the names the guard
        knows a link by; a plain word naming one is still judged a read of it.
        """
        return word in self._by_name or (self.named is not None and self.named.names(word))

    def link_names(self) -> Iterable[str]:
        """Every name :meth:`names_link` is true of."""
        named: Iterable[str] = () if self.named is None else self.named.link_names()
        return itertools.chain(self._by_name, named)

    def bases_above_scanned(self, token: str) -> list[str]:
        """Where a computed move could leave ``token`` passing through a scanned directory.

        Round 6 class sweep: the scan names each directory holding a link, but
        the shell may be ABOVE one, and ``a/late`` read there reaches the link
        in ``a``. For each scanned ``.../x/a`` whose trailing components spell
        the word's leading ones, the directory they hang from is a base.
        """
        if not self._by_name or not _may_be_relative_path(token):
            return []
        components = [part for part in token.split("/") if part not in ("", ".")]
        if ".." in components:
            # Plan 00623 final review: before the first `..` the spelled names are
            # real directories the shell passes through, so a scanned one is met.
            leading = components[: components.index("..")]
            return self._bases_spelling(leading, len(leading))
        return self._bases_spelling(components, len(components) - 1)

    def _bases_spelling(self, spelled: list[str], deepest: int) -> list[str]:
        """Each base from which ``spelled``'s first ``deepest`` components reach a scanned directory."""
        bases: list[str] = []
        for depth in range(1, deepest + 1):
            # Ledger 00474 N710: a globbed component spells every scanned name it matches.
            for directory in self._scanned_named(spelled[depth - 1]):
                parts = directory.split("/")
                if len(parts) > depth and all(
                    _component_spells(spelling, name)
                    for spelling, name in zip(spelled[:depth], parts[-depth:], strict=True)
                ):
                    bases.append("/".join(parts[:-depth]) or "/")
        return list(dict.fromkeys(bases))

    def _scanned_named(self, spelling: str) -> list[str]:
        """The scanned directories whose own name ``spelling`` spells."""
        if not _component_is_pattern(spelling):
            return self._by_name.get(spelling, [])
        return [
            directory
            for name, directories in self._by_name.items()
            if _component_spells(spelling, name)
            for directory in directories
        ]

    def collapsed_above_scanned(self, token: str) -> list[str]:
        """Where a ``token`` holding ``..`` lands past a scanned directory, read after a computed move.

        Plan 00623 final review: bash takes ``..`` physically, so once the
        spelled names before it are real directories the word goes on from its
        collapsed spelling, read from wherever a leading ``..`` lands: another
        project directory a computed move could equally have reached.
        """
        if not self._by_name or not _may_be_relative_path(token):
            return []
        components = [part for part in token.split("/") if part not in ("", ".")]
        if ".." not in components:
            return []
        collapsed = [part for part in os.path.normpath("/".join(components)).split("/") if part]
        while collapsed and collapsed[0] == "..":
            collapsed.pop(0)
        word = "/".join(collapsed)
        return [
            f"{base.rstrip('/')}/{word}"
            for base in self._bases_spelling(collapsed, len(collapsed) - 1)
        ]

    def _listing(self, directory: str) -> dict[str, tuple[bool, bool]] | None:
        """``name -> (is a link, is a directory)`` for ``directory``; None when it cannot be listed."""
        if directory not in self._listings:
            try:
                with os.scandir(directory) as entries:
                    self._listings[directory] = {
                        entry.name: _listed_kind(entry) for entry in entries
                    }
            except OSError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="a directory the command moves to that cannot be listed may hold a link, so a relative word read there is a finding (fail closed)",
                    level=logging.DEBUG,
                )
                self._listings[directory] = None
        return self._listings[directory]

    @fails_closed
    def could_be_link(self, token: str) -> bool:
        """Could relative ``token`` pass through a link in some existing directory?

        One listing per directory, not one call per word per directory. A first
        component that is ``..``, a link, or a glob matching a link counts; so does
        a deeper path whose real location differs from its spelling, a glob in a
        later part being expanded (:func:`expand_word_glob`). A directory
        that cannot be listed is passed over (:attr:`unlisted` names it). Past the
        scan cap, a word that :meth:`LinkNames.reaches` a link counts too.
        """
        if not _may_be_relative_path(token):
            return False
        if self.named is not None and self.named.reaches(token):
            return True
        components = [part for part in token.split("/") if part not in ("", ".")]
        first = components[0]
        if first == "..":
            return True
        globbed = _component_is_pattern(first)
        # Ledger 00474 N710: a glob past the first part is expanded, never realpath-ed as text.
        later_globbed = any(_component_is_pattern(part) for part in components[1:])
        for directory in self._existing:
            listing = self._listing(directory)
            if listing is None:
                continue
            if globbed:
                hits = [kind for name, kind in listing.items() if _component_spells(first, name)]
            else:
                hits = [listing[first]] if first in listing else []
            for is_link, is_dir in hits:
                if is_link:
                    return True
                if is_dir and len(components) > 1:
                    if globbed:
                        return True
                    if later_globbed:
                        expanded = expand_word_glob(directory, "/".join(components))
                        if not expanded.complete or expanded.value:
                            return True
                    elif _realpath_if_resolvable(f"{directory}/{token}") is not None:
                        return True
        return False

    @property
    def unlisted(self) -> str | None:
        """The first existing directory that cannot be listed: what a word meets there is unknown."""
        return next((path for path in self._existing if self._listing(path) is None), None)

    def link_bases(self, token: str) -> tuple[str, ...] | None:
        """Every existing directory a relative ``token`` can be resolved from; None: cannot tell.

        Past :data:`LINK_DIRECTORY_CAP` the word is resolved (a glob: expanded)
        from each directory whose listing holds an entry its first component
        spells, so the verdict is the one a smaller project gets rather than
        "could be a link". In a project judged by name only (GitHub #394), each
        directory an indexed link hangs from that the word reaches
        (:meth:`LinkNames.bases`) is a base too. A directory that cannot be
        listed is none (:attr:`unlisted` names it). A ``..`` or a parameter
        expansion (a ``${X:-creds}`` default is never substituted, so expanding its
        text literally would match nothing, :func:`_resolvable_by_name`) is None,
        and the caller fails closed.
        """
        if not _may_be_relative_path(token) or not _resolvable_by_name(token):
            return None
        components = [part for part in token.split("/") if part not in ("", ".")]
        if _PARENT in components:
            return None
        first = components[0]
        globbed = _component_is_pattern(first)
        bases: list[str] = []
        for directory in self._existing:
            listing = self._listing(directory)
            if listing is None:
                continue
            if globbed:
                held = any(_component_spells(first, name) for name in listing)
            else:
                held = first in listing
            if held:
                bases.append(directory)
        if self.named is not None:
            bases.extend(self.named.bases(components))
        return tuple(dict.fromkeys(bases))


#: A here-doc operator (`<<`, `<<-`), never the here-string `<<<`.
_HEREDOC_OPENER: Final[re.Pattern[str]] = re.compile(r"(?<!<)<<(?!<)")


class _DirectoryWalk:
    """The directories a command moves through, gathered word by word (review F1)."""

    def __init__(
        self,
        cwd: str | None,
        *,
        cdpath: bool = False,
        command: str = "",
        deadline: float | None = None,
    ) -> None:
        self.command = command
        # Past this monotonic time the walk raises TimeoutError (None: no deadline).
        self.deadline = deadline
        # The CDPATH entries the command assigns, read from it once per walk.
        self._cdpath_entries: list[str | None] | None = None
        # How many relative moves CDPATH may have redirected so far.
        self.cdpath_moves = 0
        self.directories: list[str] = []
        self.existing: dict[str, None] = {}
        self.assigned: dict[str, str] = {}
        # The command names CDPATH: a relative cd may land in any directory it lists.
        self.cdpath = cdpath
        # A computed move's link scan did not finish: where it lands is not known.
        self.unscanned = False
        # A move whose target is in the command's text in no form (GitHub #1184).
        self.unplaced_move = False
        # Why it is unscanned, in order (GitHub #958: only time or size warns).
        self.unscanned_causes: dict[str, None] = {}
        # What a computed move's scan found: a deeper word may pass through one of them.
        self.scanned: dict[str, None] = {}
        # Past the scan cap: the project's link paths, judged by name (N669/N670).
        self.named: LinkNames | None = None
        # Words seen as a bare command name or a cd operand, and words seen anywhere
        # else (a read position): only the first kind that is never the second is kept.
        self.named_only: set[str] = set()
        self.moved_only: set[str] = set()
        self.read: set[str] = set()
        if cwd is not None and Path(cwd).is_absolute():
            self._add(cwd)

    def check_deadline(self) -> None:
        """Raise :class:`TimeoutError` once the walk has run past its deadline.

        The evaluation deadline a guard bound is checked too: a walk started late
        in an evaluation, or in its short re-check, ends with it, not 5 s later.
        """
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise TimeoutError("the directory walk ran past the scan deadline")
        check_evaluation_deadline()

    def cdpath_entries(self) -> list[str | None]:
        """:func:`cdpath_entries` of the command, computed on first use only."""
        if self._cdpath_entries is None:
            self._cdpath_entries = cdpath_entries(self.command)
        return self._cdpath_entries

    def _add(self, directory: str, *, exists: bool | None = None) -> None:
        self.directories.append(directory)
        if directory in self.existing:
            return
        # A directory that cannot be stat-ed (over-long, unreadable) may still
        # be one: it is kept, and nothing read through it is resolved (review 614b).
        if exists if exists is not None else path_is_dir(directory, unreadable_means=True):
            self.existing[directory] = None

    def indeterminate(self) -> None:
        """A move bash computes: read from the project root and every place it could land badly.

        Review 614b R4 and 614c N1: every project directory holding a link, and
        every directory link, found by :func:`scan_project_links`, a bounded
        scan. A scan that did not finish marks the walk ``unscanned``: a
        relative word read after the move is then denied (review D2). A caller
        that also placed the move (git's top level, ``~``) still fails closed:
        its placement rests on state the command can change.
        """
        root = resolve_project_root()
        if root:
            self._add(os.path.normpath(root))
            scan = scan_project_links(root)
            if not scan.complete:
                self.mark_unscanned(scan.reason)
            if scan.value.named is not None:
                self.named = scan.value.named
            for directory in scan.value.directories:
                self._add(directory, exists=True)
                self.scanned[directory] = None

    def mark_unscanned(self, why: str) -> None:
        """Where a later word lands is not known, because of ``why``."""
        self.unscanned = True
        self.unscanned_causes[why] = None

    def to_toplevel(self) -> None:
        """A move to git's top level: an ancestor of where the command is, each one kept.

        It only adds: the computed-move judgement is made too, and a scan that
        did not finish still denies (Plan 00623 review: the top level can be
        moved by config or environment the guard cannot read).
        Past :data:`LINK_DIRECTORY_CAP` bases it is a plain computed move.
        """
        bases = list(dict.fromkeys([*self.directories[-1:], *self.existing]))
        if not bases or len(bases) > LINK_DIRECTORY_CAP + 1 or toplevel_relocated(bases):
            # N667: persisted git config or the environment may put the top level
            # elsewhere, so the move is not placed at an ancestor.
            self.indeterminate()
            return
        root = resolve_project_root()
        for base in bases:
            for ancestor in directory_ancestors(base, root):
                self._add(ancestor)
        # Still fails closed: config or environment the guard cannot read (a
        # split-spelled GIT_WORK_TREE, a core.worktree this command writes) moves it.
        self.indeterminate()

    def assign(self, name: str, value: str) -> None:
        """Record ``name=value``; a value bash would expand is not known, so it is forgotten."""
        if any(char in _WORD_EXPANDING_CHARACTERS for char in value):
            self.assigned.pop(name, None)
        else:
            self.assigned[name] = value

    def _substituted(self, target: str) -> str:
        """``target`` with each ``$NAME``/``${NAME}`` the command assigned literally put in."""
        return _VARIABLE_REFERENCE.sub(
            lambda found: self.assigned.get(found.group(1) or found.group(2), found.group(0)),
            target,
        )

    def _expand(self, target: str) -> None:
        """A globbed move: each directory it matches from where the command may be (review 614b R4)."""
        if Path(target).is_absolute():
            bases: list[str] = ["/"]
        elif self.directories:
            bases = list(dict.fromkeys([self.directories[-1], *self.existing]))
        else:
            bases = []
        found: dict[str, None] = {}
        if len(bases) > LINK_DIRECTORY_CAP + 1 or self.named is not None:
            # Plan 00623 item 6: the bases past the slice are not looked at, so
            # where the move lands from them is unknown (a later word denies).
            self.mark_unscanned(_MOVES_PAST_CAP)
        for base in bases[: LINK_DIRECTORY_CAP + 1]:
            matches = expand_directory_glob(base, target)
            if not matches.complete:
                # Too wide to follow: judged as a computed move instead.
                self.indeterminate()
                return
            found.update(dict.fromkeys(matches.value))
            if len(found) > LINK_DIRECTORY_CAP:
                # Review 614c X1: none of them is kept; bash refuses a cd with
                # several matches, and every one kept costs each later word.
                self.indeterminate()
                return
        if not found:
            # No match leaves the word as written, which then names no directory.
            self.indeterminate()
        for match in found:
            self._add(match, exists=True)

    def change(self, target: str | None) -> None:
        """Record a ``cd``-like move to ``target`` (None: no literal operand)."""
        self.check_deadline()
        if target is not None:
            target = target.rstrip("`)")
            outside = place_outside_project(target, self.command)
            if outside:
                # Plan 00623: a move to ~, $HOME or $TMPDIR outside the project is
                # placed there, and is still judged as computed, failing closed: the
                # shell's value can differ (getopts, let, a link made by this command).
                for directory in outside:
                    self._add(directory)
                self.indeterminate()
                return
            substituted = self._substituted(target)
            if substituted != target:
                # The literal value is the likely target, not a certain one: a
                # reassignment this walk cannot read may have changed it.
                self.indeterminate()
                target = substituted
        if (
            not target
            or target == "-"
            or any(c in _COMPUTED_CHARACTERS for c in target)
            or any(opener in target for opener in EXTGLOB_OPENERS)
        ):
            self.unplaced_move = True
            self.indeterminate()
            return
        if self.cdpath and not Path(target).is_absolute():
            # Review 614c N3: bash may find the operand under a CDPATH entry instead.
            # Each literal entry is placed too; one only the shell can expand leaves a
            # relative word read after the move unplaceable. Each placement can nest one
            # level below the last, so past LINK_DIRECTORY_CAP such moves none is placed
            # and a relative word read after them is denied.
            here = self.directories[-1] if self.directories else None
            self.indeterminate()
            self.cdpath_moves += 1
            if self.cdpath_moves > LINK_DIRECTORY_CAP:
                self.mark_unscanned(_MOVES_PAST_CAP)
            else:
                for entry in self.cdpath_entries():
                    if entry is None:
                        self.mark_unscanned(_CDPATH_UNEXPANDED)
                    elif Path(entry).is_absolute() or here is not None:
                        self._add(os.path.normpath(str(Path(here or "/") / entry / target)))
        if any(char in _GLOB_CHARACTERS for char in target):
            self._expand(target)
            return
        if Path(target).is_absolute():
            self._add(os.path.normpath(target))
            return
        if not self.directories:
            return
        self._add(os.path.normpath(str(Path(self.directories[-1]) / target)))
        # The chain's last directory is a guess once a group's cd is in it, so the
        # step is joined to every existing directory too -- kept only where real,
        # which bounds the set by what exists rather than by the number of cds.
        if len(self.existing) > LINK_DIRECTORY_CAP + 1 or self.named is not None:
            # Plan 00623 item 6: the directories past the slice (or judged by name
            # only) are not joined.
            self.mark_unscanned(_MOVES_PAST_CAP)
        for base in list(self.existing)[: LINK_DIRECTORY_CAP + 1]:
            joined = os.path.normpath(str(Path(base) / target))
            if joined not in self.existing and path_is_dir(joined, unreadable_means=True):
                self._add(joined, exists=True)

    def result(self) -> CwdSet:
        # A here-doc body is read by its command one name per line, and an odd delimiter
        # (`-`, `.`, `/`) is not judged as a path: no word is exempt in such a command.
        exempt = frozenset() if _HEREDOC_OPENER.search(self.command) else self.named_only
        return CwdSet(
            self.directories,
            list(self.existing),
            unscanned=self.unscanned,
            unscanned_causes=tuple(self.unscanned_causes),
            unplaced_move=self.unplaced_move,
            scanned=tuple(self.scanned),
            named=self.named,
            not_read=frozenset(exempt - self.read),
            moved_only=frozenset(
                set() if _HEREDOC_OPENER.search(self.command) else self.moved_only - self.read
            ),
        )


def _is_redirection(words: list[str], index: int) -> bool:
    """Is ``words[index]`` a redirection operator, or the file descriptor glued before one?"""
    word = words[index]
    if word in _REDIRECTION_OPERATORS:
        return True
    return word.isdigit() and index + 1 < len(words) and words[index + 1] in _REDIRECTION_OPERATORS


def _change_targets(words: list[str], start: int) -> list[str | None]:
    """The operand of a ``cd``/``pushd`` whose name is ``words[start - 1]`` ([None]: none).

    A redirection and its file are passed over wherever they sit (review 614b R3).
    The split words cannot tell ``cd 2>f x`` from ``cd 2 >f x``, so a number before
    a redirection is a candidate as well as the operand after it.
    """
    candidates: list[str | None] = []
    index = start
    while index < len(words):
        word = words[index]
        if word.isdigit() and _is_redirection(words, index):
            candidates.append(word)
            index += 1
            continue
        if word in _REDIRECTION_OPERATORS:
            index += 2
            continue
        if word and all(char in _SHELL_OPERATOR_CHARS for char in word):
            break
        if word == "-" or not word.startswith("-"):
            # The split words carry `@(x)` as `@`, `(`, `x`, `)`: the opener is put
            # back so the move is judged as the extended glob it is (review 614c N3).
            glued = index + 1 < len(words) and words[index + 1] == "("
            candidates.append(f"{word}(" if glued else word)
            return candidates
        index += 1
    return candidates or [None]


def chdir_wrapper_targets(name: str, words: list[str], start: int) -> list[str]:
    """The directories a :data:`_CHDIR_OPTIONS` command at ``words[start - 1]`` moves to."""
    # Scanned to the next operator, not to the first operand: an option before
    # `-C` takes a value (`env -u HOME -C x`, `git -c k=v -C x`). A later `-C`
    # of the wrapped command is read as a move too, which only adds a directory.
    # Review D3: getopt reads a short option inside a cluster (`env -iC d`, `sudo -nDd`)
    # and a long one by any unambiguous prefix (`env --chd=d`). Every cluster holding
    # the letter and every prefix is read as a move: a misreading only adds a directory.
    short, long = _CHDIR_OPTIONS[name]
    clustered = name != _GIT_EXECUTABLE
    letter = short[1:]
    targets: list[str] = []
    index = start
    while index < len(words) and not all(char in _SHELL_OPERATOR_CHARS for char in words[index]):
        word = words[index]
        following = words[index + 1] if index + 1 < len(words) else None
        if word.startswith("--"):
            option, equals, value = word.partition("=")
            if long is not None and len(option) > len("--") and long.startswith(option):
                if equals:
                    targets.append(value)
                elif following is not None:
                    targets.append(following)
                    index += 1
        elif word == short or (clustered and word.startswith("-") and letter in word[1:]):
            glued_value = word[word.index(letter, 1) + 1 :]
            if glued_value:
                targets.append(glued_value)
            elif following is not None:
                targets.append(following)
                index += 1
        index += 1
    return targets


def _set_option_values(words: list[str]) -> frozenset[int]:
    """Indexes of the option names of a ``set -o NAME`` / ``set +o NAME`` command (``pipefail``).

    An option name is no path the shell opens. Only the word after an option
    cluster ending in ``o`` of a command whose first word is ``set`` counts.
    """
    if not words or words[0] != "set":
        return frozenset()
    return frozenset(
        index + 1
        for index, word in enumerate(words[:-1])
        if index > 0 and word[:1] in "-+" and word.endswith("o") and len(word) > 1
    )


#: Commands whose arguments are text or variable names, never a path they open.
_PRINT_COMMANDS: Final[frozenset[str]] = frozenset(
    {"echo", "printf", "local", "declare", "typeset", "readonly", "export", "unset"}
)
#: Git subcommands whose `REV:path` words name an object in the repository, not a file read.
_GIT_REVISION_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"show", "log", "diff", "rev-parse"})


def _revision_word_indexes(words: list[str], subcommand_at: int) -> frozenset[int]:
    """Indexes of the `REV:path` words after a git subcommand that reads them from its object store."""
    if subcommand_at < 0 or _CLOSED_SUBSTITUTION_TAIL.sub("", words[subcommand_at]) not in (
        _GIT_REVISION_SUBCOMMANDS
    ):
        return frozenset()
    if any(_bare_word(word).strip("\"'") == "--no-index" for word in words[subcommand_at + 1 :]):
        # `git diff --no-index a:b c:d` compares two files on disk: its words are paths.
        return frozenset()
    return frozenset(
        index
        for index in range(subcommand_at + 1, len(words))
        if ":" in words[index]
        and not any(char in _REDIRECT_CHARACTERS for char in words[index])
        and _bare_word(words[index]).lstrip("\"'")[:1] not in ("-", "/", ".", "~")
    )


def _leading_syntax_count(words: list[str]) -> int:
    """How many words open a plain segment as syntax: `name()`, `{`, `}`."""
    count = 0
    while count < len(words) and (
        words[count] in _GROUP_RESERVED_WORDS
        or (
            words[count].endswith(("()", "("))
            and _CLEAN_COMMAND_NAME.fullmatch(words[count].removesuffix("(").removesuffix(")"))
        )
    ):
        count += 1
    return count


_REDIRECT_CHARACTERS: Final[frozenset[str]] = frozenset("<>|&")


def _plain_git_index(words: list[str]) -> int:
    """Index of the `git` command word of a plain segment (first word, or one a `$(` opens), else -1."""
    for index, word in enumerate(words):
        if index == 0 and word == "git":
            return index
        for opener in _SUBSTITUTION_OPENERS:
            if opener in word and word.rpartition(opener)[2] == "git":
                return index
    return -1


def _data_argument_indexes(words: list[str]) -> frozenset[int]:
    """Indexes of the arguments of a leading `echo`/`printf` that are only printed.

    A word that holds a redirect character, or follows one, is a file the
    command opens (and a link there is a real write): it is not data. Once a
    substitution opens (`"$(< f)"`, a backtick) the words are another command's,
    so none from there on is data. A segment that ends on a redirect operator
    (`>&`, `>|` are cut at their `&`/`|`) lost its target to the next piece, so
    nothing in it is data either.
    """
    if not words or words[0] not in _PRINT_COMMANDS or words[-1][-1:] in ("<", ">"):
        return frozenset()
    data: set[int] = set()
    for index in range(1, len(words)):
        word = words[index]
        if any(opener in word for opener in _SUBSTITUTION_OPENERS_IN_QUOTES):
            break
        if any(char in _REDIRECT_CHARACTERS for char in word) or words[index - 1] in (
            _REDIRECTION_OPERATORS
        ):
            continue
        data.add(index)
    return frozenset(data)


def _output_may_be_run(segments: list[str], separators: list[str], position: int) -> bool:
    """Whether a later pipe stage may open or run what ``segments[position]`` prints.

    An ALLOWLIST, as for a ``find``'s names: every stage the output is piped
    to must only read text (``grep``, ``wc``, ...). A shell, ``xargs`` or any
    stage not named reads the printed words as commands or paths
    (``echo ./notes | sh``), so they are not mere data.
    """
    for later in range(position + 1, len(segments)):
        if separators[later - 1] != "|":
            return False
        stage = segments[later]
        head = segment_command_word(stage)
        if head not in _PIPE_TEXT_CONSUMERS:
            return True
        if head in _AWK_HEADS and _awk_runs_or_reads(stage):
            return True
    return False


def _note_plain_segment(segment: str, walk: _DirectoryWalk, *, output_is_run: bool) -> None:
    """Record the words of a segment that moves nowhere: its first is a command name, the rest are read.

    GitHub #406. Only the first word of a balanced segment counts as a name; a
    segment the split cannot read, or one that starts with an assignment, a
    redirection or a path, makes every word a read position.
    """
    # Split at blanks, never shell-tokenised (a script of many lines must stay cheap). A word
    # that is not one clean name (quotes, a glued redirect) is marked read by every clean piece
    # the scan judges it as, and only a clean first word is a command name.
    words = segment.split()
    if words and (closed := _CLOSED_SUBSTITUTION_TAIL.sub("", words[0])) != words[0]:
        # `pwd)"`: the end of a quoted `$( ... )` the split cut at `&&` -- the command is `pwd`.
        words[0] = closed
    if len(words) > 2 and words[0] == "for" and words[2] == "in":
        # `for NAME in LIST`: the variable name and `in` are syntax. The LIST words stay
        # read positions: they are what `$NAME` later names, so they are judged as paths.
        walk.named_only.update((words[1], "in"))
        words = [words[0], *words[3:]]
    if words and words[0].startswith("#!"):
        # A shebang line is a comment to the shell: its interpreter and argument are names.
        walk.named_only.update(_bare_word(word) for word in words)
        return
    syntax = _leading_syntax_count(words)
    if syntax:
        walk.named_only.update(_bare_word(word) for word in words[:syntax])
        walk.named_only.update(
            word.removesuffix("(").removesuffix(")") for word in words[:syntax] if "(" in word
        )
        words = words[syntax:]
    git_at = _plain_git_index(words)
    subcommand_at = (
        _git_subcommand_index(
            [_CLOSED_SUBSTITUTION_TAIL.sub("", word) for word in words], git_at + 1
        )
        if git_at >= 0
        else -1
    )
    option_values = _set_option_values(words)
    data_only = (
        frozenset()
        if output_is_run
        else _data_argument_indexes(words)
        | _revision_word_indexes(
            [_CLOSED_SUBSTITUTION_TAIL.sub("", word) for word in words], subcommand_at
        )
    )
    # Only words in front of the command word may be assignments; tracked as a running flag
    # so the cost stays linear in the segment's length.
    only_assignments_before = True
    for index, word in enumerate(words):
        if index in option_values:
            walk.named_only.add(_bare_word(word))
            continue
        if index in data_only:
            _note_data_word(walk, word)
            continue
        if word.startswith("-") and _CLOSED_SUBSTITUTION_TAIL.search(word):
            # `--show-toplevel)"`: an option that ends the quoted substitution it sits in.
            walk.named_only.update((_bare_word(word), _CLOSED_SUBSTITUTION_TAIL.sub("", word)))
            continue
        if words[0] == "set" and _SHORT_OPTION_CLUSTER.fullmatch(word):
            # `set -euo`: the scan judges a run of letters of the cluster as a word of its
            # own, but a shell option opens no path. Only `set` is read this way: for `tar -h`
            # or `ls -a` the flags change what is read, so they stay read positions.
            letters = word[1:]
            walk.named_only.update(
                letters[start:stop]
                for start in range(len(letters))
                for stop in range(start + 1, len(letters) + 1)
            )
            walk.named_only.add(word)
            continue
        if index == subcommand_at:
            walk.named_only.update((_bare_word(word), _CLOSED_SUBSTITUTION_TAIL.sub("", word)))
            continue
        _note_word_role(
            walk,
            word,
            word,
            is_head=index == 0 and not _is_redirection(words, index),
            loose=False,
            operands=[],
            may_assign=only_assignments_before and not _is_redirection(words, index),
        )
        only_assignments_before = only_assignments_before and bool(_ASSIGNMENT_WORD.match(word))


def _walk_directory_changes(text: str, walk: _DirectoryWalk, depth: int) -> None:
    """Feed every directory change in ``text`` to ``walk``, wherever bash runs it."""
    segments = _COMMAND_SEGMENT_SEPARATORS.split(text)
    separators = _COMMAND_SEGMENT_SEPARATORS.findall(text)
    for position, segment in enumerate(segments):
        walk.check_deadline()
        assignment = _ASSIGNMENT_SEGMENT.fullmatch(segment)
        if assignment is not None:
            # `D=inner; cd "$D"` moves to inner (review 614b R4).
            value = assignment.group(2)
            if value[:1] in ("'", '"'):
                value = value[1:-1]
            walk.assign(assignment.group(1), value)
            # The value is still walked: `x="$(env -C d cat l)"` moves inside it.
        if not _may_change_directory(segment):
            _note_plain_segment(
                segment, walk, output_is_run=_output_may_be_run(segments, separators, position)
            )
            continue
        words = _shell_words(segment)
        loose = words is None
        restarts: frozenset[str] = frozenset()
        if words is None:
            # Unbalanced here (a quoted body split at an operator): read without
            # quotes, count a change at a command start or just inside a quote,
            # and read from the root too.
            words = _shell_words(segment.translate(_SHLEX_REMOVED_CHARS)) or []
            restarts = _quote_opened_words(segment)
        _walk_words(words, walk, depth, loose=loose, restarts=restarts)


#: The word just inside a quote: the leading run up to a blank or another quote.
_QUOTE_OPENED_WORD: Final[re.Pattern[str]] = re.compile(r"""\s*([^\s'"]+)""")
_QUOTE_CHARACTERS: Final[frozenset[str]] = frozenset("'\"")


def _quote_opened_words(segment: str) -> frozenset[str]:
    """The words a quote in an unbalanced ``segment`` may open a command with.

    Release review 2 F4 (b): a segment split out of a quoted body
    (``bash -c 'cd d``) has lost its quotes, so where its commands start is
    unknown. A command can start just inside a quote, never in the middle of
    prose (``it's sudo -D x``), so the first word after each quote character
    is a command start. Matched by value, so every occurrence of that word
    counts: a misreading only adds a move.
    """
    opened: set[str] = set()
    for index, char in enumerate(segment):
        if char not in _QUOTE_CHARACTERS:
            continue
        match = _QUOTE_OPENED_WORD.match(segment, index + 1)
        if match is None:
            continue
        words = _shell_words(match.group(1).translate(_SHLEX_REMOVED_CHARS))
        if words:
            opened.add(words[0])
    return frozenset(opened)


_WORD_EDGE_CHARACTERS: Final[str] = "();&|`"
_OPERAND_PIECES: Final[re.Pattern[str]] = re.compile(r"[^\w./-]+")
#: A variable expansion alone in a word, with the quotes and the redirect operator around it:
#: `$f`, `"${out}"`, `>"${out}"`, `<"$in"`. The scan reads the NAME inside as a word.
_WHOLE_VARIABLE_REFERENCE: Final[re.Pattern[str]] = re.compile(
    r"""[<>&\d]*["']*\$(?P<brace>\{)?(?P<name>\w+)(?:\[(?P<index>[\w@*]*)\])?\}?["']*"""
)
#: A cluster of single-letter flags: `-e`, `-euo`, `-la`.
_SHORT_OPTION_CLUSTER: Final[re.Pattern[str]] = re.compile(r"[-+][A-Za-z]{1,8}")
#: The `)"` that closes a quoted command substitution after its last word.
_CLOSED_SUBSTITUTION_TAIL: Final[re.Pattern[str]] = re.compile(r"""\)+["']*$""")
#: The `NAME=` that opens an assignment word.
_ASSIGNMENT_NAME: Final[re.Pattern[str]] = re.compile(r"([A-Za-z_]\w*)=")
#: One clean command name (`cd`, `dirname`): no path character, no quote.
_CLEAN_COMMAND_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][\w-]*")


def _note_variable_reference(walk: _DirectoryWalk, word: str) -> bool:
    """Record ``word`` as a variable expansion alone (``$f``, ``${out}``) and say whether it is one.

    The scan judges the name inside (``f``, ``{out}``), which is no path: what
    the variable holds is not placed by it either way. Recorded as a name only,
    so the same text read as a plain word elsewhere in the command is still a read.
    """
    reference = _WHOLE_VARIABLE_REFERENCE.fullmatch(word)
    if reference is None:
        return False
    name = reference.group("name")
    walk.named_only.add(name)
    if reference.group("index"):
        walk.named_only.add(reference.group("index"))
    if reference.group("brace"):
        walk.named_only.add("{" + name + "}")
    return True


_EXPANSION_TAIL_SPLIT: Final[re.Pattern[str]] = re.compile(r"(?<=\})")


def _note_data_word(walk: _DirectoryWalk, word: str) -> None:
    """Record ``word`` as text a command prints or a revision it looks up, in every spelling the scan judges.

    The scan reads a word once with its quotes and once with its ``$`` removed and
    cut after each ``}``, so each of those spellings is a name here too.
    """
    spellings = {word, _bare_word(word), word.strip("\"'"), _CLOSED_SUBSTITUTION_TAIL.sub("", word)}
    for spelling in tuple(spellings):
        plain = spelling.replace("$", "")
        spellings.add(plain)
        spellings.update(_EXPANSION_TAIL_SPLIT.split(plain))
    walk.named_only.update(spelling for spelling in spellings if spelling)


#: Reserved words that open or close a command group; only in command position, never as an argument.
_GROUP_RESERVED_WORDS: Final[frozenset[str]] = frozenset({"{", "}"})


def _note_substituted_command(walk: _DirectoryWalk, word: str) -> bool:
    """Record the command a word opens with `$(` or a backtick (`"$(git`) and say whether it did.

    The word after the opener is looked up on PATH, never opened as a relative
    path, so it is a name. Only a clean name counts, and only when nothing but
    quotes or a `NAME=` assignment precedes the opener: `dir/$(date` still reads
    `dir/`.
    """
    for opener in _SUBSTITUTION_OPENERS:
        if opener not in word:
            continue
        prefix, _, command = word.rpartition(opener)
        assignment = _ASSIGNMENT_NAME.match(prefix)
        if assignment is not None:
            walk.named_only.update((assignment.group(1), assignment.group(0)))
            prefix = prefix[assignment.end() :]
        if prefix.strip("\"'"):
            return False
        if _CLEAN_COMMAND_NAME.fullmatch(command):
            walk.named_only.add(command)
            return True
        # A whole quoted substitution (`"$(git -C "$r" show x)"`) read as one word: its own
        # words are walked on their own, and its value is the output of a command.
        return " " in word
    return False


def _bare_word(word: str) -> str:
    """``word`` without the operator characters the split leaves glued to it."""
    return word.strip(_WORD_EDGE_CHARACTERS)


def _note_word_role(
    walk: _DirectoryWalk,
    word: str,
    head: str,
    *,
    is_head: bool,
    loose: bool,
    operands: list[str],
    after_operator: bool = False,
    may_assign: bool | None = None,
) -> None:
    """Record whether ``word`` is only a command's name or a ``cd`` operand, else a read position.

    GitHub #406. A bare command name (``pwd``) is found on PATH, and the operand
    of a ``cd`` is moved to, not read: neither is a relative path whose link the
    shell opens, so an unfinished link scan need not deny it. Anything else
    (an argument, a redirect file, a path-like or assigned head, any word of an
    unbalanced segment) is a read position and stays judged. A word is exempt
    only when ALL its occurrences in the command are of the first kind.

    A ``NAME=`` word is an assignment only in a command's leading assignment
    position (``may_assign``, by default ``is_head``), as in bash: after the
    command word it is an argument, and ``cat lnk=`` opens a link named ``lnk=``.
    """
    bare = _bare_word(word)
    if _note_variable_reference(walk, bare):
        return
    if is_head and not loose and bare in _GROUP_RESERVED_WORDS:
        # `{ cmd; }`: the braces of a group or function body are syntax in command position.
        walk.named_only.add(bare)
        return
    if _note_substituted_command(walk, bare):
        return
    assignment = (
        _ASSIGNMENT_NAME.match(bare) if (is_head if may_assign is None else may_assign) else None
    )
    if assignment is not None and not loose:
        # `NAME=value`: the name is assigned, never opened; the value is judged as a word.
        walk.named_only.update((assignment.group(1), assignment.group(0)))
        value = bare[assignment.end() :]
        if value == "$":
            # `n="$(cmd`: the split leaves the opener alone; a value is assigned, never opened.
            walk.named_only.add(value)
        elif value:
            _note_word_role(
                walk,
                value,
                value if head == word else head,
                is_head=False,
                loose=loose,
                operands=operands,
            )
        return
    if loose and assignment is not None:
        walk.named_only.update((assignment.group(1), assignment.group(0)))
        bare = bare[assignment.end() :]
    if not loose and bare in operands:
        operands.remove(bare)
        walk.moved_only.add(bare)
        # A computed operand (`fx/$R`) reaches the scan as the pieces it splits
        # into at the expansion (`fx/`, `R`); they are the move's own spelling.
        walk.named_only.update(piece for piece in _OPERAND_PIECES.split(bare) if piece)
        walk.named_only.add(bare)
    elif (
        not loose
        and is_head
        and head
        and not set("/=") & set(head)
        and _OPERAND_PIECES.split(_bare_word(head)) == [_bare_word(head)]
    ):
        # Only a head that is already one clean word: `"key"` or `key>f` is a read.
        walk.named_only.add(_bare_word(head))
    elif loose and (
        (head != word and _CLEAN_COMMAND_NAME.fullmatch(_bare_word(head)))
        or (after_operator and _CLEAN_COMMAND_NAME.fullmatch(bare))
    ):
        # The command right after an explicit `$(` or `(` is a command name even in a
        # segment that lost its quotes (`SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"`): a
        # name is no path the shell opens. Any other occurrence of the word stays a read.
        walk.named_only.add(_bare_word(head) if head != word else bare)
    else:
        _mark_read(walk, bare)


def _mark_read(walk: _DirectoryWalk, word: str) -> None:
    """Record ``word`` as a read position, in every spelling the scan may judge it as.

    The scan judges the clean pieces of a word, never its quotes or redirects:
    ``"key"``, ``<key`` and ``key>/dev/null`` are all a read of ``key``. So the
    word and each piece it splits into at a non-path character are recorded.
    """
    walk.read.add(word)
    walk.read.update(piece for piece in _OPERAND_PIECES.split(word) if piece)


#: The unary file-test operators of ``[``, ``[[`` and ``test``: each reads the file's metadata
#: (existence, type, mode, size, owner), never its content. ``-t`` (a descriptor), ``-v`` (a
#: variable), ``-n`` and ``-z`` (strings) are not file tests; ``-a`` is a conjunction here.
_FILE_TEST_OPERATORS: Final[frozenset[str]] = frozenset(
    "-" + letter for letter in "efdsrwxLhpSbcOGkugN"
)
#: Words that may precede a test command in its own segment (``until [ -f x ]``, ``! test -d d``).
_TEST_LEADERS: Final[frozenset[str]] = frozenset(
    {"if", "elif", "while", "until", "then", "do", "else", "!", "time"}
)
#: The closing word of each test command; ``test`` has none.
_TEST_CLOSERS: Final[dict[str, str | None]] = {"[": "]", "[[": "]]", "test": None}
#: Words that join the primaries of a test expression (the next word starts a primary).
_TEST_JOINERS: Final[frozenset[str]] = frozenset({"!", "(", "-a", "-o"})
_WHITESPACE_WORD: Final[re.Pattern[str]] = re.compile(r"\S+")
#: A file-test operand the shell passes through unchanged: plain path characters, optionally
#: quoted, and only simple ``$NAME`` / ``${NAME}`` expansions. No substitution, glob or redirect
#: character, and no other brace form: ``${F:=name}`` and ``${F=name}`` ASSIGN a variable, so a
#: later ``cat "$F"`` reads the tested name without naming it. Every quantifier is possessive, so
#: the overlap of ``\w`` between the alternatives cannot be re-split and a failing match is linear.
_FILE_TEST_OPERAND: Final[re.Pattern[str]] = re.compile(
    r"""(["']?)(?:[\w./+@%,:=-]++|\$\w++|\$\{\w++\})++\1"""
)


def _test_operand_indexes(words: list[str]) -> list[int]:
    """The indexes of ``words`` that are the operand of a real unary file test.

    GitHub #464. ``[ -f conf/marker.cfg ]`` asks whether the file exists; it opens no
    content, so its operand is not a read even when a link on it leads to a protected
    file. Only a test command in command position counts (``[``/``[[`` that is closed,
    or ``test``), only an operator in :data:`_FILE_TEST_OPERATORS` at the start of a
    primary, and only an operand that is one plain word.
    """
    start = 0
    while start < len(words) and words[start] in _TEST_LEADERS:
        start += 1
    if start >= len(words) or words[start] not in _TEST_CLOSERS:
        return []
    closer = _TEST_CLOSERS[words[start]]
    if closer is not None and closer not in words[start + 1 :]:
        return []  # bash refuses an unclosed `[`: nothing ran as a test
    operands: list[int] = []
    primary_starts = True
    index = start + 1
    while index < len(words) and words[index] != closer:
        word = words[index]
        if (
            primary_starts
            and word in _FILE_TEST_OPERATORS
            and index + 1 < len(words)
            and words[index + 1] != closer
            and _FILE_TEST_OPERAND.fullmatch(words[index + 1])
        ):
            operands.append(index + 1)
            index += 2
            primary_starts = False
            continue
        primary_starts = word in _TEST_JOINERS
        index += 1
    return operands


_CASE_WORD: Final[re.Pattern[str]] = re.compile(r"(?<![\w.-])case(?![\w.-])")
#: A word that may give ``[`` or ``test`` a new meaning: a function body, an alias, a
#: disabled builtin, an ``eval`` or a DEBUG trap can turn the "test" into a read of its
#: operand. Matched by :func:`_may_rebind_test` with quotes and backslashes removed, so a
#: split spelling (``en''able``, ``al\ias``) still matches. Best effort against a careless
#: author, not a complete one: a sourced file may define ``[`` too, and ``source`` is left
#: out because the reported bootstrap sources an env file after its walk-up.
_TEST_REBINDER: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w.-])(?:alias|enable|function|eval|trap|expand_aliases|BASH_ALIASES)(?![\w.-])"
    r"|(?:\[|\btest)\s*\(\s*\)"
)
_QUOTE_OR_ESCAPE: Final[re.Pattern[str]] = re.compile(r"[\\'\"]")


def _may_rebind_test(command: str) -> bool:
    """True when ``command`` may give ``[`` or ``test`` a meaning other than the builtin."""
    return _TEST_REBINDER.search(_QUOTE_OR_ESCAPE.sub("", command)) is not None


_COMMENT_PREFIXES: Final[str] = " \t;&|(\n"
#: A word ending in one of these takes the next word as its operand (a redirect, a here-string).
_REDIRECT_ENDINGS: Final[tuple[str, ...]] = ("<", ">")


def _command_position_segments(command: str) -> list[tuple[int, int]]:
    """``(start, end)`` of each segment of ``command`` that provably starts a command.

    GitHub #464. A single quote-aware pass splits at the unquoted ``;``, ``&&``, ``||``,
    ``|``, ``&`` and newline. It fails closed: a segment is returned only when the text
    before it left no quote, ``(``, ``$(``, ``${`` or backtick open, the segment itself
    holds no line continuation, newline or nesting, and the segment before it did not end
    in ``in`` (a ``for`` list), a redirect or here-string operator, or a ``for`` header
    cut at a newline. Anything else may be data, not a command, so it is left out.
    """
    segments: list[tuple[int, int]] = []
    stack: list[str] = []
    start = 0
    dirty = False  # the segment being scanned must not be exempted
    pending = False  # the segment before this one expects this text as its operand
    index = 0
    length = len(command)
    ansi = False
    escaped_at = -2  # index of the character the last unquoted backslash escaped
    refuse_rest = False  # a quote spanned a newline: the scanner may disagree with bash from here

    def ansi_quote_at(quote: int) -> bool:
        """True when the ``'`` at ``quote`` opens ``$'...'`` (an unescaped, unpaired ``$``)."""
        run = 0
        while quote - run > 0 and command[quote - run - 1] == "$":
            run += 1
        slashes = 0
        while quote - run - slashes > 0 and command[quote - run - slashes - 1] == "\\":
            slashes += 1
        if slashes % 2 == 1 and run:
            run -= 1  # the first `$` of the run is escaped
        return run % 2 == 1

    def close(end: int, terminator: str) -> bool:
        text = command[start:end]
        if not dirty and not pending and not refuse_rest and text.strip():
            segments.append((start, end))
        words = text.split()
        head = words[0] if words else ""
        return bool(words) and (
            words[-1] == "in"
            or words[-1].endswith(_REDIRECT_ENDINGS)
            or (head in {"for", "select"} and terminator == "\n")
        )

    while index < length:
        char = command[index]
        top = stack[-1] if stack else ""
        if top in {"sq", "dq", "bt"} and (
            char == "\n" or (char == "\\" and command.startswith("\n", index + 1))
        ):
            dirty = True
            refuse_rest = True
        if top == "sq":
            if char == "\\" and ansi:
                index += 1
            elif char == "'":
                stack.pop()
        elif top in {"dq", "bt"}:
            if char == "\\":
                index += 1
            elif char == ("`" if top == "bt" else '"'):
                stack.pop()
            elif top == "dq" and command.startswith(("$(", "${"), index):
                stack.append("paren" if command[index + 1] == "(" else "brace")
                dirty = dirty or command[index + 1] == "("
                index += 1
            elif char == "`":
                stack.append("bt")
                dirty = True
            elif char in "'\"" and top == "bt":
                # bash ends a backtick body at the first unescaped backtick, quotes or no, so
                # a quote in there may not shield one: refuse the exemption from here on.
                dirty = True
                refuse_rest = True
        elif char == "\\":
            if command.startswith("\n", index + 1):
                # A continuation joins the next line into the token: bash may read `${` or a
                # `(#` here that this scan does not, so refuse the exemption from here on.
                dirty = True
                refuse_rest = True
            index += 1
            escaped_at = index
        elif (
            char == "#"
            and (index == 0 or command[index - 1] in _COMMENT_PREFIXES)
            and escaped_at != index - 1  # `\ #` is mid-word, not a comment
        ):
            newline = command.find("\n", index)
            index = length if newline == -1 else newline - 1
        elif char == "'":
            stack.append("sq")
            ansi = ansi_quote_at(index)
        elif char == '"':
            stack.append("dq")
        elif char == "`":
            stack.append("bt")
            dirty = True
        elif command.startswith("${", index):
            stack.append("brace")
            index += 1
        elif char == "(" or command.startswith("$(", index):
            stack.append("paren")
            dirty = True
            index += 1 if char == "$" else 0
        elif (char == ")" and top == "paren") or (char == "}" and top == "brace"):
            stack.pop()
        elif not stack and char in ";|&\n":
            if char == "&" and (
                command[index - 1 : index] in {"<", ">"} or command[index + 1 : index + 2] == ">"
            ):
                index += 1
                continue
            width = 2 if command.startswith(("&&", "||"), index) else 1
            pending = close(index, char)
            dirty = False
            index += width
            start = index
            continue
        index += 1
    if stack:
        dirty = True
    close(length, "")
    return segments


def without_file_test_operands(command: str) -> str | None:
    """``command`` with each file-test operand word blanked out, or None when it has none.

    GitHub #464. The operand of ``[ -f x ]`` reads a file's metadata, not its content, so a
    name is no read when that is its only occurrence. Rather than rebuild the spellings a
    word may be judged as, the caller runs the guard's own token streams over this text:
    a token those streams still produce is read somewhere else, in any spelling.
    """
    if "[" not in command and "test" not in command:
        return None
    if _HEREDOC_OPENER.search(command):
        return None  # a here-doc body is read word by word: no word is exempt
    if _CASE_WORD.search(command):
        return None  # a `case` pattern's `)` unbalances the nesting scan
    if _may_rebind_test(command):
        return None  # `[`/`test` may not be the test builtin here
    pieces: list[str] = []
    position = 0
    blanked = False
    for start, end in _command_position_segments(command):
        words = list(_WHITESPACE_WORD.finditer(command, start, end))
        for index in _test_operand_indexes([word.group() for word in words]):
            pieces.append(command[position : words[index].start()])
            position = words[index].end()
            blanked = True
    if not blanked:
        return None
    pieces.append(command[position:])
    return "".join(pieces)


#: Subcommands whose NAME is all the guard needs to see: none is a path, a link or a wrapper.
_GIT_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {
        "add", "bisect", "blame", "branch", "checkout", "cherry-pick", "clean", "clone",
        "commit", "describe", "diff", "fetch", "grep", "init", "log", "ls-files", "ls-tree",
        "merge", "mv", "pull", "push", "rebase", "remote", "reset", "restore", "revert",
        "rev-parse", "rm", "show", "stash", "status", "switch", "tag", "worktree",
    }
)  # fmt: skip


def _git_subcommand_index(words: list[str], start: int) -> int:
    """Index of the subcommand word of a ``git`` command whose arguments begin at ``start``, else -1.

    Global options are skipped (``-C dir`` takes its value); only a name from
    :data:`_GIT_SUBCOMMANDS` counts, so an alias or an unknown word stays a read.
    """
    index = start
    while index < len(words):
        word = words[index]
        if word == "-c" or word.startswith("--config-env"):
            return -1  # a configuration option may define an alias: the subcommand is unknown
        if word in _GIT_GLOBAL_OPTIONS_WITH_VALUE:
            index += 2
        elif word.startswith("-"):
            index += 1
        else:
            return index if word in _GIT_SUBCOMMANDS else -1
    return -1


_FUNCTION_KEYWORD: Final[str] = "function"


def _walk_words(
    words: list[str],
    walk: _DirectoryWalk,
    depth: int,
    *,
    loose: bool,
    restarts: frozenset[str] = frozenset(),
) -> None:
    at_start = True
    prefixed = False
    redirect_file = False
    prefix_value = False
    wrapped_at = -1
    subcommand_at = -1
    revision_words: frozenset[int] = frozenset()
    after_operator = False
    function_name = False
    operands: list[str] = []
    for index, word in enumerate(words):
        walk.check_deadline()
        if " " in word and _may_change_directory(word):
            if depth >= _MAX_DIRECTORY_CHANGE_DEPTH:
                # N664 (Plan 00623): a move nested past the limit is not walked,
                # so where the command runs is unknown, never "where it started".
                raise IncompleteScanError(
                    "a directory change is nested deeper than the walk follows"
                )
            _walk_directory_changes(word, walk, depth + 1)
        # A redirection, its descriptor and its file leave the command position
        # as it was: `>/dev/null cd x` still runs cd (review 614b R3).
        if redirect_file:
            redirect_file = False
            if not _note_variable_reference(walk, _bare_word(word)):
                _mark_read(walk, _bare_word(word))
            continue
        if _is_redirection(words, index):
            redirect_file = word in _REDIRECTION_OPERATORS
            _mark_read(walk, _bare_word(word))
            continue
        if word and all(char in _SHELL_OPERATOR_CHARS for char in word):
            at_start, prefixed = True, False
            after_operator = word.endswith("(")
            operands.clear()
            continue
        if word in restarts:
            at_start, prefixed, prefix_value = True, False, False
        if prefix_value:
            # The value of `exec -a NAME`: the command is the word after it.
            prefix_value = False
            _mark_read(walk, _bare_word(word))
            continue
        if at_start and (word in _BUILTIN_PREFIXES or (prefixed and word.startswith("-"))):
            prefix_value = prefixed and word in _PREFIX_OPTIONS_WITH_VALUE
            prefixed = True
            _mark_read(walk, _bare_word(word))
            continue
        prefixed = False
        head, opened = word, False
        for opener in _SUBSTITUTION_OPENERS:
            if opener in head:
                head, opened = head.rsplit(opener, 1)[1], True
        if index == wrapped_at:
            at_start = True
        if index == subcommand_at:
            # `git -C "$dir" status`: the subcommand names what git does, it opens no path.
            walk.named_only.add(_bare_word(word))
            at_start = False
            continue
        if index in revision_words:
            # `git show "$sha:x"`: git reads the object from its store, it opens no path.
            _note_data_word(walk, word)
            continue
        _note_word_role(
            walk,
            word,
            head,
            is_head=at_start or opened,
            loose=loose,
            operands=operands,
            after_operator=after_operator,
        )
        after_operator = False
        if at_start or opened:
            moves: list[str | None] = []
            # `/usr/bin/env -C d` is env: the command is named by its last component.
            name = Path(head).name
            if head in _DIRECTORY_CHANGE_COMMANDS:
                operand = index + 1
                while operand < len(words) and words[operand].startswith("-"):
                    operand += 1
                if toplevel_move_length(words[operand:], walk.command):
                    walk.to_toplevel()
                else:
                    moves.extend(_change_targets(words, index + 1))
            elif name in _CHDIR_OPTIONS:
                moves.extend(chdir_wrapper_targets(name, words, index + 1))
            if name == "git":
                subcommand_at = _git_subcommand_index(words, index + 1)
                revision_words = _revision_word_indexes(words, subcommand_at)
            for move in moves:
                walk.change(move)
                if loose:
                    # The segment lost its quotes, so the target may be mis-split
                    # (`cd 'a && b'`): no literal placement is certain.
                    walk.indeterminate()
            if head in _DIRECTORY_CHANGE_COMMANDS:
                operands[:] = [_bare_word(move) for move in moves if move]
            if name in COMMAND_WRAPPERS:
                # `sudo tar -C d`, `nice git -C d`: the wrapped command is at start too.
                _names, offset = peel_command_wrappers([name, *words[index + 1 :]])
                wrapped_at = index + offset
                # A chdir wrapper inside the chain (`nohup env -C d`) moves too.
                for inner in range(index + 1, wrapped_at):
                    inner_name = Path(words[inner]).name
                    if inner_name in _CHDIR_OPTIONS and inner_name in COMMAND_WRAPPERS:
                        for move in chdir_wrapper_targets(inner_name, words, inner + 1):
                            walk.change(move)
        if function_name:
            # `function NAME {`: the body starts a command, as after `NAME() {` (GitHub #1184).
            function_name, at_start = False, True
        elif at_start and word == _FUNCTION_KEYWORD:
            function_name, at_start = True, False
        elif not (word in _COMMAND_START_WORDS or (at_start and _ASSIGNMENT_WORD.match(word))):
            at_start = opened and not head


#: The grep family whose arguments are only ever data: none runs a command (`rg --pre` does).
_DATA_ONLY_GREP_COMMANDS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep"})
#: The words after which a word starts a command (`&& grep`, `then grep`).
_COMMAND_LEADING_WORDS: Final[frozenset[str]] = frozenset(
    {
        "&&",
        "||",
        "|",
        "|&",
        "&",
        ";",
        "(",
        "{",
        "!",
        "then",
        "do",
        "else",
        "elif",
        "if",
        "while",
        "until",
    }
)
#: The characters that, unquoted in a word, may end a command or run one.
_COMMAND_ENDING_CHARACTERS: Final[frozenset[str]] = frozenset(";&|()<>`$")
#: Text that may give `grep` another meaning (an alias or a function), so nothing is blanked.
_REDEFINING_MARKERS: Final[tuple[str, ...]] = ("alias", "function", "()")
_SINGLE_QUOTE: Final[str] = "'"
_DOUBLE_QUOTE: Final[str] = '"'
_BACKSLASH: Final[str] = "\\"


def _single_quoted_spans(word: str) -> list[tuple[int, int]] | None:
    """The interiors of ``word``'s single-quoted spans; None when an unquoted character may end the command.

    Read as bash reads quotes: a backslash escapes the next character outside
    quotes, a single quote inside a double-quoted span is literal.
    """
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(word):
        char = word[index]
        if char == _BACKSLASH:
            index += 2
            continue
        if char == _SINGLE_QUOTE:
            close = word.find(_SINGLE_QUOTE, index + 1)
            if close < 0:
                return None
            spans.append((index + 1, close))
            index = close + 1
            continue
        if char == _DOUBLE_QUOTE:
            index += 1
            while index < len(word) and word[index] != _DOUBLE_QUOTE:
                if word[index] in "`$":
                    return None
                index += 2 if word[index] == _BACKSLASH else 1
            index += 1
            continue
        if char in _COMMAND_ENDING_CHARACTERS:
            return None
        index += 1
    return spans


def _blank_grep_quoted_operands(text: str) -> str:
    """``text`` with each single-quoted argument of a top-level `grep` blanked (GitHub #607).

    GNU `grep` runs none of its arguments, and nothing is substituted in a
    single-quoted span, so a `cd` in a pattern (`grep -nE 'cd |pushd' f`)
    moves nothing; left in, the operator-split walk read it as a computed move.
    Only a plain `grep` word at the start of a command is taken: a wrapper, a
    path, a nested body or a command that may redefine `grep` is left alone,
    and an unquoted operator or expansion in a word ends the blanking (fail
    closed: what is not blanked is walked as before).
    """
    if _SINGLE_QUOTE not in text or not any(name in text for name in _DATA_ONLY_GREP_COMMANDS):
        return text
    if _HEREDOC_OPERATOR in text or any(marker in text for marker in _REDEFINING_MARKERS):
        return text
    blanked = list(text)
    in_grep = False
    previous: str | None = None
    previous_end = 0
    for start, end in shell_word_spans(text):
        word = text[start:end]
        starts_command = (
            previous is None
            or "\n" in text[previous_end:start]
            or previous in _COMMAND_LEADING_WORDS
            or previous.endswith((";", "&&", "||", "|", "("))
        )
        if starts_command:
            in_grep = word in _DATA_ONLY_GREP_COMMANDS
        elif in_grep:
            spans = _single_quoted_spans(word)
            if spans is None:
                in_grep = False
            else:
                for span_start, span_end in spans:
                    for index in range(start + span_start, start + span_end):
                        blanked[index] = " "
        previous, previous_end = word, end
    return "".join(blanked)


#: A character no wrapper word, flag, value or assignment of a peelable prefix holds.
_WRAPPER_PREFIX_STOP: Final[frozenset[str]] = frozenset(";|&<>()`$\n")


def _wrapped_command_position(text: str, spans: list[tuple[int, int]], position: int) -> int:
    """Index in ``spans`` of the command the wrappers starting at ``position`` run.

    ``timeout 60 env FOO=1 nice -n 5 ssh host 'cd d'`` runs ``ssh``: each
    wrapper is skipped with its own flag grammar (:func:`peel_command_wrappers`)
    and the assignments ``env`` takes are skipped with it. ``position`` itself
    when no wrapper starts there. Peeling stops at a word holding an operator,
    a substitution or a redirect, so it never crosses into another command.
    """
    argv: list[str] = []
    for start, end in spans[position:]:
        word = text[start:end]
        if _WRAPPER_PREFIX_STOP.intersection(word):
            break
        argv.append(word)
    index = 0
    while True:
        _, peeled = peel_command_wrappers(argv[index:])
        advanced = index + peeled
        while advanced < len(argv) and _ASSIGNMENT_WORD.match(argv[advanced]):
            advanced += 1  # `env FOO=1 cmd`: the assignment is env's, cmd is run
        if advanced == index or advanced >= len(argv):
            break
        index = advanced
    return position + index


def _blank_ssh_remote_commands(text: str) -> str:
    """``text`` with the remote command of each top-level `ssh` blanked.

    The words after `ssh [options] TARGET` run on the remote host, so a `cd` or
    `env -C` in them never moves the LOCAL directory a later local relative word
    is read from. Only whole words are blanked, up to the first word that may end
    the command, run a local substitution or redirect (a word whose unquoted part
    holds an operator, or whose double quotes hold `$` or a backtick): anything
    not blanked is walked as before (fail closed). The remote text is still
    scanned for protected names by the mention scan, which does not use this.
    """
    if "ssh" not in text or _HEREDOC_OPERATOR in text:
        return text
    blanked = list(text)
    ssh_options_end = False
    in_ssh = False
    awaiting_value = False
    previous: str | None = None
    previous_end = 0
    spans = list(shell_word_spans(text))
    wrapped_at = -1
    for position, (start, end) in enumerate(spans):
        word = text[start:end]
        if position < wrapped_at:
            previous, previous_end = word, end
            continue  # a wrapper's own word, flag, value or assignment: never blanked
        starts_command = (
            position == wrapped_at
            or previous is None
            or "\n" in text[previous_end:start]
            or previous in _COMMAND_LEADING_WORDS
            or previous.endswith((";", "&&", "||", "|", "("))
        )
        previous, previous_end = word, end
        if starts_command and position != wrapped_at:
            wrapped_at = _wrapped_command_position(text, spans, position)
            if wrapped_at > position:
                in_ssh = False
                previous, previous_end = word, end
                continue
        if starts_command:
            in_ssh = word.rsplit("/", 1)[-1] in shell_expansion.SSH_BASENAMES
            ssh_options_end = False
            awaiting_value = False
            continue
        if not in_ssh:
            continue
        if not ssh_options_end:
            if awaiting_value:
                awaiting_value = False
            elif word.startswith("-"):
                awaiting_value = word in shell_expansion.SSH_SHORT_VALUE_FLAGS
            else:
                ssh_options_end = True  # the target; the remote command follows
                if shell_expansion.is_loopback_ssh_target(word.strip("'\"")):
                    in_ssh = False  # a loopback host runs the command here: keep it walked
            continue
        if _single_quoted_spans(word) is None:
            in_ssh = False
            continue
        for index in range(start, end):
            blanked[index] = " "
    return "".join(blanked)


@fails_closed
def effective_cwds(command: str, cwd: str | None) -> CwdSet:
    """The directories ``command`` may run in: the hook's ``cwd``, then each literal move.

    Ledger 00474 N221. A relative path in a command is read from where the
    command is, so ``cd vault && cat r.md`` reaches ``vault/r.md``. Every
    ``cd``/``pushd``, ``env -C``/``--chdir`` and ``git -C`` is tracked
    cumulatively and ALL the resulting directories are returned, because a word
    is judged against each: the over-approximation errs towards denying and
    needs no per-word ordering. Review F1: a move counts wherever bash runs it
    -- in a subshell, a brace group, after ``if``/``while``/``then``, in a
    command substitution or a quoted ``bash -c`` body, behind ``builtin``,
    ``command`` or a redirection. Review 614b R4: a globbed target adds each
    directory it matches; a variable the command assigned literally is put in;
    any other computed target (substitution, unknown variable, brace list,
    tilde, ``cd -``, no operand) adds the project root, every project
    directory holding a link and every directory link
    (:func:`scan_project_links`, a bounded scan; past its bound, a relative
    word read after the move is denied).

    Only a segment that could make such a move is tokenised
    (:func:`_may_change_directory`), not every line of a large authored script
    (ledger 00474 N465).

    Release review 2 F4: a quoted heredoc body that nothing runs, now
    or later (:func:`strip_never_run_heredoc_bodies`), is not walked. It is
    data, so a ``cd`` in it moves nothing. A body that is executed, written to
    a file that could be run later, or written to a ``.md`` file the command
    names again (``bash n.md``) is still walked.
    """
    walk = _DirectoryWalk(
        cwd,
        cdpath=CDPATH_VARIABLE in command,
        command=command,
        deadline=deadline_within(SCAN_DEADLINE_SECONDS),
    )
    run_text = strip_never_run_heredoc_bodies(command) if _HEREDOC_OPERATOR in command else command
    run_text = _blank_grep_quoted_operands(run_text)
    run_text = _blank_ssh_remote_commands(run_text)
    # One scan for the command's many computed moves, even outside a guard's scope.
    with link_scan_scope():
        _walk_directory_changes(run_text, walk, 0)
    return walk.result()


def _anchored_spellings(form: str, cwds: tuple[str, ...]) -> list[str]:
    """The lexically collapsed paths ``form`` reaches, when they differ from its spelling.

    Ledger 00474 N184: an absolute ``form`` has its ``..`` collapsed
    (``os.path.normpath``, symlinks untouched). N221: a relative ``form`` is
    joined to each of ``cwds`` and collapsed. A home-relative or NUL-bearing
    word is left alone.
    """
    if not form or "\0" in form or form.startswith("~"):
        return []
    if form.startswith("/"):
        bases: tuple[str, ...] = ("",)
    else:
        bases = cwds
    spellings: dict[str, None] = {}
    for base in bases:
        collapsed = os.path.normpath(str(Path(base) / form) if base else form)
        if collapsed != form:
            spellings[collapsed] = None
    return list(spellings)


#: Distinct ``(patterns, cwds)`` pairs whose :class:`_AnchorScreen` is kept (one per evaluation).
_ANCHOR_SCREEN_CACHE_SIZE: Final[int] = 16


@dataclass(frozen=True)
class _AnchorScreen:
    """Which cwds hold each literal run the protected patterns need (:func:`_screened_cwds`)."""

    requirements: tuple[tuple[str, ...], ...]
    holders: dict[str, frozenset[int]]


@functools.lru_cache(maxsize=_ANCHOR_SCREEN_CACHE_SIZE)
def _anchor_screen(patterns: tuple[str, ...], cwds: tuple[str, ...]) -> _AnchorScreen | None:
    """The screen for ``patterns`` over ``cwds``; None where it could not be sound.

    It needs every pattern to carry literal runs
    (:func:`pattern_literal_requirements`), no run to hold a ``/`` (it could
    span the join of a cwd and a word) or be ``.`` (the project-relative
    spelling of the root itself), and every cwd to be absolute (a relative one
    is placed from the process cwd, whose own names would then count).
    """
    requirements = pattern_literal_requirements(patterns)
    if requirements is None or not all(cwd.startswith("/") for cwd in cwds):
        return None
    literals = {literal for needed in requirements for literal in needed}
    if any("/" in literal or literal == "." for literal in literals):
        return None
    holders = {
        literal: frozenset(index for index, cwd in enumerate(cwds) if literal in cwd)
        for literal in literals
    }
    return _AnchorScreen(requirements=requirements, holders=holders)


def _screened_cwds(form: str, cwds: tuple[str, ...], patterns: tuple[str, ...]) -> tuple[str, ...]:
    """The ``cwds`` from which relative ``form`` could reach a path some pattern matches.

    Review F5 (many ``cd`` targets): each joined spelling cost a full match, so a
    word cost one per cwd. A literal run without ``/`` lies inside one component
    of the path matched, and every component of ``cwd/form`` collapsed is part
    of ``cwd`` or of ``form``. So a pattern can match from a cwd only when that
    cwd holds every run ``form`` lacks; any other cwd is skipped, in order, and
    the first pattern matched is the one the full walk finds.
    """
    if not cwds or form.startswith(("/", "~")) or "\0" in form:
        return cwds
    screen = _anchor_screen(patterns, tuple(cwds))
    if screen is None:
        return cwds
    chosen: set[int] = set()
    for needed in screen.requirements:
        missing = [literal for literal in needed if literal not in form]
        if not missing:
            return cwds
        chosen.update(frozenset.intersection(*(screen.holders[literal] for literal in missing)))
    return tuple(cwds[index] for index in sorted(chosen))


#: Linux's PATH_MAX and NAME_MAX, in bytes: past them the kernel resolves no word either.
_PATH_MAX_BYTES: Final[int] = 4096
_NAME_MAX_BYTES: Final[int] = 255
#: What the placement stat may answer for a path that does not exist (or loops).
_NO_SUCH_PATH_ERRNOS: Final[frozenset[int]] = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP})


def components_fit_name_max(path: str) -> bool:
    """Does every component of ``path`` fit NAME_MAX (one past it names nothing)?"""
    return all(
        len(part) <= _NAME_MAX_BYTES for part in path.encode(errors="surrogateescape").split(b"/")
    )


def _kernel_could_resolve(word: str) -> bool:
    """Could the shell open ``word`` as written: it fits PATH_MAX and each component NAME_MAX."""
    return len(word.encode(errors="surrogateescape")) < _PATH_MAX_BYTES and (
        components_fit_name_max(word)
    )


#: The lone surrogates ``surrogateescape`` maps back to bytes; any other cannot be encoded.
_ESCAPED_BYTE_SURROGATES: Final[tuple[str, str]] = ("\udc80", "\udcff")
_SURROGATES: Final[tuple[str, str]] = ("\ud800", "\udfff")


def _could_name_a_path(token: str) -> bool:
    """Can ``token`` be handed to the kernel: no NUL, and every character encodable."""
    low, high = _ESCAPED_BYTE_SURROGATES
    first, last = _SURROGATES
    return "\x00" not in token and all(
        not first <= char <= last or low <= char <= high for char in token
    )


def _realpath_if_resolvable(token: str, word: str | None = None) -> str | None:
    """Realpath of ``token`` when a link on its path leads elsewhere, else None.

    Any component counts, not only the last: ``dlink/innocuous`` reaches what
    ``dlink`` points at. A relative ``token`` is placed from the PROCESS cwd;
    a caller holding the hook's cwd uses :func:`_link_targets` instead.

    N663: ``token`` may be a relative ``word`` joined to a directory. A stat
    that fails for any reason other than "no such path" is unresolvable when
    the shell could still open ``word`` itself (it fits PATH_MAX and NAME_MAX
    relative to the shell's own cwd), so it raises
    :class:`ResolutionFailedError`, but for a closed folder inside
    :func:`closed_folders_as_written`. A word the kernel could not resolve either
    (over-long prose, a NUL) is no path, and costs one call.
    """
    if not token or not _could_name_a_path(token):
        return None
    try:
        os.lstat(token)
    except OSError as exc:
        if (
            exc.errno in _NO_SUCH_PATH_ERRNOS
            or (exc.errno == errno.EACCES and _CLOSED_FOLDERS_AS_WRITTEN.get())
            or not _kernel_could_resolve(word or token)
            # A base whose own name is past NAME_MAX cannot be one the shell is in.
            or not components_fit_name_max(token)
        ):
            return None
        raise ResolutionFailedError(
            f"a word could not be placed: its stat failed ({errno.errorcode.get(exc.errno or 0, exc.errno)})"
        ) from exc
    placed = Path.cwd() / token
    # `..` after a link climbs from where the link LEADS, so the physical
    # resolution starts from the path as spelled, never its normpath.
    real = os.path.realpath(placed)
    return real if real != os.path.normpath(placed) else None


@fails_closed
def _link_targets(token: str, cwds: tuple[str, ...]) -> tuple[str, ...]:
    """Where ``token`` really leads, read from each of ``cwds`` and from the process cwd.

    Plan 00614: the daemon runs from ``/``, so a relative word resolved only
    against the process cwd judged ``cat link`` from the wrong directory. The
    hook's cwds (:func:`effective_cwds`) are tried first; the process cwd is
    kept, so nothing judged before is judged less.
    """
    if not token or "\0" in token:
        return ()
    candidates = [token]
    if not token.startswith(("/", "~")):
        # Only a directory that exists can hold a link (review F5).
        bases: Sequence[str] = cwds
        collapsed: list[str] = []
        if isinstance(cwds, CwdSet):
            bases = [*cwds.link_dirs, *cwds.bases_above_scanned(token)]
            collapsed = cwds.collapsed_above_scanned(token)
        candidates = [str(Path(cwd) / token) for cwd in bases if cwd] + collapsed + candidates
    unique = list(dict.fromkeys(candidates))
    for candidate in unique:
        # N668: through /proc/self the daemon would read its own cwd, not the shell's.
        refuse_process_view(candidate)
    found = (_realpath_if_resolvable(candidate, token) for candidate in unique)
    return tuple(dict.fromkeys(real for real in found if real is not None))


def _links_resolve(path: str) -> bool:
    """Does every link on ``path`` resolve? A missing leaf is fine; a loop or a refused stat is not."""
    try:
        os.path.realpath(path, strict=True)
    except OSError as exc:
        return exc.errno in (errno.ENOENT, errno.ENOTDIR)
    return True


@functools.lru_cache(maxsize=_COMPONENT_REGEX_CACHE_SIZE)
def _protected_components(patterns: tuple[str, ...]) -> tuple[str, ...]:
    """Every path component the protected ``patterns`` spell, ``**`` aside.

    A word read from an unknown directory names a protected file (or a
    directory a recursive read reaches one through) only when it spells one of
    these: the place the shell stands in supplies the components before it.
    """
    parts = (
        part
        for pattern in patterns
        for part in pattern.removeprefix("!").split("/")
        if part and part != _GLOBSTAR
    )
    return tuple(dict.fromkeys(parts))


def _spelling_may_name(spelling: str, cwds: CwdSet, patterns: tuple[str, ...]) -> bool:
    """Could one bracket-expanded spelling of a word name a protected component or a known link?

    Two patterns are taken to overlap (fail closed): whether two globs share a
    match is not worked out.
    """
    pattern = _component_is_pattern(spelling)
    for component in _protected_components(patterns):
        if _component_is_pattern(component):
            if pattern or _component_spells(component, spelling):
                return True
        elif pattern:
            if _component_spells(spelling, component):
                return True
        elif spelling.casefold() == component.casefold():
            return True
    if pattern:
        return _component_regex(spelling) is None or any(
            _component_spells(spelling, name) for name in cwds.link_names()
        )
    return cwds.names_link(spelling)


def _unscanned_word_may_reach(token: str, cwds: CwdSet, patterns: tuple[str, ...]) -> bool:
    """Could relative ``token``, read where an unfinished scan cannot place, reach a protected file?

    GitHub #607. Only when the link index named every link path in the project
    (:attr:`CwdSet.named`) can a word be cleared by name: before it is built,
    or past :data:`INDEXED_LINK_CAP`, every relative word stays suspect, as a
    link may be called anything. A word with a ``/`` (or a ``..``) walks through directories
    the scan never saw, and a brace list or an extglob may spell anything, so both are suspect (fail closed). Any other
    word reaches a protected file only by spelling a protected component, or
    a link the scan or the index knows by name. Residual risk, accepted: a
    bare word naming a link the stopped scan never reached is not found by
    name, as no listing of it exists to find it in.
    """
    if cwds.named is None or "/" in token or token == _PARENT:
        # Without the index's names a link may be called anything (a cold or overflowed index).
        return True
    if any(char in _UNOPENED_PATTERN_CHARACTERS for char in token):
        return True
    # An escape is read both ways: as the character it is, and as what it escapes.
    forms = dict.fromkeys((token, token.replace(_BACKSLASH, "")))
    return any(
        _spelling_may_name(spelling, cwds, patterns)
        for form in forms
        for spelling in _expand_bracket_expressions(form)
    )


#: A brace list or an extglob may spell any name, so a word holding one is never cleared by name.
_UNOPENED_PATTERN_CHARACTERS: Final[frozenset[str]] = frozenset("({")


def _overflow_mention(
    token: str,
    cwds: tuple[str, ...],
    patterns: tuple[str, ...],
    project_root: str | None = None,
) -> str | None:
    """A finding for a relative word past the directory cap that could be a link (review F5).

    Only :data:`LINK_DIRECTORY_CAP` directories are resolved by the caller; past
    that, a plain word that could pass through a link is resolved from every
    directory holding its first component (:meth:`CwdSet.link_bases`) and is a
    finding only when it reaches a protected path, as in a smaller project; a
    glob is expanded from each of them (:func:`_overflow_glob_mention`). A
    plain word that cannot be resolved that way (``..``, a link that does not
    resolve) raises :class:`LinkUnresolvedError`, which the guard denies with its
    own reason (GitHub #394): no protected pattern matched it, so none is claimed.
    GitHub #965: when one of the directories cannot be listed, a word the others
    clear raises :class:`UnscannedWithCauseError` naming that directory.

    Review D2: after a computed move whose link scan did not finish, a
    relative word that could name a path reaching a protected file
    (:func:`_unscanned_word_may_reach`) may lie on a link the scan never
    reached, so it raises :class:`UnscannedWordError`, which the guard denies
    naming the word. GitHub #607: a word of no path shape that names no
    protected file and no known link (a number, a flag value, a plain name)
    is not denied for that alone.
    GitHub #406: a word that is only a command's name or a ``cd`` operand
    (:attr:`CwdSet.not_read`) is no such read and is not judged here.
    """
    if not patterns or not isinstance(cwds, CwdSet):
        return None
    if (
        cwds.unscanned
        and token not in cwds.not_read
        and not token.startswith("#!")  # a shebang line is a comment: no shell opens it
        and _may_be_relative_path(token)
        and _unscanned_word_may_reach(token, cwds, patterns)
    ):
        detail = "a computed directory change's link scan stopped before it finished"
        if cwds.scan_stop is not None:
            # GitHub #958, #965: a stopped scan is the guard unable to judge, so it warns.
            raise UnscannedWithCauseError(token, detail, cwds.scan_stop)
        raise UnscannedWordError(token, detail)
    if not cwds.overflowed:
        return None
    found = _listed_overflow_mention(token, cwds, patterns, project_root)
    if (
        found is None
        and token not in cwds.not_read
        and token not in cwds.moved_only
        and _may_be_relative_path(token)
        and (unlisted := cwds.unlisted) is not None
        and _unscanned_word_may_reach(token, cwds, patterns)
    ):
        raise UnscannedWithCauseError(
            token,
            "a word may pass through a link in a directory that cannot be listed",
            _DIRECTORY_UNLISTED.format(directory=unlisted),
        )
    return found


def _listed_overflow_mention(
    token: str, cwds: CwdSet, patterns: tuple[str, ...], project_root: str | None
) -> str | None:
    """:func:`_overflow_mention` over the directories past the cap that can be listed."""
    if not cwds.could_be_link(token):
        return None
    if token in cwds.moved_only:
        # GitHub #464: the operand of a `cd` (such as the `..` of a walk-up loop) is a move,
        # not a read; judged here it would fail every such script, whatever its other words are.
        return None
    bases = cwds.link_bases(token)
    if bases is None:
        raise LinkUnresolvedError(
            token,
            "a word that may pass through a link holds a `..` or an expansion",
        )
    if any(_component_is_pattern(part) for part in _glob_components(token)):
        return _overflow_glob_mention(token, bases, patterns, project_root)
    if not all(_links_resolve(f"{base}/{token}") for base in bases):
        raise LinkUnresolvedError(token, "a word passes through a link that does not resolve")
    for real in _link_targets(token, bases):
        matched = first_matching_glob(real, patterns, project_root=project_root)
        if matched is not None:
            return matched
    return None


def _overflow_glob_mention(
    token: str,
    bases: tuple[str, ...],
    patterns: tuple[str, ...],
    project_root: str | None,
) -> str | None:
    """The protected glob a match of globbed ``token``, expanded from each of ``bases``, reaches.

    The past-the-cap counterpart of :func:`_glob_link_mention`: each match that
    passes through a link is judged by its real path, so the verdict does not
    depend on how many folders hold links. Bounded by :func:`expand_word_glob`
    (:data:`GLOB_WORD_MATCH_CAP` matches, :data:`GLOB_LISTING_CAP` listings): an
    expansion that cannot finish, or a match whose links do not resolve (a
    loop, a refused stat), raises :class:`LinkUnresolvedError` (fail closed,
    GitHub #394: with its own reason, never a pattern that did not match).
    """
    components = _glob_components(token)
    literal = "/".join(
        itertools.takewhile(lambda part: not _component_is_pattern(part), components)
    )
    for base in bases:
        # A loop on the literal lead (`t2/*`) is judged as the plain word `t2` would be.
        if literal and not _links_resolve(f"{base}/{literal}"):
            raise LinkUnresolvedError(token, "a glob's literal lead passes through a broken link")
        expanded = expand_word_glob(base, token)
        if not expanded.complete:
            raise LinkUnresolvedError(token, "a glob read through a link could not be expanded")
        # A match through no link is judged by its own spelling (PR 312 review).
        matched = _glob_spelling_mention(base, components, patterns, project_root, token)
        if matched is not None:
            return matched
        for match in expanded.value:
            if not _links_resolve(match):
                raise LinkUnresolvedError(token, "a glob match passes through a broken link")
            matched = first_matching_glob(
                os.path.realpath(match), patterns, project_root=project_root
            )
            if matched is not None:
                return matched
    return None


def _glob_spelling_mention(
    base: str,
    components: list[str],
    patterns: tuple[str, ...],
    project_root: str | None,
    token: str,
) -> str | None:
    """The protected glob a match of ``components`` (word ``token``) from ``base`` spells.

    Every match of :func:`_every_glob_match` is judged by its own path, links
    or not. A walk that cannot finish raises :class:`LinkUnresolvedError`
    (fail closed, GitHub #394: no deny names a pattern that did not match).
    """
    every = _every_glob_match(base, components)
    if every is None:
        raise LinkUnresolvedError(token, "a glob's every match could not be listed")
    for match in every:
        matched = first_matching_glob(match, patterns, project_root=project_root)
        if matched is not None:
            return matched
    return None


def _is_directory(path: str) -> bool:
    """Is ``path`` a directory? A name the kernel refuses (too long, a loop) is none."""
    is_directory = False
    try:
        is_directory = Path(path).is_dir()
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a path the kernel cannot stat holds nothing a glob could match",
            level=logging.DEBUG,
        )
    return is_directory


def _glob_names(directory: str) -> list[str] | None:
    """The names in ``directory``; None when it cannot be listed, which the caller denies."""
    names: list[str] | None = None
    try:
        with os.scandir(directory) as entries:
            names = [entry.name for entry in entries]
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a glob over a directory that cannot be listed may name a protected file (fail closed)",
            level=logging.DEBUG,
        )
    return names


def _every_glob_match(
    base: str,
    components: list[str],
    *,
    bash_reading: bool = False,
    default_semantics: bool = False,
    hide_dots: bool = False,
) -> list[str] | None:
    """Every path ``components`` matches from ``base``, links or not; None: cannot tell.

    Bounded by :data:`GLOB_LISTING_CAP` listings, :data:`GLOB_WORD_FRONTIER_CAP`
    paths a step and :data:`GLOB_WORD_MATCH_CAP` matches; a directory that
    cannot be listed, or a cap passed, is None and the caller fails closed.

    By default the reading is wider than bash (a wildcard matches a dot name,
    case-blind) and a ``**`` is None. ``bash_reading`` reads ``**`` as bash
    does: a ``**`` part descends every directory below (globstar may be on),
    not following links. ``default_semantics`` (bash's defaults known) reads
    ``**`` as ``*`` and compares case exactly. ``hide_dots`` (``dotglob`` known
    off) makes a wildcard skip a dot name unless the part spells the dot.
    """
    current = [base]
    listings = [0]
    for spelled in components:
        if "**" in spelled and not bash_reading:
            return None
        descends = spelled == "**" and not default_semantics
        component = spelled.replace("**", "*")
        hides_dots = hide_dots and not component.startswith(".")
        ignore_case = not (bash_reading and default_semantics)
        following: list[str] = []
        for path in current:
            if descends:
                below = _every_path_below(path, listings, hide_dots=hide_dots)
                if below is None:
                    return None
                following.extend(below)
                continue
            if not _component_is_pattern(component):
                following.append(f"{path.rstrip('/')}/{component}")
                continue
            names = _listed_names(path, listings)
            if names is None:
                return None
            following.extend(
                f"{path.rstrip('/')}/{name}"
                for name in names
                if not (hides_dots and name.startswith("."))
                and _component_spells(component, name, ignore_case=ignore_case)
            )
        if len(following) > GLOB_WORD_FRONTIER_CAP:
            return None
        current = following
    if len(current) > GLOB_WORD_MATCH_CAP:
        return None
    return [path for path in current if os.path.lexists(path)]


def _listed_names(path: str, listings: list[int]) -> list[str] | None:
    """The names under ``path`` (none when it is no directory); None past the cap or unlistable."""
    if not _is_directory(path):
        # Nothing to match under a path that is no directory (or a loop): bash matches nothing.
        return []
    listings[0] += 1
    if listings[0] > GLOB_LISTING_CAP:
        return None
    return _glob_names(path)


def _every_path_below(path: str, listings: list[int], *, hide_dots: bool) -> list[str] | None:
    """``path`` and every path below it, as a globstar ``**`` reads them; None: cannot tell.

    A dot name is skipped only when ``hide_dots`` (``dotglob`` known off).

    A link is a match but is not descended, as bash's globstar does not; the
    walk shares ``listings`` with its caller and stops past
    :data:`GLOB_WORD_FRONTIER_CAP` paths.
    """
    found = [path]
    pending = [path]
    while pending:
        directory = pending.pop()
        names = _listed_names(directory, listings)
        if names is None:
            return None
        for name in names:
            if hide_dots and name.startswith("."):
                continue
            child = f"{directory.rstrip('/')}/{name}"
            found.append(child)
            if not Path(child).is_symlink() and _is_directory(child):
                pending.append(child)
        if len(found) > GLOB_WORD_FRONTIER_CAP:
            return None
    return found


def _link_mention(
    token: str,
    cwds: tuple[str, ...],
    patterns: tuple[str, ...],
    project_root: str | None,
    reals: tuple[str, ...] | None = None,
) -> str | None:
    """The protected glob ``token`` reaches through a link from one of ``cwds``, else None.

    GitHub #965: a link known although the scan met something unknown in the tree is judged
    before that doubt is raised. A scan that ran out of time or size warns at once (#958).
    """

    def through_known_links() -> str | None:
        for real in _link_targets(token, cwds) if reals is None else reals:
            matched = first_matching_glob(real, patterns, project_root=project_root)
            if matched is not None:
                return matched
        return None

    try:
        overflow = _overflow_mention(token, cwds, patterns, project_root)
    except UnscannedWithCauseError as doubt:
        known = None if doubt.why in _BUDGET_SCAN_STOPS else through_known_links()
        if known is None:
            raise
        return known
    return overflow if overflow is not None else through_known_links()


_CD_EXECUTABLE: Final[str] = "cd"
_AND_SEPARATOR: Final[str] = "&&"
# A substitution in the cd TARGET runs a command and puts its output on the
# argument, so `cd $(cat <protected>)` really does disclose. A bare `cd` does
# not, and that difference is the whole basis for stripping the prefix.
_COMPOUND_MARKERS: Final[tuple[str, ...]] = ("&", "$(", "`")
_SUBSTITUTION_MARKERS: Final[tuple[str, ...]] = ("$(", "`", "${", _PROCESS_SUBSTITUTION)
# The `&` of a redirection operator (`2>&1`, `>&2`, `&>f`, `&>>f`, `>&f`,
# `<&0`) duplicates or redirects a descriptor; it neither backgrounds nor joins
# commands. Only the operator is rewritten (to a plain `>`), so a redirection
# TARGET stays in the command as a word and is still judged by the flag-position
# check: `&> <protected>` becomes `> <protected>`, which is denied.
_REDIRECTION_AMPERSAND: Final[re.Pattern[str]] = re.compile(r"\d*>&|&>>?|\d*<&")


def _without_redirection_ampersands(command: str) -> str:
    """``command`` with every redirection operator's ``&`` rewritten away."""
    return _REDIRECTION_AMPERSAND.sub(">", command)


def _strip_leading_cd(command: str, patterns: tuple[str, ...]) -> str | None:
    """Remove ONE leading ``cd <dir> &&``, or return ``None`` to leave the
    command untouched.

    A trusted consumer stopped being exempt the moment it was reached via
    ``cd <dir> && ...``, because the compound rule voids the exemption before
    the consumer is ever examined. That shape is not incidental: a tool whose
    project root is resolved by walking up from cwd can only be invoked from
    its own directory. It is the same failing-closed case ``git -C <path>``
    already carries an exemption for.

    The prefix is safe to remove because ``cd`` names a directory and sets
    cwd — it neither reads nor transmits the protected file. Nothing else is
    relaxed: the REMAINDER goes through the unchanged separator and
    process-substitution rules, so a disclosure chained after the consumer is
    still caught by the rule that caught it before.

    Deliberately narrow, because each restriction removes a way to launder a
    command through the prefix:

    * ``&&`` only, not ``;`` — ``&&`` proves the ``cd`` succeeded, so the
      consumer runs where the caller intended.
    * Exactly ``cd`` plus ONE argument. A redirection or extra word is not
      this shape.
    * No substitution in the target (above).
    * The target must not itself be a protected path — not a disclosure, but
      a mistake or a probe, and refusing costs a legitimate caller nothing.
    * Stripped ONCE. Recursion would peel an arbitrary chain one command at a
      time; after one strip a second ``cd`` leaves a separator behind and the
      compound is judged whole.
    """
    head, separator, remainder = command.partition(_AND_SEPARATOR)
    if not separator:
        return None
    words = head.split()
    if len(words) != 2 or words[0] != _CD_EXECUTABLE:
        return None
    target = words[1]
    if any(marker in head for marker in _SUBSTITUTION_MARKERS):
        return None
    if path_is_protected(target.strip("\"'"), patterns):
        return None
    return remainder.strip() or None


#: Leading-assignment names that can steer what the consumer executes or which
#: secret it reads (GitHub #728). Such an assignment is never looked past, so
#: the exemption is withheld; every other plain assignment is transparent.
#: Owner's threat model: accidents, not malice, so this names the families a
#: careless command could trip, not every variable a program reads. Each entry
#: is a name pattern (full match) and the reason it is here.
EXECUTION_STEERING_ASSIGNMENTS: Final[tuple[tuple[str, str], ...]] = (
    # GIT_CONFIG_* sets core.fsmonitor, core.pager and the like, which run a
    # command; GIT_EXEC_PATH, GIT_SSH_COMMAND, GIT_DIR and the rest pick the
    # program or the repository git acts on.
    (r"GIT_\w*", "git reads its configuration and its programs from these"),
    # The dynamic loader injects a library into whatever runs next.
    (r"(?:LD|DYLD)_\w*", "the dynamic loader loads code named here"),
    # A shell started by the consumer runs this file, or splits words on it.
    (r"BASH_ENV|ENV|IFS|SHELL", "a shell the command starts runs or parses by this"),
    # Which program a bare name runs.
    (r"PATH", "it decides which program a bare command name runs"),
    # Programs a consumer hands output or a file to.
    (r"PAGER|MANPAGER|EDITOR|VISUAL", "a consumer runs the program named here"),
    # Interpreter options and module paths load or run code before the program.
    (r"PYTHON\w*|PERL\w*|RUBY\w*|NODE_OPTIONS", "the interpreter loads or runs code from this"),
    # Ansible: a config file can set anything; plugin, library, module, role and
    # collection paths (and ANSIBLE_HOME, their default root) load code; an
    # inventory can be a script that runs; the ssh and become executables choose
    # a program; the vault and password-file names choose another secret source.
    (
        r"ANSIBLE_CONFIG|ANSIBLE_\w*_PLUGINS|ANSIBLE_LIBRARY|ANSIBLE_MODULE_UTILS"
        r"|ANSIBLE_ROLES_PATH|ANSIBLE_COLLECTIONS_PATHS?|ANSIBLE_INVENTORY|ANSIBLE_HOME"
        r"|ANSIBLE_SSH_EXECUTABLE|ANSIBLE_BECOME_EXE"
        r"|ANSIBLE_\w*PASSWORD_FILE|ANSIBLE_VAULT_ID\w*",
        "ansible loads code or reads another secret from this",
    ),
)
#: The leading ``NAME=value`` words :func:`_without_plain_leading_assignments` may look
#: past. Stricter than ``_PLAIN_LEADING_ASSIGNMENTS``: a value also holds no ``;``, ``&``,
#: ``|``, ``<``, ``>``, ``(`` or ``)``, because the exemption strips these words BEFORE its
#: separator and process-substitution checks, and such a character would hide a second
#: command (``A=1;head<F consumer ...``) from them. Only blanks separate the words:
#: a newline is a separator, so an assignment on a line of its own is never looked past.
#: A change to what counts as a plain value here should be weighed against
#: ``_PLAIN_LEADING_ASSIGNMENTS`` too, and the other way round.
_INERT_LEADING_ASSIGNMENTS: Final = re.compile(
    r"""\A[ \t]*(?:[A-Za-z_][A-Za-z0-9_]*=[^\s"'$`\\;&|<>()]*+[ \t]++)+"""
)
_EXECUTION_STEERING_NAME: Final = re.compile(
    "|".join(f"(?:{pattern})" for pattern, _reason in EXECUTION_STEERING_ASSIGNMENTS)
)
#: What joins several paths, or a flag and its path, inside one assignment value
#: (``a:b``, ``a,b``, ``--x=b``, ``user@b``): each piece is checked on its own.
_VALUE_PIECE_SEPARATORS: Final = re.compile(r"[:,@=]")


def _value_names_a_protected_path(value: str, patterns: tuple[str, ...]) -> bool:
    """Whether ``value``, or any piece of it, is a protected path."""
    pieces = [value, *_VALUE_PIECE_SEPARATORS.split(value)]
    return any(piece and path_is_protected(piece, patterns) for piece in pieces)


def _without_plain_leading_assignments(command: str, patterns: tuple[str, ...]) -> str | None:
    """``command`` past its leading ``NAME=value`` words, or None when a value is protected.

    GitHub #728: an assignment in front of a command runs the same program with
    the same arguments, so ``NAME=value ansible-playbook --vault-password-file
    <path>`` is the consumer shape the exemption is for. Only plain values are
    looked past (``_INERT_LEADING_ASSIGNMENTS``: no quote, ``$``, backtick,
    backslash, separator, redirect or parenthesis, so a value can never hide a
    second command from the separator checks that run after this); any other
    assignment leaves the command word unfound, so the
    exemption is withheld. A name that can steer execution
    (``EXECUTION_STEERING_ASSIGNMENTS``), or a value that is a protected path or
    holds one in a list or flag (``a:<path>``, ``--x=<path>``): None, never exempt.
    """
    found = _INERT_LEADING_ASSIGNMENTS.match(command)
    if found is None:
        return command
    for word in found.group(0).split():
        name, value = word.split("=", maxsplit=1)
        if _EXECUTION_STEERING_NAME.fullmatch(name):
            return None
        if _value_names_a_protected_path(value, patterns):
            return None
    return command[found.end() :]


def is_exempt_invocation(
    command: str,
    consumers: tuple[ConsumerSpec, ...],
    patterns: tuple[str, ...] = DEFAULT_PROTECTED_PATTERNS,
    *,
    deadline: float | None = None,
    cwd: str | None = None,
) -> bool:
    """True when ``command`` is one of the two sanctioned path-mention shapes.

    1. The metadata helper: ``.../hooks-daemon secret-meta <path> ...``.
    2. An allowlisted consumer whose subcommand is not disclosure-purposed,
       with every protected-looking argument in FLAG POSITION (immediately
       following a recognised path flag, or as ``--flag=path``).

    ``patterns`` MUST be the caller's EFFECTIVE protected globs (review
    finding 1): the flag-position check re-tests each bare argument against
    them, and testing the shipped defaults instead would make every
    project-configured pattern — all of them, under ``mode: replace`` —
    invisible here, exempting ``ansible-playbook <protected-file>`` with the
    path in POSITIONAL position. The default exists for callers that really
    do run with the shipped defaults, not as a shortcut.

    An exemption applies only to a SINGLE command: any separator (``;``,
    ``&&``, ``||``, a pipe, a newline) or process substitution voids it —
    the compound as a whole is judged by the deny rule instead. A single
    leading ``cd <dir> &&`` is removed before that judgement (see
    ``_strip_leading_cd``); everything after it faces the unchanged rule.

    A leading ``time`` or ``!`` is looked past (Plan 00422 N25): neither
    changes which command runs or what it reads. So are leading plain
    ``NAME=value`` assignments (GitHub #728), in any order with ``time`` and
    ``!``, unless a name can steer what runs
    (``EXECUTION_STEERING_ASSIGNMENTS``) or a value is a protected path
    (:func:`_without_plain_leading_assignments`). ``then``, ``do`` and the
    other compound-only reserved words are NOT, so a fragment of a compound
    command is never judged as the single command this exemption requires.

    ``deadline`` (Plan 00466 review 8 L1) is forwarded to
    :func:`_paths_only_in_flag_position`'s per-word mention checks. ``cwd`` is
    the hook's: a positional word that is a relative link to a protected file
    is resolved from it (Plan 00614) and voids the exemption.
    """
    stripped = command.strip()
    if not stripped:
        return False
    stripped = _strip_leading_cd(stripped, patterns) or stripped
    while True:
        unassigned = _without_plain_leading_assignments(stripped, patterns)
        if unassigned is None:
            return False
        unwrapped = strip_transparent_reserved_words(unassigned)
        if unwrapped == stripped:
            break
        stripped = unwrapped
    if _PROCESS_SUBSTITUTION in stripped:
        return False
    if any(separator in stripped for separator in _COMMAND_SEPARATORS):
        return False
    unredirected = _without_redirection_ampersands(stripped)
    if any(marker in unredirected for marker in _COMPOUND_MARKERS):
        return False

    words = stripped.split()
    if not words:
        return False
    head = words[0].strip("\"'")
    head_base = head.rsplit("/", maxsplit=1)[-1]

    if head_base == _HELPER_EXECUTABLE:
        return len(words) > 1 and words[1] == SECRET_META_SUBCOMMAND

    if head_base == _GIT_EXECUTABLE and _is_git_rm_cached(words):
        return True

    for consumer in consumers:
        if head_base != consumer.command:
            continue
        if _denied_subcommand_used(words, consumer):
            return False
        return _paths_only_in_flag_position(
            words, consumer, patterns, deadline=deadline, cwds=effective_cwds(command, cwd)
        )
    return False


def _is_git_rm_cached(words: list[str]) -> bool:
    """True when ``words`` is ``git <global options> rm ... --cached ...`` --
    untrack only, with no content-reading flag present.

    Both option lists are CLOSED (N253). Before the subcommand only
    ``_GIT_SAFE_GLOBAL_FLAGS`` and ``-C <dir>`` are looked past; ``-c``,
    ``--config-env`` and every other global option voids the exemption,
    because a config key such as ``core.fsmonitor`` runs a command. After
    ``rm`` only ``_GIT_RM_GRAMMAR`` is accepted, so ``--pathspec-from-file`` (which makes ``rm``
    READ a file and echo its lines in an error -- Plan 00311 Task 1.3) and
    every abbreviation git would accept of it or of any other option are
    refused, not skipped. ``--cached`` must be present: without it the
    command can delete the working-tree file too, so it is not exempt.
    """
    subcommand_index = _git_closed_global_options_end(words)
    if subcommand_index is None or len(words) < subcommand_index + 2:
        return False
    if words[subcommand_index] != _GIT_RM_SUBCOMMAND:
        return False
    rm_options = _GIT_RM_GRAMMAR.option_names(words[subcommand_index + 1 :])
    return rm_options is not None and _GIT_RM_CACHED_FLAG in rm_options


#: The ONLY git global options the ``rm --cached`` exemption looks past (N253).
#: ``-c``/``--config-env`` are absent on purpose: they set ``core.fsmonitor``
#: and friends, which EXECUTE a command; ``--git-dir``/``--work-tree``/
#: ``--exec-path`` redirect which repository, config or helper git runs.
_GIT_SAFE_GLOBAL_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--no-pager",
        "--no-optional-locks",
        "--literal-pathspecs",
        "--glob-pathspecs",
        "--noglob-pathspecs",
        "--icase-pathspecs",
        "--no-replace-objects",
    }
)
_GIT_CHDIR_FLAG: Final[str] = "-C"

_END_OF_OPTIONS: Final[str] = "--"


@dataclass(frozen=True)
class _OptionGrammar:
    """The CLOSED set of options one git subcommand may carry (N253).

    Every option is matched by its FULL name. git's parse-options accepts an
    unambiguous prefix of a long option, so an abbreviation (``--verb`` for
    ``--verbose``, ``--pathspec-from`` for ``--pathspec-from-file``) is
    refused here rather than skipped as unknown: a denylist cannot know every
    prefix, an allowlist needs no list of them.
    """

    short_flags: frozenset[str]
    long_flags: frozenset[str]
    short_valued: frozenset[str] = frozenset()
    long_valued: frozenset[str] = frozenset()
    long_optional_value: frozenset[str] = frozenset()

    def option_names(self, words: Sequence[str]) -> frozenset[str] | None:
        """The long option names in ``words``, or ``None`` if any option is outside
        the grammar. A flag takes no value (``--cached=x`` is not ``--cached``);
        a value-taking option consumes its attached value, or the next word; an
        optional-value option takes only an attached one. Words after ``--``
        and non-option words are not examined."""
        seen: set[str] = set()
        index = 0
        while index < len(words):
            word = words[index].strip("\"'")
            index += 1
            if word == _END_OF_OPTIONS:
                break
            if not word.startswith("-") or word == "-":
                continue
            if word.startswith("--"):
                name, has_value, _value = word.partition("=")
                if name in self.long_valued:
                    index += 0 if has_value else 1
                elif name in self.long_optional_value:
                    pass
                elif name not in self.long_flags or has_value:
                    return None
                seen.add(name)
                continue
            for position, letter in enumerate(word[1:], start=1):
                if letter in self.short_valued:
                    index += 0 if word[position + 1 :] else 1
                    break
                if letter not in self.short_flags:
                    return None
        return frozenset(seen)


_GIT_RM_GRAMMAR: Final[_OptionGrammar] = _OptionGrammar(
    short_flags=frozenset("rfnq"),
    long_flags=frozenset(
        {"--cached", "--force", "--dry-run", "--quiet", "--ignore-unmatch", "--sparse"}
    ),
)


def _git_closed_global_options_end(words: list[str]) -> int | None:
    """Index of the subcommand after ``git``, or ``None`` if any global option
    before it is not on the closed safe list (``-C <dir>`` is the one
    value-taking member). A leading environment assignment never gets here:
    the head word is then not ``git``."""
    index = 1
    while index < len(words):
        word = words[index].strip("\"'")
        if not word.startswith("-"):
            return index
        if word in _GIT_SAFE_GLOBAL_FLAGS:
            index += 1
        elif word == _GIT_CHDIR_FLAG and index + 1 < len(words):
            if words[index + 1].startswith("-"):
                return None
            index += 2
        else:
            return None
    return None


def _denied_subcommand_used(words: list[str], consumer: ConsumerSpec) -> bool:
    """True when ANY argument is a disclosure subcommand.

    Not just the first non-flag word: an option this module does not know may
    take a separate value (``ansible-vault --output x view``), which would
    otherwise be mistaken for the subcommand.
    """
    return any(word.strip("\"'") in consumer.denied_subcommands for word in words[1:])


def _paths_only_in_flag_position(
    words: list[str],
    consumer: ConsumerSpec,
    patterns: tuple[str, ...],
    *,
    deadline: float | None = None,
    cwds: tuple[str, ...] = (),
) -> bool:
    """True when no bare word other than a flag VALUE looks path-mention-risky.

    Conservative: every word is fine unless it follows nothing recognisable.
    The caller has already established the command mentions a protected path;
    this checks the mention sits directly after a recognised path flag (or in
    a ``--flag=value`` form). Any other placement voids the exemption — the
    deny rule then applies. ``patterns`` are the caller's EFFECTIVE globs —
    see ``is_exempt_invocation`` for why the defaults must not be used here.
    ``deadline`` (Plan 00466 review 8 L1) is forwarded to
    :func:`find_protected_mention` per word -- this loop's own total cost
    across many words is otherwise unbounded the same way B1 found for
    :func:`iter_protected_mentions`. ``cwds`` place a relative word that is a
    link (:func:`_link_targets`), which the text check alone cannot see through.
    """
    project_root = resolve_project_root()
    flag_value_positions: set[int] = set()
    for index, word in enumerate(words):
        bare = word.strip("\"'")
        if bare in consumer.path_flags and index + 1 < len(words):
            flag_value_positions.add(index + 1)
        for flag in consumer.path_flags:
            if bare.startswith(flag + "="):
                flag_value_positions.add(index)
    # Every word that would count as a protected mention must be a flag value.
    for index, word in enumerate(words[1:], start=1):
        if index in flag_value_positions:
            continue
        bare = word.strip("\"'")
        # An option word is judged too (N253): `--inventory=<key>` or
        # `-i<key>` carries a path in a position no recognised path flag owns,
        # so the value after `=` and the tail of a short option are judged
        # as words of their own.
        candidates = [bare]
        if bare.startswith("-"):
            candidates.append(bare.partition("=")[2])
            if not bare.startswith("--"):
                candidates.append(bare[2:])
        if any(
            candidate
            and (
                find_protected_mention(candidate, patterns, deadline=deadline) is not None
                or _link_mention(candidate, cwds, patterns, project_root) is not None
            )
            for candidate in candidates
        ):
            return False
    return True


# ── Encrypted-target exemption (Plan 00459) ──────────────────────────────────
#
# Ciphertext is harmless to read only while the reader cannot decrypt it, and
# Ansible finds a vault password WITHOUT the command naming it (the
# `DEFAULT_VAULT_PASSWORD_FILE` config key, `ANSIBLE_VAULT_PASSWORD_FILE`), as
# does `git diff` under the common `diff=ansible-vault` textconv setup. A list
# of commands that decrypt could never be complete, so the heads below are
# the ones that CANNOT, and every other head keeps the existing verdict.

#: Plain file commands that print, count, list or relocate bytes as they are.
#: `grep` is absent on purpose: `grep -r` reads a whole tree, and the named
#: encrypted file must not vouch for the plaintext beside it (the Grep TOOL
#: covers searching an encrypted file).
_ENCRYPTED_TARGET_COMMANDS: Final[frozenset[str]] = frozenset(
    {"cat", "head", "tail", "wc", "ls", "stat", "file", "cp", "mv"}
)

#: git subcommands that never run a textconv filter (`diff`, `log`, `show`,
#: `blame` and `grep` all can), each with the CLOSED option set it may carry
#: (N253). Anything outside it -- including an abbreviation git would accept
#: of a diff-rendering or editor-opening option (`--verb`, `--patc`, `--ed`)
#: -- is not exempt. The omissions are deliberate: `-v`/`--verbose`,
#: `-p`/`--patch`, `-i`/`--interactive`, `-e`/`--edit`, `-F`, `-c`/`-C`.
_ENCRYPTED_TARGET_GIT_GRAMMARS: Final[dict[str, _OptionGrammar]] = {
    "add": _OptionGrammar(
        short_flags=frozenset("fnuAN"),
        long_flags=frozenset(
            {
                "--force",
                "--dry-run",
                "--update",
                "--all",
                "--no-all",
                "--intent-to-add",
                "--ignore-errors",
                "--renormalize",
                "--sparse",
                "--ignore-removal",
                "--no-ignore-removal",
            }
        ),
    ),
    "commit": _OptionGrammar(
        short_flags=frozenset("aqsn"),
        long_flags=frozenset({"--all", "--quiet", "--signoff", "--no-verify", "--allow-empty"}),
        short_valued=frozenset("m"),
        long_valued=frozenset({"--message"}),
    ),
    "status": _OptionGrammar(
        short_flags=frozenset("sbz"),
        long_flags=frozenset(
            {
                "--short",
                "--branch",
                "--no-renames",
                "--renames",
                "--null",
                "--long",
                "--show-stash",
                "--no-column",
                "--ahead-behind",
                "--no-ahead-behind",
            }
        ),
        long_optional_value=frozenset(
            {"--porcelain", "--ignored", "--untracked-files", "--column"}
        ),
    ),
    "mv": _OptionGrammar(
        short_flags=frozenset("fnkv"),
        long_flags=frozenset({"--force", "--dry-run", "--verbose", "--sparse"}),
    ),
    "rm": _GIT_RM_GRAMMAR,
    "ls-files": _OptionGrammar(
        short_flags=frozenset("cdmoiskztvf"),
        long_flags=frozenset(
            {
                "--cached",
                "--deleted",
                "--modified",
                "--others",
                "--ignored",
                "--stage",
                "--killed",
                "--unmerged",
                "--exclude-standard",
                "--full-name",
                "--error-unmatch",
                "--directory",
                "--no-empty-directory",
                "--eol",
                "--deduplicate",
                "--recurse-submodules",
                "--resolve-undo",
                "--sparse",
            }
        ),
    ),
    "check-ignore": _OptionGrammar(
        short_flags=frozenset("qnz"),
        long_flags=frozenset({"--quiet", "--non-matching", "--no-index"}),
    ),
}

#: Any of these makes the word the shell opens differ from the text written:
#: parameter/command substitution, escapes, line continuation, globs, braces
#: and tilde. Refused anywhere in the command, not just in the mention, since
#: an expansion in another word can change where the mention resolves.
_EXPANSION_CHARS: Final[frozenset[str]] = frozenset("$`\\\n\r*?[]{}~")

#: Operator characters shlex splits out as their own tokens.
_SHELL_OPERATOR_CHARS: Final[frozenset[str]] = frozenset("();<>|&")

#: The only operator tokens allowed: redirections. Everything else joins,
#: backgrounds, pipes or wraps commands, and a second command could change
#: directory before the first reads (`cd other && cat <file>`).
_REDIRECTION_OPERATORS: Final[frozenset[str]] = frozenset(
    {"<", ">", ">>", ">&", "<&", "&>", "&>>", "<>"}
)


def is_encrypted_target_invocation(
    command: str,
    patterns: tuple[str, ...],
    *,
    cwd: str | None,
    is_encrypted: Callable[[str], bool],
    deadline: float | None = None,
) -> bool:
    """True when ``command`` names only protected files confirmed encrypted,
    in a command that cannot decrypt them (Plan 00459).

    ALL of these must hold, and anything unrecognised fails closed:

    - one simple command: no expansion characters anywhere, quoting that
      parses, and no operator but a redirection;
    - its head is an allowlisted reader (``_ENCRYPTED_TARGET_COMMANDS``, or
      ``git`` with an allowlisted subcommand directly after it, so no global
      option such as ``-C`` can move the read, and no diff-rendering flag);
    - at least one protected mention, and EVERY one is a complete literal
      shell word that resolves -- absolute, or joined to the absolute
      ``cwd`` -- to a file ``is_encrypted`` confirms. A glob that could also
      reach a plaintext sibling is never a complete literal word.

    ``is_encrypted`` receives an absolute path and must read the file at the
    time of the call: the answer is not cached here.

    A leading ``time`` or ``!`` is looked past before the head is read, as in
    ``is_exempt_invocation``; no other reserved word is.

    ``deadline`` (Plan 00466 review 8 L1) is forwarded to
    :func:`iter_protected_mentions`.
    """
    if any(char in _EXPANSION_CHARS for char in command):
        return False
    words = _shell_words(strip_transparent_reserved_words(command))
    if not words or not _is_single_simple_command(words):
        return False
    if not _is_encrypted_target_reader(words):
        return False
    mentions = list(iter_protected_mentions(command, patterns, deadline=deadline, cwd=cwd))
    if not mentions or any(pattern == PROCESS_VIEW_PATTERN for pattern, _token in mentions):
        # A process-view word would be read for encryption through the
        # DAEMON's own view, not the shell's, so it is never confirmed.
        return False
    literal_words = frozenset(words)
    return all(
        _mention_is_encrypted(token, literal_words, cwd, is_encrypted)
        for _pattern, token in mentions
    )


def _shell_words(command: str) -> list[str] | None:
    """POSIX shell words with operators split out, or ``None`` if unparseable."""
    lexer = linear_shlex.LinearShlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    # `#` starts a comment only at the start of a word in bash; left as a word
    # character, nothing that bash would read is ever dropped from the view.
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError as exc:
        # Unbalanced quoting: the shell's own reading is unknown, so the
        # command is not confirmed. Registered in error_hiding_exclusions.json.
        log_and_continue(
            logger,
            exc,
            reason="a command with unbalanced quoting is not confirmed (None), so the encrypted-target exemption does not apply and the ordinary deny-by-default mention rule decides",
            level=logging.DEBUG,
        )
        return None


def _is_single_simple_command(words: list[str]) -> bool:
    for word in words:
        if word and all(char in _SHELL_OPERATOR_CHARS for char in word):
            if word not in _REDIRECTION_OPERATORS:
                return False
    return True


def _is_encrypted_target_reader(words: list[str]) -> bool:
    head = words[0]
    if head in _ENCRYPTED_TARGET_COMMANDS:
        return True
    if head != _GIT_EXECUTABLE or len(words) < 2:
        return False
    grammar = _ENCRYPTED_TARGET_GIT_GRAMMARS.get(words[1])
    return grammar is not None and grammar.option_names(words[2:]) is not None


#: grep-family binaries: their FIRST positional argument (or an `-e`
#: flag's value) is a search PATTERN, not a filesystem path.
_GREP_FAMILY_COMMANDS: Final[frozenset[str]] = frozenset({"grep", "egrep", "fgrep", _RG_HEAD})

#: Long flag whose VALUE is pattern content, never a file target.
_GREP_PATTERN_VALUE_LONG_FLAG: Final[str] = "--regexp"

#: Long flags whose VALUE is a FILE that grep itself opens and reads (taken
#: from GNU grep 3.8's `--help`, not from memory): `--file` reads patterns
#: from it, `--exclude-from` reads exclusion globs from it. Unlike a search
#: PATTERN, grep performs a real read of this path, so its value is a
#: file-target word and must be judged like any other one -- exempting it
#: would let `grep -f ~/.ssh/id_rsa docs/a.md` print the key.
_GREP_FILE_VALUE_LONG_FLAGS: Final[frozenset[str]] = frozenset({"--file", "--exclude-from"})

#: Short options that consume the rest of their token (or the next word) as
#: a value, keyed by what that value IS. GNU grep's getopt clustering means
#: the first such letter reached inside a `-xyz` cluster claims everything
#: after it in the token (attached value); letters before it in the same
#: cluster are plain flags. `e` supplies a PATTERN; `f` supplies a FILE
#: grep reads; the rest (`m`, `A`, `B`, `C`, `d`, `D`) take a value that is
#: neither, so it is consumed and dropped rather than left to be
#: misclassified as a positional file-target word.
_GREP_SHORT_PATTERN_VALUE_OPT: Final[str] = "e"
_GREP_SHORT_FILE_VALUE_OPT: Final[str] = "f"
_GREP_SHORT_OTHER_VALUE_OPTS: Final[frozenset[str]] = frozenset({"m", "A", "B", "C", "d", "D"})
_GREP_SHORT_VALUE_OPTS: Final[frozenset[str]] = (
    frozenset({_GREP_SHORT_PATTERN_VALUE_OPT, _GREP_SHORT_FILE_VALUE_OPT})
    | _GREP_SHORT_OTHER_VALUE_OPTS
)

#: The CLOSED option list (N253). An option outside it voids the exemption,
#: because GNU getopt_long accepts any unambiguous PREFIX of a long option
#: (`--rege=.` is `--regexp=.`) and ugrep has pattern-supplying options of its
#: own (`--and`); a parser that skips what it does not know would then treat
#: the real pattern slot as a file target's neighbour and exempt a command
#: that prints the file. Long options are matched by their FULL name only.
#: `--group-separator` is absent: ugrep reads its arity differently.
_GREP_FLAG_LONG_OPTIONS: Final[frozenset[str]] = frozenset(
    {
        "--basic-regexp",
        "--extended-regexp",
        "--fixed-strings",
        "--perl-regexp",
        "--byte-offset",
        "--count",
        "--dereference-recursive",
        "--files-with-matches",
        "--files-without-match",
        "--help",
        "--ignore-case",
        "--no-ignore-case",
        "--initial-tab",
        "--line-buffered",
        "--line-number",
        "--line-regexp",
        "--no-filename",
        "--no-group-separator",
        "--no-messages",
        "--null",
        "--null-data",
        "--only-matching",
        "--quiet",
        "--recursive",
        "--invert-match",
        "--silent",
        "--text",
        "--binary",
        "--version",
        "--with-filename",
        "--word-regexp",
        "--color",
        "--colour",
    }
)

#: Long options that take a value; the value must be ATTACHED (`--max-count=3`)
#: because GNU grep and ugrep disagree on whether a separate word is the value.
#: `--regexp`, `--file` and `--exclude-from` are handled separately.
_GREP_ATTACHED_VALUE_LONG_OPTIONS: Final[frozenset[str]] = frozenset(
    {
        "--after-context",
        "--before-context",
        "--binary-files",
        "--context",
        "--color",
        "--colour",
        "--devices",
        "--directories",
        "--label",
        "--max-count",
    }
)

#: Long options whose attached value is a glob matched against file names:
#: it selects which files print, so it is judged like a file target.
_GREP_FILE_SELECTOR_LONG_OPTIONS: Final[frozenset[str]] = frozenset(
    {"--include", "--exclude", "--exclude-dir"}
)

#: Short options that take no value. Digits (`-2`, context) are also allowed.
_GREP_SHORT_FLAG_OPTS: Final[frozenset[str]] = frozenset("EFGPiwxzsvVbnHhoqaIrRLlcTZU0123456789")


def _without_single_quoted_content(command: str) -> str:
    """``command`` with the inside of each plain ``'...'`` span blanked.

    Bash reads everything between single quotes literally, so a regex
    metacharacter there (``'foo\\.bar'``, ``'a|b'``) expands nothing and does
    not move any word. An ANSI-C ``$'...'`` span is left alone (its escapes
    DO decode), as is everything inside double quotes and any escaped quote.
    """
    out = list(command)
    index = 0
    in_double = False
    while index < len(command):
        char = command[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            in_double = not in_double
        elif char == "'" and not in_double:
            if index > 0 and command[index - 1] == "$":
                return command
            close = command.find("'", index + 1)
            if close < 0:
                return command
            out[index + 1 : close] = " " * (close - index - 1)
            index = close
        index += 1
    return "".join(out)


def is_grep_pattern_only_mention(
    command: str,
    patterns: tuple[str, ...] = DEFAULT_PROTECTED_PATTERNS,
    *,
    deadline: float | None = None,
    cwd: str | None = None,
) -> bool:
    """True when EVERY protected mention in ``command`` sits only in a
    grep-family command's PATTERN argument, never in a FILE-TARGET argument
    (Plan 00466 niggle, gd5_fp review probe).

    Searching FOR a protected name's literal text is not reading the file:
    ``grep 'id_rsa' docs/ssh-setup.md`` was denied outright, blocking an
    ordinary documentation search that never opens the real key. The
    protected mention here is the search PATTERN, not a path.

    Scoped the same way :func:`is_encrypted_target_invocation` is (and
    reusing its exact primitives): no expansion character anywhere in
    ``command`` (glob, substitution, tilde -- keeping this to the simple,
    fully-literal case, so a pattern assigned in one statement and expanded
    in another still fails closed).

    A compound command (``;``, ``&&``, ``||``; an unquoted newline counts as
    ``;`` unless the command has a heredoc, issue #144) is judged statement
    by statement: exempt only when every statement is a bare grep/egrep/fgrep
    whose file targets are unprotected, or carries no protected mention at
    all. A pipe, ``&`` or subshell voids the exemption.

    Only ``-e``/``--regexp`` supplies a PATTERN. ``-f``/``--file`` and
    ``--exclude-from`` name a FILE that grep itself opens and reads (GNU
    grep 3.8's own ``--help`` lists no other file-reading pattern/exclusion
    flags), so their value is checked exactly like a file-target word, not
    exempted as a pattern -- this is what stops ``grep -f ~/.ssh/id_rsa
    docs/a.md`` (main denies it; an earlier version of this exemption
    wrongly allowed it, Plan 00466 review 8 MAJOR-A) and an attached
    ``-f<key>``/``--file=<key>``/``--exclude-from=<key>`` value from
    slipping through, whether the flag stands alone or is clustered with
    other short options (``-rhf <key>``).

    Every OTHER bare positional word (after the pattern slot -- an
    ``-e``/``--regexp`` flag's value when present, otherwise the first bare
    word) is a file-target argument and is checked with the SAME per-token
    judge (:func:`_token_mention`) the rest of the scan trusts; if ANY of
    them, or any ``-f``/``--file``/``--exclude-from`` value, is itself a
    protected mention, the exemption does not apply and the deny rule
    stands -- this is what stops ``grep foo ~/.ssh/id_rsa``-shaped commands
    (though the tilde alone already fails closed above) or ``grep id_rsa
    id_rsa`` (the second, file-target occurrence) from slipping through.

    ``deadline`` (Plan 00466 review 8 L1) is forwarded to
    :func:`iter_protected_mentions`. ``cwd`` is the hook's: a relative
    file-target link is resolved from it (Plan 00614), not from the daemon's.
    """
    normalised = _newlines_as_statement_separators(command)
    if normalised is None:
        return False
    if any(char in _EXPANSION_CHARS for char in _without_single_quoted_content(normalised)):
        return False
    statements = _split_statements(normalised)
    if statements is None:
        return False
    if _may_rebind_test(normalised):
        # GitHub #464: each statement below is judged alone, so one statement's file test
        # would be exempted without the alias or function that rebinds `test` in another.
        return False
    if expanded_glob_words(normalised, second_shell=_names_a_second_shell(normalised)):
        # GitHub #1130: each statement below is judged alone, and a glob one statement puts in
        # a variable is expanded in another (`export x='*'; bash -c 'cat $x'`).
        return False

    if _runs_what_awk_prints(normalised) or (
        _names_a_pager(normalised) and any(_git_format_spans(text) for text, _ in statements)
    ):
        return False  # the text stands in one statement below and is run by another

    mentions = list(iter_protected_mentions(normalised, patterns, deadline=deadline, cwd=cwd))
    if not mentions:
        return False
    cwds = effective_cwds(normalised, cwd)

    project_root = resolve_project_root()
    stem_pairs = _pattern_literal_stems(patterns)
    # Team-lead's memoisation cut: the file-target loop calls `_token_mention`
    # directly, outside `iter_protected_mentions`'s own per-scan
    # `mention_cache`, so a file-target word repeated across several
    # arguments would otherwise pay for a fresh `os.path.realpath` syscall
    # every occurrence. LOCAL to this one call, never module-level (N23).
    realpath_cache: dict[str, tuple[str, ...]] = {}
    for text, words in statements:
        if words[0] in _GREP_FAMILY_COMMANDS:
            targets = _grep_file_target_words(words)
            if targets is None:
                return False
            if any(
                _token_mention(
                    target,
                    patterns,
                    stem_pairs,
                    project_root,
                    realpath_cache=realpath_cache,
                    effective_cwds=cwds,
                )
                is not None
                for target in targets
            ):
                return False
        elif (
            next(iter_protected_mentions(text, patterns, deadline=deadline, cwds=cwds), None)
            is not None
        ):
            return False
    return True


def _newlines_as_statement_separators(command: str) -> str | None:
    """``command`` with each unquoted newline read as ``;``, or ``None``.

    ``None`` (fail closed) when a heredoc could swallow the newlines as a body
    (`<<` anywhere in a multi-line command) or a newline sits inside quotes.
    A newline after a list operator or a `;` continues the line, so no
    separator is added there; a carriage return is left for the expansion
    check to refuse.
    """
    if "\n" not in command:
        return command
    if "<<" in command:
        return None
    out: list[str] = []
    quote: str | None = None
    for char in command:
        if quote is not None:
            if char == "\n":
                return None
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "\n":
            tail = "".join(out).rstrip()
            out.append(" " if not tail or tail.endswith((";", "&&", "||")) else ";")
            continue
        out.append(char)
    return "".join(out)


def _split_statement_texts(command: str) -> list[str]:
    """``command`` cut at each unquoted ``;``, ``&&`` and ``||``.

    Quote tracking is the same as :func:`_newlines_as_statement_separators`; a
    backslash never reaches here (an expansion character, refused earlier).
    """
    texts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(command):
        char = command[index]
        if quote is not None:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == ";" or command.startswith(("&&", "||"), index):
            texts.append("".join(current))
            current = []
            index += 1 if char == ";" else 2
            continue
        current.append(char)
        index += 1
    texts.append("".join(current))
    return texts


def _split_statements(command: str) -> list[tuple[str, list[str]]] | None:
    """``(text, words)`` for each non-empty statement of ``command``, or ``None``.

    The statement's own text is kept (not re-quoted from its words) so the
    mention scan reads exactly what the shell would, redirections included.
    ``None`` when a statement will not parse or carries an operator other than
    a redirection (a pipe, a background `&`, a subshell).
    """
    statements: list[tuple[str, list[str]]] = []
    for text in _split_statement_texts(command):
        if not text.strip():
            continue
        words = _shell_words(strip_transparent_reserved_words(text))
        if not words or not _is_single_simple_command(words):
            return None
        statements.append((text, words))
    return statements or None


def _grep_file_target_words(words: list[str]) -> list[str] | None:
    """The FILE-TARGET words of one grep-family statement, or ``None``.

    ``None`` when an option falls outside the closed grammar, so the
    statement's pattern slot cannot be told from its file targets.
    """
    saw_explicit_pattern_source = False
    file_target_values: list[str] = []
    positional_indices: list[int] = []
    cursor = 1
    end_of_options = False
    while cursor < len(words):
        word = words[cursor]
        if not end_of_options and word == "--":
            end_of_options = True
            cursor += 1
            continue
        if end_of_options or word == "-" or not word.startswith("-"):
            positional_indices.append(cursor)
            cursor += 1
            continue
        if word.startswith("--"):
            long_flag, has_eq, attached_value = word.partition("=")
            if long_flag == _GREP_PATTERN_VALUE_LONG_FLAG:
                saw_explicit_pattern_source = True
                # The value is pattern content either way; nothing to check.
                if not has_eq and cursor + 1 < len(words):
                    cursor += 1
                cursor += 1
                continue
            if long_flag in _GREP_FILE_VALUE_LONG_FLAGS:
                if long_flag == "--file":
                    saw_explicit_pattern_source = True
                if has_eq:
                    file_target_values.append(attached_value)
                elif cursor + 1 < len(words):
                    file_target_values.append(words[cursor + 1])
                    cursor += 1
                cursor += 1
                continue
            if long_flag in _GREP_FILE_SELECTOR_LONG_OPTIONS and has_eq:
                file_target_values.append(attached_value)
            elif not (
                (long_flag in _GREP_ATTACHED_VALUE_LONG_OPTIONS and has_eq)
                or (long_flag in _GREP_FLAG_LONG_OPTIONS and not has_eq)
            ):
                return None
            cursor += 1
            continue
        # Short-option cluster: GNU grep's getopt claims the rest of the
        # token for the FIRST value-taking letter it reaches, attached if
        # anything follows in the token, otherwise the next word.
        consumed_next = False
        for position, letter in enumerate(word[1:], start=1):
            if letter not in _GREP_SHORT_VALUE_OPTS:
                if letter not in _GREP_SHORT_FLAG_OPTS:
                    return None
                continue
            attached_value = word[position + 1 :]
            value: str | None
            if attached_value:
                value = attached_value
            elif cursor + 1 < len(words):
                value = words[cursor + 1]
                consumed_next = True
            else:
                value = None
            if letter == _GREP_SHORT_PATTERN_VALUE_OPT:
                saw_explicit_pattern_source = True
                # Pattern content either way; nothing to check.
            elif letter == _GREP_SHORT_FILE_VALUE_OPT:
                saw_explicit_pattern_source = True
                if value is not None:
                    file_target_values.append(value)
            break
        cursor += 2 if consumed_next else 1

    if not saw_explicit_pattern_source and positional_indices:
        positional_indices = positional_indices[1:]

    return [words[index] for index in positional_indices] + file_target_values


def _mention_is_encrypted(
    token: str,
    literal_words: frozenset[str],
    cwd: str | None,
    is_encrypted: Callable[[str], bool],
) -> bool:
    # A token that is only PART of a shell word (`x<file>`, `--flag=<file>`,
    # a commit message naming it) does not name the file the command opens.
    if token not in literal_words or token.startswith("-"):
        return False
    path = resolve_against_cwd(token, cwd)
    return path is not None and is_encrypted(path)


def resolve_against_cwd(path: str, cwd: str | None) -> str | None:
    """``path`` as a normalised absolute path, or ``None`` if that is unknowable.

    A relative path means nothing without the caller's working directory,
    and resolving it against the DAEMON's would judge a different file, so
    a missing or relative ``cwd`` answers ``None`` rather than a guess.
    """
    candidate = Path(path)
    if not candidate.is_absolute():
        if cwd is None or not Path(cwd).is_absolute():
            return None
        candidate = Path(cwd) / candidate
    return os.path.normpath(candidate)
