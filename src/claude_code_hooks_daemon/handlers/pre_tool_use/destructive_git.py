"""DestructiveGitHandler - blocks destructive git commands that permanently destroy data."""

import fnmatch
import functools
import logging
import os
import re
import shlex
import stat
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, NamedTuple, cast

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.branch_guard import (
    BRANCH_LIMIT_PRINCIPLE,
    REASONS_ARGUMENT,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.branch_cleanup import (
    preview_paths,
    split_check_failures,
    whole_way_out,
    worktree_blocker_groups,
)
from claude_code_hooks_daemon.core.branch_rescue import landing_targets
from claude_code_hooks_daemon.core.command_dropped_refs import dropped_refs
from claude_code_hooks_daemon.core.conceded_removals import conceded_removal_fn
from claude_code_hooks_daemon.core.evacuation import (
    Evacuation,
    EvacuationMatch,
    destroys_recorded,
    evacuate_then_destroy,
)
from claude_code_hooks_daemon.core.evacuation_turns import recorded_evacuations
from claude_code_hooks_daemon.core.force_removal import (
    ALL_HOLDERS,
    REMOTE_HOLDERS,
    ContainmentUnknown,
    lost_commit_count,
    uncontained_tips,
    unreached_commits,
)
from claude_code_hooks_daemon.core.gh_delete_routes import (
    API,
    GhDeleteRoute,
    GhDeleteUnreadable,
    check_canonical_origin,
    gh_delete_routes,
    names_a_gh_delete,
    pull_request_head,
    remote_for_repository,
)
from claude_code_hooks_daemon.core.git_long_options import (
    AmbiguousOptionError,
    resolve_long_option,
)
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.meta_worktree_raw_git import (
    PLANS_COMMIT_COMMAND,
    PLANS_PUSH_COMMAND,
    meta_worktree_raw_git_denial,
)
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.ref_names import literal_branch_of_ref, short_flag_letters
from claude_code_hooks_daemon.core.ref_rewrite import ref_rewrite_refusal
from claude_code_hooks_daemon.core.remote_branch_proof import (
    LITERAL_BRANCH_NAME,
    branch_name,
)
from claude_code_hooks_daemon.core.rm_worktree_targets import (
    reached_worktrees,
    recursive_rm_targets,
    worktrees_a_variable_may_name,
)
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.scratch_worktree_release import (
    PATCH_COMPARISONS,
    unlanded_commits,
)
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.core.worktree_reaping import LiveReads
from claude_code_hooks_daemon.core.worktree_side import (
    gone_unique_commit_reason,
    stale_tracking_refs,
    unique_commit_reason,
)
from claude_code_hooks_daemon.core.worktree_side_guard import (
    SAFE_PRUNE_COMMAND,
    missing_registered_record,
    names_worktree_prune_or_remove,
    unverified_denial,
    worktree_side_denial,
)
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command_for_docs,
    whole_reap_command,
)
from claude_code_hooks_daemon.utils.command_evasion import (
    GIT_INVOCATION,
    SUBCOMMAND_SEPARATOR_CHARS,
    remove_word_quoting,
)
from claude_code_hooks_daemon.utils.command_position import (
    blank_printed_substitutions,
    command_position_argument_segments,
    command_position_segments,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import (
    GitInvocation,
    SimpleCommand,
    git_invocations,
    is_assignment_word,
    simple_commands,
)
from claude_code_hooks_daemon.utils.git_invocation_directory import (
    invocation_directory,
    placement_problem,
)
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_TIMED_OUT,
    HEADS_PREFIX,
    git_deadline,
    parse_worktree_porcelain,
    run_git,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhRunner, make_gh_runner
from claude_code_hooks_daemon.utils.message_sink import (
    only_gives_a_reason,
    only_posts_literal_text,
)
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.path_predicates import path_exists, path_is_dir, path_is_file
from claude_code_hooks_daemon.utils.regenerable_paths import NEVER_REGENERABLE, is_regenerable
from claude_code_hooks_daemon.utils.shell_segmentation import (
    blank_leading_cd_operand,
    command_word,
    expand_known_variables,
    known_variables,
)

logger = logging.getLogger(__name__)

#: The no-value verdict route every branch-removal denial points at (Plan 00637 D11).
_REJECT_REQUEST: Final[str] = daemon_cli_command_for_docs(
    "branch-reject", "request", "<name>", REASONS_ARGUMENT
)
_REJECT_REMOTE: Final[str] = daemon_cli_command_for_docs(
    "branch-reject", "request", "<name>", "--remote-only", REASONS_ARGUMENT
)

# Generic reason used when a destructive pattern matches but warrants no
# command-specific explanation (e.g. bare `git checkout .`).
_GENERIC_DESTRUCTIVE_REASON = "This git command destroys uncommitted changes permanently"

# Git accepts GLOBAL OPTIONS between `git` and the subcommand -- `-C <path>`,
# `-c <k>=<v>`, `--git-dir=<path>`, `--work-tree=<path>`, `--no-pager`, and more.
# Every pattern below must tolerate them. Anchoring on a bare `\bgit\s+<sub>`
# made ONE inserted token silently disable the whole handler:
#
#     git reset --hard origin/main            -> denied
#     git -C /path reset --hard origin/main   -> ALLOWED
#
# The same insertion bypassed clean -f, push --force, stash drop and the rest.
# `--git-dir=/repo/.git reset --hard` looked covered, but only by accident: the
# path ends in `.git`, so `\bgit` matched INSIDE THE PATH and `\s+reset` matched
# right after it. Aim it at a directory not ending in `.git` and the block
# disappeared -- so the near-miss also hid how broad the hole was.
#
# GIT_INVOCATION is SHARED (utils.command_evasion) rather than defined here:
# git_stash and sensitive_content had the identical defect, and a fix that lives
# in one handler cannot reach the others. See
# tests/unit/handlers/pre_tool_use/test_blocking_handler_evasion.py.
_SUBCOMMAND_SEPARATOR_CHARS = SUBCOMMAND_SEPARATOR_CHARS
_GIT_INVOCATION = GIT_INVOCATION

# ANSI-C quoting (`$'checkout'`, `$'\x63heckout'`): bash decodes the escapes and drops the
# quotes, so `git $'checkout' -- f` is `git checkout -- f`. Quote removal alone left
# `$checkout`, and every rule read past it.
_ANSI_C_QUOTED: Final[re.Pattern[str]] = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
_ANSI_C_ESCAPE: Final[re.Pattern[str]] = re.compile(
    r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|.)", re.DOTALL
)
_ANSI_C_SIMPLE: Final[dict[str, str]] = {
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
_HEX_ESCAPES: Final[str] = "xuU"
_OCTAL_DIGITS: Final[str] = "01234567"
_CONTROL_ESCAPE: Final[str] = "c"
_HEX_BASE: Final[int] = 16
_OCTAL_BASE: Final[int] = 8
_CONTROL_MASK: Final[int] = 0x1F
_SINGLE_QUOTE: Final[str] = "'"
# Distinct commands whose scan segments are kept: matches(), handle() and every pattern
# read the same command within one hook call.
_SCAN_CACHE_SIZE: Final[int] = 16


def _ansi_c_escape(found: re.Match[str]) -> str:
    """The character one ANSI-C escape stands for (an unknown escape stays as written)."""
    escape = found.group(1)
    if escape[0] in _HEX_ESCAPES and len(escape) > 1:
        code = int(escape[1:], _HEX_BASE)
    elif escape[0] in _OCTAL_DIGITS:
        code = int(escape, _OCTAL_BASE)
    elif escape[0] == _CONTROL_ESCAPE and len(escape) > 1:
        code = ord(escape[1]) & _CONTROL_MASK
    else:
        return _ANSI_C_SIMPLE.get(escape, found.group(0))
    return chr(code) if code <= sys.maxunicode else found.group(0)


def _decode_ansi_c(text: str) -> str:
    """``text`` with each ``$'...'`` span decoded and single-quoted, as bash reads it."""
    return _ANSI_C_QUOTED.sub(
        lambda quoted: _SINGLE_QUOTE
        + _ANSI_C_ESCAPE.sub(_ansi_c_escape, quoted.group(1)).replace(_SINGLE_QUOTE, "")
        + _SINGLE_QUOTE,
        text,
    )


@functools.lru_cache(maxsize=_SCAN_CACHE_SIZE)
def _scan_segments(command: str) -> tuple[str, ...]:
    """The scan target of ``command`` (see ``DestructiveGitHandler._scan_target``), cached."""
    return tuple(
        remove_word_quoting(_decode_ansi_c(segment))
        # A message piped to a bare teamchat message verb is posted, never run
        # (Plan 00651 P1, GitHub #486).
        for segment in command_position_argument_segments(
            blank_printed_substitutions(blank_leading_cd_operand(command)),
            awk_dollar_is_data=True,
            message_receivers=True,
        )
    )


def _long_option(name: str) -> str:
    """A regex for the whole token ``--<name>`` or any abbreviation git accepts of it.

    git's option parser takes every unique prefix of a long option (`--forc`, `--ha`), so
    a rule naming only the full spelling is passed by a shorter one. Every prefix down to
    one letter is matched: a prefix git finds ambiguous is refused by git, so denying it
    as well costs nothing. The token ends at anything but a word character or a hyphen,
    as `\b` did for the full spelling: a quote may follow it (`'git reset --hard'`).
    """
    prefixes = "|".join(re.escape(f"--{name[:length]}") for length in range(len(name), 0, -1))
    return rf"(?<![\w-])(?:{prefixes})(?![\w-])"


def _abbreviated_long(flag: str) -> str:
    """A regex for the whole token ``<flag>`` or any prefix of it (``--d`` .. ``--delete``).

    ``flag`` carries its dashes (``--delete``). git takes any unique prefix, so the pattern
    over-matches a prefix git rejects as ambiguous, which is the safe side. The token ends
    at whitespace, so a branch name that merely contains the text is untouched, and
    ``--delete=x`` is not read here.
    """
    name = flag.removeprefix("--")
    prefixes = "|".join(re.escape(f"--{name[:length]}") for length in range(len(name), 0, -1))
    return rf"(?:{prefixes})"


def _resolve_long(command: str, argument: str) -> str:
    """The full long option git reads ``argument`` as, or ``argument`` when it is none.

    Read against the whole option list of git ``command``, as git does. An ambiguous prefix
    or a text that is no option is returned unchanged, so a caller sees it as the unknown
    flag it is.
    """
    try:
        return resolve_long_option(command, argument) or argument
    except AmbiguousOptionError:
        return argument


# Force-push detection, scoped to the `git push` sub-command segment.
# The negated class consumes only characters within the push segment (never a
# command separator), so a non-push `--force` later in a compound command —
# e.g. `git push origin main; git worktree remove <path> --force` — is NOT
# matched. A NEWLINE is one of those separators (Plan 00406): the same pair
# written on two lines was matched, so `git push origin main` followed by
# `grep -f patterns.txt notes.txt` was denied on grep's `-f`.
#
# EVERY alternative below guards its leading position with `(?<!\S)`, so each
# must START a whitespace-delimited token rather than merely appear inside one.
# The refspec branch has done this since Plan 00205; the flag branches did not,
# and GitHub issue #37 is what that cost: `-f` inside `lane-f-adoption` matched,
# because the `f` is followed by `-` and that counts as a word boundary. An
# ordinary push was denied purely for its branch NAME.
#
# The two flag syntaxes need DIFFERENT rules, which is why they are separate
# alternatives rather than one group behind a shared guard:
#
#   - a LONG option is forceful only when it is exactly `--force` or
#     `--force-with-lease`. Matching a prefix would catch `--follow-tags`, and
#     dropping the leading guard would catch `--no-force-with-lease`, which
#     NEGATES the lease.
#   - a SHORT cluster is any single-dash token containing `f`, whatever else
#     rides along with it. Git groups short options — `git push -nq <remote>`
#     is accepted by its own parser, failing on the remote rather than on an
#     unknown switch — so `-uf`, `-fu` and `-nf` are all real force pushes.
#     Requiring the literal `-f` missed every one of them: that substring does
#     not occur in `-uf` at all, and in `-fu` the `f` is followed by a word
#     character so a trailing `\b` fails. `(?!-)` keeps this branch off long
#     options, leaving those to the rule above.
#   - a `+`-prefixed REFSPEC (Plan 00205): `git push origin +main:main` forces
#     the update exactly like `--force` and needs no flag at all, so a branch
#     name that merely CONTAINS `+` (`feature+fix`) is never matched.
_GIT_PUSH_FORCE_PATTERN = (
    rf"{_GIT_INVOCATION}push\b[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
    r"(?:(?<!\S)--for(?:c(?:e)?)?\b"
    r"|(?<!\S)-(?!-)[A-Za-z0-9]*f[A-Za-z0-9]*\b"
    r"|(?<!\S)\+\S)"
)

# Remote ref deletion (Plan 00483 Task 2.2, owner ruling A6), scoped to the `git push`
# segment exactly like the force-push pattern above, and with the same token rule:
# every marker must START a whitespace-delimited argument. Three spellings delete a
# ref on the remote:
#
#   - `--delete`, exactly (never a prefix, so a branch NAME like `my-delete-branch`
#     is untouched);
#   - a SHORT cluster containing `d` (`-d`, `-ud`), because git groups short
#     options, mirroring the force-push cluster branch;
#   - a refspec with an EMPTY source, `:<name>` -- no flag at all, one key away
#     from the `+<name>` force refspec. `main:feature` and `HEAD:refs/heads/x`
#     have a source and are ordinary pushes.
#
# `--mirror` and `--prune` delete remote refs too (the remote is made to match
# the local refs, dropping the rest), so they are the same human-only act. They
# are never in `_PUSH_LONG_FLAGS`: the merged-branch allowance cannot read what
# they delete, so they stay denied.
#
# Deleting a LOCAL ref (`git tag -d`, `git branch -d`) is a different command and a
# different pattern; the owner ruled `git tag -d` allowed.
_DELETE_LONG: Final[str] = "--delete"
_DELETE_LETTER: Final[str] = "d"
_REF_DROPPING_LONG_FLAGS: Final[tuple[str, ...]] = ("--mirror", "--prune")
_PUSH_DELETE_LONG_ALTERNATIVES = "|".join(
    _abbreviated_long(flag) for flag in (_DELETE_LONG, *_REF_DROPPING_LONG_FLAGS)
)
_GIT_PUSH_DELETE_PATTERN = (
    rf"{_GIT_INVOCATION}push\b[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
    rf"(?:(?<!\S)(?:{_PUSH_DELETE_LONG_ALTERNATIVES})(?!\S)"
    rf"|(?<!\S)-(?!-)[A-Za-z0-9]*{_DELETE_LETTER}[A-Za-z0-9]*(?!\S)"
    r"|(?<!\S)\+?:[^\s:]\S*)"
)

# SINGLE SOURCE OF TRUTH: ordered (pattern, reason) pairs consumed by BOTH matches()
# and handle(). Order matters — handle() returns the reason of the FIRST matching
# pattern, exactly mirroring matches()' first-hit semantics. Keeping one ordered
# list prevents the pattern source from drifting between the two methods.
_DESTRUCTIVE_PATTERN_REASONS: tuple[tuple[str, str], ...] = (
    (
        # `--keep` is allowed by owner ruling A6 (Plan 00483), so it is not listed here.
        rf"{_GIT_INVOCATION}reset\s+.*(?:{_long_option('hard')}|{_long_option('merge')})",
        "git reset --hard/--merge rewrites the working tree and can destroy "
        "uncommitted changes and ignored files permanently",
    ),
    (
        # The force flag must START a whitespace-delimited token: `-f` inside the
        # operand `build-final/` is a directory name, not the flag.
        rf"{_GIT_INVOCATION}clean\s+(?:.*\s)?(?:{_long_option('force')}|-(?!-)[a-z]*f)",
        "git clean -f permanently deletes untracked files",
    ),
    # Bare `git checkout .` discards working-tree changes; generic reason suffices.
    (
        rf"{_GIT_INVOCATION}checkout\s+\.\s*(?:$|;|&&|\|)",
        _GENERIC_DESTRUCTIVE_REASON,
    ),
    # Match all variants of checkout with -- and a file:
    # git checkout -- file / git checkout HEAD -- file / git checkout main -- file
    (
        rf"{_GIT_INVOCATION}checkout\s+(?:.*\s)?--\s+\S",
        "git checkout [REF] -- file discards all local changes to that file permanently",
    ),
    # git restore with file paths discards working-tree changes.
    # Does NOT match the staged-only forms (safe - they only unstage), wherever
    # the flag sits and whatever else rides along (`--source=<tree>`):
    #   git restore --staged file.txt   (long flag)
    #   git restore -S file.txt          (short flag, equivalent to --staged)
    # `--staged --worktree` (`-SW`) restores the working tree too, so it matches.
    # The short letters are case-SENSITIVE: `-s` is `--source`, not `-S`.
    (
        rf"{_GIT_INVOCATION}restore\s+"
        r"(?!(?=.*(?<!\S)(?:--staged|-(?!-)(?-i:[A-Za-z]*S[A-Za-z]*))(?!\S))"
        rf"(?!.*(?:{_long_option('worktree')}|(?<!\S)-(?!-)(?-i:[A-Za-z]*W[A-Za-z]*)(?!\S))))"
        r".*\S",
        "git restore discards all local changes to files permanently",
    ),
    (
        rf"{_GIT_INVOCATION}stash\s+drop\b",
        "git stash drop permanently destroys stashed changes",
    ),
    (
        rf"{_GIT_INVOCATION}stash\s+clear\b",
        "git stash clear permanently destroys all stashed changes",
    ),
    (
        _GIT_PUSH_FORCE_PATTERN,
        "git push --force can overwrite remote history and destroy team members' work",
    ),
    # Force branch deletion bypasses merge check. (?-i:) matches only uppercase -D
    # (lowercase -d is safe, it checks merge status).
    (
        rf"{_GIT_INVOCATION}branch\s+.*(?-i:-D)\b",
        "git branch -D force-deletes a branch without checking if it has been merged",
    ),
    # Plan 00205: `git update-ref -d refs/heads/<name>` is the plumbing
    # equivalent of `git branch -D` — same force delete, no merge check, no
    # flag an agent would recognise as "the dangerous one". Scoped to `-d`
    # with a `refs/heads/` target (PLAN.md Risks & Mitigations): creating or
    # moving a ref (no `-d`), and deleting a non-branch ref (e.g.
    # `refs/remotes/...`), stay untouched.
    #
    # `[^;&|<newline>]*?` for the same reason as the push-force sibling above: a
    # `.*` spans a separator, so `git update-ref refs/heads/backup HEAD; echo -d
    # refs/heads/backup` — a ref CREATE plus unrelated text — was denied under
    # a rule neither statement matches. The separator set includes the newline
    # (Plan 00406), because the same pair written on two LINES was denied too.
    #
    # The gap after `update-ref` is horizontal-only for a separate reason:
    # `\s` matches a newline, so `\s+` would step over the end of this command
    # even once the class stops it, and `git update-ref` ⏎ `-d refs/heads/x`
    # would read as one call. A continuation cannot be lost this way — it is
    # already normalised away before any pattern here runs.
    (
        rf"{_GIT_INVOCATION}update-ref[ \t]+[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
        rf"-d[ \t]+refs/heads/\S+",
        "git update-ref -d refs/heads/<name> force-deletes a branch ref with no "
        "merge check — the plumbing equivalent of git branch -D",
    ),
    # `git branch -d --force` / `--delete --force` / `-fd` are `-D` spelled as two
    # options, in either order: the same force delete with no merge check. Each
    # lookahead needs a whole token, so a branch NAME ending in `-f` or `-d`
    # never counts, and the class stops at a command separator.
    (
        rf"{_GIT_INVOCATION}branch(?=[ \t])"
        rf"(?=[^{_SUBCOMMAND_SEPARATOR_CHARS}]*(?<!\S)(?:{_abbreviated_long('--delete')}"
        rf"|-[A-Za-z]*d[A-Za-z]*)(?!\S))"
        rf"(?=[^{_SUBCOMMAND_SEPARATOR_CHARS}]*(?<!\S)(?:{_abbreviated_long('--force')}"
        rf"|-[A-Za-z]*f[A-Za-z]*)(?!\S))",
        "git branch -d --force force-deletes a branch without checking if it has been "
        "merged — the same delete as git branch -D",
    ),
    # A plain `git branch -d`/`--delete` is a typed local delete too: git's own merge check
    # trusts a stale upstream or an unpushed HEAD. A delete of a remote-tracking ref
    # (`-dr`) names no branch, and handle() lets it through.
    (
        rf"{_GIT_INVOCATION}branch(?=[ \t])"
        rf"(?=[^{_SUBCOMMAND_SEPARATOR_CHARS}]*(?<!\S)(?:{_abbreviated_long('--delete')}"
        rf"|-[A-Za-z]*d[A-Za-z]*)(?!\S))",
        "git branch -d deletes a branch on git's own merge check, which can trust a stale "
        "upstream or an unpushed HEAD",
    ),
    (
        rf"{_GIT_INVOCATION}commit\s+.*--amend\b",
        "git commit --amend rewrites the previous commit, creating messy history "
        "and potential data loss — create a new commit instead",
    ),
    # Plan 00412 class 6. `git checkout -- <file>` above is already denied, so
    # discarding the working tree is judged worth guarding; `-f` reaches the
    # same outcome and names no file at all.
    #
    # The force test mirrors the push-force sibling deliberately rather than
    # re-deriving it: exact `--force` (never a prefix, so `--force-with-lease`
    # and a hypothetical `--foo` stay out) or a short cluster containing `f`,
    # because git groups short options. The negated class stops at a command
    # separator so a later unrelated `-f` -- `git status && grep -f patterns
    # notes` -- is not swept in.
    #
    # `b`/`B` take a value, which swallows the rest of their cluster (`-bfeature` names the
    # branch `feature`), so the `f` must come before any of them: `[^\WbB]*` stops there.
    (
        rf"{_GIT_INVOCATION}checkout[ \t]+[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
        rf"(?:{_long_option('force')}|(?<!\S)-(?!-)[^\WbB]*f[A-Za-z0-9]*\b)",
        "git checkout -f discards every uncommitted change in the working tree",
    ),
    # The plumbing spelling: `git checkout-index -f` (`-a` for every path) overwrites
    # worktree files from the index. `checkout[ \t]+` above never matches it, and without
    # the force git refuses to overwrite an existing file, so only the forced form is denied.
    (
        rf"{_GIT_INVOCATION}checkout-index\b[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
        rf"(?:{_long_option('force')}|(?<!\S)-(?!-)[A-Za-z0-9]*f[A-Za-z0-9]*\b)",
        "git checkout-index -f overwrites working-tree files from the index, discarding "
        "their uncommitted changes",
    ),
    (
        rf"{_GIT_INVOCATION}switch[ \t]+[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
        # `force(?!-)` mirrors the checkout sibling above: exact `--force`,
        # never a prefix. Without the negative lookahead, `\b` matches
        # mid-token and `--force-create` (the long spelling of `-C`, which
        # resets a branch ref and cannot discard uncommitted changes — git
        # refuses it when that would happen) was denied for a loss it cannot
        # cause.
        # Every prefix of `--force` is also one of `--force-create`, so git refuses them;
        # every prefix of `--discard-changes` is matched.
        rf"(?:(?<!\S)--force(?!\S)|{_long_option('discard-changes')}"
        # `c`/`C` take a value that swallows the rest of the cluster (`-cfixC`).
        r"|(?<!\S)-(?!-)[^\WcC]*f[A-Za-z0-9]*\b)",
        "git switch -f/--discard-changes discards every uncommitted change — the "
        "`switch` spelling of the same loss `git checkout -f` causes",
    ),
    # `=now` is load-bearing, not decoration: expiring entries older than ninety
    # days is routine housekeeping, and only `now` cuts the net that this
    # handler's OWN acceptance test leans on when it justifies a decision with
    # "recoverable via reflog".
    (
        rf"{_GIT_INVOCATION}reflog[ \t]+expire[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
        r"--expire(?:-unreachable)?=now\b",
        "git reflog expire --expire=now destroys the reflog, which is the recovery "
        "route every other rule in this handler assumes is still there",
    ),
    (
        rf"{_GIT_INVOCATION}gc[ \t]+[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?--prune=now\b",
        "git gc --prune=now drops unreachable objects immediately, making anything "
        "only the reflog still referenced unrecoverable",
    ),
    (
        rf"{_GIT_INVOCATION}filter-(?:branch|repo)\b",
        "git filter-branch/filter-repo rewrites every commit in the history",
    ),
    (
        _GIT_PUSH_DELETE_PATTERN,
        "git push --delete (or a `:<name>` refspec) deletes a branch or tag on the remote, "
        "in the shared repository",
    ),
    # Forced or not: git deletes a worktree's ignored files either way (Plan 00558
    # section 11), so every removal is judged and a lossless one is allowed.
    (
        rf"{_GIT_INVOCATION}worktree[ \t]+remove\b",
        "git worktree remove deletes the worktree's ignored files, and with --force its "
        "modified and untracked files and any commit only its HEAD or its reflog holds",
    ),
    # An alias defined on the command line names a subcommand no rule here knows:
    # `git -c alias.co=checkout co f.txt` is `git checkout f.txt`, under a name of its own.
    (
        rf"\bgit[ \t]+[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?(?<!\S)(?:-c|--config-env)[ \t=]*"
        r"['\"]?alias\."
        r"|(?<!\S)GIT_CONFIG_(?:PARAMETERS|KEY_\d+)=['\"]*alias\.",
        "a git alias defined on the command line runs a subcommand under a name no rule reads",
    ),
)

# Parallel, index-aligned RuleID for each entry in _DESTRUCTIVE_PATTERN_REASONS
# (Plan 00116, Decision B: per-rule granularity). The bare `git checkout .` and
# `git checkout -- file` patterns (indices 2 and 3) share one rule -- both are
# "discards local changes"; every other pattern maps 1:1 to its own rule.
_PATTERN_RULE_IDS: tuple[str, ...] = (
    RuleID.GIT_RESET_HARD,
    RuleID.GIT_CLEAN_FORCE,
    RuleID.GIT_CHECKOUT_DISCARD,
    RuleID.GIT_CHECKOUT_DISCARD,
    RuleID.GIT_RESTORE,
    RuleID.GIT_STASH_DROP,
    RuleID.GIT_STASH_CLEAR,
    RuleID.GIT_PUSH_FORCE,
    RuleID.GIT_BRANCH_FORCE_DELETE,
    RuleID.GIT_BRANCH_FORCE_DELETE,  # git update-ref -d refs/heads/<name> (Plan 00205)
    RuleID.GIT_BRANCH_FORCE_DELETE,  # git branch -d --force, the two-option spelling of -D
    RuleID.GIT_BRANCH_FORCE_DELETE,  # plain git branch -d of an unmerged agent branch (A3)
    RuleID.GIT_COMMIT_AMEND,
    RuleID.GIT_CHECKOUT_FORCE,
    RuleID.GIT_CHECKOUT_FORCE,  # git checkout-index -f, the plumbing spelling
    RuleID.GIT_SWITCH_FORCE,
    RuleID.GIT_REFLOG_EXPIRE,
    RuleID.GIT_GC_PRUNE_NOW,
    RuleID.GIT_FILTER_HISTORY,
    RuleID.GIT_PUSH_DELETE_REMOTE,
    RuleID.GIT_WORKTREE_REMOVE_FORCE,
    RuleID.GIT_DESTRUCTIVE_UNREADABLE,  # an alias defined on the command line
)

# Shared teaching content appended after the rule-specific "why" in every
# verbose block (Plan 00116, Task 3.2: preserves the boilerplate previously
# emitted by the old count-driven `_verbose_reason` ladder).
_SAFE_ALTERNATIVES_BLOCK = (
    "This command PERMANENTLY DESTROYS data with NO recovery possible.\n\n"
    "If this operation is truly necessary, you must ask the human user to run it manually.\n\n"
    "SAFE alternatives:\n"
    "  - git diff         (review changes first)\n"
    "  - git status       (see what would be affected)\n"
    "  - git commit       (save changes on a branch first, a WIP commit is fine)\n\n"
    "The LLM is NOT ALLOWED to run destructive git commands. Ask the user to do it."
)


def _verbose_content(why: str) -> str:
    """Build the full first-fire teaching content for a rule from its "why"."""
    return f"{why}.\n\n{_SAFE_ALTERNATIVES_BLOCK}"


# A forced branch delete cannot lose a commit a remote-tracking ref already
# reaches, so clearing up such a branch needs no human. The teaching for that
# rule therefore says how to get there, not that the LLM may not.
_BRANCH_DELETE_VERBOSE: Final[str] = (
    "A typed local branch delete (`git branch -d`, `-D`, `--delete`, or the `update-ref` "
    "delete of a `refs/heads/` ref) deletes whatever the branch holds when it runs, after any earlier "
    "check, so it is not run.\n\n"
    "Run `hooks-daemon delete-branch <name>` instead. It proves the branch against the live "
    "tip of the default and deletes only the proven tip. A branch checked out in a worktree "
    "must first be switched away from in that worktree. A branch it refuses is merged into "
    "its target, or given the "
    f"no-value vote (`{_REJECT_REQUEST}`), first. Deleting a remote-tracking ref "
    "(`git branch -dr`) is judged as before."
)
_WORKTREE_REMOVE_VERBOSE: Final[str] = (
    "`git worktree remove` deletes the worktree directory. Even without `--force` git "
    "deletes its IGNORED files (scratch notes, reports, patches), and `--force` also "
    "deletes modified and untracked files. Forced or not, a clean worktree on a detached "
    "HEAD is removed too, and any commit that only that HEAD holds is orphaned. The "
    "worktree's reflog goes with it, so a commit made there and then left (a detached HEAD, "
    "an amend, a rebase) is lost the same way.\n\n"
    "It is ALLOWED when nothing would be lost: `git status --porcelain` is empty (forced "
    "form), every ignored entry matches a `branches.cleanup_after_merge.regenerable` glob "
    "(`untracked/scratch/` never does) or is a `worktree_create` copy-mode seeded file "
    "byte-identical to its source in the main checkout (a copy that differs, or whose "
    "source is gone, blocks and is named as differing from its source) or holds only "
    "links into the main checkout that lead to something there, and the HEAD is held by a branch, tag "
    "or remote-tracking ref (one the same command deletes or moves does not count), and "
    "so is every commit its "
    "reflog names, unless that commit's change has landed or a recorded no-value vote covers "
    "it.\n\n"
    "To proceed: commit or push the work on the lane's branch, move each listed path to a "
    "tracked home, or delete it deliberately, then retry with a plain "
    "`git worktree remove <path>`. For a commit only the reflog holds, run "
    "`git tag --no-sign <name> <commit>`, or, when the "
    f"worktree's own work has landed, run `{whole_reap_command('<name>')}`, which removes the "
    "worktree and keeps such commits for 14 days.\n\n"
    "A recursive `rm` (`rm -rf`, `rm -fr`, `rm -r`, `rm --recursive`) of a registered "
    "worktree, or of a directory holding one, is the same removal and is judged the same "
    "way, each affected worktree named, also behind `sudo`, `env`, `command`, `timeout`, "
    "`nice` and the like. `$HOME`, `$PWD` and `~` are expanded; a symlink is judged as the "
    "worktree behind it only with a trailing slash (`rm -rf link/`), otherwise only the "
    "link goes. A clean worktree is allowed with a reminder to run `git worktree prune`. A "
    "target the guard cannot read behind a written-out folder (`trees/w$N`, `$( )`, a brace "
    "expansion) is refused as "
    "unverifiable when the directory it starts from holds a worktree, as is any `rm -r` "
    "while `git worktree list` fails; a plain `rm` and an `rm -r` that reaches no "
    "worktree are not judged. A target that BEGINS with another `$VAR` is judged when the same "
    "command gives the variable a literal value. Otherwise it is allowed: a value set elsewhere "
    "is not known here, and refusing it would refuse every clean-up of a `mktemp -d` folder. "
    "The answer then only names the worktrees below the current directory, so write a "
    "worktree's path out."
)
# A remote ref deletion removes the ref from the SHARED repository, where this
# checkout's reflog cannot bring it back and other people may be working from it.
# Coordinator ruling: an agent never types it; the leased `delete-branch --remote-only`
# command is the one route. Tags stay human-only.
_PUSH_DELETE_VERBOSE: Final[str] = (
    "This command deletes a branch or tag on the REMOTE repository. Other people and other "
    "machines share that ref, and nothing in this checkout (reflog included) restores it.\n\n"
    "It is never run as typed, whatever the spelling: `git push --delete` (and any prefix "
    "of it), a `:<name>` or `+:<name>` refspec, `--mirror`, `--prune`, `gh api -X DELETE "
    ".../git/refs/heads/<name>` and `gh pr close|merge --delete-branch`. Run "
    "`hooks-daemon delete-branch --remote-only <name>` instead: it proves the branch "
    "against the live remote, holds a lease on the proven tip, deletes only that tip and "
    "prints the restore line.\n\n"
    "A branch it refuses goes through "
    f"`{_REJECT_REMOTE}` (an independent reviewer's verdict), or "
    "`delete-branch --remote-only <name> --approval <id> "
    "--approval-team <team>` (a declared human's approval of that exact branch and full "
    "tip, deleted under a lease on that tip); a tag, the default branch or "
    "a protected name is left in place. Do not look for another spelling of the delete.\n\n"
    "`git tag -d <tag>` only touches this checkout and is allowed. A typed local branch "
    "delete is not run either: use `hooks-daemon delete-branch <name>`."
)
_EVACUATE_VERBOSE: Final[str] = (
    "This command writes a worktree's or branch's work out to a file no repository tracks "
    "(a patch, a diff, a `tee` copy) and then destroys the worktree or branch it came from. "
    "History, review and the branch's remote copy are traded for one loose file that nothing "
    "checks and the next clean-up deletes.\n\n"
    "To proceed: commit the work on the lane's branch and push it (or merge it), then remove "
    "the worktree or branch in its own command. If the work should not be kept, send "
    f"the branch through `{_REJECT_REQUEST}`. "
    "`branches.evacuation.mode` is `block`, `warn` or `off`."
)
_WORKTREE_OTHER_SIDE_VERBOSE: Final[str] = (
    "A checkout shared by a container (say `/workspace`) and its host records every worktree "
    "in the form of the side that made it. From the other side that path does not exist, so "
    "git calls a LIVE worktree `prunable`, and `git worktree prune` deletes its registration "
    "(`git worktree remove` deletes its directory). Prune has no per-path form, so it cannot "
    "be told to spare one record.\n\n"
    "Each record is classified from this side: `live`, `foreign-side` (reachable under this "
    "side's main checkout), `truly-gone` (this side's own origin marker says so) or "
    "`unverifiable` (missing, no proof either way, as for a worktree made with a plain "
    "`git worktree add`). A bare prune is denied while any `foreign-side` or `unverifiable` "
    "record is unlocked: it may belong to the other side. A locked record is skipped by "
    "prune and is not counted. `git worktree prune --dry-run` is always allowed.\n\n"
    f"To prune: run `{SAFE_PRUNE_COMMAND}`. It locks each such record for the length of the "
    "prune, prunes the rest and unlocks them, and prints what it spared and pruned. To clear "
    "one `unverifiable` record you know is gone on every side: "
    "`git worktree remove <path>`; naming one record is a deliberate choice and is allowed. "
    "A `foreign-side` record is live on the other side, so `git worktree remove` of it is "
    "denied: judge it from the other side, where its path is live. The operand is read as git "
    "reads it (`..`, a trailing slash, `git -C`, `cd`). If the records could not be verified, "
    "the command is denied until they can be."
)
_VERBOSE_OVERRIDES: Final[dict[str, str]] = {
    RuleID.GIT_WORKTREE_PRUNE_OTHER_SIDE: _WORKTREE_OTHER_SIDE_VERBOSE,
    RuleID.GIT_EVACUATE_THEN_DESTROY: _EVACUATE_VERBOSE,
    RuleID.GIT_BRANCH_FORCE_DELETE: _BRANCH_DELETE_VERBOSE,
    RuleID.GIT_PUSH_DELETE_REMOTE: _PUSH_DELETE_VERBOSE,
    RuleID.GIT_WORKTREE_REMOVE_FORCE: _WORKTREE_REMOVE_VERBOSE,
}


#: Rules with a lossless case: allowed when the containment proof passes (section 11).
_LOSSLESS_WHEN_PROVEN: Final[frozenset[str]] = frozenset(
    {
        RuleID.GIT_BRANCH_FORCE_DELETE,
        RuleID.GIT_WORKTREE_REMOVE_FORCE,
        RuleID.GIT_RESTORE,
        RuleID.GIT_CHECKOUT_DISCARD,
    }
)
_MODE_OFF: Final[str] = "off"
_MODE_WARN: Final[str] = "warn"


class _Unverifiable(Exception):
    """A forced branch delete whose target this handler cannot establish."""


_BRANCH: Final[str] = "branch"
_UPDATE_REF: Final[str] = "update-ref"
_OPTIONS_END: Final[str] = "--"
# `git branch` flags a forced delete may carry. Anything else (`-r` deletes a
# remote-tracking ref, for one) changes what is deleted, so it is unverifiable.
_BRANCH_FLAG_LETTERS: Final[frozenset[str]] = frozenset("dDfq")
_BRANCH_LONG_FLAGS: Final[frozenset[str]] = frozenset({_DELETE_LONG, "--force", "--quiet"})
# A branch name that is safe to hand to git as one argument (shared with the remote proof).
_LITERAL_BRANCH_NAME: Final[re.Pattern[str]] = LITERAL_BRANCH_NAME
# Command and process substitution can run a git command this reading never sees.
_SUBSTITUTION: Final[re.Pattern[str]] = re.compile(r"\$\(|`|[<>]\(")
_UNVERIFIED_ADVICE: Final[str] = (
    "Name each branch literally, merge it or file the no-value vote for it "
    f"(`{_REJECT_REQUEST}`) first, then retry."
)


@dataclass(frozen=True)
class _BranchArguments:
    """What the arguments of one ``git branch`` invocation say about a delete."""

    delete: bool
    force: bool
    remote: bool
    unknown: list[str]
    names: list[str]


def _scan_branch_arguments(run: GitInvocation) -> _BranchArguments:
    """Read the delete, force and remote flags, unknown flags and operands of ``git branch``."""
    delete = force = remote = False
    unknown: list[str] = []
    names: list[str] = []
    options_ended = False
    for argument in run.arguments:
        if options_ended or not argument.startswith("-"):
            names.append(argument)
        elif argument == _OPTIONS_END:
            options_ended = True
        elif argument.startswith("--"):
            option = _resolve_long(_BRANCH, argument)
            delete = delete or option == _DELETE_LONG
            force = force or option == "--force"
            remote = remote or option == "--remotes"
            if option not in _BRANCH_LONG_FLAGS:
                unknown.append(argument)
        else:
            letters = set(argument[1:])
            delete = delete or bool(letters & {_DELETE_LETTER, "D"})
            force = force or bool(letters & {"f", "D"})
            remote = remote or "r" in letters
            if not letters <= _BRANCH_FLAG_LETTERS:
                unknown.append(argument)
    return _BranchArguments(delete=delete, force=force, remote=remote, unknown=unknown, names=names)


def _forced_branch_names(run: GitInvocation) -> list[str] | None:
    """The branches ``git branch`` force-deletes, or None when ``run`` does not."""
    scanned = _scan_branch_arguments(run)
    if not (scanned.delete and scanned.force):
        return None
    if scanned.unknown:
        raise _Unverifiable(f"`{scanned.unknown[0]}` changes what `git branch` deletes")
    return scanned.names


def _plain_deleted_branches(command: str) -> list[tuple[GitInvocation, list[str]]]:
    """Every plain (unforced) ``git branch -d`` in ``command``, with the names it deletes.

    Only a delete of remote-tracking refs (``-r``/``--remotes``) names no branch here: it
    is not judged. Any other flag this reading does not know is skipped, and the operands
    that can be read are still named, so the delete is refused rather than let through.
    """
    deletions: list[tuple[GitInvocation, list[str]]] = []
    for run in git_invocations(command):
        if run.subcommand != _BRANCH:
            continue
        scanned = _scan_branch_arguments(run)
        if scanned.delete and not scanned.force:
            deletions.append((run, [] if scanned.remote else scanned.names))
    return deletions


def _update_ref_branch_names(run: GitInvocation) -> list[str] | None:
    """The branches ``git update-ref -d`` deletes, or None when ``run`` deletes none."""
    if not any(_DELETE_LETTER in short_flag_letters(argument) for argument in run.arguments):
        return None
    if "--stdin" in run.arguments:
        raise _Unverifiable("`--stdin` names its refs where this handler cannot read them")
    return [
        branch
        for argument in run.arguments
        if (branch := literal_branch_of_ref(argument)) is not None
    ] or None


def _deleted_branches(command: str) -> list[tuple[GitInvocation, list[str]]]:
    """Every forced branch deletion in ``command``, with the invocation that makes it."""
    deletions: list[tuple[GitInvocation, list[str]]] = []
    for run in git_invocations(command):
        if run.subcommand == _BRANCH:
            names = _forced_branch_names(run)
        elif run.subcommand == _UPDATE_REF:
            names = _update_ref_branch_names(run)
        else:
            continue
        if names is not None:
            deletions.append((run, names))
    return deletions


_WORKTREE: Final[str] = "worktree"
_REMOVE: Final[str] = "remove"
_FORCE_LETTER: Final[str] = "f"


@dataclass(frozen=True)
class _WorktreeRemoval:
    """One ``git worktree remove``: the invocation, the path it names, and whether forced."""

    run: GitInvocation
    path: str
    forced: bool


#: A variable's value that is one plain word wherever it is written in.
_PLAIN_VALUE: Final[re.Pattern[str]] = re.compile(r"[\w./:@%+=,-]+")


def _with_removal_values(command: str) -> str:
    """``command``, when it removes a worktree, with the plain values it sets itself written in.

    ``W=<path>; git worktree remove "$W"`` is then judged on the path. Any other
    variable stays as it is written, which the judgement refuses. A command that
    removes no worktree comes back unchanged.
    """
    if not names_worktree_prune_or_remove(command):
        return command
    known = known_variables(command)
    return expand_known_variables(
        command, {name: value for name, value in known.items() if _PLAIN_VALUE.fullmatch(value)}
    )


def _worktree_removals(command: str) -> list[_WorktreeRemoval]:
    """Every ``git worktree remove`` in ``command``.

    Raises:
        _Unverifiable: When an option this reading does not know, or other than one
            path, could change what is removed.
    """
    removals: list[_WorktreeRemoval] = []
    for run in git_invocations(command):
        if run.subcommand != _WORKTREE or run.arguments[:1] != (_REMOVE,):
            continue
        forced = options_ended = False
        paths: list[str] = []
        for argument in run.arguments[1:]:
            if options_ended or not argument.startswith("-"):
                paths.append(argument)
            elif argument == _OPTIONS_END:
                options_ended = True
            elif argument == "--force" or (
                not argument.startswith("--") and set(argument[1:]) == {_FORCE_LETTER}
            ):
                forced = True
            else:
                raise _Unverifiable(f"`{argument}` changes what `git worktree remove` removes")
        if len(paths) != 1:
            raise _Unverifiable("`git worktree remove` must name exactly one worktree")
        removals.append(_WorktreeRemoval(run=run, path=paths[0], forced=forced))
    return removals


@dataclass
class _HeldTip:
    """A commit a deletion leaves to the refs that survive it."""

    label: str
    rule_id: str
    directory: Path
    tip: str | None
    advice: str


def _git_line(directory: Path, *args: str) -> str | None:
    """The trimmed stdout of one git call, or None when it fails or prints nothing."""
    result = run_git(directory, *args, timeout=Timeout.GIT_CONTEXT)
    line = result.stdout.strip()
    return line if result.returncode == 0 and line else None


def _commit_of(directory: Path, revision: str) -> str | None:
    return _git_line(directory, "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")


def _common_dir(directory: Path) -> str | None:
    """The repository ``directory`` belongs to, shared by all of its worktrees."""
    return _git_line(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")


def _unverified(reason: str) -> str:
    return f"This delete could not be verified as safe: {reason}. {_UNVERIFIED_ADVICE}"


def _with_principle(note: str) -> str:
    return f"{note}\n\n{BRANCH_LIMIT_PRINCIPLE}"


def _lost_phrase(count: int | None) -> str:
    if count is None:
        return "an unknown number of commits"
    return f"{count} commit" + ("" if count == 1 else "s")


_STATEMENT_SPLIT: Final[re.Pattern[str]] = re.compile(r"&&|\|\||;|\n")


def _words_of(statement: str) -> list[str]:
    """The shell words of ``statement``, or none when its quoting cannot be read."""
    try:
        return linear_shlex.split(statement)
    except ValueError:
        return []


def _rm_covers(command: str, cwd: Path, target: Path) -> bool:
    """Whether an ``rm`` statement in ``command`` names ``target`` or a directory holding it."""
    for statement in _STATEMENT_SPLIT.split(command):
        words = _words_of(statement)
        if not words or words[0] != "rm":
            continue
        for word in words[1:]:
            if word.startswith("-"):
                continue
            try:
                named = Path(word).expanduser()
            except RuntimeError as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason=(
                        f"`{word}` names a home directory that cannot be resolved, so it covers "
                        "no path; this advice-building code must never fail the judgement"
                    ),
                    level=logging.DEBUG,
                )
                continue
            named = named if named.is_absolute() else cwd / named
            if path_is_relative_to(target, named):
                return True
    return False


@dataclass(frozen=True)
class _RemovedRecord:
    """A registration a removal deletes, whose HEAD reflog and per-worktree refs go with it."""

    #: The worktree, or the repository when ``gone``: where git is asked.
    directory: Path
    path: Path
    branch: str | None
    #: The label its HEAD is held under, so a HEAD already refused is not reported twice.
    head_label: str
    gone: bool = False


class _ForceRemovalJudge:
    """Judges every forced branch delete and worktree removal in one command as a whole."""

    def __init__(self, cwd: Path, branches: BranchesConfig) -> None:
        self._cwd = cwd
        self._branches = branches
        self._judge_worktrees = branches.force_removal.mode != _MODE_OFF
        self._namespaces = ALL_HOLDERS if self._judge_worktrees else REMOTE_HOLDERS
        self._held: dict[str, list[_HeldTip]] = {}
        self._unheld: list[_HeldTip] = []
        self._records: list[_RemovedRecord] = []
        self._live: dict[Path, LiveReads] = {}
        #: Per worktree, the commits the HEAD proof found saved: never compared a second time.
        self._saved: dict[Path, frozenset[str]] = {}
        self._worktree_losses: list[str] = []
        self._command = ""
        self._deletable: list[str] = []
        self._chained_rm: list[str] = []
        self._stale: dict[Path, frozenset[str]] = {}

    def _not_holders(self, directory: Path) -> frozenset[str]:
        """The refs under ``directory`` that hold nothing once this command has run.

        The ones the command itself deletes or moves (GitHub #1121), and the
        remote-tracking refs not at their remote's live tip.

        A tracking ref as last fetched is a memory of the remote: a later pruning fetch
        deletes one the remote has dropped, and whatever only it held. An unread remote
        leaves all its refs stale.

        Raises:
            _Unverifiable: When the tracking refs cannot be listed.
        """
        if directory not in self._stale:
            stale = stale_tracking_refs(directory, Timeout.GIT_CONTEXT, self._live_reads(directory))
            if isinstance(stale, str):
                raise _Unverifiable(f"what holds commits in {directory} could not be read: {stale}")
            self._stale[directory] = frozenset(stale) | self._dropped(directory)
        return self._stale[directory]

    def _dropped(self, directory: Path) -> frozenset[str]:
        """The full names of the refs of ``directory`` this command deletes or moves.

        Raises:
            _Unverifiable: When the refs cannot be listed.
        """
        dropped = dropped_refs(self._command)
        if not dropped:
            return frozenset()
        listed = run_git(
            directory, "for-each-ref", "--format=%(refname)", timeout=Timeout.GIT_CONTEXT
        )
        if listed.returncode != 0:
            raise _Unverifiable(f"the refs of {directory} could not be listed")
        return frozenset(ref for ref in listed.stdout.split() if dropped.drops(ref))

    def _delete_first_advice(self) -> str:
        """Tell the agent to delete ignored blockers on their own, since judging precedes running."""
        if not self._deletable:
            return ""
        advice = (
            f" Look at {preview_paths(self._deletable)} first: move anything worth keeping "
            "to a tracked home; if it is disposable, delete it in a separate command first "
            "(this command is judged before any of it runs, so a delete chained in front of "
            "the removal does not count), then retry the removal."
        )
        if self._chained_rm:
            advice = (
                f" The chained delete is not counted: {preview_paths(self._chained_rm)} "
                "still exists when this command is judged." + advice
            )
        return advice

    def _place(self, run: GitInvocation) -> Path:
        problem = placement_problem(run, self._cwd)
        if problem is not None:
            raise _Unverifiable(problem)
        directory = invocation_directory(run, self._cwd)
        if not path_is_dir(directory, unreadable_means=False):
            raise _Unverifiable(f"`{directory}` is not a directory")
        return directory

    def _hold(self, held: _HeldTip) -> None:
        """Queue ``held`` for the containment proof of its repository."""
        repository = _common_dir(held.directory) if held.tip is not None else None
        if repository is None:
            self._unheld.append(held)
            return
        self._held.setdefault(repository, []).append(held)

    def _typed_delete_note(self, names: list[str]) -> str:
        """Why a typed local branch delete is refused, and the one route that deletes."""
        unique = sorted(set(names))
        shown = ", ".join(f"`{name}`" for name in unique) or "a branch"
        routes = [
            daemon_cli_command_for_docs("delete-branch", shlex.quote(name))
            for name in unique or ["<name>"]
        ]
        run = " ; ".join(f"`{route}`" for route in routes)
        return (
            f"Not run: a typed local branch delete of {shown}. Git would delete whatever the "
            f"branch holds when the command runs, with no proof. Run {run} instead: it proves "
            "the branch against the live default and deletes only the proven tip. A branch "
            "checked out in a worktree must first be switched away from in that worktree."
        )

    def _add_removal(self, removal: _WorktreeRemoval) -> None:
        self._add_worktree(self._place(removal.run), removal.path)

    def _add_worktree(self, directory: Path, operand: str) -> None:
        """Judge the removal of the worktree ``operand`` names, run from ``directory``.

        The one judgement of a worktree's removal: ``git worktree remove`` and an ``rm``
        that reaches the worktree both come through here.
        """
        path = directory / Path(operand).expanduser()
        if not path_is_dir(path, unreadable_means=False):
            try:
                missing = missing_registered_record(directory, operand)
            except (RuntimeError, OSError) as exc:
                raise _Unverifiable(
                    f"worktree `{path}` is not a directory and its record was not classified: "
                    f"{exc}"
                ) from exc
            if missing is None or missing.record.head is None:
                raise _Unverifiable(f"worktree `{path}` is not a directory")
            # No files remain, but removing the registration deletes its admin entry (HEAD,
            # index, reflog): the HEAD it names must still be held by a surviving ref. The
            # directory is never read; the commit comes from git's own listing.
            self._hold(
                _HeldTip(
                    label=f"worktree `{missing.record.path}` HEAD",
                    rule_id=RuleID.GIT_WORKTREE_REMOVE_FORCE,
                    directory=directory,
                    tip=missing.record.head,
                    advice=f"hold it with a tag: `git -C {directory} tag --no-sign <name> "
                    f"{missing.record.head}`",
                )
            )
            self._records.append(
                _RemovedRecord(
                    directory=directory,
                    path=missing.record.path,
                    branch=missing.record.branch,
                    head_label=f"worktree `{missing.record.path}` HEAD",
                    gone=True,
                )
            )
            return
        # Runs inside judge()'s deadline: the status and its retry get what remains of it.
        regenerable = self._branches.cleanup_after_merge.regenerable
        dirty, ignored = worktree_blocker_groups(path, regenerable)
        blockers = (*dirty, *ignored)
        self._deletable.extend(ignored)
        self._chained_rm.extend(
            entry for entry in ignored if _rm_covers(self._command, self._cwd, path / entry)
        )
        lost, unchecked = split_check_failures(blockers)
        if lost:
            self._worktree_losses.append(
                f"worktree `{path}` holds {len(lost)} path(s) the removal would lose: "
                f"{preview_paths(lost)}" + ("" if unchecked else f"; {whole_way_out(path)}")
            )
        # A check that timed out is refused too (an unread tree may hide work), but it
        # is named as a check, never counted as a lost path (GitHub #405).
        self._worktree_losses.extend(f"worktree `{path}`: {failure}" for failure in unchecked)
        # Forced or not: a clean detached worktree is removed by plain git too, and its
        # HEAD commits then survive only if some ref holds them.
        self._hold(
            _HeldTip(
                label=f"worktree `{path}` HEAD",
                rule_id=RuleID.GIT_WORKTREE_REMOVE_FORCE,
                directory=path,
                tip=_commit_of(path, "HEAD"),
                # A tag, not a branch: the branch WIP cap refuses `switch -c`, and a tag is a
                # surviving ref this proof counts.
                advice=f"hold it with a tag: `git -C {path} tag --no-sign <name>`; when a "
                "no-value vote covers it, run "
                f"`{whole_reap_command(path.name)}` instead, which counts that vote",
            )
        )
        self._records.append(
            _RemovedRecord(
                directory=path,
                path=path,
                branch=_git_line(path, "symbolic-ref", "-q", "--short", "HEAD"),
                head_label=f"worktree `{path}` HEAD",
            )
        )

    def _prove_records(self) -> None:
        """Refuse a removal whose record is the only holder of a commit its HEAD does not reach.

        A commit made on a detached HEAD and then left is named by the HEAD reflog alone, and
        the removal deletes that reflog. The check every other removal route makes, inside the
        same deadline; what it cannot read counts as a loss.
        """
        refused = {held.label for held in self._unheld}
        for record in self._records:
            if record.head_label in refused:
                continue
            reason = self._record_reason(record)
            if reason is not None:
                self._worktree_losses.append(
                    f"worktree `{record.path}`: {reason}. Keep such a commit with "
                    f"`git -C {record.directory} tag --no-sign <name> <commit>` (push the tag "
                    "only if others need the commit); or, "
                    f"when the worktree's own work has landed, remove it with "
                    f"`{whole_reap_command(record.path.name)}`, which keeps these commits for "
                    "14 days"
                )

    def _record_reason(self, record: _RemovedRecord) -> str | None:
        """Why deleting ``record`` could lose a commit, or None when it cannot."""
        conceded = conceded_removal_fn(record.directory, self._branches)
        saved = self._saved.get(record.directory, frozenset())
        check = gone_unique_commit_reason if record.gone else unique_commit_reason
        return check(
            record.directory,
            record.path,
            timeout=Timeout.GIT_CONTEXT,
            live_heads_fn=self._live_reads(record.directory),
            covered_fn=lambda sha: sha in saved or conceded(sha, record.branch) is not None,
            landed_on=landing_targets(record.directory, self._branches) or (),
            dropped=sorted(self._dropped(record.directory)),
        )

    def _live_reads(self, directory: Path) -> LiveReads:
        """The remote's heads as read from ``directory``, asked once for the whole judgement."""
        return self._live.setdefault(directory, LiveReads(directory))

    def _prove(self) -> None:
        """Move every held tip no surviving ref contains onto ``_unheld``."""
        for held in self._held.values():
            tips = [h.tip for h in held if h.tip is not None]
            # Every typed local branch delete is refused before this runs, so the refs that do
            # not hold are the tracking refs the live remote does not confirm and the ones
            # this command drops.
            not_holders = self._not_holders(held[0].directory)
            try:
                stranded = uncontained_tips(held[0].directory, tips, not_holders, self._namespaces)
            except ContainmentUnknown as exc:
                labels = ", ".join(h.label for h in held)
                raise _Unverifiable(f"what holds {labels} could not be read ({exc})") from exc
            # Ancestry is the proof for a branch or tag; a worktree's HEAD is also saved
            # when the default or a declared line carries its patch or its clean merge (#832).
            self._unheld.extend(h for h in held if h.tip in stranded and not self._head_saved(h))

    def _head_saved(self, held: _HeldTip) -> bool:
        """Whether a worktree HEAD is saved on a landing target.

        False when the landing targets or the commit chain are unread, or the chain is over
        the comparison cap. An unlistable tracking-ref set is not False: it raises.

        Raises:
            _Unverifiable: When the tracking refs cannot be listed (fail closed: the caller
                denies; ``_prove`` has normally listed them already, so this is a backstop).
        """
        if held.rule_id != RuleID.GIT_WORKTREE_REMOVE_FORCE or held.tip is None:
            return False
        found = landing_targets(held.directory, self._branches)
        # A tracking ref the live remote does not confirm saves nothing.
        stale = self._not_holders(held.directory)
        targets = [ref for ref in found or () if ref not in stale]
        if not targets:
            return False
        tip = held.tip
        # Every commit no surviving ref reaches, not the tip alone: the tip's landed patch
        # saves nothing beneath it. A chain over the comparison cap is kept.
        try:
            chain = unreached_commits(held.directory, [tip], stale, self._namespaces)
        except ContainmentUnknown as exc:
            log_and_continue(
                logger, exc, reason=f"destructive_git: the unheld chain of {tip} could not be read"
            )
            return False
        if len(chain) > PATCH_COMPARISONS:
            return False
        unlanded = unlanded_commits(
            lambda *argv: run_git(held.directory, *argv, timeout=Timeout.GIT_CONTEXT),
            tip,
            chain,
            targets,
        )
        if unlanded == []:
            self._saved[held.directory] = frozenset(chain)
        return unlanded == []

    def _describe(self, held: _HeldTip) -> str:
        if held.tip is None:
            return f"{held.label} (its tip could not be read)"
        unread = self._only_unread_remotes_hold(held)
        if unread:
            named = ", ".join(f"`{remote}`" for remote in unread)
            return (
                f"{held.label} is held only by what was last fetched from {named}, and {named} "
                f"could not be read now to confirm it: retry once it answers, or {held.advice}"
            )
        count = lost_commit_count(
            held.directory, held.tip, self._stale.get(held.directory, frozenset()), self._namespaces
        )
        return f"{held.label} ({held.advice}) would lose {_lost_phrase(count)}"

    def _only_unread_remotes_hold(self, held: _HeldTip) -> tuple[str, ...]:
        """The remotes that could not be read, when their fetched copies hold all of ``held``."""
        if held.tip is None:
            return ()
        # Read by _not_holders, so it goes first.
        not_holders = self._not_holders(held.directory)
        unread = self._live_reads(held.directory).unread_remotes
        if not unread:
            return ()
        copies = tuple(f"{_REMOTES_PREFIX}{remote}/" for remote in unread)
        dropped = self._dropped(held.directory)
        rest = {ref for ref in not_holders if ref in dropped or not ref.startswith(copies)}
        lost = lost_commit_count(held.directory, held.tip, rest, self._namespaces)
        return unread if lost == 0 else ()

    def judge(self, command: str) -> tuple[str, str] | None:
        """None when nothing would be lost, else the rule that denies and why.

        The whole judgement (every removal, status, listing and containment proof) runs
        under ONE git deadline, because the chain is cut at ``CHAIN_DEADLINE_DEFAULT``
        however many removals the command holds. A call that starts after it spawns no
        git and fails closed (GitHub #405).
        """
        with git_deadline(time.monotonic() + Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET):
            return self._judge(command)

    def _judge(self, command: str) -> tuple[str, str] | None:
        self._command = command
        deletions = _deleted_branches(command)
        removals = _worktree_removals(command) if self._judge_worktrees else []
        plain = _plain_deleted_branches(command)
        if not deletions and not removals and not plain:
            if self._judge_worktrees or not _worktree_removals(command):
                raise _Unverifiable("no forced branch delete or worktree removal could be read")
            return None
        typed_names = [name for _, names in (*deletions, *plain) for name in names]
        typed_note = self._typed_delete_note(typed_names) if deletions or typed_names else None
        for removal in removals:
            self._add_removal(removal)
        return self._verdict(typed_note)

    def judge_rm(
        self, command: str, directory: Path, worktrees: Sequence[Path]
    ) -> tuple[str, str] | None:
        """None when an ``rm`` of ``worktrees`` loses nothing, else the rule and why.

        Each worktree is judged exactly as ``git worktree remove`` of it would be.
        """
        with git_deadline(time.monotonic() + Timeout.GIT_FORCE_REMOVAL_JUDGE_BUDGET):
            self._command = command
            for worktree in worktrees:
                self._add_worktree(directory, str(worktree))
            return self._verdict(None)

    def _verdict(self, typed_note: str | None) -> tuple[str, str] | None:
        """The verdict on everything added so far: None when nothing would be lost."""
        self._prove()
        self._prove_records()
        losses = [
            *self._worktree_losses,
            *(self._describe(h) for h in self._unheld),
        ]
        if not losses:
            return (
                None
                if typed_note is None
                else (
                    RuleID.GIT_BRANCH_FORCE_DELETE,
                    _with_principle(typed_note),
                )
            )
        worktree_rule = self._worktree_losses or any(
            h.rule_id == RuleID.GIT_WORKTREE_REMOVE_FORCE for h in self._unheld
        )
        rule_id = (
            RuleID.GIT_WORKTREE_REMOVE_FORCE if worktree_rule else RuleID.GIT_BRANCH_FORCE_DELETE
        )
        note = (
            "Not removed: nothing that survives this command (another branch, a tag, a "
            "remote-tracking ref) holds this work, or it could not be checked, so it would be "
            "lost: "
            + "; ".join(losses)
            + ". Commit or push the work, move each path, then retry."
            + self._delete_first_advice()
        )
        if typed_note is not None:
            note = f"{typed_note}\n\n{note}"
        return rule_id, _with_principle(note)


class _RemovalVerdict(NamedTuple):
    """A denying removal verdict: the rule and the reason."""

    rule_id: str
    note: str


def _force_removal_note(
    command: str, cwd: Path, branches: BranchesConfig, fallback_rule: str
) -> _RemovalVerdict | None:
    """None when every forced deletion and worktree removal loses nothing, else the verdict."""
    if _SUBSTITUTION.search(command):
        return _RemovalVerdict(
            fallback_rule,
            _with_principle(
                _unverified(
                    "a command or process substitution can run a delete this reading misses"
                )
            ),
        )
    judge = _ForceRemovalJudge(cwd, branches)
    try:
        verdict = judge.judge(_with_removal_values(command))
    except _Unverifiable as exc:
        return _RemovalVerdict(fallback_rule, _with_principle(_unverified(str(exc))))
    if verdict is None:
        return None
    return _RemovalVerdict(verdict[0], verdict[1])


#: git's exit status and message for a directory that is no repository.
_GIT_NOT_A_REPOSITORY: Final[int] = 128
_NOT_A_REPOSITORY: Final[str] = "not a git repository"


class _RmVerdict(NamedTuple):
    """What a recursive ``rm`` of worktrees comes to: a denial, or an advisory when clean."""

    denial: _RemovalVerdict | None
    advisory: str | None


def _rm_advisory(worktrees: Sequence[Path]) -> str:
    named = ", ".join(f"`{path}`" for path in worktrees)
    return (
        f"This `rm` removes the registered worktree {named}, which loses nothing, so it is "
        "allowed. It leaves git's admin entry for each behind as a prunable record: run "
        "`git worktree prune` afterwards, and prefer `git worktree remove <path>`, which "
        "removes both."
    )


def _variable_rm_advisory(worktrees: list[Path]) -> str:
    """The advisory for an ``rm -r`` whose target is a variable this guard cannot read."""
    named = ", ".join(f"`{path}`" for path in worktrees)
    return (
        "An `rm -r` target here is a variable the guard cannot read, so it is allowed "
        f"unjudged. If it names the registered worktree {named}, use "
        "`git worktree remove <path>` instead: that judges what the removal would lose."
    )


def _rm_worktree_verdict(command: str, cwd: Path, branches: BranchesConfig) -> _RmVerdict | None:
    """The verdict on the registered worktrees a recursive ``rm`` in ``command`` removes.

    None when the command has no recursive ``rm``, the mode is off, or no worktree is
    reached. Git is asked for the worktree list only once a recursive ``rm`` is read.
    The main checkout, bare repositories, records whose directory is already gone, and
    other repositories' worktrees are out of scope: only the linked worktrees of the
    repository the command runs in are judged.
    """
    if branches.force_removal.mode == _MODE_OFF:
        return None
    targets = recursive_rm_targets(command, cwd)
    if targets is None or not (targets.paths or targets.doubts or targets.variable_doubts):
        return None
    listing = run_git(cwd, "worktree", "list", "--porcelain", timeout=Timeout.GIT_CONTEXT)
    if listing.returncode != 0:
        if listing.returncode == _GIT_NOT_A_REPOSITORY and _NOT_A_REPOSITORY in listing.stderr:
            return None  # git says so: no worktree is registered here
        # A timeout is refused too, even for `rm -rf build`: a wedged git fails every other
        # guard closed, the loss is unrecoverable, and a retry costs one command.
        reason = (
            "the worktree list could not be read in time"
            if listing.returncode == GIT_TIMED_OUT
            else f"the worktree list could not be read ({listing.stderr.strip()[:200]})"
        )
        return _RmVerdict(
            _RemovalVerdict(RuleID.GIT_WORKTREE_REMOVE_FORCE, _with_principle(_unverified(reason))),
            None,
        )
    linked = [
        record.path
        for record in parse_worktree_porcelain(listing.stdout)[1:]
        if not record.bare
        and not record.prunable
        and path_is_dir(record.path, unreadable_means=True)
    ]
    reached, doubtful = reached_worktrees(linked, targets)
    if doubtful:
        shown = ", ".join(f"`{path}`" for path in doubtful)
        return _RmVerdict(
            _RemovalVerdict(
                RuleID.GIT_WORKTREE_REMOVE_FORCE,
                _with_principle(
                    _unverified(
                        f"an `rm -r` target cannot be read and may be the registered worktree {shown}"
                    )
                ),
            ),
            None,
        )
    if not reached:
        # A variable's value may be absolute, so the cwd anchor is only where a relative
        # value lands: refusing on it would deny `rm -rf "$tmp"` on every seat whose
        # checkout holds worktrees, and still miss an absolute value. Advise instead.
        maybe = worktrees_a_variable_may_name(linked, targets)
        return _RmVerdict(None, _variable_rm_advisory(maybe)) if maybe else None
    try:
        verdict = _ForceRemovalJudge(cwd, branches).judge_rm(command, cwd, reached)
    except _Unverifiable as exc:
        return _RmVerdict(
            _RemovalVerdict(
                RuleID.GIT_WORKTREE_REMOVE_FORCE, _with_principle(_unverified(str(exc)))
            ),
            None,
        )
    if verdict is None:
        return _RmVerdict(None, _rm_advisory(reached))
    return _RmVerdict(_RemovalVerdict(verdict[0], verdict[1]), None)


_RESTORE: Final[str] = "restore"
_DIRECTORY_CHANGES: Final[frozenset[str]] = frozenset({"cd", "pushd"})
# Flags a restore may carry without changing WHICH files it overwrites. Anything else
# (`--source`, `-p`, `--pathspec-from-file`, `--staged`, `--ours`...) is unverifiable.
_RESTORE_FLAGS: Final[frozenset[str]] = frozenset({"--worktree", "-W", "--quiet", "-q"})
# A word bash rewrites before git runs: brace expansion (`{a,b}`, `{1..3}`) and a tilde
# at the start of the word or of an assignment-like value (`~+/f`, `x=~/f`). The words
# this reading gets are already unquoted, so a quoted brace is refused too (fail closed).
_SHELL_EXPANSION: Final[str] = r"\{[^}]*(?:,|\.\.)[^}]*\}|(?:^|[=:])~"
_SHELL_EXPANSION_PATTERN: Final[re.Pattern[str]] = re.compile(_SHELL_EXPANSION)
# A path word that is not one literal file name: a glob, a pathspec magic prefix, a
# variable, an escape, or a shell expansion. `.` and `..` name a directory.
_NOT_A_LITERAL_PATH: Final[re.Pattern[str]] = re.compile(
    rf"[*?\[\]$\\`]|^:|^\.{{1,2}}$|{_SHELL_EXPANSION}"
)


def _tracked_name(directory: Path, name: str) -> str | None:
    """The repository-relative name of tracked ``name``, or None when it is not tracked."""
    tracked = run_git(
        directory,
        "ls-files",
        "--full-name",
        "--error-unmatch",
        "--",
        name,
        timeout=Timeout.GIT_CONTEXT,
    )
    if tracked.returncode != 0:
        return None
    return tracked.stdout.strip()


_WILDCARD_ONLY: Final[re.Pattern[str]] = re.compile(r"[*?\[\]!/]*")
_RECURSIVE: Final[str] = "**"
_GLOB_META: Final[re.Pattern[str]] = re.compile(r"[*?\[\]]")


def generated_paths_problem(value: object) -> str | None:
    """Why ``value`` cannot be the `generated_paths` option, or None when it can.

    It must be a list of strings, each a repository-root-relative pattern holding at
    least one literal character (so `*`, `**` and `**/*` are refused), a first segment with
    no glob character (so every pattern is rooted in a literal name), and no `.` or `..`
    segment. `**` may only end a pattern.
    """
    if not isinstance(value, list):
        return f"must be a list of path patterns, not {type(value).__name__}"
    for entry in value:
        if not isinstance(entry, str):
            return f"entry {entry!r} must be a string"
        segments = entry.strip("/").split(_PATH_SEPARATOR)
        if _WILDCARD_ONLY.fullmatch(entry):
            return f"entry {entry!r} would match every file"
        if _GLOB_META.search(segments[0]):
            return f"entry {entry!r} must start with a literal directory or file name"
        if any(part in _NON_NAMING_COMPONENTS for part in segments):
            return f"entry {entry!r} is not a clean repository-relative path"
        if _RECURSIVE in segments[:-1]:
            return f"entry {entry!r} may use `**` only as its last segment"
    return None


def _pattern_matches(full_name: str, pattern: str) -> bool:
    """Whether root-anchored ``pattern`` matches the whole path ``full_name``.

    ``*``, ``?`` and ``[..]`` stay inside one path segment (gitignore style); a final
    ``**`` segment matches anything below its directory.
    """
    segments = pattern.strip("/").split(_PATH_SEPARATOR)
    parts = full_name.split(_PATH_SEPARATOR)
    if segments[-1] == _RECURSIVE:
        segments = segments[:-1]
        if len(parts) <= len(segments):
            return False
        parts = parts[: len(segments)]
    if len(parts) != len(segments):
        return False
    return all(
        fnmatch.fnmatchcase(part, segment) for part, segment in zip(parts, segments, strict=True)
    )


def _is_generated(full_name: str, generated: Sequence[str]) -> bool:
    """Whether the project declares ``full_name`` generated (never the scratch notes)."""
    if is_regenerable(full_name, [NEVER_REGENERABLE]):
        return False
    return any(_pattern_matches(full_name, pattern) for pattern in generated)


def _restore_loss(run: GitInvocation, cwd: Path, generated: Sequence[str] = ()) -> str | None:
    """Why ``run`` (one ``git restore``) may lose content, or None when it loses none.

    It loses none when every path it names is a tracked, regular file that is zero-byte or
    matches the project's ``generated_paths``: the restore then replaces nothing but
    emptiness or output the project regenerates.
    """
    problem = placement_problem(run, cwd)
    if problem is not None:
        return problem
    directory = invocation_directory(run, cwd)
    if not path_is_dir(directory, unreadable_means=False):
        return f"`{directory}` is not a directory"
    paths: list[str] = []
    options_ended = False
    for word in run.arguments:
        if options_ended:
            paths.append(word)
        elif word == _OPTIONS_END:
            options_ended = True
        elif word.startswith("-"):
            if word not in _RESTORE_FLAGS:
                return f"`{word}` changes what `git restore` overwrites"
        else:
            paths.append(word)
    if not paths:
        return "it names no file"
    for name in paths:
        if _NOT_A_LITERAL_PATH.search(name):
            return f"`{name}` is not one literal file name"
        target = directory / name
        if target.is_symlink() or not path_is_file(target, unreadable_means=False):
            return f"`{name}` is not a regular file"
        full_name = _tracked_name(directory, name)
        if target.stat().st_size != 0 and not (
            full_name is not None and _is_generated(full_name, generated)
        ):
            return f"`{name}` holds content that the restore would discard"
        if full_name is None:
            return f"`{name}` is not tracked, so there is nothing to restore it from"
    return None


def _restore_note(command: str, cwd: Path, generated: Sequence[str] = ()) -> tuple[str, str] | None:
    """None when every ``git restore`` in ``command`` only fills empty files, else (rule, why)."""
    if _SUBSTITUTION.search(command):
        return RuleID.GIT_RESTORE, _with_principle(
            _unverified("a command or process substitution can run a restore this reading misses")
        )
    loss = _restore_command_loss(command, cwd, generated)
    if loss is None:
        return None
    return RuleID.GIT_RESTORE, _with_principle(
        f"Not restored: {loss}. Only a command made of plain `git restore` runs (and `cd`) "
        "whose every named file is a tracked, zero-byte file or matches the project's "
        "`generated_paths` option is allowed, since that discards no content the project "
        "cannot regenerate. Ask the user to run any other restore."
    )


def _restore_command_loss(command: str, cwd: Path, generated: Sequence[str] = ()) -> str | None:
    """Why ``command`` as a whole may lose content, or None when it only fills empty files.

    Every simple command must be a ``git restore`` or a ``cd``: any other command (``mv``
    that fills the file first, ``xargs`` that adds paths, ``export`` that moves the
    repository, ``bash`` running text this reading cannot see) is a way for the restore
    to do more than the paths this reading checks.
    """
    restores = 0
    for simple in simple_commands(command):
        if simple.git is None:
            if simple.words and simple.words[0] in _DIRECTORY_CHANGES:
                continue
            return "the command runs something other than `git restore` and `cd`"
        if simple.git.subcommand != _RESTORE:
            return "the command runs a git command other than `git restore`"
        if simple.words[0] != "git":
            return "the restore is run through a wrapper"
        loss = _restore_loss(simple.git, cwd, generated)
        if loss is not None:
            return loss
        restores += 1
    if restores == 0:
        return "no `git restore` in the command could be read"
    return None


_CHECKOUT: Final[str] = "checkout"
_DASH_C: Final[str] = "-C"
#: One wall-clock bound on every git call of the checkout proof (module-level for tests).
_CHECKOUT_PROOF_BUDGET: float = Timeout.GIT_CHECKOUT_RESTORE_PROOF
# A commit word safe to hand to git as one argument: ASCII only, and no option, glob,
# variable, escape, comma, `=`, `%` or `#`. `_plain_revision` also refuses a shell expansion.
_LITERAL_COMMIT: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_@][A-Za-z0-9._/@~^{}+-]*$")


def _plain_revision(word: str) -> bool:
    """Whether ``word`` is a revision spelling git gets exactly as written (no expansion)."""
    return bool(_LITERAL_COMMIT.match(word)) and not _SHELL_EXPANSION_PATTERN.search(word)


#: What a refused ``git checkout --ours|--theirs`` protects, and the ways on (GitHub #1071).
_SIDE_REFUSAL: Final[str] = (
    "Not taken: {loss}. A conflicted file may have been edited by hand, and taking a side "
    "writes over that. `git checkout --ours|--theirs -- <paths>` is allowed as the one command, "
    "while a merge, rebase, cherry-pick or revert is stopped on a conflict, when every path is one "
    "literal unmerged file that still holds exactly the conflict text git wrote. Otherwise read a "
    "side without writing the file, `git show :2:<path>` (ours) or `git show :3:<path>` "
    "(theirs), and resolve the file with Edit. `git checkout -m -- <path>` writes the "
    "conflict anew and discards the edits too, so ask the user to run it."
)
_PATH_SEPARATOR: Final[str] = "/"
# Path components that do not name one entry: `a//b`, `a/.`, `a/../b`, a trailing `/`.
_NON_NAMING_COMPONENTS: Final[frozenset[str]] = frozenset({"", ".", ".."})
_DIFF_CLEAN: Final[int] = 0
_DIFF_DIFFERS: Final[int] = 1
# Pathspec magic is off for the proof's git calls; `_NOT_A_LITERAL_PATH` has already
# refused every word where that changes the meaning, so the proof reads the same paths.
_LITERAL_PATHSPECS: Final[str] = "--literal-pathspecs"


def _checkout_note(
    command: str, cwd: Path, generated: Sequence[str] = ()
) -> tuple[str, str] | None:
    """None when ``command`` is one checkout with nothing local to lose, else (rule, why)."""
    if _SUBSTITUTION.search(command):
        return RuleID.GIT_CHECKOUT_DISCARD, _with_principle(
            _unverified("a command or process substitution can name a path this reading misses")
        )
    for step in simple_commands(command):
        run = step.git
        if run is None or run.subcommand != _CHECKOUT or not _only_detaches(run):
            continue
        operation = _operation_a_detach_ends(run, cwd)
        if operation is not None:
            return RuleID.GIT_CHECKOUT_DISCARD, _with_principle(
                f"Not detached: a {operation} is in progress there, and `git checkout` can end "
                f"it without a word, so that the next commit no longer records it. First, in a "
                f"call of its own, finish it with `git {operation} --continue` or give it up "
                f"with `git {operation} --abort`."
            )
    loss = _checkout_command_loss(command, cwd, generated)
    if loss is None:
        return None
    if any(
        step.git is not None
        and step.git.subcommand == _CHECKOUT
        and not _SIDE_OPTIONS.isdisjoint(step.git.arguments)
        for step in simple_commands(command)
    ):
        return RuleID.GIT_CHECKOUT_DISCARD, _with_principle(_SIDE_REFUSAL.format(loss=loss))
    return RuleID.GIT_CHECKOUT_DISCARD, _with_principle(
        f"Not restored: {loss}. Only a command that is ONE plain "
        "`git checkout <commit> -- <paths>` (or `git checkout <commit> <paths>`, when the "
        "commit names no path) is allowed, and only when every literal path is "
        "absent from the working tree and the index or is a tracked regular file, and "
        "`git diff` and `git diff --cached` are both clean for them, since that discards "
        "nothing local. `git checkout -- <paths>` (no commit) is allowed only when every path "
        "is a tracked regular file matching the project's `generated_paths` option. Paths supplied by `xargs`, `find -exec` or a pipe are never judged. "
        "`git show <commit>:<path>` reads a file without writing it. To switch beside other "
        "commands use `git switch <branch>` or `git switch --detach <commit>`: it never "
        "restores a path."
    )


def _checkout_command_loss(command: str, cwd: Path, generated: Sequence[str] = ()) -> str | None:
    """Why ``command`` as a whole may lose content, or None when it provably loses none.

    It must be exactly one simple command: any other statement in a chain (``&&``,
    ``;``, ``||``, a newline, a pipe) could change or recreate a path between this
    reading and the checkout, so only a lone checkout is judged.
    """
    steps = simple_commands(command)
    if len(steps) != 1:
        for other in steps:
            if other.git is not None and other.git.subcommand == _CHECKOUT:
                problem = _switch_reading_problem(other.git, cwd)
                if problem is not None:
                    return problem
        return "the command runs more than the one `git checkout`"
    step = steps[0]
    if step.git is None or step.git.subcommand != _CHECKOUT:
        return "no plain `git checkout` in the command could be read"
    if step.words[0] != "git":
        return "the checkout is run through a wrapper"
    if step.redirects:
        return "the command also writes a file by redirect"
    return _checkout_restore_loss(step.git, cwd, generated=generated)


def _generated_index_loss(
    directory: Path, paths: Sequence[str], generated: Sequence[str]
) -> str | None:
    """Why discarding ``paths`` back to the index may lose content, or None when it loses none.

    It loses none when every path is one literal tracked regular file the project declares
    generated: the discard then replaces output the project rebuilds.
    """
    for name in paths:
        if _NOT_A_LITERAL_PATH.search(name) or name.startswith(_PATH_SEPARATOR):
            return f"`{name}` is not one literal relative path"
        if any(part in _NON_NAMING_COMPONENTS for part in name.split(_PATH_SEPARATOR)):
            return f"`{name}` is not one literal relative path"
        target = directory / name
        if target.is_symlink() or not path_is_file(target, unreadable_means=False):
            return f"`{name}` is not a regular file"
        full_name = _tracked_name(directory, name)
        if full_name is None:
            return f"`{name}` is not tracked, so there is nothing to restore it from"
        if not _is_generated(full_name, generated):
            return f"`{name}` is not declared in the `generated_paths` option"
    return None


def _checkout_restore_loss(
    run: GitInvocation,
    cwd: Path,
    clock: Callable[[], float] = time.monotonic,
    generated: Sequence[str] = (),
) -> str | None:
    """Why ``run`` (one ``git checkout``) may lose content, or None when it loses none.

    It loses none when it is ``git checkout <commit> -- <paths>``, or the same without
    ``--`` where git reads the first operand as that commit (N764), and every path is
    literal, inside the repository, and has no local state git would overwrite.
    """
    problem = _reading_problem(run, cwd)
    if problem is not None:
        return problem
    directory = invocation_directory(run, cwd)
    if any(word in _SIDE_OPTIONS for word in run.arguments):
        with git_deadline(clock() + _CHECKOUT_PROOF_BUDGET, clock):
            return _side_checkout_loss(run, directory)
    dashed = _OPTIONS_END in run.arguments
    if dashed:
        split = run.arguments.index(_OPTIONS_END)
        before, paths = run.arguments[:split], run.arguments[split + 1 :]
    else:
        before, paths = run.arguments[:1], run.arguments[1:]
    if not before:
        if dashed and paths and generated:
            return _generated_index_loss(directory, paths, generated)
        return "it names no commit, so it restores from the index and discards unstaged changes"
    for word in run.arguments if not dashed else before:
        if word.startswith("-"):
            return f"`{word}` changes what `git checkout` overwrites"
    if not dashed and not paths:
        return (
            f"`{before[0]}` is not a commit git switches to, so it is read as a path and "
            "restored from the index, which discards unstaged changes (to switch branches, "
            "write the branch name literally)"
        )
    if len(before) != 1 or not _plain_revision(before[0]):
        return "it must name exactly one literal commit before its paths"
    if not paths:
        return "it names no path"
    for name in paths:
        if _NOT_A_LITERAL_PATH.search(name) or name.startswith(_PATH_SEPARATOR):
            return f"`{name}` is not one literal relative path"
        if any(part in _NON_NAMING_COMPONENTS for part in name.split(_PATH_SEPARATOR)):
            return f"`{name}` is not one literal relative path"
    # Every git call below shares one deadline: a call past it reports a timeout, which
    # each check reads as "not proven", so a slow git denies instead of stalling.
    with git_deadline(clock() + _CHECKOUT_PROOF_BUDGET, clock):
        if not dashed:
            ambiguity = _undashed_commit_problem(directory, before[0])
            if ambiguity is not None:
                return ambiguity
        return _checkout_paths_loss(directory, paths)


_SIDE_OPTIONS: Final[frozenset[str]] = frozenset({"--ours", "--theirs"})


# Files in the git directory that exist only while an operation stopped on a conflict.
# Each maps to the git subcommand that started it.
_OPERATION_NAMES: Final[dict[str, str]] = {
    "MERGE_HEAD": "merge",
    "CHERRY_PICK_HEAD": "cherry-pick",
    "REVERT_HEAD": "revert",
    "rebase-merge": "rebase",
    "rebase-apply": "rebase",
}
# Attributes and settings that can change the bytes a checkout writes for a path. One set
# to any but a harmless value means the conflict text cannot be reproduced from the index
# stages alone.
_CONTENT_ATTRIBUTES: Final[tuple[str, ...]] = (
    "merge",
    "conflict-marker-size",
    "text",
    "eol",
    "filter",
    "ident",
    "working-tree-encoding",
)
_ATTRIBUTE_UNSPECIFIED: Final[str] = "unspecified"
# The attribute values that leave the bytes a checkout writes alone. `text` only names
# what is converted on add; `eol=lf` writes the stored bytes (GitHub #1115). Where a
# platform or setting does convert, the byte comparison that follows refuses.
_HARMLESS_ATTRIBUTE_VALUES: Final[dict[str, frozenset[str]]] = {
    "text": frozenset({"set", "unset", "auto"}),
    "eol": frozenset({"lf"}),
}
# Each setting maps to the values that leave the written bytes alone. `core.autocrlf=input`
# converts only on add, never on checkout, so it cannot change what a checkout writes.
_CONVERSION_SETTINGS: Final[dict[str, frozenset[str]]] = {
    "core.autocrlf": frozenset({"false", "input"}),
    "core.eol": frozenset({"false"}),
    "merge.renormalize": frozenset({"false"}),
}
_UNMERGED_TAG: Final[str] = "M"
_OURS_STAGE: Final[str] = "2"
_THEIRS_STAGE: Final[str] = "3"
_BASE_STAGE: Final[str] = "1"
_UNMERGED_STAGES: Final[frozenset[str]] = frozenset({_BASE_STAGE, _OURS_STAGE, _THEIRS_STAGE})
_OBJECT_ID: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40,64}")
# `git merge-file` exits with the number of conflicts, and 128 or more is an error.
_MERGE_FILE_MAX_CONFLICTS: Final[int] = 127
# The label git gives the current side of every conflict, whatever the operation.
_OURS_LABEL: Final[str] = "HEAD"
# Unused by `git merge-file` unless the conflict style prints a base section.
_UNUSED_BASE_LABEL: Final[str] = "base"
_KNOWN_CONFLICT_STYLES: Final[frozenset[str]] = frozenset({"merge", "diff3", "zdiff3"})
# The first line `git merge` leaves in MERGE_MSG for one plainly named branch.
_MERGE_BRANCH_MESSAGE: Final[re.Pattern[str]] = re.compile(
    r"Merge (?:remote-tracking )?branch '(\S+)'(?: into \S+)?"
)


def _side_checkout_loss(run: GitInvocation, directory: Path) -> str | None:
    """Why ``git checkout --ours|--theirs <paths>`` may lose content, or None.

    It loses none when an operation is stopped on a conflict, every operand is one
    literal unmerged file, and each file holds exactly the conflict text git's own
    three-way merge of the index stages produces, so nothing hand-edited is in it.
    """
    arguments = list(run.arguments)
    sides = [word for word in arguments if word in _SIDE_OPTIONS]
    if len(sides) != 1:
        return "it names both `--ours` and `--theirs`"
    arguments.remove(sides[0])
    if _OPTIONS_END in arguments:
        split = arguments.index(_OPTIONS_END)
        if split:
            return "it names something before `--`, so it is not a plain side checkout"
        paths = arguments[1:]
    else:
        paths = arguments
    if not paths:
        return "it names no path"
    for name in paths:
        if name.startswith("-"):
            return f"`{name}` changes what `git checkout` overwrites"
        if _NOT_A_LITERAL_PATH.search(name) or name.startswith(_PATH_SEPARATOR):
            return f"`{name}` is not one literal relative path"
        if any(part in _NON_NAMING_COMPONENTS for part in name.split(_PATH_SEPARATOR)):
            return f"`{name}` is not one literal relative path"
    try:
        return _side_checkout_proof(
            directory, tuple(dict.fromkeys(paths)), dashed=_OPTIONS_END in run.arguments
        )
    except _CheckoutUnproven as unproven:
        return str(unproven)
    except OSError as error:
        return f"a named path could not be read ({error.strerror or type(error).__name__})"


def _operations_in_progress(directory: Path) -> list[str]:
    """The state names of the merge, cherry-pick, revert or rebase stopped in this repository.

    `rebase-apply` is reported as itself so the label derivation can refuse it.
    """
    found: list[str] = []
    for name in _OPERATION_NAMES:
        located = run_git(directory, "rev-parse", "--git-path", name, timeout=Timeout.GIT_CONTEXT)
        if located.returncode != 0 or not located.stdout.strip():
            raise _CheckoutUnproven("git could not say whether an operation is in progress")
        state = Path(located.stdout.strip())
        if path_exists(state if state.is_absolute() else directory / state, unreadable_means=True):
            found.append(name)
    return found


def _conversion_problem(directory: Path, name: str) -> str | None:
    """Why git may write ``name`` through a driver or conversion this proof cannot reproduce."""
    for setting, harmless in _CONVERSION_SETTINGS.items():
        configured = run_git(directory, "config", "--get", setting, timeout=Timeout.GIT_CONTEXT)
        if configured.returncode == 0 and configured.stdout.strip().lower() not in harmless:
            return f"`{setting}` is set, so the written bytes may differ from the stages"
        if configured.returncode not in (0, 1):
            return f"git could not read `{setting}`"
    attributes = run_git(
        directory,
        "check-attr",
        "-z",
        *_CONTENT_ATTRIBUTES,
        _OPTIONS_END,
        name,
        timeout=Timeout.GIT_CONTEXT,
    )
    fields = attributes.stdout.split(_RECORD_SEPARATOR)
    if attributes.returncode != 0 or len(fields) != len(_CONTENT_ATTRIBUTES) * 3 + 1:
        return f"git could not read the attributes of `{name}`"
    for attribute, value in zip(fields[1:-1:3], fields[2:-1:3], strict=True):
        if value != _ATTRIBUTE_UNSPECIFIED and value not in _HARMLESS_ATTRIBUTE_VALUES.get(
            attribute, frozenset()
        ):
            return f"`{name}` has a merge or conversion attribute this proof cannot reproduce"
    return None


def _git_text(directory: Path, *arguments: str) -> str:
    """The stripped output of one git read, or :class:`_CheckoutUnproven` if git fails."""
    done = run_git(directory, *arguments, timeout=Timeout.GIT_CONTEXT)
    if done.returncode != 0 or not done.stdout.strip():
        raise _CheckoutUnproven(f"git could not state `{arguments[0]}` for the conflict labels")
    return done.stdout.strip()


def _commit_label(directory: Path, commit: str) -> str:
    """``<short sha> (<subject>)``, how git names a picked or reverted commit in a marker."""
    short = _git_text(directory, "rev-parse", "--short", commit)
    subject = _git_text(directory, "log", "-1", "--format=%s", commit, _OPTIONS_END)
    return f"{short} ({subject})"


def _merge_labels(directory: Path, diff3: bool) -> tuple[str, str]:
    """The (base, theirs) labels of a stopped ``git merge`` of one named branch."""
    heads = _git_text(directory, "rev-parse", "--verify", "-q", "MERGE_HEAD^{commit}")
    located = _git_text(directory, "rev-parse", "--git-path", "MERGE_MSG")
    message_path = (
        Path(located) if Path(located).is_absolute() else directory / located
    ).absolute()
    if sfm.path_is_protected(str(message_path), sfm.resolve_configured_patterns()):
        raise _CheckoutUnproven("the merge message is a protected path, so it is not read")
    first = message_path.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
    named = _MERGE_BRANCH_MESSAGE.fullmatch(first)
    if named is None or named.group(1).startswith("-"):
        raise _CheckoutUnproven(
            "the merge was not of one plainly named branch, so its label is unknown"
        )
    branch = named.group(1)
    if _git_text(directory, "rev-parse", "--verify", "-q", f"{branch}^{{commit}}") != heads:
        raise _CheckoutUnproven(f"`{branch}` is not the commit being merged")
    if not diff3:
        return _UNUSED_BASE_LABEL, branch
    bases = _git_text(directory, "merge-base", "--all", "HEAD", "MERGE_HEAD").split("\n")
    if len(bases) != 1:
        raise _CheckoutUnproven(
            "the merge has several common ancestors, so the base label is unknown"
        )
    return _git_text(directory, "rev-parse", "--short", bases[0]), branch


def _expected_labels(directory: Path, operations: list[str]) -> tuple[str, str, str]:
    """The (ours, base, theirs) marker labels git writes, derived from git's own state.

    Never read from the file: whatever is in the file is what the proof must not trust.
    Any operation or conflict style whose labels cannot be derived with certainty is
    refused with :class:`_CheckoutUnproven`.
    """
    if len(operations) != 1:
        raise _CheckoutUnproven("more than one operation is in progress, so the labels are unknown")
    style = "merge"
    configured = run_git(
        directory, "config", "--get", "merge.conflictStyle", timeout=Timeout.GIT_CONTEXT
    )
    if configured.returncode == 0:
        style = configured.stdout.strip().lower() or style
    elif configured.returncode != 1:
        raise _CheckoutUnproven("git could not read `merge.conflictStyle`")
    if style not in _KNOWN_CONFLICT_STYLES:
        raise _CheckoutUnproven(
            f"`merge.conflictStyle={style}` is a style this proof does not know"
        )
    operation = operations[0]
    if operation == "MERGE_HEAD":
        base, theirs = _merge_labels(directory, style != "merge")
    elif operation == "CHERRY_PICK_HEAD":
        theirs = _commit_label(
            directory, _git_text(directory, "rev-parse", "--verify", "-q", "CHERRY_PICK_HEAD")
        )
        base = f"parent of {theirs}"
    elif operation == "REVERT_HEAD":
        base = _commit_label(
            directory, _git_text(directory, "rev-parse", "--verify", "-q", "REVERT_HEAD")
        )
        theirs = f"parent of {base}"
    elif operation == "rebase-merge":
        theirs = _commit_label(
            directory, _git_text(directory, "rev-parse", "--verify", "-q", "REBASE_HEAD")
        )
        base = f"parent of {theirs}"
    else:
        raise _CheckoutUnproven("this kind of rebase writes labels this proof cannot derive")
    return _OURS_LABEL, base, theirs


def _conflict_text_problem(
    directory: Path,
    name: str,
    entries: "list[_IndexEntry]",
    present: Path,
    labels: tuple[str, str, str],
) -> str | None:
    """Why ``name`` does not hold exactly git's merge of its stages, or None when it does."""
    stages = {entry.stage: entry for entry in entries}
    if not {_BASE_STAGE, _OURS_STAGE, _THEIRS_STAGE} <= stages.keys():
        return f"`{name}` was added or deleted on one side, so a side checkout is not proven"
    modes = {entry.mode for entry in entries}
    if len(modes) != 1 or not modes <= _REGULAR_FILE_MODES.keys():
        return f"`{name}` is not one regular file in every stage"
    if not path_is_file(present, unreadable_means=False) or present.is_symlink():
        return f"`{name}` is not one regular file"
    merged = run_git(
        directory,
        "merge-file",
        "--object-id",
        "-L",
        labels[0],
        "-L",
        labels[1],
        "-L",
        labels[2],
        stages[_OURS_STAGE].object_id,
        stages[_BASE_STAGE].object_id,
        stages[_THEIRS_STAGE].object_id,
        timeout=Timeout.GIT_CONTEXT,
    )
    produced = merged.stdout.strip()
    if merged.returncode > _MERGE_FILE_MAX_CONFLICTS or not _OBJECT_ID.fullmatch(produced):
        return f"git could not reproduce the conflict text of `{name}`"
    hashed = run_git(
        directory, "hash-object", "--no-filters", _OPTIONS_END, name, timeout=Timeout.GIT_CONTEXT
    )
    if hashed.returncode != 0 or hashed.stdout.strip() != produced:
        return f"`{name}` holds content other than the conflict text git wrote"
    return None


def _side_checkout_proof(directory: Path, paths: tuple[str, ...], *, dashed: bool) -> str | None:
    """:func:`_side_checkout_loss` once the operands are known to be literal names."""
    top = run_git(directory, "rev-parse", "--show-toplevel", timeout=Timeout.GIT_CONTEXT)
    if top.returncode != 0 or not top.stdout.strip():
        return f"`{directory}` is not in a git working tree git could read"
    top_level = Path(top.stdout.strip()).resolve()
    base = directory.resolve()
    if not dashed and _resolves(directory, paths[0], "tree"):
        return f"`{paths[0]}` is also a commit, so git may read it as one"
    operations = _operations_in_progress(directory)
    if not operations:
        return "no merge, cherry-pick, revert or rebase is in progress"
    labels = _expected_labels(directory, operations)
    index = _index_records_by_name(
        directory, [*paths, *(parent for name in paths for parent in _parents(name))]
    )
    for name in paths:
        target = directory / name
        parent_problem = _parent_problem(directory, name, index)
        if parent_problem is not None:
            return parent_problem
        if target.is_symlink() or target.resolve() != base / name:
            return f"`{name}` is a symlink or passes through one"
        if not path_is_relative_to(base / name, top_level):
            return f"`{name}` is outside the repository"
        entries = index[name]
        if not entries or any(
            entry.path != name or entry.tag != _UNMERGED_TAG or entry.stage not in _UNMERGED_STAGES
            for entry in entries
        ):
            return f"`{name}` is not one unmerged file"
        problem = _conversion_problem(directory, name) or _conflict_text_problem(
            directory, name, entries, target, labels
        )
        if problem is not None:
            return problem
    return None


def _reading_problem(run: GitInvocation, cwd: Path) -> str | None:
    """Why the repository and environment ``run`` reads cannot be stated, else None.

    Only ``-C`` may move git; an assignment or any other global option can change which
    repository, index or pathspec rules git uses, so the proof would read another one.
    """
    if run.assignments:
        return f"`{run.assignments[0]}` changes what git reads"
    options = iter(run.global_options)
    for option in options:
        if option == _DASH_C:
            next(options, None)
        elif not option.startswith(_DASH_C):
            return f"`{option}` changes how git reads the command"
    problem = placement_problem(run, cwd)
    if problem is not None:
        return problem
    directory = invocation_directory(run, cwd)
    if not path_is_dir(directory, unreadable_means=False):
        return f"`{directory}` is not a directory"
    return None


def _resolves(directory: Path, revision: str, kind: str) -> bool:
    """Whether git peels the literal ``revision`` to an object of ``kind`` in ``directory``."""
    peeled = run_git(
        directory,
        "rev-parse",
        "--verify",
        "--quiet",
        f"{revision}^{{{kind}}}",
        timeout=Timeout.GIT_CONTEXT,
    )
    return peeled.returncode == 0


def _path_reading(directory: Path, name: str) -> str | None:
    """Why git may read the operand ``name`` as a path in ``directory``, or None.

    Git reads an operand as a path when it exists in the working tree (lstat, so a
    dangling symlink counts) or matches an index entry; a glob, pathspec magic or a
    shell expansion may match either, so it is a path as far as the proof can tell.
    Any failure to look is a path too.
    """
    if _NOT_A_LITERAL_PATH.search(name):
        return f"`{name}` is not one literal name, so it may match a path"
    try:
        (directory / name).lstat()
    except FileNotFoundError:
        # Not there is an answer, not a failure: the index decides whether git still
        # reads a path.
        return _index_reading(directory, name)
    except OSError as error:
        return f"`{name}` could not be looked up ({error.strerror or type(error).__name__})"
    return f"`{name}` exists in the working tree"


def _index_reading(directory: Path, name: str) -> str | None:
    """Why the index makes git read ``name`` as a path, or None when no entry matches."""
    try:
        entries = _index_records(directory, name)
    except _CheckoutUnproven as unproven:
        return str(unproven)
    if entries:
        return f"`{name}` names an index entry"
    return None


def _undashed_commit_problem(directory: Path, revision: str) -> str | None:
    """Why git may not read ``revision`` as the commit of ``git checkout <revision> <paths>``.

    Git takes the first operand as the source only when it resolves to a tree and is not
    also a path; when it is both, git refuses, and when it does not resolve, git restores
    EVERY operand from the index. Requiring that it name no path at all also keeps a
    misreading harmless: an operand matching nothing makes git refuse the whole checkout.
    """
    if not _resolves(directory, revision, "tree"):
        return (
            f"`{revision}` is not a commit git can read, so git would restore every operand "
            "from the index"
        )
    path = _path_reading(directory, revision)
    if path is not None:
        return f"{path}, so git cannot tell the commit from a path"
    return None


# Options a branch-switching `git checkout` may carry without becoming a path checkout.
# Anything else (`-p`, `--ours`, `--no-overlay`, `--pathspec-from-file`, `--conflict`,
# an abbreviation) is read as a possible path checkout and judged.
_SWITCH_LONG_OPTIONS: Final[frozenset[str]] = frozenset(
    {
        "--quiet",
        "--progress",
        "--no-progress",
        "--track",
        "--track=direct",
        "--track=inherit",
        "--no-track",
        "--guess",
        "--no-guess",
        "--detach",
        "--merge",
        "--ignore-other-worktrees",
        # `--recurse-submodules` is not here: it writes inside submodules, which the switch
        # check does not read (third review, minor 1).
        "--no-recurse-submodules",
    }
)
_SWITCH_SHORT_LETTERS: Final[frozenset[str]] = frozenset("qtlm")
# Options naming the branch to create; the name is the rest of the cluster or the next word.
_BRANCH_NAME_SHORT_LETTERS: Final[frozenset[str]] = frozenset("bB")
_BRANCH_NAME_LONG: Final[str] = "--orphan"
# `--conflict=<style>` (or `--conflict <style>`) is `--merge` with another conflict style.
_CONFLICT_LONG: Final[str] = "--conflict"
_VALUE_LONG_OPTIONS: Final[frozenset[str]] = frozenset({_BRANCH_NAME_LONG, _CONFLICT_LONG})
_LONG_PREFIX: Final[str] = "--"
_VALUE_SEPARATOR: Final[str] = "="
# `git checkout -` switches to the previous branch (`@{-1}`).
_PREVIOUS_BRANCH: Final[str] = "-"
_PREVIOUS_BRANCH_REVISION: Final[str] = "@{-1}"
# `A...B` names the merge base of A and B.
_MERGE_BASE_MARK: Final[str] = "..."
_REFS_PREFIX: Final[str] = "refs/"
_TAGS_PREFIX: Final[str] = "refs/tags/"
_REMOTES_PREFIX: Final[str] = "refs/remotes/"
# The ref namespaces a one-operand switch may reach a commit through.
_SWITCH_REF_NAMESPACES: Final[tuple[str, ...]] = (HEADS_PREFIX, _TAGS_PREFIX, _REMOTES_PREFIX)
_FETCH_REFSPEC_KEYS: Final[str] = r"^remote\..*\.fetch$"
_FETCH_REFSPEC_KEY: Final[re.Pattern[str]] = re.compile(r"remote\.(?P<remote>.+)\.fetch")
_FORCED_REFSPEC: Final[str] = "+"
# `git config --get` exits 1 when the key is not set.
_CONFIG_KEY_ABSENT: Final[int] = 1
_SUBMODULE_RECURSE_KEY: Final[str] = "submodule.recurse"
_CONFIG_FALSE: Final[str] = "false"
_GITLINK_MODE: Final[str] = "160000"
# A `git diff --raw -z` record header: `:`, two modes, two object ids and a status.
_RAW_RECORD_MARK: Final[str] = ":"
_RAW_HEADER_FIELDS: Final[int] = 5
_HEAD: Final[str] = "HEAD"
# The paths a switch writes: added, modified or retyped between HEAD and the target.
_WRITTEN_PATHS_FILTER: Final[str] = "--diff-filter=ADMT"
_ADDED_STATUS: Final[str] = "A"
_DELETED_STATUS: Final[str] = "D"
# Paths named in one `git ls-files --others` call.
_PATHS_PER_LISTING: Final[int] = 4096
# ... and at most this many bytes of path, so a list is never one oversized command line.
_PATH_BYTES_PER_LISTING: Final[int] = 64 * 1024
# Past this many touched paths, a whole-tree listing is cheaper than naming each one.
_NAMED_PATHSPECS_LIMIT: Final[int] = 64
# Runners that add words of their own to the command they run (N765).
_ARGUMENT_FEEDERS: Final[frozenset[str]] = frozenset({"xargs", "parallel", "find", "fd", "fdfind"})
# Prefixes that run the command they are given with its words unchanged.
_PLAIN_WRAPPERS: Final[frozenset[str]] = frozenset(
    {"sudo", "env", "command", "builtin", "exec", "nice", "nohup", "time", "timeout", "stdbuf"}
)
# Plain wrappers with an option that moves the directory (`env -C`, `sudo -D`, `--chdir`)
# or the environment; with any option at all they are not plain.
_OPTION_FREE_WRAPPERS: Final[frozenset[str]] = frozenset({"sudo", "env"})
_GIT_WORD: Final[str] = "git"
# Settings a one-operand switch may carry: none of them changes which repository, index,
# worktree or pathspec rules git reads the operand with.
_SWITCH_GLOBAL_FLAGS: Final[frozenset[str]] = frozenset(
    {"--no-pager", "-P", "-p", "--paginate", "--no-optional-locks", "--no-advice"}
)
_DASH_LOWER_C: Final[str] = "-c"
_SWITCH_CONFIG_PREFIXES: Final[tuple[str, ...]] = (
    "advice.",
    "color.",
    "column.",
    "pager.",
    "core.pager=",
    "core.quotepath=",
    "user.",
)
_SWITCH_GIT_VARIABLES: Final[frozenset[str]] = frozenset(
    {"GIT_LFS_SKIP_SMUDGE", "GIT_PAGER", "GIT_TERMINAL_PROMPT", "GIT_TRACE"}
)
_GIT_VARIABLE_PREFIX: Final[str] = "GIT_"
# Variables that move where git finds its configuration.
_CONFIG_LOCATING_VARIABLES: Final[frozenset[str]] = frozenset({"HOME", "XDG_CONFIG_HOME"})
# Statements that cannot change the refs, HEAD, config or environment a later switch is
# read against (fourth review). Every other statement may, and denies the switch.
_READ_ONLY_GIT_SUBCOMMANDS: Final[frozenset[str]] = frozenset(
    {
        "status",
        "log",
        "show",
        "diff",
        "rev-parse",
        "ls-files",
        "ls-tree",
        "describe",
        "cat-file",
        "for-each-ref",
        "show-ref",
        "blame",
        "grep",
        "shortlog",
        "merge-base",
        "name-rev",
        "rev-list",
        "whatchanged",
        "help",
        "version",
    }
)
# `git branch` with only these options lists branches; with anything else it may make one.
_BRANCH_LISTING_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--list", "--show-current"}
)
_STATE_FREE_COMMANDS: Final[frozenset[str]] = frozenset(
    # Readers that write no file of their own (no `-o`): `sort`, `uniq`, `awk` and `tee`
    # can, so they are not here.
    {
        "cd",
        "pushd",
        "popd",
        "echo",
        "printf",
        "true",
        ":",
        "pwd",
        "ls",
        "cat",
        "test",
        "[",
        "grep",
        "head",
        "tail",
        "wc",
        # `set` changes shell options and positional parameters only; a GIT_* variable
        # is changed by an assignment or `export`, which are judged on their own.
        "set",
    }
)
_ENVIRONMENT_DECLARATIONS: Final[frozenset[str]] = frozenset(
    {"export", "declare", "typeset", "readonly", "local"}
)
_HARMLESS_REDIRECT_TARGETS: Final[frozenset[str]] = frozenset(
    {"/dev/null", "/dev/stdout", "/dev/stderr"}
)
# List operators under which the next statement runs at the same time as the one before.
_CONCURRENT_OPERATORS: Final[frozenset[str]] = frozenset({"&", "|", "|&"})
# A statement the parse cannot see as a step of its own: a command or process
# substitution, or a here-string (fifth review).
_HIDDEN_STATEMENT: Final[re.Pattern[str]] = re.compile(rf"{_SUBSTITUTION.pattern}|<<<")
# Options that make a read-only git command write a file or run a program, each with the
# shortest abbreviation that names it alone (`--o` is ambiguous with `--oneline`).
_WRITING_READER_OPTIONS: Final[tuple[tuple[str, int], ...]] = (
    ("--output", len("--ou")),
    ("--open-files-in-pager", len("--op")),
)
_GREP_PAGER_SHORT: Final[str] = "-O"
# The `_stale_readings` key for a run whose place in the command's order is not known
# (`id()` of a live object is never negative).
_ANY_STATEMENT: Final[int] = -1
# Past this many distinct one-operand checkouts in one command, the command is judged as a
# whole (and denied by the one-checkout rule) instead of asking git about each operand.
_MAX_SWITCH_READINGS: Final[int] = 4
_BACKTICK: Final[str] = "`"
# A backtick read as the command boundary it is: its body runs as a command of its own.
_BACKTICK_AS_BOUNDARY: Final[str] = " ; "
_RESTORE_STAGED_LONG: Final[str] = "--staged"
_RESTORE_STAGED_LETTER: Final[str] = "S"
_RESTORE_WORKTREE_LETTER: Final[str] = "W"
_WORKTREE_OPTION: Final[re.Pattern[str]] = re.compile(_long_option("worktree"))
# A git checkout or restore at command position in one scan-target segment; an `echo`
# or `grep` argument is blanked out of that target, so a mention never matches.
# The subcommand must end its word, so `git checkout-index` is not a checkout.
_COMMAND_POSITION_RUN: Final[dict[str, re.Pattern[str]]] = {
    subcommand: re.compile(rf"{_GIT_INVOCATION}{subcommand}(?=[\s;&|()]|$)", re.IGNORECASE)
    for subcommand in (_CHECKOUT, _RESTORE)
}
# The rule a checkout or restore no pattern saw is judged under.
_UNPATTERNED_RULES: Final[dict[str, str]] = {
    _CHECKOUT: RuleID.GIT_CHECKOUT_DISCARD,
    _RESTORE: RuleID.GIT_RESTORE,
}


_DETACH: Final[str] = "--detach"
#: The words of a checkout that names nothing. Not `-b`/`-B`: they take a branch name.
_NAMELESS_CHECKOUT_WORDS: Final[frozenset[str]] = frozenset(
    {"-q", "--quiet", _DETACH, "--progress", "--no-progress"}
)


def _switch_operands(arguments: tuple[str, ...]) -> tuple[str, ...] | None:
    """The operands of a ``git checkout`` that may be a branch switch, else None.

    None when an option this reading does not know as a switch option is present, or
    when ``--`` is followed by paths: either may make it a path checkout.
    """
    operands: list[str] = []
    words = iter(arguments)
    for word in words:
        if word == _OPTIONS_END:
            if next(words, None) is not None:
                return None
            break
        if word == _PREVIOUS_BRANCH or not word.startswith("-"):
            operands.append(word)
        elif word.startswith(_LONG_PREFIX):
            if word in _VALUE_LONG_OPTIONS:
                next(words, None)
            elif word.split(_VALUE_SEPARATOR, 1)[0] not in _VALUE_LONG_OPTIONS and (
                word not in _SWITCH_LONG_OPTIONS
            ):
                return None
        else:
            letters = word[1:]
            for index, letter in enumerate(letters):
                if letter in _BRANCH_NAME_SHORT_LETTERS:
                    if index == len(letters) - 1:
                        next(words, None)
                    break
                if letter not in _SWITCH_SHORT_LETTERS:
                    return None
    return tuple(operands)


def _only_detaches(run: GitInvocation) -> bool:
    """Whether ``run`` is a ``git checkout --detach`` with no option that forces it (#1074).

    Such a run takes no path, and git refuses it where it would write over a changed or
    untracked file that is not ignored, whatever its operand names. The one thing it can
    lose is an operation in progress (:func:`_operation_a_detach_ends`).
    """
    options = iter(run.global_options)
    if any(option != _DASH_C or next(options, None) is None for option in options):
        return False
    given = {word for word in run.arguments if word.startswith("-")}
    return _DETACH in given and given <= _NAMELESS_CHECKOUT_WORDS


def _operation_a_detach_ends(run: GitInvocation, cwd: Path | None) -> str | None:
    """The operation in progress that the detaching ``run`` may end, or None.

    ``git checkout`` drops a merge, cherry-pick or revert that is resolved and not
    committed, where ``git switch`` refuses: the next commit no longer records it. A folder
    only the running shell knows, or one git cannot read, gives None.
    """
    if cwd is None or placement_problem(run, cwd) is not None:
        return None
    directory = invocation_directory(run, cwd)
    if not path_is_dir(directory, unreadable_means=False):
        return None
    try:
        found = _operations_in_progress(directory)
    except _CheckoutUnproven as unproven:
        log_and_continue(
            logger,
            unproven,
            reason="the detach is allowed: no operation in progress is known, and git keeps "
            "every changed file",
        )
        return None
    return _OPERATION_NAMES[found[0]] if found else None


def _names_nothing(run: GitInvocation) -> bool:
    """Whether the ``git checkout`` ``run`` names no commit, branch or path (GitHub #1074).

    Git then writes no file, so what an earlier statement changed cannot make it a restore.
    """
    return all(word in _NAMELESS_CHECKOUT_WORDS for word in run.arguments)


def _may_change_what_a_switch_reads(step: SimpleCommand) -> bool:
    """Whether ``step``, run before or beside a switch, may change refs, HEAD, config or the
    environment git reads (fourth review): the switch is read against the repository as
    it is before the command runs, so after such a statement that reading is stale.

    Only a statement known to change none of them passes: a read-only git command, a
    plain shell builtin or reader with no file-writing redirect, ``cd``, or an assignment
    or ``export`` that names no ``GIT_*``, ``HOME`` or ``XDG_CONFIG_HOME``. Anything not
    classified (``make``, a script, an alias) may change them (fail closed).
    """
    if any(target not in _HARMLESS_REDIRECT_TARGETS for _, target in step.redirects):
        return True
    words = step.words
    assignments = 0
    while assignments < len(words) and is_assignment_word(words[assignments]):
        assignments += 1
    rest = words[assignments:]
    if not rest:
        return any(_names_a_state_variable(word) for word in words)
    # The command word decides first: `echo git checkout x` carries a parsed git run in
    # its words, but what runs is `echo`.
    head = command_word(rest[0])
    if head in _STATE_FREE_COMMANDS:
        return False
    if step.git is not None and (head == _GIT_WORD or head in _PLAIN_WRAPPERS):
        subcommand = step.git.subcommand
        if subcommand == _BRANCH:
            return not set(step.git.arguments) <= _BRANCH_LISTING_OPTIONS
        if any(_writes_or_runs(argument) for argument in step.git.arguments):
            return True
        return subcommand not in _READ_ONLY_GIT_SUBCOMMANDS
    if head in _ENVIRONMENT_DECLARATIONS:
        declared = rest[1:]
        return any(word.startswith("-") or _names_a_state_variable(word) for word in declared)
    return True


_SWITCH: Final[str] = "switch"
_FETCH: Final[str] = "fetch"
#: The words of a ``git switch`` that moves HEAD, or creates a branch, and nothing else.
_PLAIN_SWITCH_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-q", "--quiet", "-c", "--create", "-d", "--detach", _PREVIOUS_BRANCH}
)
_PLAIN_FETCH_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-q", "--quiet", "-v", "--verbose", "-p", "--prune", "--all", "-t", "--tags", "--no-tags"}
)
#: Options of ``git checkout`` that move an existing branch or carry local changes along.
_MOVING_CHECKOUT_OPTIONS: Final[re.Pattern[str]] = re.compile(
    r"-[a-zA-Z]*[Bm].*|--(?:merge|conflict|orphan).*"
)
_FULL_COMMIT_ID: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _keeps_names(step: SimpleCommand) -> bool:
    """Whether ``step`` is a plain switch or fetch (GitHub #815).

    It moves HEAD, adds a branch or updates remote refs, so a local branch and a full commit
    id name afterwards what they named before. A switch that is none (``git checkout f``)
    is judged on its own.
    """
    run = step.git
    if run is None or step.words[0] != _GIT_WORD or step.redirects:
        return False
    options = iter(run.global_options)
    if any(option != _DASH_C or next(options, None) is None for option in options):
        return False
    options_given = [word for word in run.arguments if word.startswith("-")]
    if run.subcommand == _CHECKOUT:
        operands = _switch_operands(run.arguments)
        return (
            operands is not None
            and len(operands) < 2
            and not any(_MOVING_CHECKOUT_OPTIONS.fullmatch(word) for word in options_given)
        )
    if run.subcommand == _SWITCH:
        return _PLAIN_SWITCH_OPTIONS.issuperset(options_given)
    if run.subcommand == _FETCH:
        return _PLAIN_FETCH_OPTIONS.issuperset(options_given) and not any(
            ":" in word for word in run.arguments
        )
    return False


def _names_a_settled_commit(run: GitInvocation, cwd: Path | None) -> bool:
    """Whether the one operand of the checkout ``run`` names the same commit after a plain
    switch or fetch: a full commit id the repository holds, or a local branch where no
    fetch writes local branches."""
    operands = _switch_operands(run.arguments)
    if cwd is None or operands is None or len(operands) != 1 or not _plain_revision(operands[0]):
        return False
    if _switch_reading_problem(run, cwd) is not None:
        return False
    directory, name = invocation_directory(run, cwd), operands[0]
    if _FULL_COMMIT_ID.fullmatch(name):
        return _resolves(directory, name, "commit")
    branch = run_git(
        directory, "show-ref", "--verify", f"{HEADS_PREFIX}{name}", timeout=Timeout.GIT_CONTEXT
    )
    return branch.returncode == 0 and _standard_fetch_remotes(directory) is not None


# A subshell, a brace group or a background `&` (not `&&`, `>&`, `&>`): the flattened steps
# then hide which statements run beside each other.
_GROUPING_OR_BACKGROUND: Final[re.Pattern[str]] = re.compile(r"[(){}]|(?<![&<>])&(?![&>])")


def _stale_readings(
    steps: list[SimpleCommand], *, hidden: bool, grouped: bool = True, settled: bool = False
) -> dict[int, bool]:
    """For each step of one parse (keyed by ``id``), whether a switch there would be read
    against state another statement may change first.

    ``hidden``: the command text holds a command or process substitution or a here-string.
    A statement inside one stays a single word of the step around it, or is lost by the
    parse (``cat <(git branch t f)``), so it cannot be classified, and every switch is stale
    (fifth review). Otherwise a switch is stale after any statement that may change state.
    When the command runs anything at the same time (``&``, a pipe), the flattened steps no
    longer say which statements share a compound (``( ...; git checkout x ) & git branch
    x f``), so then any OTHER statement that may change state makes it stale; ``grouped``
    False (the text holds no grouping and no background ``&``) narrows that to the
    statements joined to the switch by pipes. Under
    ``_ANY_STATEMENT``: the answer for a run found only by re-parsing a segment, whose
    place in the order is not known. With ``settled`` a statement that keeps what names name
    (:func:`_keeps_names`) counts as changing nothing, unless statements may run beside
    each other: two switches at once are not one after the other.
    """
    concurrent = any(step.operator in _CONCURRENT_OPERATORS for step in steps)
    settled = settled and not grouped and not concurrent
    changes = [
        _may_change_what_a_switch_reads(step) and not (settled and _keeps_names(step))
        for step in steps
    ]
    changed_after = [False] * (len(steps) + 1)
    # Without grouping or `&`, only the statements joined to a step by pipes run beside it:
    # `git status | head; git checkout x && make` runs `make` after the checkout.
    # `changed_in_pipeline[i]`: a step after `i` in its own pipeline may change state.
    changed_in_pipeline = [False] * (len(steps) + 1)
    for index in range(len(steps) - 1, -1, -1):
        changed_after[index] = changed_after[index + 1] or changes[index]
        joined = index + 1 < len(steps) and steps[index + 1].operator in _CONCURRENT_OPERATORS
        changed_in_pipeline[index] = joined and (
            changes[index + 1] or changed_in_pipeline[index + 1]
        )
    stale: dict[int, bool] = {_ANY_STATEMENT: hidden or any(changes)}
    changed_before = False
    for index, step in enumerate(steps):
        beside = concurrent and changed_after[index + 1] if grouped else changed_in_pipeline[index]
        stale[id(step)] = hidden or changed_before or beside
        changed_before = changed_before or changes[index]
    return stale


def _chunk_bounds(names: Sequence[str]) -> list[tuple[int, int]]:
    """``(start, end)`` slices of ``names``, each within the per-call path count and bytes."""
    bounds: list[tuple[int, int]] = []
    start = size = 0
    for index, name in enumerate(names):
        cost = len(name.encode()) + 1
        if index > start and (
            index - start >= _PATHS_PER_LISTING or size + cost > _PATH_BYTES_PER_LISTING
        ):
            bounds.append((start, index))
            start, size = index, 0
        size += cost
    if start < len(names):
        bounds.append((start, len(names)))
    return bounds


def _writes_or_runs(argument: str) -> bool:
    """Whether a read-only git command's ``argument`` makes it write a file or run a
    program: ``--output`` (log, show, diff) or ``-O``/``--open-files-in-pager`` (grep),
    in any abbreviation git accepts."""
    name = argument.split(_VALUE_SEPARATOR, 1)[0]
    if argument.startswith(_GREP_PAGER_SHORT):
        return True
    return any(
        len(name) >= shortest and option.startswith(name)
        for option, shortest in _WRITING_READER_OPTIONS
    )


def _names_a_state_variable(word: str) -> bool:
    """Whether the assignment or name ``word`` sets a variable git reads its state through."""
    name = word.split(_VALUE_SEPARATOR, 1)[0]
    return name.startswith(_GIT_VARIABLE_PREFIX) or name in _CONFIG_LOCATING_VARIABLES


def _feeding_problem(step: SimpleCommand) -> str | None:
    """Why ``step``'s git run may get words, or a directory, this reading cannot see, or None.

    A runner such as ``xargs`` or ``find -exec`` appends the paths itself (N765); a
    prefix this reading does not know may do that or move the directory, so only plain
    wrappers pass, and ``env``/``sudo`` only with no option (``env -C sub`` and
    ``sudo -D sub`` run git elsewhere). Stdin is not a feed here: git checkout reads it
    only for ``--pathspec-from-file=-`` and ``-p``, which a switch never carries.
    """
    words = step.words
    git_at = next((index for index, word in enumerate(words) if command_word(word) == _GIT_WORD), 0)
    prefix = [word for word in words[:git_at] if not is_assignment_word(word)]
    if not prefix:
        return None
    if any(command_word(word) in _ARGUMENT_FEEDERS for word in prefix) or (
        command_word(prefix[0]) not in _PLAIN_WRAPPERS
    ):
        return f"`{prefix[0]}` runs git and can add paths this reading never sees"
    for index, word in enumerate(prefix):
        if command_word(word) in _OPTION_FREE_WRAPPERS and any(
            later.startswith("-") for later in prefix[index + 1 :]
        ):
            return f"`{word}` carries an option, which can move the directory git runs in"
    return None


def _restores_worktree(arguments: tuple[str, ...]) -> bool:
    """Whether ``git restore <arguments>`` writes the working tree, not only the index.

    Only ``--staged`` (or a short cluster with ``S``) and no ``--worktree`` in any
    abbreviation (or a cluster with ``W``) keeps the restore to the index.
    """
    staged = False
    for word in arguments:
        if word == _OPTIONS_END:
            break
        if _WORKTREE_OPTION.fullmatch(word):
            return True
        if word == _RESTORE_STAGED_LONG:
            staged = True
        elif word.startswith("-") and not word.startswith(_LONG_PREFIX):
            if _RESTORE_WORKTREE_LETTER in word:
                return True
            staged = staged or _RESTORE_STAGED_LETTER in word
    return not staged


def _switch_reading_problem(run: GitInvocation, cwd: Path) -> str | None:
    """Why a one-operand ``run`` cannot be read as a switch where it starts, else None.

    Looser than :func:`_reading_problem` (which guards the restore proof): a variable
    or setting that only changes output (`X=1`, `-c advice.*`, `--no-pager`) is fine,
    but one that can move the repository, index or worktree, change how pathspecs
    match, or move the configuration (any other `GIT_*` variable, `HOME`, any other
    `-c`) means the operand may be read as a path this reading does not see.
    """
    for assignment in run.assignments:
        name = assignment.split(_VALUE_SEPARATOR, 1)[0]
        if name in _CONFIG_LOCATING_VARIABLES or (
            name.startswith(_GIT_VARIABLE_PREFIX) and name not in _SWITCH_GIT_VARIABLES
        ):
            return f"`{name}` can change how git reads the operand"
    options = iter(run.global_options)
    for option in options:
        if option == _DASH_C:
            next(options, None)
        elif option.startswith(_DASH_C) or option in _SWITCH_GLOBAL_FLAGS:
            continue
        elif option.startswith(_DASH_LOWER_C):
            setting = option[len(_DASH_LOWER_C) :] or next(options, "")
            if not setting.lower().startswith(_SWITCH_CONFIG_PREFIXES):
                return f"`{option} {setting}` can change how git reads the operand"
        else:
            return f"`{option}` can change how git reads the operand"
    problem = placement_problem(run, cwd)
    if problem is not None:
        return problem
    if not path_is_dir(invocation_directory(run, cwd), unreadable_means=False):
        return "the directory git runs in is not a directory"
    return None


def _undashed_may_restore(run: GitInvocation, cwd: Path | None) -> bool:
    """Whether the ``git checkout`` ``run`` may restore paths though no rule pattern saw it.

    Two operands or more are always a path checkout (or a refusal). One operand is a
    switch when it is a commit, and when it names no path git can see; otherwise git
    restores it from the index. An option this reading does not know, a repository it
    cannot place, or any git failure counts as a possible restore.
    """
    operands = _switch_operands(run.arguments)
    if operands is None or len(operands) > 1:
        return True
    if not operands:
        return False
    if cwd is None or _switch_reading_problem(run, cwd) is not None:
        return True
    directory = invocation_directory(run, cwd)
    previous = operands[0] == _PREVIOUS_BRANCH
    operand = _PREVIOUS_BRANCH_REVISION if previous else operands[0]
    with git_deadline(time.monotonic() + _CHECKOUT_PROOF_BUDGET):
        if _MERGE_BASE_MARK in operand:
            return _merge_base_switch_may_restore(directory, operand)
        if not _plain_revision(operand):
            # Only a plain ASCII spelling is read as a switch (third review): any other
            # name is denied, whether git would switch to it or restore it as a path.
            return True
        if previous:
            if _resolves(directory, operand, "commit"):
                return _switch_overwrite(directory, operand) is not None
            # No previous branch: git refuses the switch, so nothing is written.
            return False
        return _named_switch_may_restore(directory, operand)


def _merge_base_switch_may_restore(directory: Path, operand: str) -> bool:
    """Whether ``git checkout A...B`` may lose work: it switches to the one merge base.

    Either side may be empty, meaning ``HEAD``. No single merge base, a side that is
    not one literal revision, or a git failure counts as a possible loss.
    """
    left, _, right = operand.partition(_MERGE_BASE_MARK)
    sides = [side or _HEAD for side in (left, right)]
    if not all(_plain_revision(side) and _MERGE_BASE_MARK not in side for side in sides):
        return True
    bases = run_git(directory, "merge-base", "--all", *sides, timeout=Timeout.GIT_CONTEXT)
    found = bases.stdout.split()
    if bases.returncode != 0 or len(found) != 1:
        return True
    return _switch_overwrite(directory, found[0]) is not None


def _named_switch_may_restore(directory: Path, name: str) -> bool:
    """Whether ``git checkout <name>`` may lose work, resolved as checkout resolves it.

    Every ref ending in ``/<name>`` is listed once. A name more than one of git's
    readings matches (``refs/<name>``, a tag, a branch, ``refs/remotes/<name>``) is
    ambiguous and denied. A local branch is checked; then any commit, unless git reaches
    it through a ref outside ``refs/heads``, ``refs/tags`` and ``refs/remotes``; then a
    path, which git restores from the index; then the remote-branch shortcut. Any git
    failure counts as a possible loss; a name that is none of these makes git refuse.
    """
    listed = run_git(
        directory,
        "for-each-ref",
        "--format=%(refname)",
        f"{_REFS_PREFIX}**/{name}",
        timeout=Timeout.GIT_CONTEXT,
    )
    if listed.returncode != 0:
        return True
    refs = {ref for ref in listed.stdout.split() if ref.endswith(f"{_PATH_SEPARATOR}{name}")}
    readings = (_REFS_PREFIX, _TAGS_PREFIX, HEADS_PREFIX, _REMOTES_PREFIX)
    if sum(f"{prefix}{name}" in refs for prefix in readings) > 1:
        return True
    branch = f"{HEADS_PREFIX}{name}"
    if branch in refs:
        return _switch_overwrite(directory, branch) is not None
    if _resolves(directory, name, "commit"):
        full = name if name.startswith(_REFS_PREFIX) else f"{_REFS_PREFIX}{name}"
        if (full == name or full in refs) and not full.startswith(_SWITCH_REF_NAMESPACES):
            return True
        return _switch_overwrite(directory, name) is not None
    if _path_reading(directory, name) is not None:
        return True
    return _remote_shortcut_may_restore(directory, name, refs)


def _remote_shortcut_may_restore(directory: Path, name: str, refs: set[str]) -> bool:
    """Whether the remote-branch shortcut ``git checkout <name>`` may lose work.

    Git maps ``refs/heads/<name>`` through every remote's fetch refspec, which can point
    anywhere, so the shortcut is read only when every refspec is the standard one. Then
    the one ref outside ``refs/heads`` and ``refs/tags`` ending in ``/<name>`` must be
    ``refs/remotes/<remote>/<name>`` of a configured remote, and is checked; more than
    one, or any other ref, denies. None found means git refuses the checkout.
    """
    remotes = _standard_fetch_remotes(directory)
    if remotes is None:
        return True
    others = [ref for ref in refs if not ref.startswith((HEADS_PREFIX, _TAGS_PREFIX))]
    if not others:
        return False
    if len(others) > 1 or others[0] not in {
        f"{_REMOTES_PREFIX}{remote}{_PATH_SEPARATOR}{name}" for remote in remotes
    }:
        return True
    return _switch_overwrite(directory, others[0]) is not None


def _standard_fetch_remotes(directory: Path) -> frozenset[str] | None:
    """The configured remotes, or None when any fetch refspec is not the standard one.

    Standard is ``[+]refs/heads/*:refs/remotes/<remote>/*`` for a remote whose name has
    no ``/``; any other shape, or a git failure, is None.
    """
    listed = run_git(
        directory, "config", "--get-regexp", _FETCH_REFSPEC_KEYS, timeout=Timeout.GIT_CONTEXT
    )
    if listed.returncode == _CONFIG_KEY_ABSENT and not listed.stdout.strip():
        return frozenset()
    if listed.returncode != 0:
        return None
    remotes: set[str] = set()
    for line in listed.stdout.splitlines():
        key, _, value = line.partition(" ")
        found = _FETCH_REFSPEC_KEY.fullmatch(key)
        if found is None:
            return None
        remote = found["remote"]
        standard = f"{HEADS_PREFIX}*:{_REMOTES_PREFIX}{remote}{_PATH_SEPARATOR}*"
        if _PATH_SEPARATOR in remote or value.removeprefix(_FORCED_REFSPEC) != standard:
            return None
        remotes.add(remote)
    return frozenset(remotes)


def _switch_overwrite(directory: Path, revision: str) -> str | None:
    """Why switching to ``revision`` would write over a local path git does not track, or None.

    Git refuses to switch over a modified tracked file or an untracked one, but it writes
    over an IGNORED file the target tracks without a word, and to write a path whose
    tracked parent was replaced locally (by an untracked file or symlink) it removes that
    parent. So for every path the switch writes (added, modified or retyped between
    ``HEAD`` and ``revision``) each parent must be absent or a real directory, and an
    added path must be absent. A switch that moves a submodule while recursion is on (or
    may be) writes inside it, which this check does not read. Any git failure is a
    reason too.
    """
    top = run_git(directory, "rev-parse", "--show-toplevel", timeout=Timeout.GIT_CONTEXT)
    if top.returncode != 0 or not top.stdout.strip():
        return f"`{directory}` is not in a git working tree git could read"
    written = run_git(
        directory,
        "diff",
        "--raw",
        "-z",
        "--no-renames",
        "--no-ext-diff",
        "--no-relative",
        _WRITTEN_PATHS_FILTER,
        _HEAD,
        revision,
        _OPTIONS_END,
        timeout=Timeout.GIT_CONTEXT,
    )
    if written.returncode != 0:
        return f"git could not list what switching to `{revision}` writes"
    fields = written.stdout.split(_RECORD_SEPARATOR)
    if fields and not fields[-1]:
        fields.pop()
    if len(fields) % 2:
        return f"git's list of what switching to `{revision}` writes could not be read"
    root = Path(top.stdout.strip())
    in_the_way: list[str] = []
    touched: list[str] = []
    moves_a_submodule = False
    for header, name in zip(fields[::2], fields[1::2], strict=True):
        # `:<old mode> <new mode> <old id> <new id> <status>`
        parts = header.removeprefix(_RAW_RECORD_MARK).split()
        if not header.startswith(_RAW_RECORD_MARK) or len(parts) != _RAW_HEADER_FIELDS:
            return f"git's list of what switching to `{revision}` writes could not be read"
        status = parts[-1]
        moves_a_submodule = moves_a_submodule or _GITLINK_MODE in parts[:2]
        touched.append(name)
        if status == _DELETED_STATUS:
            continue
        try:
            in_the_way.extend(_paths_in_the_way(root, name, added=status == _ADDED_STATUS))
        except OSError as error:
            return f"`{name}` could not be looked up ({error.strerror or type(error).__name__})"
    if moves_a_submodule:
        problem = _submodule_recursion_problem(root)
        if problem is not None:
            return problem
    problem = _untracked_content(root, list(dict.fromkeys(in_the_way)))
    if problem is not None:
        return problem
    return _touched_local_changes(root, touched)


def _submodule_recursion_problem(root: Path) -> str | None:
    """Why a switch in ``root`` may recurse into the submodules it moves, or None.

    Only ``submodule.recurse`` unset or false is no recursion: git then leaves each
    submodule's working tree alone. Any other value, or a git failure, is a reason.
    """
    setting = run_git(
        root, "config", "--type=bool", "--get", _SUBMODULE_RECURSE_KEY, timeout=Timeout.GIT_CONTEXT
    )
    if setting.returncode == _CONFIG_KEY_ABSENT and not setting.stdout.strip():
        return None
    if setting.returncode == 0 and setting.stdout.strip() == _CONFIG_FALSE:
        return None
    return (
        f"`{_SUBMODULE_RECURSE_KEY}` makes the switch write inside a submodule it moves, "
        "which this check does not read"
    )


def _touched_local_changes(root: Path, names: list[str]) -> str | None:
    """Why any path the switch touches holds a local change, or None.

    Git refuses most such switches, but not all: a staged edit on a path the target
    removes was dropped (review fuzz, seed 777). So every touched path must be clean
    against ``HEAD`` in the working tree and in the index, and carry a plain index
    entry (an assume-unchanged or skip-worktree flag hides a change from ``git diff``).

    Git matches each pathspec against every index entry, so past a few names one
    whole-tree listing, matched here, is far cheaper than naming them all.
    """
    if len(names) > _NAMED_PATHSPECS_LIMIT:
        return _touched_local_changes_whole_tree(root, names)
    for start, end in _chunk_bounds(names):
        chunk = names[start:end]
        for compared, where in ((("diff",), "unstaged"), (("diff", "--cached"), "staged")):
            diff = run_git(
                root,
                _LITERAL_PATHSPECS,
                *compared,
                "--quiet",
                "--no-ext-diff",
                _HEAD,
                _OPTIONS_END,
                *chunk,
                timeout=Timeout.GIT_CONTEXT,
            )
            if diff.returncode == _DIFF_DIFFERS:
                return f"a path the switch writes or removes holds {where} changes"
            if diff.returncode != _DIFF_CLEAN:
                return f"git could not compare the paths the switch touches for {where} changes"
        tags = run_git(
            root,
            _LITERAL_PATHSPECS,
            "ls-files",
            "-v",
            "-z",
            _OPTIONS_END,
            *chunk,
            timeout=Timeout.GIT_CONTEXT,
        )
        if tags.returncode != 0:
            return "git could not list the index entries the switch touches"
        for record in tags.stdout.split(_RECORD_SEPARATOR):
            if record and not record.startswith(_PLAIN_CACHED_TAG):
                return f"`{record[2:]}` carries an index flag that hides its changes from git diff"
    return None


def _touched_local_changes_whole_tree(root: Path, names: list[str]) -> str | None:
    """:func:`_touched_local_changes` read from whole-tree listings, for a long ``names``.

    A listed path counts for a name when it is that name or lies under it, which is how
    the literal pathspec ``name`` would have matched it.
    """
    touched = set(names)

    def under_a_touched_name(path: str) -> bool:
        parts = path.split(_PATH_SEPARATOR)
        return any(
            _PATH_SEPARATOR.join(parts[:depth]) in touched for depth in range(1, len(parts) + 1)
        )

    for compared, where in ((("diff",), "unstaged"), (("diff", "--cached"), "staged")):
        listed = run_git(
            root,
            *compared,
            "--name-only",
            "-z",
            "--no-renames",
            "--no-ext-diff",
            "--no-relative",
            _HEAD,
            _OPTIONS_END,
            timeout=Timeout.GIT_CONTEXT,
        )
        if listed.returncode != 0:
            return f"git could not compare the paths the switch touches for {where} changes"
        if any(
            under_a_touched_name(path) for path in listed.stdout.split(_RECORD_SEPARATOR) if path
        ):
            return f"a path the switch writes or removes holds {where} changes"
    tags = run_git(root, "ls-files", "-v", "-z", timeout=Timeout.GIT_CONTEXT)
    if tags.returncode != 0:
        return "git could not list the index entries the switch touches"
    for record in tags.stdout.split(_RECORD_SEPARATOR):
        if record and not record.startswith(_PLAIN_CACHED_TAG) and under_a_touched_name(record[2:]):
            return f"`{record[2:]}` carries an index flag that hides its changes from git diff"
    return None


def _paths_in_the_way(root: Path, name: str, *, added: bool) -> list[str]:
    """The local paths writing ``name`` under ``root`` would replace (lstat errors raise).

    A non-directory parent (lstat: a symlink is not a directory) is replaced to make room;
    so is the path itself when it is ``added`` or is locally a directory. A modified or
    retyped path that is a local file is tracked, and git refuses to drop a change to it.
    """
    parts = name.split(_PATH_SEPARATOR)
    for depth in range(1, len(parts) + 1):
        prefix = _PATH_SEPARATOR.join(parts[:depth])
        try:
            mode = (root / prefix).lstat().st_mode
        except FileNotFoundError:
            # Nothing there, so nothing below it either: the switch only creates.
            return []
        if depth < len(parts):
            if not stat.S_ISDIR(mode):
                return [prefix]
        elif added or stat.S_ISDIR(mode):
            return [prefix]
    return []


def _untracked_content(root: Path, names: list[str]) -> str | None:
    """Why any of ``names`` holds content git does not track (ignored included), or None.

    Git refuses to replace a modified tracked file, so only what it does not track is at
    risk: ``git ls-files --others`` with no exclude options lists untracked and ignored
    files alike. Asked in chunks, so a long list is never one oversized command.
    """
    for start, end in _chunk_bounds(names):
        chunk = names[start:end]
        listed = run_git(
            root,
            _LITERAL_PATHSPECS,
            "ls-files",
            "-z",
            "--others",
            _OPTIONS_END,
            *chunk,
            timeout=Timeout.GIT_CONTEXT,
        )
        if listed.returncode != 0:
            return "git could not list what the switch would replace"
        untracked = [entry for entry in listed.stdout.split(_RECORD_SEPARATOR) if entry]
        if untracked:
            return (
                f"`{untracked[0]}` is local content git does not track, which the switch replaces"
            )
    return None


class _CheckoutUnproven(Exception):
    """A checkout path whose local state the proof could not show is empty of changes."""


@dataclass(frozen=True)
class _IndexEntry:
    """One index entry of ``git ls-files --stage -v``: what a checkout would replace."""

    tag: str
    mode: str
    object_id: str
    stage: str
    path: str


# `git ls-files --stage -v -z` record: tag, mode, object id, stage, a TAB, then the path.
_INDEX_RECORD: Final[re.Pattern[str]] = re.compile(
    r"(?P<tag>\S) (?P<mode>[0-7]{6}) (?P<object_id>[0-9a-f]{40,64}) (?P<stage>[0-3])\t(?P<path>.+)",
    re.DOTALL,
)
_RECORD_SEPARATOR: Final[str] = "\0"
# `H` is a plain cached entry. Every other tag hides worktree state from `git diff`: a
# lowercase tag is assume-unchanged, `S`/`s` is skip-worktree, `M` is unmerged.
_PLAIN_CACHED_TAG: Final[str] = "H"
_MERGED_STAGE: Final[str] = "0"
# Regular-file index modes, mapped to whether the file is executable.
_REGULAR_FILE_MODES: Final[dict[str, bool]] = {"100644": False, "100755": True}
_EXECUTABLE_BITS: Final[int] = 0o111


def _index_records(directory: Path, name: str) -> list[_IndexEntry]:
    """Every index entry the literal pathspec ``name`` matches, else _CheckoutUnproven."""
    listed = run_git(
        directory,
        _LITERAL_PATHSPECS,
        "ls-files",
        "--stage",
        "-v",
        "-z",
        _OPTIONS_END,
        name,
        timeout=Timeout.GIT_CONTEXT,
    )
    if listed.returncode != 0:
        raise _CheckoutUnproven(f"git could not list `{name}` in the index")
    entries: list[_IndexEntry] = []
    for record in listed.stdout.split(_RECORD_SEPARATOR):
        if not record:
            continue
        found = _INDEX_RECORD.fullmatch(record)
        if found is None:
            raise _CheckoutUnproven(f"git's index listing for `{name}` could not be read")
        entries.append(_IndexEntry(**found.groupdict()))
    return entries


def _index_records_by_name(directory: Path, names: list[str]) -> dict[str, list[_IndexEntry]]:
    """The index entries each literal pathspec in ``names`` matches, else _CheckoutUnproven.

    One ``ls-files`` call per chunk of names rather than one per name. A pathspec
    ``d`` matches ``d`` itself and everything under ``d/``, so each entry is filed
    under every name in its chunk that is the entry's path or one of its parents.
    """
    unique = list(dict.fromkeys(names))
    found: dict[str, list[_IndexEntry]] = {name: [] for name in unique}
    for start, end in _chunk_bounds(unique):
        chunk = unique[start:end]
        asked = set(chunk)
        listed = run_git(
            directory,
            _LITERAL_PATHSPECS,
            "ls-files",
            "--stage",
            "-v",
            "-z",
            _OPTIONS_END,
            *chunk,
            timeout=Timeout.GIT_CONTEXT,
        )
        if listed.returncode != 0:
            raise _CheckoutUnproven(f"git could not list `{chunk[0]}` in the index")
        for record in listed.stdout.split(_RECORD_SEPARATOR):
            if not record:
                continue
            parsed = _INDEX_RECORD.fullmatch(record)
            if parsed is None:
                raise _CheckoutUnproven(f"git's index listing for `{chunk[0]}` could not be read")
            entry = _IndexEntry(**parsed.groupdict())
            parts = entry.path.split(_PATH_SEPARATOR)
            for depth in range(1, len(parts) + 1):
                prefix = _PATH_SEPARATOR.join(parts[:depth])
                if prefix in asked:
                    found[prefix].append(entry)
    return found


def _plain_index_entries(entries: list[_IndexEntry]) -> list[_IndexEntry]:
    """``entries``, each a plain merged entry, else _CheckoutUnproven."""
    for entry in entries:
        if entry.tag != _PLAIN_CACHED_TAG:
            raise _CheckoutUnproven(
                f"`{entry.path}` carries index tag `{entry.tag}` (assume-unchanged, "
                "skip-worktree or unmerged), which hides its changes from `git diff`"
            )
        if entry.stage != _MERGED_STAGE:
            raise _CheckoutUnproven(f"`{entry.path}` is unmerged")
    return entries


def _parents(name: str) -> list[str]:
    """Every proper parent prefix of the relative path ``name``, shallowest first."""
    parts = name.split(_PATH_SEPARATOR)
    return [_PATH_SEPARATOR.join(parts[:depth]) for depth in range(1, len(parts))]


def _parent_problem(directory: Path, name: str, index: dict[str, list[_IndexEntry]]) -> str | None:
    """Why a parent of ``name`` would be replaced to make room for it, or None.

    Restoring ``d/x`` first removes whatever sits at ``d`` when it is not a directory,
    so every parent prefix must be absent or a real directory (lstat: a symlink counts
    as not a directory), and no parent may itself be an index entry (``index`` holds
    the entries each parent matches). An lstat error other than absence propagates as
    OSError, which the caller turns into a denial.
    """
    parents = _parents(name)
    for parent in parents:
        if any(entry.path == parent for entry in index[parent]):
            return f"`{parent}` is a file in the index, so restoring `{name}` would replace it"
    for parent in parents:
        try:
            mode = (directory / parent).lstat().st_mode
        except FileNotFoundError:
            # Not there is an answer, not a failure: the checkout creates this parent
            # and every deeper one as directories, so nothing below it can be replaced.
            break
        if not stat.S_ISDIR(mode):
            return f"`{parent}` is not a directory, so restoring `{name}` would replace it"
    return None


def _present_file_problem(directory: Path, name: str, entries: list[_IndexEntry]) -> str | None:
    """Why the existing ``name`` is not one regular tracked file with its index mode, or None.

    ``git diff`` may ignore the executable bit, so it is compared with the index mode
    here; the raw bytes are compared by :func:`_raw_bytes_problem`.
    """
    target = directory / name
    if not path_is_file(target, unreadable_means=False):
        return f"`{name}` is not one regular file"
    if not entries:
        return f"`{name}` is untracked work the checkout would overwrite"
    if len(entries) != 1 or entries[0].path != name:
        return f"`{name}` is not one tracked file"
    executable = _REGULAR_FILE_MODES.get(entries[0].mode)
    if executable is None:
        return f"`{name}` is not a regular file in the index"
    if bool(target.stat().st_mode & _EXECUTABLE_BITS) != executable:
        return f"`{name}` has an executable bit the index does not record"
    return None


def _raw_bytes_problem(directory: Path, present: list[tuple[str, _IndexEntry]]) -> str | None:
    """Why any present file holds raw bytes its index object lacks, or None.

    ``git diff`` compares after clean filters and line-ending conversion, so the raw
    bytes are hashed with no filters, one ``hash-object`` call per chunk of files, and
    each hash is compared with the index object.
    """
    for start, end in _chunk_bounds([name for name, _ in present]):
        chunk = present[start:end]
        hashed = run_git(
            directory,
            "hash-object",
            "--no-filters",
            _OPTIONS_END,
            *(name for name, _ in chunk),
            timeout=Timeout.GIT_CONTEXT,
        )
        hashes = hashed.stdout.split()
        if hashed.returncode != 0 or len(hashes) != len(chunk):
            return f"git could not hash `{chunk[0][0]}`"
        for (name, entry), found in zip(chunk, hashes, strict=True):
            if found != entry.object_id:
                return f"`{name}` holds bytes (line endings or filtered content) the index does not"
    return None


def _checkout_paths_loss(directory: Path, paths: tuple[str, ...]) -> str | None:
    """Why checking out ``paths`` in ``directory`` may lose local state, or None.

    Any filesystem error on a probe (a name too long, a permission refusal) is a path
    whose state is unknown, so it denies with the reason rather than escaping.
    """
    try:
        return _checkout_paths_proof(directory, paths)
    except _CheckoutUnproven as unproven:
        return str(unproven)
    except OSError as error:
        return f"a named path could not be read ({error.strerror or type(error).__name__})"


# A directory named to a checkout is judged file by file; past this many files it is not proven.
_MAX_DIRECTORY_FILES: Final[int] = 5000


def _directory_files(directory: Path, name: str, indexed: list[_IndexEntry]) -> list[str]:
    """Every file path under the real directory ``name``: on disk or in the index.

    Symlinks are listed, never followed, so a symlinked directory is one name that the
    per-file proof then denies. Files only on disk are untracked or ignored work the
    checkout might overwrite, and files only in the index are deleted in the working
    tree; both are denied by the per-file proof, which is why the union is taken.

    Raises:
        _CheckoutUnproven: When the directory holds more than ``_MAX_DIRECTORY_FILES`` files
            or a subdirectory cannot be listed.
    """
    found: dict[str, None] = dict.fromkeys(entry.path for entry in indexed)

    def unreadable(error: OSError) -> None:
        raise error

    for root_text, subdirectories, files in os.walk(
        directory / name, onerror=unreadable, followlinks=False
    ):
        root = Path(root_text)
        relative = path_relative_to(root, directory)
        for child in (*files, *(sub for sub in subdirectories if (root / sub).is_symlink())):
            found[(relative / child).as_posix()] = None
        if len(found) > _MAX_DIRECTORY_FILES:
            raise _CheckoutUnproven(f"`{name}` holds more than {_MAX_DIRECTORY_FILES} files")
    return list(found)


def _expand_directories(directory: Path, paths: tuple[str, ...]) -> tuple[str, ...]:
    """``paths`` with each real directory replaced by the files it holds."""
    listed = _index_records_by_name(directory, list(paths))
    names: dict[str, None] = {}
    for name in paths:
        target = directory / name
        if path_is_dir(target, unreadable_means=True) and not target.is_symlink():
            names.update(dict.fromkeys(_directory_files(directory, name, listed[name])))
        else:
            names[name] = None
    return tuple(names)


def _checkout_paths_proof(directory: Path, paths: tuple[str, ...]) -> str | None:
    """:func:`_checkout_paths_loss` without its error translation."""
    top = run_git(directory, "rev-parse", "--show-toplevel", timeout=Timeout.GIT_CONTEXT)
    if top.returncode != 0 or not top.stdout.strip():
        return f"`{directory}` is not in a git working tree git could read"
    top_level = Path(top.stdout.strip()).resolve()
    base = directory.resolve()
    files = _expand_directories(directory, paths)
    index = _index_records_by_name(
        directory, [*files, *(parent for name in files for parent in _parents(name))]
    )
    present: list[tuple[str, _IndexEntry]] = []
    for name in files:
        target = directory / name
        parent_problem = _parent_problem(directory, name, index)
        if parent_problem is not None:
            return parent_problem
        if target.is_symlink():
            return f"`{name}` is a symlink"
        if target.resolve() != base / name:
            return f"`{name}` passes through a symlink"
        if not path_is_relative_to(base / name, top_level):
            return f"`{name}` is outside the repository"
        entries = _plain_index_entries(index[name])
        if path_exists(target, unreadable_means=True):
            problem = _present_file_problem(directory, name, entries)
            if problem is not None:
                return problem
            present.append((name, entries[0]))
        elif entries:
            return f"`{name}` is deleted in the working tree but still in the index"
    problem = _raw_bytes_problem(directory, present)
    if problem is not None:
        return problem
    return _paths_local_changes(directory, paths)


def _paths_local_changes(directory: Path, paths: tuple[str, ...]) -> str | None:
    """Why any of ``paths`` holds a staged or unstaged change, asked in chunks, or None."""
    for start, end in _chunk_bounds(paths):
        chunk = paths[start:end]
        for staged, where in ((False, "unstaged"), (True, "staged")):
            args = ("diff", "--cached") if staged else ("diff",)
            diff = run_git(
                directory,
                _LITERAL_PATHSPECS,
                *args,
                "--quiet",
                _OPTIONS_END,
                *chunk,
                timeout=Timeout.GIT_CONTEXT,
            )
            if diff.returncode == _DIFF_DIFFERS:
                return f"`{' '.join(chunk)}` holds {where} changes the checkout would discard"
            if diff.returncode != _DIFF_CLEAN:
                return f"git could not compare `{' '.join(chunk)}` for {where} changes"
    return None


_PUSH: Final[str] = "push"
# `git push` flags a remote delete may carry without changing WHAT it deletes. Anything
# else (`--repo`, `-o`, `--receive-pack`, ...) can redirect or reshape the push, so a
# command using one is unverifiable.
_PUSH_FLAG_LETTERS: Final[frozenset[str]] = frozenset({_DELETE_LETTER, *"qvnu"})
_PUSH_LONG_FLAGS: Final[frozenset[str]] = frozenset(
    {_DELETE_LONG, "--quiet", "--verbose", "--dry-run", "--no-verify", "--set-upstream"}
)
_REFSPEC_SEPARATOR: Final[str] = ":"


def _remote_delete_targets(run: GitInvocation) -> tuple[str, list[str]] | None:
    """The ``(remote, refs)`` a ``git push`` deletes, or None when ``run`` deletes none.

    A ref is what follows ``--delete`` or an empty-source ``:`` refspec. Refspecs that
    have a source are ordinary pushes and are not judged here.

    Raises:
        _Unverifiable: When a flag changes what the push does, or no remote is named.
    """
    delete = False
    positional: list[str] = []
    options_ended = False
    for argument in run.arguments:
        if options_ended or not argument.startswith("-"):
            positional.append(argument)
        elif argument == _OPTIONS_END:
            options_ended = True
        elif argument.startswith("--"):
            option = _resolve_long(_PUSH, argument)
            delete = delete or option == _DELETE_LONG
            if option not in _PUSH_LONG_FLAGS:
                raise _Unverifiable(f"`{argument}` changes what `git push` does")
        else:
            letters = set(argument[1:])
            delete = delete or _DELETE_LETTER in letters
            if not letters <= _PUSH_FLAG_LETTERS:
                raise _Unverifiable(f"`{argument}` changes what `git push` does")
    refspecs = positional[1:]
    if delete:
        refs = refspecs
    else:
        refs = [
            spec.removeprefix("+")[1:]
            for spec in refspecs
            if spec.removeprefix("+").startswith(_REFSPEC_SEPARATOR)
            and len(spec.removeprefix("+")) > len(_REFSPEC_SEPARATOR)
        ]
    if not refs:
        return None
    if not positional:
        raise _Unverifiable("it names no remote")
    return positional[0], refs


_TAG: Final[str] = "tag"
_TAG_DELETE_LONG: Final[str] = "--delete"
#: `gh api` asked to DELETE a git ref (`-X DELETE`, `-XDELETE`, `--method DELETE`).
_GH_API_REF_DELETE: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bgh\b.*\bapi\b"),
    re.compile(r"(?:-X\s*|--method[=\s]\s*)DELETE\b", re.IGNORECASE),
    re.compile(r"\bgit/refs/"),
)
#: `rm` naming a ref file or the packed-refs file of a repository.
_RM_REF_FILE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s/])rm\s.*(?:^|[\s/])\.git/(?:refs(?:/|\s|$)|packed-refs\b)"
)


def _deletes_a_tag(command: str) -> bool:
    for run in git_invocations(command):
        if run.subcommand != _TAG:
            continue
        for word in run.arguments:
            if word == _TAG_DELETE_LONG:
                return True
            if _DELETE_LETTER in short_flag_letters(word):
                return True
    return False


def _deletes_a_ref_outside_git(command: str) -> bool:
    """A ref deleted through the GitHub API, or by removing its file."""
    for segment in command_position_segments(command, message_receivers=True):
        if all(pattern.search(segment) for pattern in _GH_API_REF_DELETE):
            return True
        if _RM_REF_FILE.search(segment):
            return True
    return False


def names_a_deletion(command: str) -> bool:
    """Whether ``command`` names a branch, tag, remote-ref or worktree deletion.

    Covers forced branch deletes (``branch -D``, ``update-ref -d``), tag
    deletes (``tag -d``), any push that deletes a remote ref, any
    ``git worktree remove``, a ``gh api`` DELETE of a ``git/refs/`` path, and
    an ``rm`` of a ``.git/refs`` path or ``.git/packed-refs``. A shape this
    reading cannot establish counts as a deletion: fail closed. Public so
    another handler can reuse it without importing this handler class.
    """
    try:
        if _deleted_branches(command) or _worktree_removals(command):
            return True
        if _deletes_a_tag(command) or _deletes_a_ref_outside_git(command):
            return True
        return any(
            _remote_delete_targets(run) is not None
            for run in git_invocations(command)
            if run.subcommand == _PUSH
        )
    except _Unverifiable:
        return True


def _gh_runner_in(directory: Path) -> GhRunner:
    """The real ``gh`` runner, run in ``directory``."""
    return make_gh_runner(cwd=directory)


@dataclass(frozen=True)
class _RemoteDeletion:
    """One remote-branch delete a command makes, whichever route it takes."""

    directory: Path
    remote: str
    refs: list[str]


def _placed_directory(run: GitInvocation, cwd: Path) -> Path:
    """Where ``run`` executes.

    Raises:
        _Unverifiable: When the directory cannot be stated, or is not one.
    """
    problem = placement_problem(run, cwd)
    if problem is not None:
        raise _Unverifiable(problem)
    directory = invocation_directory(run, cwd)
    if not path_is_dir(directory, unreadable_means=False):
        raise _Unverifiable(f"`{directory}` is not a directory")
    return directory


def _gh_deletion(
    route: GhDeleteRoute,
    cwd: Path,
    branches: BranchesConfig,
    gh_runner_factory: Callable[[Path], GhRunner],
) -> _RemoteDeletion:
    """The remote delete a ``gh`` route makes: its remote, its branch, and where a merge lands.

    Raises:
        _Unverifiable: When the directory cannot be placed.
        GhDeleteUnreadable: When the remote, the pull request or its head cannot be read.
    """
    # The placement reading is the git one: `cd` steps and the assignments in front.
    words = route.step.words
    leading = tuple(word for word in words[: _gh_word_index(words)] if is_assignment_word(word))
    run = GitInvocation(
        subcommand=route.kind,
        global_options=(),
        arguments=(),
        assignments=leading,
        directory=route.step.directory,
        moves_certain=route.step.moves_certain,
        position=route.step.position,
    )
    directory = _placed_directory(run, cwd)
    target = remote_for_repository(directory, None, branches.remote)
    check_canonical_origin(route, target)
    if route.kind == API and route.ref is not None:
        return _RemoteDeletion(directory, target.remote, [route.ref])
    hosted = f"{route.host}/{route.repository}" if route.host and route.repository else None
    head = pull_request_head(gh_runner_factory(directory), route.selector, hosted)
    if head.owner.lower() != target.owner.lower():
        raise GhDeleteUnreadable(
            f"the pull request's head branch is in `{head.owner}`'s repository, not in "
            f"`{target.remote}`'s"
        )
    return _RemoteDeletion(directory, target.remote, [head.branch])


def _gh_word_index(words: Sequence[str]) -> int:
    """The index of the first ``gh`` word (the route was found, so there is one)."""
    return next(index for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == "gh")


def _remote_delete_note(
    command: str,
    cwd: Path,
    branches: BranchesConfig,
    gh_runner_factory: Callable[[Path], GhRunner] = _gh_runner_in,
) -> str | None:
    """Why a typed remote branch delete is refused, naming the leased command per branch.

    An agent never runs a remote delete itself, whatever the spelling: the leased
    ``delete-branch --remote-only <name>`` proves the branch against the live remote and
    deletes only the proven tip. ``branches`` and ``gh_runner_factory`` are used only to
    read the branch a pull request's ``--delete-branch`` would delete.
    """
    names: list[str] = []
    unnamed = False
    read_as = ""
    try:
        for run in git_invocations(command):
            if run.subcommand != _PUSH:
                continue
            try:
                targets = _remote_delete_targets(run)
            except _Unverifiable:
                unnamed = True  # --mirror, --prune or an option this reading cannot place
                continue
            if targets is not None:
                names.extend(branch_name(ref) for ref in targets[1])
        gh_routes = gh_delete_routes(command, cwd)
    except _Unverifiable:
        gh_routes = []
        unnamed = True
    except GhDeleteUnreadable as refused:
        gh_routes = []
        unnamed = True
        # #757: say which trigger the command was read by, so a false positive is diagnosable.
        first = str(refused).split(". ", 1)[0].rstrip(".")
        read_as = f" Read as a possible delete because {first}." if first else ""
    for route in gh_routes:
        if route.kind == API and route.ref is not None:
            names.append(branch_name(route.ref))
            continue
        try:
            names.extend(
                branch_name(ref)
                for ref in _gh_deletion(route, cwd, branches, gh_runner_factory).refs
            )
        except (_Unverifiable, GhDeleteUnreadable, RuntimeError, OSError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="the branch a pull-request delete would remove could not be read, so "
                "the refusal names <name>",
                level=logging.INFO,
            )
            unnamed = True
    unique = sorted(set(names))
    if unnamed or not unique:
        unique.append("<name>")
    shown = ", ".join(f"`{name}`" for name in unique)
    routes = " ; ".join(
        (
            f"`{daemon_cli_command_for_docs('delete-branch', '--remote-only', shlex.quote(name))}`"
            if name != "<name>"
            else f"`{daemon_cli_command_for_docs('delete-branch', '--remote-only', name)}`"
        )
        for name in unique
    )
    return (
        f"Not run: a typed remote branch delete of {shown}. Git or `gh` would delete whatever "
        "the remote branch holds when the command runs, with no proof and no lease. Run "
        f"{routes} instead: it proves the branch against the live remote and deletes only "
        "the proven tip, then prints the restore line. A branch it refuses goes through "
        f"`{_REJECT_REMOTE}` (an independent reviewer's verdict) or a human's approval. "
        "The default branch, an exempt or protected name and any tag are left in place."
        f"{read_as}"
    )


# SINGLE SOURCE OF TRUTH for get_rules(): (rule_id, blocked, why, fix). One
# entry per unique RuleID in _PATTERN_RULE_IDS (9 rules, Decision B).
_RULE_DEFINITIONS: tuple[tuple[str, str, str, str], ...] = (
    (
        RuleID.GIT_RESET_HARD,
        "`git reset --hard` / `git reset --merge`",
        "Permanently destroys all uncommitted changes",
        "Ask the user to run it manually",
    ),
    (
        RuleID.GIT_CLEAN_FORCE,
        "`git clean -f`",
        "Permanently deletes untracked files",
        "Ask the user to run it manually",
    ),
    (
        RuleID.GIT_CHECKOUT_DISCARD,
        "`git checkout -- <file>` / `git checkout .`",
        "Discards local changes to file(s) permanently",
        "Ask the user to run it manually",
    ),
    (
        RuleID.GIT_RESTORE,
        "`git restore <file>`",
        "Discards local changes to files permanently (`--staged`/`-S` is allowed)",
        "Ask the user to run it manually",
    ),
    (
        RuleID.GIT_STASH_DROP,
        "`git stash drop`",
        "Permanently destroys a stashed change",
        "Ask the user to run it manually",
    ),
    (
        RuleID.GIT_STASH_CLEAR,
        "`git stash clear`",
        "Permanently destroys all stashed changes",
        "Ask the user to run it manually",
    ),
    (
        RuleID.GIT_PUSH_FORCE,
        "`git push --force` / `git push <remote> +<refspec>`",
        "Can overwrite remote history and destroy team members' work",
        "Ask the user to run it manually, or coordinate and use `--force-with-lease`",
    ),
    (
        RuleID.GIT_BRANCH_FORCE_DELETE,
        "a typed local branch delete (`git branch -d` / `-D` / `--delete`, "
        "`git update-ref -d refs/heads/<name>`)",
        "Deletes whatever the branch holds when it runs, with no proof of its tip",
        "Run `hooks-daemon delete-branch <name>`, which proves the branch against the live "
        "default and deletes only the proven tip",
    ),
    (
        RuleID.GIT_COMMIT_AMEND,
        "`git commit --amend`",
        "Rewrites the previous commit, creating messy history and potential data loss",
        "Create a new commit instead",
    ),
    (
        RuleID.GIT_CHECKOUT_FORCE,
        "`git checkout -f` / `git checkout --force`",
        "Discards every uncommitted change in the working tree, naming no file",
        "Commit first (a WIP commit is fine); ask the user if the discard is genuinely wanted",
    ),
    (
        RuleID.GIT_SWITCH_FORCE,
        "`git switch -f` / `git switch --discard-changes`",
        "Discards every uncommitted change — the `switch` spelling of `checkout -f`",
        "Commit first (a WIP commit is fine); `git switch <branch>` alone is never blocked",
    ),
    (
        RuleID.GIT_REFLOG_EXPIRE,
        "`git reflog expire --expire=now`",
        "Destroys the reflog, which is the recovery route the other rules assume",
        "Use a real expiry window (`--expire=90.days.ago`), which is not blocked",
    ),
    (
        RuleID.GIT_GC_PRUNE_NOW,
        "`git gc --prune=now`",
        "Drops unreachable objects immediately, so reflog-only history is gone",
        "Plain `git gc` and `git gc --auto` are not blocked; use a prune window",
    ),
    (
        RuleID.GIT_FILTER_HISTORY,
        "`git filter-branch` / `git filter-repo`",
        "Rewrites every commit in the history",
        "Ask the user to run it manually, on a fresh clone with a backup ref",
    ),
    (
        RuleID.GIT_PUSH_DELETE_REMOTE,
        "`git push --delete <name>` (or a prefix of it) / `git push <remote> :<name>` / "
        "`+:<name>`, and the same delete through `gh api -X DELETE "
        ".../git/refs/heads/<name>` or `gh pr close|merge --delete-branch`; "
        "`git push --mirror` / `--prune`",
        "Deletes a branch or tag in the shared remote repository, beyond any local recovery",
        "Run `delete-branch --remote-only <name>`, which proves the branch, holds a lease on "
        "the proven tip and prints the restore line; a branch it refuses goes through "
        f"`{_REJECT_REMOTE}`; a tag, the default branch or a protected name is left in place",
    ),
    (
        RuleID.GIT_WORKTREE_REMOVE_FORCE,
        "`git worktree remove [--force]`, or a recursive `rm` of a worktree or of a "
        "directory holding one, when the worktree holds dirty files, unregenerable "
        "ignored content, or a HEAD no surviving ref holds (forced or not)",
        "The removal deletes that work with no recovery",
        "Commit, push or deliberately delete each listed path, then remove",
    ),
    (
        RuleID.GIT_WORKTREE_PRUNE_OTHER_SIDE,
        "`git worktree prune` while a worktree record may be live on the other side of a "
        "shared checkout (not locked, `foreign-side` or `unverifiable`), and `git worktree "
        "remove` of a `foreign-side` record",
        "A checkout shared by a container and its host records each worktree in the form of "
        "the side that made it, so from this side the other side's live worktrees look "
        "missing and prune deletes their registrations",
        f"Run `{SAFE_PRUNE_COMMAND}`, which spares those records; remove a foreign-side record "
        "from the side whose path it is; name one unverifiable record you know is gone with "
        "`git worktree remove <path>`",
    ),
    (
        RuleID.GIT_EVACUATE_THEN_DESTROY,
        "one command that copies a worktree's or branch's work to an untracked file "
        "(`git diff`/`format-patch`/`stash show -p`/`show` by redirect, `tee` or `-o`) and "
        "then destroys that worktree or branch",
        "The work survives only as an unreviewed patch file outside history",
        "Commit or push the work on the lane's branch, then remove it; or send the branch "
        f"through `{_REJECT_REQUEST}`",
    ),
    (
        RuleID.GIT_META_WORKTREE_RAW,
        "a raw `git commit`, `git merge` or `git push` run in the plans meta worktree "
        "(`plan_workflow.storage` hybrid)",
        "Plan history there is recorded and published only through the plan gates, which a "
        "raw git command skips",
        f"Run `{PLANS_COMMIT_COMMAND}` or `{PLANS_PUSH_COMMAND}`",
    ),
    (
        RuleID.GIT_REF_REWRITE,
        "a typed `git update-ref` of a ref under `refs/hooks-daemon/`, or a reset of an "
        "existing branch (`git branch -f`, `-M`/`-C` onto it, `git checkout -B`, "
        "`git switch -C`, `git update-ref refs/heads/<x>`) to a revision that does not "
        "contain its old tip",
        "The daemon records change only through its own commands; a reset branch loses the "
        "commits only its old tip held to the reflog",
        "Use `hooks-daemon active-wip` for the ledger; fast-forward the branch, give new work "
        "another name, or retire the branch with `hooks-daemon delete-branch <name>`",
    ),
    (
        RuleID.GIT_DESTRUCTIVE_UNREADABLE,
        "a git command that may destroy changes and cannot be read in full",
        "Fail closed: a command this handler cannot parse might be any of the rules above",
        "Rewrite it as one plain git command per call, or ask the user to run it manually",
    ),
)


class DestructiveGitHandler(PreToolUseHandlerBase):
    """Block destructive git commands that permanently destroy data."""

    #: The refusal names no way to switch the guard off.
    advertises_disable = False

    def __init__(self, gh_runner_factory: Callable[[Path], GhRunner] | None = None) -> None:
        super().__init__(
            handler_id=HandlerID.DESTRUCTIVE_GIT,
            priority=Priority.DESTRUCTIVE_GIT,
            tags=[HandlerTag.SAFETY, HandlerTag.GIT, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        # The seam through which a pull request's head branch is read: a `gh` runner for
        # the directory the command runs in. Tests inject a fake; the default shells out.
        self._gh_runner_factory: Callable[[Path], GhRunner] = (
            gh_runner_factory if gh_runner_factory is not None else _gh_runner_in
        )
        # The last unpatterned reading, per thread: (hook input, command, rule ids). The
        # hook input is held, not its id, so a later event can never alias it.
        self._reading = threading.local()
        # The meta-worktree verdict of the last event, per thread: (hook input, note), so
        # matches() and handle() judge one event once.
        self._meta_note_cache = threading.local()
        self._ref_note_cache = threading.local()
        self._rm_note_cache = threading.local()
        # Compile the single source-of-truth mapping once, preserving order.
        self._pattern_reasons: tuple[tuple[re.Pattern[str], str], ...] = tuple(
            (re.compile(pattern, re.IGNORECASE), reason)
            for pattern, reason in _DESTRUCTIVE_PATTERN_REASONS
        )
        # Index-aligned rule_id per pattern (Decision B), compiled once alongside it.
        self._pattern_rule_ids: tuple[tuple[re.Pattern[str], str], ...] = tuple(
            (pattern, rule_id)
            for (pattern, _reason), rule_id in zip(
                self._pattern_reasons, _PATTERN_RULE_IDS, strict=True
            )
        )
        # One Rule per unique rule_id (Decision B: 9 rules), built once from the
        # single source-of-truth _RULE_DEFINITIONS mapping.
        self._rules: tuple[Rule, ...] = tuple(
            Rule(
                rule_id=rule_id,
                blocked=blocked,
                why=why,
                fix=fix,
                verbose=_VERBOSE_OVERRIDES.get(rule_id) or _verbose_content(why),
            )
            for rule_id, blocked, why, fix in _RULE_DEFINITIONS
        )
        self._rules_by_id: dict[str, Rule] = {rule.rule_id: rule for rule in self._rules}
        self._formatter = RuleFormatter()
        # Injected by the registry from the top-level `branches:` block (Plan 00558);
        # the model defaults apply when the config has none.
        self._branches: BranchesConfig = BranchesConfig()
        self._untracked_override: Path | None = None
        # Option `generated_paths`: repository-relative globs (dialect of
        # `utils/regenerable_paths`) of tracked files the project regenerates, so a
        # per-file restore or `checkout --` of one loses nothing.
        self._generated_paths: object = []

    @staticmethod
    def validate_options(options: Mapping[str, Any]) -> dict[str, str]:
        """Refuse a `generated_paths` value that is not a safe list of patterns."""
        if "generated_paths" not in options:
            return {}
        problem = generated_paths_problem(options["generated_paths"])
        return {} if problem is None else {"generated_paths": problem}

    def _generated(self) -> list[str]:
        """The usable `generated_paths`; a malformed value turns the allowance off (fail closed)."""
        problem = generated_paths_problem(self._generated_paths)
        if problem is not None:
            logger.warning("destructive_git: generated_paths ignored: %s", problem)
            return []
        return list(cast("list[str]", self._generated_paths))

    @property
    def destructive_patterns(self) -> tuple[re.Pattern[str], ...]:
        """Compiled destructive-command patterns (derived from the single mapping)."""
        return tuple(pattern for pattern, _reason in self._pattern_reasons)

    @staticmethod
    def _scan_target(command: str) -> list[str]:
        """The command's segments with every span bash hands over as DATA blanked out.

        A quoted-delimiter heredoc body and an inert `-m`/`-F` message value
        are prose; the shell never parses them as syntax, so neither can be the
        destructive command this handler exists to stop. Scanning the raw
        string read them as one anyway (Plan 00377 N7): a commit message
        describing a newly added `--force` flag was denied as a force push.

        The mechanism is worth naming, because it is not "two words in one
        string". The opener line was `git commit -F - <<'EOF' && git push
        origin main`, so the heredoc BODY follows `git push` in the command
        string, and `_GIT_PUSH_FORCE_PATTERN`'s negated class excluded `;`, `&`
        and `|` but NOT newlines — the scan ran straight down into the body.
        That class now excludes the newline too (Plan 00406), which closes this
        route independently; blanking is still required, because an inert span
        can sit on the SAME line as the push. A second route needs no heredoc
        at all: the single-line patterns use
        `.*`, which stays on one line but still matches inside a `-m` value, so
        `git commit -m 'document --amend'` was denied too.

        `command_position_view` goes further (ledger N241): the arguments of a
        command that only prints or searches them (`echo`, `grep`), a `gh`
        title/body and a literal `bash -c` body are read as the commands they
        are, so `echo 'do not run git reset --hard'` is prose and
        `bash -c 'git reset --hard'` is not. A single-quoted message ends at
        the next quote, backslash or not.

        Both halves of `strip_inert_spans` are therefore required; blanking
        only the heredoc leaves that second route open. Nothing a shell can
        RUN is blanked — a substituting value (`-m "$(...)"`) and an UNQUOTED
        `<<EOF` body are both left intact, because bash really does execute
        them.

        What survives then has its in-word quoting removed, because bash removes
        it too: `git checkout "--" f.txt` hands git a bare `--`, and every rule
        anchored on a leading token missed the quoted spelling (Plan 00408 Task
        3.0). Blanking runs FIRST so a message value is gone before unquoting
        could expose anything inside it.

        The result is one string PER COMMAND SEGMENT, and each pattern is
        searched in each segment on its own. A pattern's `.*` therefore cannot
        run across `&&`, `;` or a pipe into the next command (Plan 00483 Task
        3.2): `git checkout main && git log -- src/x.py` has git log's `--`,
        and `git reset HEAD f && ls --hard` has ls's `--hard`. The quoted
        pattern of `git log --grep='...'` is data for that command and is
        blanked before the quotes are removed.
        """
        return list(_scan_segments(command))

    def _segment_matches(self, pattern: re.Pattern[str], command: str) -> bool:
        """Whether ``pattern`` matches inside any one command segment."""
        return any(pattern.search(target) for target in self._scan_target(command))

    def _match_reason(self, command: str) -> str | None:
        """Return the reason for the first matching destructive pattern, or None."""
        for pattern, reason in self._pattern_reasons:
            if self._segment_matches(pattern, command):
                return reason
        return None

    def _match_rule_id(self, command: str) -> str | None:
        """Return the RuleID for the first matching destructive pattern, or None.

        Mirrors ``_match_reason`` exactly — same ordered pattern list, and the
        same blanked scan target — so the two can never disagree about which
        pattern matched first, nor about what counted as a command.
        """
        for pattern, rule_id in self._pattern_rule_ids:
            if self._segment_matches(pattern, command):
                return rule_id
        return None

    def _match_rule_ids(self, command: str) -> list[str]:
        """Every distinct RuleID whose pattern matches, in pattern order."""
        matched = (
            rule_id
            for pattern, rule_id in self._pattern_rule_ids
            if self._segment_matches(pattern, command)
        )
        return list(dict.fromkeys(matched))

    def _rule_ids(self, command: str, hook_input: dict[str, Any]) -> list[str]:
        """Every distinct RuleID the command meets: the patterns, then the readings."""
        names_gh = names_a_gh_delete(command, self._payload_cwd(hook_input))
        gh_deletes = [RuleID.GIT_PUSH_DELETE_REMOTE] if names_gh else []
        return list(
            dict.fromkeys(
                [
                    *self._match_rule_ids(command),
                    *gh_deletes,
                    *self._unpatterned_rule_ids(command, hook_input),
                ]
            )
        )

    def _unpatterned_rule_ids(self, command: str, hook_input: dict[str, Any]) -> list[str]:
        """The path-restoring checkouts and restores no pattern can see (N764, N765).

        No `--` (`git checkout <commit> <path>`, `git checkout <path>`) and paths supplied
        by another command (`xargs`, `find -exec`, a pipe) leave the text with nothing a
        pattern can key on. Each git run is read in command position only, so a mention
        inside `echo` or a message is never one.

        The command is read twice: as parsed, and segment by segment with in-word quoting
        removed, so a quoted subcommand (`git check""out`) is read too. A segment holding
        a backtick is also read with each backtick as the command boundary it is, so a
        run inside `` `...` `` is judged as one inside `$( )` is. A segment whose text
        holds a checkout or restore at command position that its parse does not yield as
        a git run (`env -S "git checkout X p"`, one quoted word) is unreadable, and is
        judged; the judgment reads the original command and denies a shape it cannot
        read as one plain checkout or restore.

        The answer is kept for the hook call it was computed for, so ``handle()`` reuses
        the reading ``matches()`` made instead of asking git again.
        """
        blanked = blank_printed_substitutions(command)
        kept = getattr(self._reading, "entry", None)
        if kept is not None and kept[0] is hook_input and kept[1] == blanked:
            return list(kept[2])
        found = self._read_unpatterned(
            blanked, hook_input, hidden=bool(_HIDDEN_STATEMENT.search(command))
        )
        self._reading.entry = (hook_input, blanked, tuple(found))
        return found

    def _read_unpatterned(
        self, blanked: str, hook_input: dict[str, Any], *, hidden: bool
    ) -> list[str]:
        """:meth:`_unpatterned_rule_ids` without its per-hook-call reuse.

        ``hidden``: the original command text holds a substitution or here-string, which
        may run a statement no step shows (see :func:`_stale_readings`).
        """
        # The linear text scan first: a command with no checkout or restore at command
        # position is never parsed, so a hostile `echo` body costs no more than before.
        in_text: dict[str, set[str]] = {}
        for segment in self._scan_target(blanked):
            variants = [segment]
            if _BACKTICK in segment:
                variants.append(segment.replace(_BACKTICK, _BACKTICK_AS_BOUNDARY))
            for variant in variants:
                named = {
                    subcommand
                    for subcommand, position in _COMMAND_POSITION_RUN.items()
                    if position.search(variant)
                }
                if named:
                    in_text.setdefault(variant, set()).update(named)
        if not in_text:
            return []
        found: set[str] = set()
        steps = simple_commands(blanked)
        grouped = bool(_GROUPING_OR_BACKGROUND.search(blanked))
        stale = _stale_readings(steps, hidden=hidden, grouped=grouped)
        # Stale also for an operand that names a settled commit (GitHub #815).
        unsettled = _stale_readings(steps, hidden=hidden, grouped=grouped, settled=True)
        # A segment is parsed with no `cd` before it, so its copy of a run the full parse
        # already holds (in the directory the chain reached) is not read a second time.
        parsed_words = {step.words for step in steps}
        for variant, named in in_text.items():
            parsed = simple_commands(variant)
            steps.extend(step for step in parsed if step.words not in parsed_words)
            yielded = {step.git.subcommand for step in parsed if step.git is not None}
            found.update(_UNPATTERNED_RULES[subcommand] for subcommand in named - yielded)
        cwd: Path | None = None
        try:
            cwd = self._cwd(hook_input)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="with no starting directory a one-operand checkout cannot be told from "
                "a path restore, so it is read as a restore and judged (fail closed)",
            )
        # A run is read once per distinct spelling and place, never per repetition.
        seen: set[tuple[tuple[str, ...], tuple[str | None, ...], bool]] = set()
        # Whether the operand of a run names a settled commit, asked once per run.
        settles: dict[tuple[tuple[str, ...], tuple[str | None, ...], bool], bool] = {}
        readings = 0
        # One deadline bounds every git call of the reading, however many runs the command
        # holds; a call past it reports a timeout, which reads as a possible restore.
        with git_deadline(time.monotonic() + _CHECKOUT_PROOF_BUDGET):
            for step in steps:
                run = step.git
                if run is None or run.subcommand not in _UNPATTERNED_RULES:
                    continue
                rule = _UNPATTERNED_RULES[run.subcommand]
                key = (step.words, run.directory, run.moves_certain)
                # A repeat is skipped only when nothing before it may have changed what it
                # reads: `git checkout x && git checkout x` reads x after the first moved HEAD.
                is_stale = stale.get(id(step), stale[_ANY_STATEMENT])
                if rule in found or (key in seen and not is_stale):
                    continue
                repeated = key in seen
                seen.add(key)
                position = _COMMAND_POSITION_RUN[run.subcommand]
                if not self._segment_matches(position, shlex.join(step.words)):
                    continue
                refused = _feeding_problem(step) is not None
                if run.subcommand == _RESTORE:
                    if refused and _restores_worktree(run.arguments):
                        found.add(rule)
                    continue
                if not refused and _only_detaches(run):
                    if _operation_a_detach_ends(run, cwd) is not None:
                        found.add(rule)
                    continue
                if not refused and is_stale and not _names_nothing(run):
                    refused = unsettled.get(id(step), unsettled[_ANY_STATEMENT])
                    if not refused:
                        if key not in settles:
                            settles[key] = _names_a_settled_commit(run, cwd)
                        refused = not settles[key]
                if refused:
                    found.add(rule)
                    continue
                if repeated:
                    # It names what it named the first time, and that was read.
                    continue
                readings += 1
                if readings > _MAX_SWITCH_READINGS or _undashed_may_restore(run, cwd):
                    found.add(rule)
        return [rule for rule in (RuleID.GIT_CHECKOUT_DISCARD, RuleID.GIT_RESTORE) if rule in found]

    @staticmethod
    def _cwd(hook_input: dict[str, Any]) -> Path:
        """The directory the command starts in.

        Raises:
            RuntimeError: When the event carries none and no project is initialised.
        """
        cwd = hook_input.get(HookInputField.CWD)
        if isinstance(cwd, str) and cwd:
            return Path(cwd)
        return ProjectContext.project_root()

    @classmethod
    def _payload_cwd(cls, hook_input: dict[str, Any]) -> Path | None:
        """The directory the command starts in, or None when it cannot be told."""
        try:
            return cls._cwd(hook_input)
        except RuntimeError:
            return None

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if this is a destructive git command."""
        command = get_bash_command(hook_input)
        if not command:
            return False
        # The whole command posts or records text: nothing in it runs (GitHub #830).
        if only_posts_literal_text(command) or only_gives_a_reason(command):
            return False
        # A `gh` route deletes a remote branch with no `git` in the command at all.
        if names_a_gh_delete(command, self._payload_cwd(hook_input)):
            return True
        # An `rm -r` of a worktree has no `git` in it at all (GitHub #904).
        if self._rm_verdict(command, hook_input) is not None:
            return True
        if "git" not in command.lower():
            return False

        if self._match_reason(command) is not None:
            return True
        if self._unpatterned_rule_ids(command, hook_input):
            return True
        if names_worktree_prune_or_remove(command):
            return True
        if self._meta_raw_note(command, hook_input) is not None:
            return True
        if self._ref_rewrite_note(command, hook_input) is not None:
            return True
        # An `rm -r` of a worktree matches no git pattern; only its evacuation makes it ours.
        return self._evacuation(command, hook_input) is not None

    def _rm_verdict(self, command: str, hook_input: dict[str, Any]) -> _RmVerdict | None:
        """The verdict on the worktrees a recursive ``rm`` removes, kept for this hook call."""
        cached: tuple[dict[str, Any], _RmVerdict | None] | None = getattr(
            self._rm_note_cache, "entry", None
        )
        if cached is not None and cached[0] is hook_input:
            return cached[1]
        cwd: Path | None = None
        try:
            cwd = self._cwd(hook_input)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="with no starting directory an rm target cannot be placed; the "
                "destructive patterns and their own fail-closed checks still apply",
            )
        verdict = None if cwd is None else _rm_worktree_verdict(command, cwd, self._branches)
        self._rm_note_cache.entry = (hook_input, verdict)
        return verdict

    def _meta_raw_note(self, command: str, hook_input: dict[str, Any]) -> str | None:
        """Why a raw commit/merge/push would run in the plans meta worktree, else None."""
        cached: tuple[dict[str, Any], str | None] | None = getattr(
            self._meta_note_cache, "entry", None
        )
        if cached is not None and cached[0] is hook_input:
            return cached[1]
        note = self._compute_meta_raw_note(command, hook_input)
        # The event itself is kept so the identity test cannot match a recycled id.
        self._meta_note_cache.entry = (hook_input, note)
        return note

    def _compute_meta_raw_note(self, command: str, hook_input: dict[str, Any]) -> str | None:
        """The uncached meta-worktree verdict for ``command``."""
        cwd: Path | None = None
        try:
            cwd = self._cwd(hook_input)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="with no starting directory the meta worktree cannot be placed; "
                "the destructive patterns and their own fail-closed checks still apply",
            )
        if cwd is None:
            return None
        return meta_worktree_raw_git_denial(command, cwd)

    def _ref_rewrite_note(self, command: str, hook_input: dict[str, Any]) -> str | None:
        """Why a typed ledger-ref rewrite or destructive branch reset is refused, else None."""
        cached: tuple[dict[str, Any], str | None] | None = getattr(
            self._ref_note_cache, "entry", None
        )
        if cached is not None and cached[0] is hook_input:
            return cached[1]
        try:
            note = ref_rewrite_refusal(command, self._cwd(hook_input))
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="with no starting directory a reset cannot be placed; the destructive "
                "patterns and their own fail-closed checks still apply",
            )
            note = None
        self._ref_note_cache.entry = (hook_input, note)
        return note

    def _worktree_side_note(self, command: str, hook_input: dict[str, Any]) -> str | None:
        """Why the command's prune or removal would delete the other side's worktrees, else None."""
        if not names_worktree_prune_or_remove(command):
            return None
        try:
            cwd = self._cwd(hook_input)
        except RuntimeError as exc:
            logger.warning("destructive_git: worktree sides not verified: %s", exc)
            return unverified_denial("the directory the command runs in is unknown")
        return worktree_side_denial(_with_removal_values(command), cwd)

    def _evacuation(self, command: str, hook_input: dict[str, Any]) -> EvacuationMatch | None:
        """The evacuate-then-destroy shape in ``command``, unless the mode turns it off."""
        if self._branches.evacuation.mode == _MODE_OFF:
            return None
        cwd: Path | None = None
        try:
            cwd = self._cwd(hook_input)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="with no starting directory the evacuation shape cannot be placed; "
                "the destructive patterns and their own fail-closed checks still apply",
            )
        if cwd is None:
            return None
        command = _with_removal_values(command)
        return evacuate_then_destroy(command, cwd) or self._same_turn(command, cwd, hook_input)

    def _same_turn(
        self, command: str, cwd: Path, hook_input: dict[str, Any]
    ) -> EvacuationMatch | None:
        """A destruction of work an earlier command of this turn evacuated (DESIGN section 13)."""
        return destroys_recorded(command, cwd, self._turn_records(hook_input))

    def _turn_records(self, hook_input: dict[str, Any]) -> list[Evacuation]:
        """The evacuations recorded this turn for the calling identity; none without a session."""
        session_id = hook_input.get(HookInputField.SESSION_ID)
        if not isinstance(session_id, str) or not session_id:
            return []
        raw_agent = hook_input.get(HookInputField.AGENT_ID)
        agent_id = raw_agent if isinstance(raw_agent, str) and raw_agent else None
        try:
            untracked = self._untracked_override or ProjectContext.daemon_untracked_dir()
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason="with no daemon untracked directory there are no turn records to read; "
                "the same-command check and the destructive patterns still apply",
            )
            return []
        return recorded_evacuations(untracked, session_id, agent_id)

    @staticmethod
    def _evacuation_note(found: EvacuationMatch) -> str:
        return _with_principle(
            f"`{found.evacuation}` writes the work to `{found.landing}`, which nothing tracks, "
            f"and `{found.destruction}` then destroys its source. Commit or push the work on "
            "the lane's branch instead, or send the branch through "
            f"`{_REJECT_REQUEST}`."
        )

    def get_rules(self) -> list[Rule]:
        """Return the Rule objects backing this handler's blocking behaviour.

        Deliberately uncounted. The previous wording named a figure, and Plan
        00412 class 6 made it false by adding five rules — a docstring that
        states a count is a claim that rots the next time anyone extends the
        single source of truth it describes.
        """
        return list(self._rules)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block the destructive command with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G): the first fire of a rule
        for a given agent is verbose (full teaching content); subsequent
        fires of the SAME rule for the SAME agent are terse. An event with no
        transcript_path fails toward verbose every time (unknown disclosure
        state -> more info, per the plan's risk table) since there is no key
        to track against.
        """
        command = get_bash_command(hook_input)
        if not command:
            return GatingResult(decision=Decision.ALLOW)

        # A recursive `rm` of a registered worktree is judged like `git worktree remove`.
        rm = self._rm_verdict(command, hook_input)
        if rm is not None and rm.denial is not None:
            return self._deny(rm.denial.rule_id, rm.denial.note, hook_input)
        result = self._handle_after_rm(command, hook_input, rm_only_advisory=rm is not None)
        if rm is None or rm.advisory is None or result.decision != Decision.ALLOW:
            return result
        return GatingResult(decision=Decision.ALLOW, context=[*result.context, rm.advisory])

    def _handle_after_rm(
        self, command: str, hook_input: dict[str, Any], *, rm_only_advisory: bool
    ) -> GatingResult:
        """The verdict of every judgement but the ``rm`` one, which has already passed."""
        meta_note = self._meta_raw_note(command, hook_input)
        if meta_note is not None:
            return self._deny(RuleID.GIT_META_WORKTREE_RAW, meta_note, hook_input)

        ref_note = self._ref_rewrite_note(command, hook_input)
        if ref_note is not None:
            return self._deny(RuleID.GIT_REF_REWRITE, ref_note, hook_input)

        # The other side's worktree records are judged before any lossless allowance: a
        # prune or removal that loses nothing to this side's git has still deleted work
        # that is live on the other side of a shared checkout (Plan 00646).
        side_note = self._worktree_side_note(command, hook_input)
        if side_note is not None:
            return self._deny(RuleID.GIT_WORKTREE_PRUNE_OTHER_SIDE, side_note, hook_input)

        # Evacuate then destroy (DESIGN section 13) is judged before any lossless allowance:
        # a removal that loses nothing to git has still moved the work out of history.
        found = self._evacuation(command, hook_input)
        if found is None:
            if (names_worktree_prune_or_remove(command) or rm_only_advisory) and not self._rule_ids(
                command, hook_input
            ):
                # Only the side rule or the rm judgement named this command, and it found
                # nothing to deny.
                return GatingResult(decision=Decision.ALLOW)
            return self._judge(command, hook_input)
        note = self._evacuation_note(found)
        if self._branches.evacuation.mode != _MODE_WARN:
            return self._deny(RuleID.GIT_EVACUATE_THEN_DESTROY, note, hook_input)
        if not self._rule_ids(command, hook_input):
            return GatingResult(decision=Decision.ALLOW, context=[note])
        result = self._judge(command, hook_input)
        if result.decision == Decision.ALLOW:
            return GatingResult(decision=Decision.ALLOW, context=[note])
        return result

    def _judge(self, command: str, hook_input: dict[str, Any]) -> GatingResult:
        """The destructive-pattern verdict, with each rule's lossless allowance."""
        # A print-only substitution that stays data is no substitution (GitHub #197).
        command = blank_printed_substitutions(command)
        # Both matches() and handle() consume the same ordered mapping, so they
        # can never drift on which pattern matched first.
        rule_ids = self._rule_ids(command, hook_input)
        # A forced branch delete, a worktree removal, a restore of empty files and a
        # checkout of paths with no local state have a safe case: when nothing can be lost they are allowed. They are judged only when
        # no other rule matched too, so a compound command cannot ride the allowance,
        # and the denial then names the rule that actually blocks it.
        others = [matched for matched in rule_ids if matched not in _LOSSLESS_WHEN_PROVEN]
        rule_id = others[0] if others else (rule_ids[0] if rule_ids else None)
        if rule_id is None:
            # Defensive only: handle() is normally invoked exclusively after
            # matches() returned True, so this path is unreachable via the
            # daemon's dispatch. Kept for callers that invoke handle() directly
            # with a command none of the patterns matches.
            unreadable = self._rules_by_id[RuleID.GIT_DESTRUCTIVE_UNREADABLE]
            return GatingResult(
                decision=Decision.DENY,
                reason=f"{self._formatter.headline(unreadable)}\n\n{_GENERIC_DESTRUCTIVE_REASON}",
                rule=unreadable.rule_id,
            )

        branches = self._branches
        # A remote delete is judged on its own proof wherever it sits in a chain, so a
        # preceding worktree removal or local branch delete never changes its verdict
        # and a denial always names the branch and the reason.
        remote_note: str | None = None
        if RuleID.GIT_PUSH_DELETE_REMOTE in rule_ids:
            try:
                remote_note = _remote_delete_note(
                    command, self._cwd(hook_input), branches, self._gh_runner_factory
                )
            except RuntimeError as exc:
                logger.warning("destructive_git: delete not verified: %s", exc)
                remote_note = _unverified("the directory the command runs in is unknown")

        hard = [matched for matched in others if matched != RuleID.GIT_PUSH_DELETE_REMOTE]
        if hard:
            # Another rule with no safe case also matched: it denies, and the remote
            # delete's own reason (if it has one) is shown beside it.
            return self._deny(rule_id, remote_note, hook_input)

        verdicts: list[tuple[str, str]] = []
        lossless = [matched for matched in rule_ids if matched in _LOSSLESS_WHEN_PROVEN]
        if RuleID.GIT_RESTORE in lossless:
            lossless.remove(RuleID.GIT_RESTORE)
            try:
                restore = _restore_note(command, self._cwd(hook_input), self._generated())
            except RuntimeError as exc:
                logger.warning("destructive_git: restore not verified: %s", exc)
                restore = RuleID.GIT_RESTORE, _with_principle(
                    _unverified("the directory the command runs in is unknown")
                )
            if restore is not None:
                verdicts.append(restore)
        if RuleID.GIT_CHECKOUT_DISCARD in lossless:
            lossless.remove(RuleID.GIT_CHECKOUT_DISCARD)
            try:
                checkout = _checkout_note(command, self._cwd(hook_input), self._generated())
            except RuntimeError as exc:
                logger.warning("destructive_git: checkout not verified: %s", exc)
                checkout = RuleID.GIT_CHECKOUT_DISCARD, _with_principle(
                    _unverified("the directory the command runs in is unknown")
                )
            if checkout is not None:
                verdicts.append(checkout)
        if lossless:
            judged: _RemovalVerdict | None
            try:
                judged = _force_removal_note(command, self._cwd(hook_input), branches, lossless[0])
            except RuntimeError as exc:
                logger.warning("destructive_git: removal not verified: %s", exc)
                judged = _RemovalVerdict(
                    lossless[0],
                    _with_principle(_unverified("the directory the command runs in is unknown")),
                )
            if judged is not None:
                verdicts.append((judged.rule_id, judged.note))
        if remote_note is not None:
            verdicts.append((RuleID.GIT_PUSH_DELETE_REMOTE, remote_note))
        if not verdicts:
            return GatingResult(decision=Decision.ALLOW)
        return self._deny(verdicts[0][0], "\n\n".join(note for _, note in verdicts), hook_input)

    def _deny(self, rule_id: str, note: str | None, hook_input: dict[str, Any]) -> GatingResult:
        """Deny under ``rule_id``: verbose on its first fire for an agent, terse after."""
        rule = self._rules_by_id[rule_id]
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, rule_id):
            message = self._formatter.terse(rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, rule_id)
            message = self._formatter.verbose(rule)

        if note is not None:
            message = f"{message}\n\n{note}"

        return GatingResult(
            decision=Decision.DENY,
            reason=message,
            rule=rule_id,
        )

    def get_claude_md(self) -> str | None:
        return (
            "## destructive_git — blocked git commands\n\n"
            "The following git commands are blocked (a forced branch delete has one "
            "exception, in its row):\n\n"
            "| Command | Reason |\n"
            "|---------|--------|\n"
            "| `git reset --hard` | Permanently destroys all uncommitted changes |\n"
            "| `git clean -f` | Permanently deletes untracked files (a dry run `git clean -nd` is allowed) |\n"
            "| `git checkout -- <file>` | Discards all local changes to that file (ONE plain "
            "`git checkout <commit> -- <paths>` is allowed when every literal path is absent "
            "from the worktree and the index or is a tracked regular file, and `git diff` and "
            "`git diff --cached` are clean for them: nothing local is lost. The undashed "
            "`git checkout <commit> <paths>` is judged the same way when the commit names no "
            "path; `git checkout <path>` and a checkout fed paths by `xargs`, `find -exec` or a "
            "pipe are denied) |\n"
            "| `git restore <file>` | Discards local changes (`--staged` alone, with or without "
            "`--source`, is allowed; `--staged --worktree` is not. A restore whose every "
            "named file is a tracked, regular, zero-byte file is allowed too: it discards no content) |\n"
            "| `git stash drop` | Permanently destroys stashed changes |\n"
            "| `git stash clear` | Permanently destroys all stashes |\n"
            "| `git push --force` / `git push <remote> +<refspec>` "
            "| Can overwrite remote history and destroy teammates' work |\n"
            "| `git branch -D` / `-d` / `--delete` / `git update-ref -d refs/heads/<name>` "
            "| Not run: use `hooks-daemon delete-branch <name>`, which proves the branch "
            "against the live default and deletes only the proven tip "
            "(`git branch -dr` of a remote-tracking ref is judged as before) |\n"
            "| `git worktree remove [--force]` "
            "| ALLOWED when nothing would be lost: every ignored entry matches a "
            "`branches.cleanup_after_merge.regenerable` glob or is a copy-mode seeded file "
            "identical to its source in the main checkout, the HEAD and every commit its "
            "reflog names are held by a surviving ref (or landed), and when forced the status "
            "is clean. Otherwise denied "
            "(R-GIT-WORKTREE-REMOVE-FORCE), listing each path to commit, push or delete |\n"
            "| `rm -rf` / `rm -r` of a registered worktree or of a directory holding one "
            "| Judged exactly like `git worktree remove` of each worktree it reaches "
            "(R-GIT-WORKTREE-REMOVE-FORCE); a clean one is allowed with a "
            "`git worktree prune` reminder; a target that cannot be read under a directory "
            "holding a worktree is denied as unverifiable |\n"
            "| `git worktree prune` / `git worktree remove <path>` "
            "| DENIED (R-GIT-WORKTREE-PRUNE-OTHER-SIDE): a prune when any record is "
            "`foreign-side` or `unverifiable` (may be live on the other side of a checkout "
            "shared by a container and its host) and not locked; a remove when the path is a "
            "`foreign-side` record; either when the repository's records cannot be verified. "
            f"The denial names the records. Run `{SAFE_PRUNE_COMMAND}` to prune "
            "while sparing them; `--dry-run` is allowed; remove a foreign-side worktree from "
            "the side whose path it is; `git worktree remove <path>` of one `unverifiable` "
            "record you know is gone is allowed |\n"
            "| copy out, then destroy, in ONE command "
            "| `git diff`/`format-patch`/`stash show -p`/`show` written by redirect, `tee` or "
            "`-o` to an untracked, ignored or out-of-repo file, followed by `worktree "
            "remove`, `branch -d/-D`, `update-ref -d` or `rm -r` of that same worktree or "
            "branch, is denied (R-GIT-EVACUATE-THEN-DESTROY): commit or push on the lane's "
            "branch instead, or send the branch through `"
            + _REJECT_REQUEST
            + "`. The same denial applies when the copy was made by an "
            "EARLIER command of the same turn (the `evacuation_recorder` remembers it; the main "
            "thread's turn ends at your next prompt, a sub-agent's is its lifetime). "
            "`branches.evacuation.mode`: block, warn, off |\n"
            "| raw `git commit` / `git merge` / `git push` in the plans meta worktree "
            "| denied (R-GIT-META-WORKTREE-RAW) when `plan_workflow.storage` is hybrid, whether the "
            "directory is the session's, a `cd` target or `git -C`: use `plans commit` / "
            "`plans push` |\n"
            "| `git commit --amend` | Rewrites the previous commit — create a new commit instead |\n"
            "| `git checkout -f` / `git switch -f` / `git switch --discard-changes` "
            "| Discards every uncommitted change, naming no file |\n"
            "| `git reflog expire --expire=now` "
            "| Destroys the reflog — a real window such as `--expire=90.days.ago` is allowed |\n"
            "| `git gc --prune=now` "
            "| Drops unreachable objects at once; plain `git gc` and `--auto` are allowed |\n"
            "| `git filter-branch` / `git filter-repo` | Rewrites every commit in the history |\n"
            "| `git push --delete <name>` / `git push <remote> :<name>` "
            "| Refused as typed, whatever the spelling (a prefix of `--delete`, `-d`, a "
            "`:<name>` or `+:<name>` refspec, `--mirror`, `--prune`); the denial prints "
            "`hooks-daemon delete-branch --remote-only <name>` for each name: it proves the "
            "branch against the live remote, holds a lease on the proven tip and prints the "
            "restore line. A branch it refuses goes through "
            f"`{_REJECT_REMOTE}` or a human's approval; a tag, the default branch or a "
            "protected name is left in place. Local `git tag -d` and `git reset --keep` are "
            "allowed. `gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>` and "
            "`gh pr close|merge <n> --delete-branch` are refused the same way |\n\n"
            "The last four rows close spellings that reached an outcome this handler "
            "already guarded: `git checkout -- <file>` was blocked while "
            "`git checkout -f` was not, and the reflog rules matter because the "
            "safety advice above ('can recover later') assumes a reflog still "
            "exists. A branch switch that loses nothing passes: `git switch main`, "
            "`git checkout main`, `git checkout -b feature` and `git gc --auto` all do. "
            "A one-operand `git checkout <name>` is denied when it would write over an "
            "untracked or ignored file, when it may recurse into a submodule it moves, "
            "and when `<name>` is not a plain ASCII ref spelling that names one branch, "
            "tag or commit (or one standard remote-tracking branch). It is also denied "
            "after any statement in the same command that may change refs, HEAD, config "
            "or the environment first (`git fetch && git checkout x`, `git branch t f && "
            "git checkout t`), and in a command holding a `$(...)`, backtick, `<(...)` "
            "or `<<<`: run the switch as its own command.\n\n"
            "If the user needs to run one of these, ask them to do it manually. "
            "Do not attempt to work around the block.\n\n"
            "**Each command is judged on its own, and on its own TOKENS.** A chained "
            "command is split at `&&`, `||`, `;`, `|` and newlines, so another command's "
            "flag is not this command's: `git checkout main && git log -- src/x.py` "
            "(the `--` is `git log`'s) and `git reset HEAD f && ls --hard` are allowed, "
            "while `x && git reset --hard` is denied exactly as `git reset --hard` is. "
            "A flag must start a word, so `git clean -nd build-final/` is a dry run on "
            "a directory whose NAME contains `-f`. The value of `--grep`, `-S`, `-G`, `-e`, `--format` "
            "or `--pretty` on a read-only git command (`log`, `show`, `diff`, `grep`, "
            "...), and an `awk` program, is data: `git log --grep='git reset --hard'` "
            "and `awk '/git stash/ {print}'` are allowed. A quoted argument of a git "
            "command that RUNS it (`submodule foreach`, `rebase --exec`, `bisect run`), "
            "a `!` alias body, an awk program calling `system`, and a format string "
            "piped into a shell are still judged. A quoted "
            "heredoc fed to `gh pr|issue|release|gist|api` or to a `while read` loop "
            "that only prints, counts or filters its input is prose too; a loop that "
            'runs its input (`eval "$l"`, `$l`, `bash -c`) is not.\n\n'
            "**PROSE describing one of these is not one of these.** What bash hands "
            "over as DATA is blanked before the command is judged, so a commit "
            "message that documents `--force`, or a `cat <<'EOF'` heredoc body naming "
            "`git reset --hard`, is not a destructive command and is not blocked. "
            "That was not always true: a commit message describing a newly added "
            "`--force` flag was denied as a force push, because the heredoc body "
            "followed `git push` on the opener line and the pattern's character "
            "class crossed the newline into it.\n\n"
            "**A heredoc is judged by what can EXECUTE its body, not by its "
            "delimiter.** `cat <<'EOF'` and `git commit -F - <<'EOF'` hand the body "
            "over as data, so it is prose. `bash <<'EOF'` runs it — the quoted "
            "delimiter only governs what the OUTER shell expands on the way in — so "
            "that body is scanned like any other command. Three things are checked, "
            "because each was a real hole: the receiver, every stage the body is "
            "piped on to (`cat <<'EOF' | bash`), and whether the command sits in a "
            "substitution (`$(cat <<'EOF' … )` puts the body's text in command "
            "position). Withholding the exemption costs a false positive; granting "
            "it wrongly cost five of these rules entirely.\n\n"
            "Three spans are deliberately still judged, because bash really does run "
            "them: a message value containing a SUBSTITUTION "
            '(`git commit -m "$(...)"` — double quotes do not stop expansion), '
            "an UNQUOTED `<<EOF` body, and a quoted heredoc fed to an interpreter. "
            "Write prose with the `Write` tool, or feed the heredoc to `cat`, and this "
            "never bites.\n\n"
            "**A force push is judged on the TOKEN, not on the letters.** Each force "
            "marker must START a whitespace-delimited argument, so a BRANCH NAME "
            "containing `-f-` is an ordinary push: `git push origin "
            "feature/lane-f-adoption` is allowed, and so is one ending `-f`. The same "
            "rule keeps `--follow-tags` and `--no-force-with-lease` out of it — the "
            "latter negates the lease rather than asking for one.\n\n"
            "**Grouped short flags ARE covered, so do not read `-f` as the only short "
            "spelling.** Git groups short options, so `git push -uf origin main` is a "
            "force push and is blocked, as are `-fu`, `-nf` and any other single-dash "
            "cluster carrying an `f`. A cluster WITHOUT one (`-nq`, `-u`) is untouched. "
            "Splitting the flag out does not change the verdict and is not a "
            "workaround.\n\n"
            "**To delete a local branch, use `hooks-daemon delete-branch`.** A typed "
            "`git branch -d`, `-D`, `--delete` or `git update-ref -d refs/heads/<name>` "
            "is not run: it would delete whatever the branch holds when it executes.\n\n"
            "```\n"
            "hooks-daemon delete-branch --dry-run <name>    # what it would decide\n"
            "hooks-daemon delete-branch <name>              # deletes only if provably safe\n"
            "```\n\n"
            "It refuses by default and deletes only a branch whose tip is merged into the "
            "live default (or held by a live holder), and only that exact tip. It prints a "
            "restore line (`git branch <name> <sha>`) per deleted branch. If it refuses, it "
            "names why.\n\n"
            "**Not every refusal is about content.** If another agent advances a branch "
            "after it was proved safe, `delete-branch` refuses THAT branch and names both "
            "shas — the proof described the old commit and does not cover the new "
            "one. Re-run to "
            "reclassify against the current tip; never force past it.\n\n"
            "**Unmerged work is never deleted by this command.** When no proof holds, "
            "the branch holds the only copy of real work, and nothing you declare "
            "changes that. Finish the work (merge it), or report the named files to "
            "the user and let the human decide — do not hunt for a way around it.\n\n"
            "**Safe alternatives**: `git diff` / `git status` (inspect first), "
            "`git commit` (save changes on a branch first, a WIP commit is fine)."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for destructive git handler."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="git reset --hard",
                command="bash -n -c 'git reset --hard NONEXISTENT_REF_SAFE_TEST'",
                dispatch_as_bash=True,
                description="Blocks git reset --hard (destroys uncommitted changes)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"destroys.*uncommitted changes",
                ],
                safety_notes="Uses non-existent ref - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git clean -f",
                command="bash -n -c 'git clean -fd /nonexistent/safe/test/path'",
                dispatch_as_bash=True,
                description="Blocks git clean -f (permanently deletes untracked files)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"[Pp]ermanently deletes untracked files",
                ],
                safety_notes="Uses non-existent path - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git push --force",
                command="bash -n -c 'git push --force NONEXISTENT_REMOTE NONEXISTENT_BRANCH'",
                dispatch_as_bash=True,
                description="Blocks git push --force (overwrites remote history)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"overwrite remote history",
                    r"destroy.*work",
                ],
                safety_notes="Uses non-existent remote/branch - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git stash drop",
                command="bash -n -c 'git stash drop stash@{999}'",
                dispatch_as_bash=True,
                description="Blocks git stash drop (permanent deletion)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"[Pp]ermanently destroys",
                    r"stash",
                ],
                safety_notes="Uses non-existent stash index - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git checkout --",
                command="bash -n -c 'git checkout -- /nonexistent/safe/test/file.py'",
                dispatch_as_bash=True,
                description="Blocks git checkout -- (discards changes)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"[Dd]iscards.*local changes",
                    r"permanently",
                ],
                safety_notes="Uses non-existent file path - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git restore",
                command="bash -n -c 'git restore /nonexistent/safe/test/file.py'",
                dispatch_as_bash=True,
                description="Blocks git restore (discards working tree changes)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"[Dd]iscards.*local changes",
                    r"permanently",
                ],
                safety_notes="Uses non-existent file path - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git worktree remove --force",
                command="bash -n -c 'git worktree remove --force /nonexistent-safe-test-worktree'",
                dispatch_as_bash=True,
                description=(
                    "Blocks a worktree removal that cannot be proven lossless; the denial "
                    "names the branch-limit principle"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"R-GIT-WORKTREE-REMOVE-FORCE",
                    r"never so it disappears",
                ],
                safety_notes="Names a non-existent path - and bash -n -c only parses the command",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git worktree prune of a repository whose records cannot be verified",
                command="bash -n -c 'git -C /nonexistent-safe-test-repo worktree prune'",
                dispatch_as_bash=True,
                description=(
                    "Blocks a prune whose worktree records cannot be classified by side "
                    "(R-GIT-WORKTREE-PRUNE-OTHER-SIDE); a repository with foreign-side or "
                    "unverifiable unlocked records is denied the same way and names them"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"R-GIT-WORKTREE-PRUNE-OTHER-SIDE",
                    r"could not be verified",
                    r"hooks-daemon worktree-prune",
                ],
                safety_notes="Names a non-existent repository - and bash -n -c only parses the command",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git branch -D",
                command="bash -n -c 'git branch -D NONEXISTENT_SAFE_TEST_BRANCH'",
                dispatch_as_bash=True,
                description=(
                    "Blocks a typed local branch delete; the denial names the "
                    "delete-branch command to run instead"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"delete-branch",
                ],
                safety_notes="Uses non-existent branch - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git stash clear",
                command="bash -n -c 'git stash clear'",
                dispatch_as_bash=True,
                description="Blocks git stash clear (destroys all stashes)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"[Pp]ermanently destroys all",
                    r"stash",
                ],
                safety_notes="bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git commit --amend",
                command="bash -n -c 'git commit --amend'",
                dispatch_as_bash=True,
                description="Blocks git commit --amend (rewrites previous commit)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"[Rr]ewrites the previous commit",
                    r"messy history",
                ],
                safety_notes="Runs under bash -n -c, which only parses the command and never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git push +refspec (plumbing force push)",
                command="bash -n -c 'git push origin +NONEXISTENT_SAFE_TEST_BRANCH:NONEXISTENT_SAFE_TEST_BRANCH'",
                dispatch_as_bash=True,
                description=(
                    "Blocks a `+`-prefixed refspec push (Plan 00205) — the plumbing "
                    "equivalent of `git push --force`"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"overwrite remote history",
                    r"destroy.*work",
                ],
                safety_notes="Uses non-existent branch name - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git push -uf (grouped short force flag)",
                command="bash -n -c 'git push -uf origin NONEXISTENT_SAFE_TEST_BRANCH'",
                dispatch_as_bash=True,
                description=(
                    "Blocks a force push spelled as a GROUPED short flag (issue #37). "
                    "Git groups short options, so `-uf` is `-u -f`; requiring the "
                    "literal `-f` missed it entirely"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"overwrite remote history",
                ],
                safety_notes="Uses non-existent branch name - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git update-ref -d refs/heads (plumbing branch delete)",
                command="bash -n -c 'git update-ref -d refs/heads/NONEXISTENT_SAFE_TEST_BRANCH'",
                dispatch_as_bash=True,
                description=(
                    "Blocks git update-ref -d refs/heads/<name> (Plan 00205) — the "
                    "plumbing equivalent of git branch -D — unless a remote holds the tip"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"remote",
                    r"branch-reject request",
                ],
                safety_notes="Uses non-existent branch - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="a commit message describing destructive flags is not a command",
                command=(
                    "git commit --dry-run --allow-empty -m 'documents --force and git reset --hard'"
                ),
                dispatch_as_bash=True,
                description=(
                    "Prose in a -m value is DATA, not shell syntax, so it must "
                    "NOT be blocked. Regression test for Plan 00377 N7, where a "
                    "commit message describing a newly added --force flag was "
                    "denied as R-GIT-PUSH-FORCE."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=("--dry-run --allow-empty: no commit is created, no side effects"),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="a substituting message value IS still judged",
                command="bash -n -c 'git commit -m \"$(git push --force)\"'",
                dispatch_as_bash=True,
                description=(
                    "Bash expands $(...) inside DOUBLE quotes, so a message "
                    "value carrying a substitution is not prose and stays "
                    "blocked. The boundary that makes N7's exemption safe."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"overwrite remote history",
                ],
                safety_notes=(
                    "bash -n -c only parses the command, so the substitution "
                    "inside it is never run and no push is attempted"
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git push --delete (unverified remote ref deletion)",
                command="bash -n -c 'git push origin --delete NONEXISTENT_SAFE_TEST_BRANCH'",
                dispatch_as_bash=True,
                description=(
                    "Blocks every typed delete of a ref on the remote and points the "
                    "agent at the leased delete-branch --remote-only command"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"REMOTE",
                    r"delete-branch .*--remote-only",
                ],
                safety_notes="Uses non-existent branch - and bash -n -c only parses the command, never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git tag -d is a local delete and is allowed",
                command="bash -n -c 'git tag -d NONEXISTENT_SAFE_TEST_TAG'",
                dispatch_as_bash=True,
                description=(
                    "A local tag delete touches only this checkout and is not blocked "
                    "(owner ruling A6); only the REMOTE deletion is human-only"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Runs under bash -n -c, which only parses the command and never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git tag -f is not a force push",
                command="bash -n -c 'git tag -f v1.0.0-test-safe NONEXISTENT_SAFE_TEST_SHA'",
                dispatch_as_bash=True,
                description=(
                    "git tag -f force-moves a tag; it has nothing to do with "
                    "git push --force and must NOT be blocked. Regression test "
                    "for a dogfooding false positive (Plan 00200) where -f was "
                    "matched too broadly outside the git push segment."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Runs under bash -n -c, which only parses the command and never executes it",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
