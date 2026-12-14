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
    local_fix_routes,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.branch_cleanup import (
    cleanup_targets,
    preview_paths,
    split_check_failures,
    worktree_blocker_groups,
)
from claude_code_hooks_daemon.core.branch_delete_decision import (
    Scope,
    decide_deletions,
    live_heads,
    never_a_candidate,
    standard_refusals,
    until_merged_reason,
)
from claude_code_hooks_daemon.core.branch_records import agent_remote_copy_refusal, is_agent_branch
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
    patch_held_tips,
    uncontained_tips,
)
from claude_code_hooks_daemon.core.gh_delete_routes import (
    API,
    PR_MERGE,
    PR_STATE_OPEN,
    REPOSITORY_PLACEHOLDER,
    GhDeleteNotCanonical,
    GhDeleteRoute,
    GhDeleteUnreadable,
    PullRequestHead,
    check_canonical_origin,
    gh_delete_routes,
    judged_host,
    names_a_gh_delete,
    pull_request_head,
    remote_for_repository,
    single_command_problem,
)
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.meta_worktree_raw_git import (
    PLANS_COMMIT_COMMAND,
    PLANS_PUSH_COMMAND,
    meta_worktree_raw_git_denial,
)
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.remote_branch_proof import (
    LITERAL_BRANCH_NAME,
    branch_name,
    live_remote_default,
    live_remote_listing,
    named_ref_problem,
    proof_listing_timeout,
    prove_remote_merged,
)
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.core.worktree_side_guard import (
    SAFE_PRUNE_COMMAND,
    missing_registered_record,
    names_worktree_prune_or_remove,
    unverified_denial,
    worktree_side_denial,
)
from claude_code_hooks_daemon.daemon.branch_safety import matches_any_glob
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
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
    AGENT_BRANCH_PREFIX,
    HEADS_PREFIX,
    branch_ref,
    git_deadline,
    run_git,
)
from claude_code_hooks_daemon.utils.git_sync import (
    resolve_default_branch,
    resolve_remote_default_branch,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhRunner, make_gh_runner
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.path_predicates import path_exists, path_is_dir, path_is_file
from claude_code_hooks_daemon.utils.regenerable_paths import NEVER_REGENERABLE, is_regenerable
from claude_code_hooks_daemon.utils.shell_segmentation import (
    blank_leading_cd_operand,
    command_word,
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
    r"(?:(?<!\S)--force(?:-with-lease)?\b"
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
    re.escape(flag) for flag in (_DELETE_LONG, *_REF_DROPPING_LONG_FLAGS)
)
_GIT_PUSH_DELETE_PATTERN = (
    rf"{_GIT_INVOCATION}push\b[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
    rf"(?:(?<!\S)(?:{_PUSH_DELETE_LONG_ALTERNATIVES})(?!\S)"
    rf"|(?<!\S)-(?!-)[A-Za-z0-9]*{_DELETE_LETTER}[A-Za-z0-9]*(?!\S)"
    r"|(?<!\S):[^\s:]\S*)"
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
        rf"(?=[^{_SUBCOMMAND_SEPARATOR_CHARS}]*(?<!\S)(?:--delete|-[A-Za-z]*d[A-Za-z]*)(?!\S))"
        rf"(?=[^{_SUBCOMMAND_SEPARATOR_CHARS}]*(?<!\S)(?:--force|-[A-Za-z]*f[A-Za-z]*)(?!\S))",
        "git branch -d --force force-deletes a branch without checking if it has been "
        "merged — the same delete as git branch -D",
    ),
    # A plain `git branch -d`/`--delete` is judged only for an UNMERGED agent branch that
    # has a remote copy: deleting just the local branch leaves that copy with no record
    # (Plan 00665 A3). Every other plain delete is allowed.
    (
        rf"{_GIT_INVOCATION}branch(?=[ \t])"
        rf"(?=[^{_SUBCOMMAND_SEPARATOR_CHARS}]*(?<!\S)(?:--delete|-[A-Za-z]*d[A-Za-z]*)(?!\S))",
        "git branch -d of an unmerged agent branch that has a remote copy leaves that copy "
        "with no record",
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
    (
        rf"{_GIT_INVOCATION}checkout[ \t]+[^{_SUBCOMMAND_SEPARATOR_CHARS}]*?"
        rf"(?:{_long_option('force')}|(?<!\S)-(?!-)[A-Za-z0-9]*f[A-Za-z0-9]*\b)",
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
        r"|(?<!\S)-(?!-)[A-Za-z0-9]*f[A-Za-z0-9]*\b)",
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
        "modified and untracked files and any commit only its HEAD holds",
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
    "  - git stash        (save changes, can recover later)\n"
    "  - git diff         (review changes first)\n"
    "  - git status       (see what would be affected)\n"
    "  - git commit       (save changes permanently first)\n\n"
    "The LLM is NOT ALLOWED to run destructive git commands. Ask the user to do it."
)


def _verbose_content(why: str) -> str:
    """Build the full first-fire teaching content for a rule from its "why"."""
    return f"{why}.\n\n{_SAFE_ALTERNATIVES_BLOCK}"


# A forced branch delete cannot lose a commit a remote-tracking ref already
# reaches, so clearing up such a branch needs no human. The teaching for that
# rule therefore says how to get there, not that the LLM may not.
_BRANCH_DELETE_VERBOSE: Final[str] = (
    "A forced branch delete skips git's merge check, so a branch whose tip no other ref "
    "holds would lose its commits with no recovery.\n\n"
    "It is ALLOWED when every named branch's tip is reachable from a ref that survives the "
    "command: another local branch, a tag or a remote-tracking ref (refs the same command "
    "deletes do not count), judged in the repository the command runs in (`git -C <dir>` "
    "and a `cd` in the same command are honoured). Anything the check cannot establish is "
    "denied. With `branches.force_removal.mode: off` only remote-tracking refs count.\n\n"
    "To proceed: merge each branch named below into its target branch, or file the "
    f"no-value vote for it (`{_REJECT_REQUEST}`), then retry. Nothing is "
    "published: no remote receives a branch it does not hold. `git branch -d` (lowercase) remains the "
    "merge-checked delete."
)
_WORKTREE_REMOVE_VERBOSE: Final[str] = (
    "`git worktree remove` deletes the worktree directory. Even without `--force` git "
    "deletes its IGNORED files (scratch notes, reports, patches), and `--force` also "
    "deletes modified and untracked files. Forced or not, a clean worktree on a detached "
    "HEAD is removed too, and any commit that only that HEAD holds is orphaned.\n\n"
    "It is ALLOWED when nothing would be lost: `git status --porcelain` is empty (forced "
    "form), every ignored entry matches a `branches.cleanup_after_merge.regenerable` glob "
    "(`untracked/scratch/` never does) or is a `worktree_create` copy-mode seeded file "
    "byte-identical to its source in the main checkout (a copy that differs, or whose "
    "source is gone, blocks and is named as differing from its source), and the HEAD is held by a branch, tag "
    "or remote-tracking ref the same command does not delete.\n\n"
    "To proceed: commit or push the work on the lane's branch, move each listed path to a "
    "tracked home, or delete it deliberately, then retry. Ask a human if none of those fits."
)
# A remote ref deletion removes the ref from the SHARED repository, where this
# checkout's reflog cannot bring it back and other people may be working from it.
# Owner ruling A6: a human runs it; ruling D11 (niggle N362) carves out ONE lossless case --
# a branch whose remote tip is already merged into the default branch. Tags stay human-only.
_PUSH_DELETE_VERBOSE: Final[str] = (
    "This command deletes a branch or tag on the REMOTE repository. Other people and other "
    "machines share that ref, and nothing in this checkout (reflog included) restores it.\n\n"
    "It is ALLOWED when every named branch's remote-tracking ref is already merged into the "
    "REMOTE default branch (`refs/remotes/<remote>/<default>`, never the local branch, whose "
    "commits may be unpushed) or an integration line's remote-tracking ref "
    "(`branches.integration_lines`; one `git for-each-ref --merged` per target), or a commit "
    "on the remote default's first-parent history holds the branch's net change (a squash "
    "merge or a renamed pull request), or its patches are all in the remote default "
    "(`git cherry`) AND every path it changes is held at its exact bytes by some commit there "
    "(cherry-picks interleaved with other edits), AND `git ls-remote` shows the remote's live "
    "tips of the branch and of the ref that proved it equal to the tracking refs (a stale "
    "tracking ref is denied: run `git fetch` and retry), judged in the repository the command "
    "runs in; nothing is lost then. With `branches.default: auto` the remote default is read "
    "from `refs/remotes/<remote>/HEAD` only. An integration line itself is "
    "judged against the DEFAULT branch only (merged into another line does not count). "
    "Tags, the default branch, an exempt or protected name (`branches.exempt`, "
    "`branches.protected_names`), an unmerged branch (an integration line not yet merged "
    "into the default branch included) and anything the check cannot establish are "
    "denied.\n\n"
    "An unmerged verdict is judged from remote-tracking refs as of the last fetch, and the guard "
    "never fetches. A branch merged on the remote since then is still denied, but the denial "
    "says so when `git ls-remote` shows the remote default differs from "
    "`refs/remotes/<remote>/<default>` (or is gone), and says the result rests on the last "
    "fetch when that live check cannot run: run `git fetch <remote>` and retry before anything "
    "else.\n\n"
    "Otherwise do not run it, and do not look for another spelling of it. A branch holding "
    f"content found nowhere else goes through `{_REJECT_REMOTE}` (an independent reviewer's "
    "verdict), or, when another remote branch holds its tip, `delete-branch --remote-only "
    "<name> --approval <id> --approval-team <team>` (a declared human's approval); a tag, the "
    "default branch or a protected name is left in place.\n\n"
    "The same proof governs `gh api -X DELETE .../git/refs/heads/<name>` and `gh pr "
    "close|merge --delete-branch`. A merge's own `--delete-branch` is the one exception: "
    "it is allowed when the pull request lands on the remote's live default branch or an "
    "integration line, because a squash or rebase merge lands the content in the base, "
    "not by ancestry.\n\n"
    "Local clean-up is not affected: `git tag -d <tag>` and `git branch -d <name>` only touch "
    "this checkout and are allowed."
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
    unknown: list[str]
    names: list[str]


def _scan_branch_arguments(run: GitInvocation) -> _BranchArguments:
    """Read the delete and force flags, unknown flags and operands of ``git branch``."""
    delete = force = False
    unknown: list[str] = []
    names: list[str] = []
    options_ended = False
    for argument in run.arguments:
        if options_ended or not argument.startswith("-"):
            names.append(argument)
        elif argument == _OPTIONS_END:
            options_ended = True
        elif argument.startswith("--"):
            delete = delete or argument == _DELETE_LONG
            force = force or argument == "--force"
            if argument not in _BRANCH_LONG_FLAGS:
                unknown.append(argument)
        else:
            letters = set(argument[1:])
            delete = delete or bool(letters & {_DELETE_LETTER, "D"})
            force = force or bool(letters & {"f", "D"})
            if not letters <= _BRANCH_FLAG_LETTERS:
                unknown.append(argument)
    return _BranchArguments(delete=delete, force=force, unknown=unknown, names=names)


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

    A delete carrying a flag this reading does not know (``-r``) names no branch here: it
    is not judged, as it never was before the remote-copy rule.
    """
    deletions: list[tuple[GitInvocation, list[str]]] = []
    for run in git_invocations(command):
        if run.subcommand != _BRANCH:
            continue
        scanned = _scan_branch_arguments(run)
        if scanned.delete and not scanned.force:
            deletions.append((run, [] if scanned.unknown else scanned.names))
    return deletions


def _update_ref_branch_names(run: GitInvocation) -> list[str] | None:
    """The branches ``git update-ref -d`` deletes, or None when ``run`` deletes none."""
    if "-d" not in run.arguments:
        return None
    if "--stdin" in run.arguments:
        raise _Unverifiable("`--stdin` names its refs where this handler cannot read them")
    return [
        argument.removeprefix(HEADS_PREFIX)
        for argument in run.arguments
        if argument.startswith(HEADS_PREFIX)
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


class _ForceRemovalJudge:
    """Judges every forced branch delete and worktree removal in one command as a whole."""

    def __init__(self, cwd: Path, branches: BranchesConfig) -> None:
        self._cwd = cwd
        self._branches = branches
        self._judge_worktrees = branches.force_removal.mode != _MODE_OFF
        self._namespaces = ALL_HOLDERS if self._judge_worktrees else REMOTE_HOLDERS
        self._held: dict[str, list[_HeldTip]] = {}
        self._excluded: dict[str, set[str]] = {}
        self._unheld: list[_HeldTip] = []
        self._worktree_losses: list[str] = []
        self._agent_losses: list[str] = []
        #: True when the verdict is only a plain `-d` of unmerged agent branches with a remote copy.
        self.agent_copy_only = False
        self._command = ""
        self._deletable: list[str] = []
        self._chained_rm: list[str] = []
        #: repository -> (a directory in it, forced-deleted branch name -> fix advice).
        self._branch_deletes: dict[str, tuple[Path, dict[str, str]]] = {}
        self._branch_losses: list[str] = []
        #: Plain ``-d`` names a keep rule refuses (ledger, protected, unmerged release line).
        self._keep_losses: list[str] = []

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

    def _merged_into_protected_line(self, directory: Path, tip: str) -> bool:
        """Whether ``tip`` is an ancestor of a protected line, from local refs only.

        Anything unreadable counts as not merged.
        """
        try:
            default = resolve_default_branch(self._branches, directory)
            if default is None:
                return False
            targets = cleanup_targets(directory, self._branches, default)
        except RuntimeError:
            return False
        return any(
            run_git(
                directory,
                "merge-base",
                "--is-ancestor",
                tip,
                target,
                timeout=Timeout.GIT_CONTEXT,
            ).returncode
            == 0
            for target in targets
        )

    def _add_remote_copy_loss(self, directory: Path, name: str) -> None:
        """Record a loss when ``name`` is an unmerged agent branch with a remote copy."""
        try:
            agent = is_agent_branch(directory, name)
        except RuntimeError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"the creator record of {name} is unreadable, so it is judged as an "
                "agent branch (an unproven branch is never deleted)",
            )
            agent = True
        if not agent:
            return
        tip = _commit_of(directory, branch_ref(name))
        if tip is None or self._merged_into_protected_line(directory, tip):
            return
        refusal = agent_remote_copy_refusal(directory, name)
        if refusal is not None:
            self._agent_losses.append(refusal)

    def _add_plain_deletions(self, deletions: list[tuple[GitInvocation, list[str]]]) -> None:
        """Judge plain ``git branch -d`` names: only the remote-copy rule applies to them."""
        for run, names in deletions:
            literal = [name for name in names if _LITERAL_BRANCH_NAME.fullmatch(name)]
            try:
                directory = self._place(run)
            except _Unverifiable:
                if any(name.startswith(AGENT_BRANCH_PREFIX) for name in literal):
                    raise
                continue
            for name in literal:
                self._add_remote_copy_loss(directory, name)
                self._add_keep_rule_loss(directory, name)

    def _add_keep_rule_loss(self, directory: Path, name: str) -> None:
        """Record a loss when a keep rule of the one delete decision refuses ``name``.

        Git's own check (merged into HEAD) still applies after this. The rules are the
        decision's: protected or exempt names, the active-wip ledger, and a release or
        integration line the default does not yet hold.
        """
        try:
            default = resolve_default_branch(self._branches, directory)
        except RuntimeError:
            default = None
        if default is None:
            self._keep_losses.append(
                f"`{name}` could not be judged: the default branch could not be determined"
            )
            return
        never = never_a_candidate(name, self._branches, default)
        if never is not None:
            self._keep_losses.append(f"`{name}` {never}")
            return
        ledger = standard_refusals(directory, remote=self._branches.remote)[0](name)
        if ledger is not None:
            self._keep_losses.append(f"`{name}`: {ledger}")
            return
        if until_merged_reason(name, self._branches) is None:
            return
        decision = decide_deletions(
            directory,
            self._branches,
            default,
            [name],
            scope=Scope.LOCAL,
            live_tips=None,
        ).get(name)
        if decision is None or not decision.allowed:
            self._keep_losses.append(
                f"`{name}` {(decision.refusal if decision else None) or 'is not proven merged'}"
            )

    def _add_deletions(self, deletions: list[tuple[GitInvocation, list[str]]]) -> None:
        for run, names in deletions:
            directory = self._place(run)
            if not names:
                raise _Unverifiable("it names no branch")
            for name in names:
                if not _LITERAL_BRANCH_NAME.fullmatch(name):
                    raise _Unverifiable(f"`{name}` is not a literal branch name")
                self._add_remote_copy_loss(directory, name)
                repository = _common_dir(directory)
                if repository is not None:
                    self._excluded.setdefault(repository, set()).add(branch_ref(name))
                advice = local_fix_routes(
                    name,
                    None,
                    daemon_cli_command_for_docs(
                        "branch-reject", "request", shlex.quote(name), REASONS_ARGUMENT
                    ),
                )
                self._branch_deletes.setdefault(repository or str(directory), (directory, {}))[1][
                    name
                ] = advice

    def _decide_branches(self) -> None:
        """Judge every forced branch delete of one repository as ONE batch (local scope).

        The same decision ``delete-branch`` makes: a branch goes only when the remote
        default or a live, up-to-date holder contains it, no other name of the batch is
        the holder, and no keep rule (the active-wip ledger) refuses it.
        """
        for directory, advice in self._branch_deletes.values():
            names = sorted(advice)
            try:
                default = resolve_default_branch(self._branches, directory)
            except RuntimeError:
                default = None
            if default is None:
                reason = "the default branch could not be determined"
                self._branch_losses.extend(f"`{n}` ({advice[n]}) {reason}" for n in names)
                continue
            live = live_heads(directory, self._branches.remote, timeout=proof_listing_timeout())
            decisions = decide_deletions(
                directory,
                self._branches,
                default,
                names,
                scope=Scope.LOCAL,
                live_tips=live,
                refusals=standard_refusals(directory, remote=self._branches.remote),
            )
            self._branch_losses.extend(
                f"`{n}` ({advice[n]}) {decisions[n].refusal or 'is not proven merged'}"
                for n in names
                if not decisions[n].allowed
            )

    def _add_removal(self, removal: _WorktreeRemoval) -> None:
        directory = self._place(removal.run)
        path = directory / Path(removal.path).expanduser()
        if not path_is_dir(path, unreadable_means=False):
            try:
                missing = missing_registered_record(directory, removal.path)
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
                    advice=f"hold it with a tag: `git -C {directory} tag <name> "
                    f"{missing.record.head}`, then push the tag",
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
                f"{preview_paths(lost)}"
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
                advice=f"hold it with a tag: `git -C {path} tag <name>`, then push the tag",
            )
        )

    def _prove(self) -> None:
        """Move every held tip no surviving ref contains onto ``_unheld``."""
        for repository, held in self._held.items():
            excluded = self._excluded.get(repository, set())
            tips = [h.tip for h in held if h.tip is not None]
            try:
                stranded = uncontained_tips(held[0].directory, tips, excluded, self._namespaces)
                # A worktree HEAD whose patch a surviving ref holds loses nothing (N752).
                head_tips = [
                    h.tip
                    for h in held
                    if h.tip in stranded and h.rule_id == RuleID.GIT_WORKTREE_REMOVE_FORCE
                ]
                patch_held = patch_held_tips(
                    held[0].directory, head_tips, excluded, self._namespaces
                )
            except ContainmentUnknown as exc:
                labels = ", ".join(h.label for h in held)
                raise _Unverifiable(f"what holds {labels} could not be read ({exc})") from exc
            # Per entry, not per hash: a branch delete sharing the HEAD's tip keeps its own proof.
            self._unheld.extend(
                h
                for h in held
                if h.tip in stranded
                and not (h.rule_id == RuleID.GIT_WORKTREE_REMOVE_FORCE and h.tip in patch_held)
            )

    def _describe(self, held: _HeldTip) -> str:
        if held.tip is None:
            return f"{held.label} (its tip could not be read)"
        repository = _common_dir(held.directory) or ""
        count = lost_commit_count(
            held.directory, held.tip, self._excluded.get(repository, set()), self._namespaces
        )
        return f"{held.label} ({held.advice}) would lose {_lost_phrase(count)}"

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
        self._add_deletions(deletions)
        self._add_plain_deletions(plain)
        for removal in removals:
            self._add_removal(removal)
        self._decide_branches()
        self._prove()
        losses = [
            *self._worktree_losses,
            *self._agent_losses,
            *self._branch_losses,
            *self._keep_losses,
            *(self._describe(h) for h in self._unheld),
        ]
        if not losses:
            return None
        if (
            not deletions
            and not removals
            and len(losses) == len(self._agent_losses) + len(self._keep_losses)
        ):
            # A plain `-d` the merge check would let through: the forced-delete wording
            # does not describe it.
            self.agent_copy_only = True
            parts: list[str] = []
            if self._agent_losses:
                parts.append(
                    "an unmerged agent branch whose remote copy would be left with no "
                    "record: " + "; ".join(self._agent_losses)
                )
            if self._keep_losses:
                parts.append("a branch a keep rule refuses: " + "; ".join(self._keep_losses))
            return RuleID.GIT_BRANCH_FORCE_DELETE, _with_principle(
                "Not removed: " + " | ".join(parts)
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
            + ". Merge each branch or file its no-value vote, commit or "
            "move each path, then retry." + self._delete_first_advice()
        )
        return rule_id, _with_principle(note)


class _RemovalVerdict(NamedTuple):
    """A denying removal verdict: the rule, the reason, and whether the plain-delete text applies."""

    rule_id: str
    note: str
    agent_copy_only: bool = False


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
        verdict = judge.judge(command)
    except _Unverifiable as exc:
        return _RemovalVerdict(fallback_rule, _with_principle(_unverified(str(exc))))
    if verdict is None:
        return None
    return _RemovalVerdict(verdict[0], verdict[1], judge.agent_copy_only)


def _only_non_agent_plain_deletes(command: str) -> bool:
    """Whether ``command``'s only branch deletes are plain ``-d`` of literal non-agent names.

    Such a command is outside the remote-copy rule until a repository read says a name has
    a creator record, so it keeps its earlier verdict when no repository can be read.
    """
    try:
        if _deleted_branches(command):
            return False
    except _Unverifiable:
        return False
    names = [name for _, listed in _plain_deleted_branches(command) for name in listed]
    return bool(names) and not any(name.startswith(AGENT_BRANCH_PREFIX) for name in names)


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
    loss = _checkout_command_loss(command, cwd, generated)
    if loss is None:
        return None
    return RuleID.GIT_CHECKOUT_DISCARD, _with_principle(
        f"Not restored: {loss}. Only a command that is ONE plain "
        "`git checkout <commit> -- <paths>` (or `git checkout <commit> <paths>`, when the "
        "commit names no path) is allowed, and only when every literal path is "
        "absent from the working tree and the index or is a tracked regular file, and "
        "`git diff` and `git diff --cached` are both clean for them, since that discards "
        "nothing local. `git checkout -- <paths>` (no commit) is allowed only when every path "
        "is a tracked regular file matching the project's `generated_paths` option. Paths supplied by `xargs`, `find -exec` or a pipe are never judged. "
        "`git show <commit>:<path>` reads a file without writing it."
    )


def _checkout_command_loss(command: str, cwd: Path, generated: Sequence[str] = ()) -> str | None:
    """Why ``command`` as a whole may lose content, or None when it provably loses none.

    It must be exactly one simple command: any other statement in a chain (``&&``,
    ``;``, ``||``, a newline, a pipe) could change or recreate a path between this
    reading and the checkout, so only a lone checkout is judged.
    """
    steps = simple_commands(command)
    if len(steps) != 1:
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


def _stale_readings(steps: list[SimpleCommand], *, hidden: bool) -> dict[int, bool]:
    """For each step of one parse (keyed by ``id``), whether a switch there would be read
    against state another statement may change first.

    ``hidden``: the command text holds a command or process substitution or a here-string.
    A statement inside one stays a single word of the step around it, or is lost by the
    parse (``cat <(git branch t f)``), so it cannot be classified, and every switch is stale
    (fifth review). Otherwise a switch is stale after any statement that may change state.
    When the command runs anything at the same time (``&``, a pipe), the flattened steps no
    longer say which statements share a compound (``( ...; git checkout x ) & git branch
    x f``), so then any OTHER statement that may change state makes it stale. Under
    ``_ANY_STATEMENT``: the answer for a run found only by re-parsing a segment, whose
    place in the order is not known.
    """
    changes = [_may_change_what_a_switch_reads(step) for step in steps]
    concurrent = any(step.operator in _CONCURRENT_OPERATORS for step in steps)
    changed_after = [False] * (len(steps) + 1)
    for index in range(len(steps) - 1, -1, -1):
        changed_after[index] = changed_after[index + 1] or changes[index]
    stale: dict[int, bool] = {_ANY_STATEMENT: hidden or any(changes)}
    changed_before = False
    for index, step in enumerate(steps):
        beside = concurrent and changed_after[index + 1]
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
            delete = delete or argument == _DELETE_LONG
            if argument not in _PUSH_LONG_FLAGS:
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
            spec[1:]
            for spec in refspecs
            if spec.startswith(_REFSPEC_SEPARATOR) and len(spec) > len(_REFSPEC_SEPARATOR)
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
            if word.startswith("-") and not word.startswith("--") and _DELETE_LETTER in word:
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


#: The one spelling of a remote branch delete the guard allows.
_CANONICAL_PUSH_DELETE: Final[str] = "git push <remote> --delete <branch>"


def _require_canonical_push(command: str, runs: Sequence[GitInvocation]) -> None:
    """Refuse a remote delete that is not exactly one plain ``git push`` command.

    Configuration or environment supplied on the command line (``-c``, ``--config-env``,
    ``--git-dir``, any ``GIT_*`` or other assignment, a wrapper) can change where the push
    goes without the proof reading it, and a chain or redirect can hide a second command.
    So the whole command must be the canonical form, with nothing before ``push``.

    Raises:
        _Unverifiable: When the command is anything else, naming the canonical form.
    """
    problem = single_command_problem(command, _GIT_WORD)
    if problem is None and any(run.global_options or run.assignments for run in runs):
        problem = "an option or assignment stands before `push`"
    if problem is not None:
        raise _Unverifiable(
            f"{problem}; a remote delete is allowed only as exactly `{_CANONICAL_PUSH_DELETE}` "
            "(or `-d`, or `git push <remote> :<branch>`), with nothing between `git` and `push`"
        )


def _gh_runner_in(directory: Path) -> GhRunner:
    """The real ``gh`` runner, run in ``directory``."""
    return make_gh_runner(cwd=directory)


@dataclass(frozen=True)
class _RemoteDeletion:
    """One remote-branch delete a command makes, whichever route it takes.

    ``lands_on`` is set for ``gh pr merge --delete-branch``: the branch the pull
    request's own merge puts its head into, which is what makes that head merged by
    the time it is deleted.
    """

    directory: Path
    remote: str
    refs: list[str]
    lands_on: str | None = None
    #: With ``lands_on``: the commit the pull request's head is at, which the remote
    #: branch must still be at for the merge's own delete to take only that head.
    head_oid: str | None = None
    #: Why the local branch of the same name, which ``gh pr ... --delete-branch`` deletes
    #: too, may not go: it holds commits the pull request's head does not.
    local_problem: str | None = None


_COMMIT_ID: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


def _local_head_problem(directory: Path, head: PullRequestHead) -> str | None:
    """Why the local branch named like the pull request's head cannot be deleted with it.

    ``gh pr close|merge --delete-branch`` removes the local branch as well. It may go when
    it is absent or every commit on it is on the pull request's head; any commit beyond
    that would be lost, and a doubt counts as a refusal. This is the narrow check, not
    the full local safety proof.
    """
    name = head.branch
    if not LITERAL_BRANCH_NAME.fullmatch(name):
        return None  # the named-ref check refuses the branch itself
    ref = f"{HEADS_PREFIX}{name}"
    exists = run_git(directory, "rev-parse", "--verify", "--quiet", ref)
    if exists.returncode == 1:
        return None
    where = f"the local branch `{name}`, which `--delete-branch` deletes too"
    if exists.returncode != 0:
        return f"{where}, could not be read"
    if not _COMMIT_ID.fullmatch(head.oid):
        return f"{where}, cannot be compared with the pull request's head `{head.oid}`"
    contained = run_git(directory, "merge-base", "--is-ancestor", ref, head.oid)
    if contained.returncode == 0:
        return None
    if contained.returncode == 1:
        return f"{where}, holds commits the pull request's head does not"
    return f"{where}, could not be compared with the pull request's head"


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
    # Only a pull request still open is merged by this very command; any other state
    # (or one that could not be read) leaves the head to the ordinary remote proof.
    merges_now = route.kind == PR_MERGE and head.state == PR_STATE_OPEN
    return _RemoteDeletion(
        directory,
        target.remote,
        [head.branch],
        lands_on=head.base if merges_now else None,
        head_oid=head.oid if merges_now else None,
        local_problem=_local_head_problem(directory, head),
    )


def _gh_word_index(words: Sequence[str]) -> int:
    """The index of the first ``gh`` word (the route was found, so there is one)."""
    return next(index for index, word in enumerate(words) if word.rsplit("/", 1)[-1] == "gh")


def _merge_lands_the_head(base: str, name: str, default: str, branches: BranchesConfig) -> bool:
    """Whether a pull request merged into ``base`` puts branch ``name`` into a proof target.

    The default branch and an integration line are the places the merged proof counts.
    An integration line's own head is still judged by the proof: it is merged into the
    default branch or it is not.
    """
    if matches_any_glob(name, branches.integration_lines):
        return False
    return base == default or matches_any_glob(base, branches.integration_lines)


#: The seconds of the guard's chain deadline its remote reads may use between them.
_REMOTE_READ_BUDGET: Final[float] = float(
    Timeout.CHAIN_DEADLINE_DEFAULT - Timeout.CHAIN_DEADLINE_HANDLER_MARGIN_SECONDS
)
_MATCH_HEAD_HINT: Final[str] = (
    "`gh pr merge --match-head-commit <head commit>` makes the merge itself refuse when the "
    "head has moved"
)


def _remote_tip_check(
    directory: Path, remote: str, name: str, oid: str | None, started: float
) -> str | None:
    """Why ``remote``'s live branch ``name`` is not at commit ``oid`` (None: it is).

    The read shares the guard's remote budget (``started`` is when its first remote read
    began). A tip that cannot be read in time, or that differs from ``oid``, is a
    refusal: the caller asks the remote nothing further.
    """
    remaining = _remote_budget_left(started)
    problem = f"the live tip of `{name}` on {remote} could not be read"
    if oid is None or remaining <= 0:
        return f"{problem} within the time the check has"
    tips, failures = live_remote_listing(
        directory, remote, [name], timeout=min(proof_listing_timeout(), remaining)
    )
    if failures:
        return f"{problem} ({'; '.join(failures)})"
    if tips.get(name) != oid:
        return (
            f"the remote branch has moved past the pull request head (`{name}` on {remote} is "
            f"not at `{oid}`); view the pull request again, or merge with "
            "`--match-head-commit <head commit>`"
        )
    return None


def _remote_budget_left(started: float) -> float:
    """Seconds of the guard's shared remote budget not yet spent since ``started``."""
    return _REMOTE_READ_BUDGET - (time.monotonic() - started)


def _judged_repository(cwd: Path, branches: BranchesConfig) -> tuple[str, str | None]:
    """``(owner/name, host)`` of the remote the guard judges against.

    The placeholder and None name them when the remote cannot be read.
    """
    try:
        target = remote_for_repository(cwd, None, branches.remote)
    except GhDeleteUnreadable:
        return REPOSITORY_PLACEHOLDER, None
    return f"{target.owner}/{target.name}", judged_host(target) or None


def _merges_a_pull_request(routes: Sequence[GhDeleteRoute]) -> bool:
    """Whether any of ``routes`` is a ``gh pr merge``."""
    return any(route.kind == PR_MERGE for route in routes)


def _remote_delete_note(
    command: str,
    cwd: Path,
    branches: BranchesConfig,
    gh_runner_factory: Callable[[Path], GhRunner] = _gh_runner_in,
) -> str | None:
    """None when every remote ref ``command`` deletes is merged, else why not."""
    if _SUBSTITUTION.search(command):
        return _unverified("a command or process substitution can run a delete this reading misses")
    pushes: list[tuple[GitInvocation, str, list[str]]] = []
    try:
        for run in git_invocations(command):
            targets = _remote_delete_targets(run) if run.subcommand == _PUSH else None
            if targets is not None:
                pushes.append((run, *targets))
        if pushes:
            _require_canonical_push(command, [run for run, _, _ in pushes])
        gh_routes = gh_delete_routes(command, cwd)
        deletions = [
            _RemoteDeletion(_placed_directory(run, cwd), remote, refs)
            for run, remote, refs in pushes
        ]
        deletions.extend(
            _gh_deletion(route, cwd, branches, gh_runner_factory) for route in gh_routes
        )
    except _Unverifiable as exc:
        return _unverified(str(exc))
    except GhDeleteNotCanonical as exc:
        return _unverified(exc.message(*_judged_repository(cwd, branches)))
    except GhDeleteUnreadable as exc:
        return _unverified(str(exc))
    if not deletions:
        return _unverified("no `git push --delete` / `git push <remote> :<name>` could be read")
    problems: list[str] = []
    # Every branch ANY delete in this command makes: none may vouch for another's content.
    batch = {branch_name(ref) for deletion in deletions for ref in deletion.refs}
    started = time.monotonic()
    for deletion in deletions:
        directory, remote = deletion.directory, deletion.remote
        if deletion.local_problem is not None:
            problems.append(deletion.local_problem)
        default = resolve_remote_default_branch(branches, directory, remote=remote)
        if default is None:
            return _unverified(
                f"the remote's default branch could not be determined (no "
                f"`refs/remotes/{remote}/HEAD`; run `git remote set-head "
                f"{remote} --auto`, or set `branches.default`)"
            )
        if deletion.lands_on is not None:
            # A merge's own delete skips the ancestry proof, so where it lands is judged
            # against the remote's LIVE default, never the clone's cached one.
            live, why = live_remote_default(directory, remote, budget=_remote_budget_left(started))
            if live is None:
                problems.append(
                    f"where the pull request lands could not be judged: {remote}'s default "
                    f"branch could not be read live ({why or 'unknown'})"
                )
                continue
            default = live
        judged: list[str] = []
        keep_rules = standard_refusals(directory, remote=remote)
        for ref in deletion.refs:
            problem = named_ref_problem(remote, ref, default, branches)
            if problem is not None:
                problems.append(problem)
                continue
            kept = next(
                (
                    kept_why
                    for rule in keep_rules
                    if (kept_why := rule(branch_name(ref))) is not None
                ),
                None,
            )
            if kept is not None:
                problems.append(kept)
                continue
            if deletion.lands_on is not None and _merge_lands_the_head(
                deletion.lands_on, branch_name(ref), default, branches
            ):
                tip_problem = _remote_tip_check(
                    directory, remote, branch_name(ref), deletion.head_oid, started
                )
                if tip_problem is not None:
                    problems.append(tip_problem)
                continue
            if branch_name(ref) not in judged:
                judged.append(branch_name(ref))
        if judged:
            # The same proof `branch-sweep --clean --remote` uses (Plan 00571).
            proof = prove_remote_merged(
                directory,
                remote,
                judged,
                default,
                branches,
                also_deleting=batch,
                remote_budget=_remote_budget_left(started),
            )
            problems.extend(proof.problems.values())
    if not problems:
        return None
    if gh_routes:
        return (
            "Not deleted: " + "; ".join(problems) + ". A remote branch that is already merged "
            "into the default branch or an integration line may be deleted by an agent, "
            "whichever way the delete is made; a branch that is not merged goes through "
            f"`{_REJECT_REMOTE}` (an independent reviewer's verdict) or a human's approval. "
            "The default branch, an exempt or protected name and any tag are left in place "
            "(after a `git fetch` and a retry, where the reason above names a stale fetch)."
            + (f" For a merge: {_MATCH_HEAD_HINT}." if _merges_a_pull_request(gh_routes) else "")
        )
    return (
        "Not deleted: " + "; ".join(problems) + ". A remote branch that is already merged into "
        "the default branch or an integration line, or whose every added or changed file "
        "already has the same content at the same path on the default or an integration line, "
        "may be deleted by an agent (`delete-branch --remote-only <name>` is the leased route: "
        "it holds a lease on the proven tip and prints the restore line); a branch holding content found nowhere else, an "
        "integration line not yet merged into the default, the default, an exempt "
        "or protected name (or any tag) is left in place; a branch holding "
        f"content found nowhere else goes through `{_REJECT_REMOTE}` "
        "(after a `git fetch` and a retry, where the reason above names a stale fetch)."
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
        "`git branch -D` / `git update-ref -d refs/heads/<name>` of a branch no remote holds",
        "Force-deletes a branch without a merge check; a tip on no remote loses its commits",
        "Merge the branch into its target branch, or file the no-value vote "
        f"(`{_REJECT_REQUEST}`), and retry; a branch a remote holds is deleted freely",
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
        "Commit or stash first; ask the user if the discard is genuinely wanted",
    ),
    (
        RuleID.GIT_SWITCH_FORCE,
        "`git switch -f` / `git switch --discard-changes`",
        "Discards every uncommitted change — the `switch` spelling of `checkout -f`",
        "Commit or stash first; `git switch <branch>` alone is never blocked",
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
        "`git push --delete <name>` / `git push <remote> :<name>` of a branch not merged "
        "into the default branch, or of a tag, and the same delete through `gh api -X DELETE "
        ".../git/refs/heads/<name>` or `gh pr close|merge --delete-branch`; "
        "`git push --mirror` / `--prune` always",
        "Deletes a branch or tag in the shared remote repository, beyond any local recovery",
        "A branch merged into the default branch or an integration line, or holding no file "
        "found nowhere else, is deleted freely: prefer `delete-branch --remote-only <name>`, "
        "which holds a lease on the proven tip and prints the restore line; otherwise do not "
        f"run it: a branch holding content found nowhere else goes through `{_REJECT_REMOTE}`; "
        "a tag, the default branch or a protected name is left in place",
    ),
    (
        RuleID.GIT_WORKTREE_REMOVE_FORCE,
        "`git worktree remove [--force]` of a worktree holding dirty files, unregenerable "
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
        RuleID.GIT_DESTRUCTIVE_UNREADABLE,
        "a git command that may destroy changes and cannot be read in full",
        "Fail closed: a command this handler cannot parse might be any of the rules above",
        "Rewrite it as one plain git command per call, or ask the user to run it manually",
    ),
)


class DestructiveGitHandler(PreToolUseHandlerBase):
    """Block destructive git commands that permanently destroy data."""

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
        stale = _stale_readings(steps, hidden=hidden)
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
                seen.add(key)
                position = _COMMAND_POSITION_RUN[run.subcommand]
                if not self._segment_matches(position, shlex.join(step.words)):
                    continue
                fed = _feeding_problem(step) is not None
                if run.subcommand == _RESTORE:
                    if fed and _restores_worktree(run.arguments):
                        found.add(rule)
                    continue
                if fed or is_stale:
                    found.add(rule)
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
        # A `gh` route deletes a remote branch with no `git` in the command at all.
        if names_a_gh_delete(command, self._payload_cwd(hook_input)):
            return True
        if "git" not in command.lower():
            return False

        if self._match_reason(command) is not None and not self._only_plain_non_agent_delete(
            command, hook_input
        ):
            return True
        if self._unpatterned_rule_ids(command, hook_input):
            return True
        if names_worktree_prune_or_remove(command):
            return True
        if self._meta_raw_note(command, hook_input) is not None:
            return True
        # An `rm -r` of a worktree matches no git pattern; only its evacuation makes it ours.
        return self._evacuation(command, hook_input) is not None

    def _only_plain_non_agent_delete(self, command: str, hook_input: dict[str, Any]) -> bool:
        """Whether the only pattern hit is a plain ``-d`` of branches that are not agent's.

        Such a delete is outside the remote-copy rule, so it does not match, as before the
        rule existed. A name is an agent branch by its literal prefix or by a creator record,
        and a record can be read only when the starting directory is known: with one, the
        command is judged once the repository has a remote (``handle()`` allows a non-agent
        name); with no remote there is no copy to strand.
        """
        if self._match_rule_ids(command) != [RuleID.GIT_BRANCH_FORCE_DELETE]:
            return False
        if not _only_non_agent_plain_deletes(command):
            return False
        directory = self._payload_cwd(hook_input)
        if directory is None:
            return True
        remotes = run_git(directory, "remote", timeout=Timeout.GIT_CONTEXT)
        return remotes.returncode == 0 and not remotes.stdout.strip()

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

    def _worktree_side_note(self, command: str, hook_input: dict[str, Any]) -> str | None:
        """Why the command's prune or removal would delete the other side's worktrees, else None."""
        if not names_worktree_prune_or_remove(command):
            return None
        try:
            cwd = self._cwd(hook_input)
        except RuntimeError as exc:
            logger.warning("destructive_git: worktree sides not verified: %s", exc)
            return unverified_denial("the directory the command runs in is unknown")
        return worktree_side_denial(command, cwd)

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

        meta_note = self._meta_raw_note(command, hook_input)
        if meta_note is not None:
            return self._deny(RuleID.GIT_META_WORKTREE_RAW, meta_note, hook_input)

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
            if names_worktree_prune_or_remove(command) and not self._rule_ids(command, hook_input):
                # Only the side rule named this command, and it found nothing to deny.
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
                if lossless == [RuleID.GIT_BRANCH_FORCE_DELETE] and _only_non_agent_plain_deletes(
                    command
                ):
                    judged = None
                else:
                    judged = _RemovalVerdict(
                        lossless[0],
                        _with_principle(
                            _unverified("the directory the command runs in is unknown")
                        ),
                    )
            if (
                judged is not None
                and judged.agent_copy_only
                and not verdicts
                and remote_note is None
            ):
                return GatingResult(
                    decision=Decision.DENY,
                    reason=f"BLOCKED [{judged.rule_id}]: `git branch -d` of a branch that is "
                    f"kept\n\n{judged.note}",
                    rule=judged.rule_id,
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
            "| `git branch -D` / `git update-ref -d refs/heads/<name>` "
            "| ALLOWED when every named branch's tip is reachable from any surviving "
            "branch, tag or remote-tracking ref (refs the same command deletes do not "
            "count), judged in the repository the command runs in (`git -C`, `cd`); "
            "otherwise denied, naming each branch with the commits it would lose. Any "
            "check failure denies. Lowercase `-d` is the merge-checked delete. "
            "`branches.force_removal.mode: off` trusts only remote-tracking refs |\n"
            "| `git worktree remove [--force]` "
            "| ALLOWED when nothing would be lost: every ignored entry matches a "
            "`branches.cleanup_after_merge.regenerable` glob or is a copy-mode seeded file "
            "identical to its source in the main checkout, the HEAD is held by a surviving "
            "ref, and when forced the status is clean. Otherwise denied "
            "(R-GIT-WORKTREE-REMOVE-FORCE), listing each path to commit, push or delete |\n"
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
            "| ALLOWED when every named branch is already merged into the default branch "
            "or an integration line (its `refs/remotes/<remote>/<name>` is an ancestor of "
            "the default branch or of a `branches.integration_lines` ref, "
            "and `git ls-remote` confirms the remote's live tip equals it, so a stale "
            "tracking ref is denied until `git fetch`; `git -C` and `cd` are honoured). "
            "Otherwise refused — an "
            "unmerged branch, a tag, the default branch, an integration line not yet merged "
            "into the default branch (merged only into another line does not count), an "
            "exempt or protected name, a missing remote-tracking ref or "
            "any check failure is denied: a branch holding content found nowhere else goes through "
            "`"
            + _REJECT_REMOTE
            + "`; a tag, the default branch or a protected name is left in place. "
            "`git push --mirror` and `git push --prune` delete remote refs the command "
            "never names, so they are always refused. Local "
            "`git tag -d` and `git reset --keep` are allowed. The same proof governs "
            "`gh api -X DELETE repos/<owner>/<repo>/git/refs/heads/<name>` and "
            "`gh pr close|merge <n> --delete-branch`: the branch of the pull request is read "
            "with `gh pr view`, and a head that cannot be read is refused. A merge's own "
            "`--delete-branch` is allowed when the pull request lands on the remote's live "
            "default branch or an integration line: a squash or rebase merge lands the "
            "content in the base, not by ancestry, so the ancestry proof is not asked of it. "
            "The local branch of the same name is deleted too, so it is refused when it holds "
            "commits the pull request's head does not. An unmerged branch goes through "
            f"`{_REJECT_REMOTE}` or a human's approval |\n\n"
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
            "**To delete a branch, ALWAYS try `git branch -d` first.** It is allowed, "
            "it is battle-tested, and it refuses unless the branch is genuinely merged. "
            "Reach for anything else only once it has actually refused:\n\n"
            "```\n"
            "git branch -d <name>                          # ALWAYS TRY THIS FIRST\n"
            "hooks-daemon delete-branch --dry-run <name>    # only if -d refused\n"
            "hooks-daemon delete-branch <name>              # deletes only if provably safe\n"
            "```\n\n"
            "`git branch -d` refuses a branch whose commits are not ancestors of the "
            "target, which after a history rewrite or a squash merge means EVERY branch "
            "— the content is upstream but the ancestry is severed. That specific gap is "
            "what `delete-branch` fills; it is not a general replacement. It refuses by "
            "default and deletes only what it can prove is recoverable: merged, or every "
            "commit already upstream by patch-id, or every file version survives "
            "(byte-identical to a blob still reachable from `main`) AND a commit on "
            "`main`'s first-parent history holds the branch's net change. For a merged branch it delegates to "
            "`git branch -d` anyway, so git re-checks the work independently. It prints a "
            "restore line (`git branch <name> <sha>`) per deleted branch. If it refuses, it "
            "names the files whose CONTENT exists nowhere else.\n\n"
            "**Not every refusal is about content.** If another agent advances a branch "
            "after it was proved safe, `delete-branch` refuses THAT branch and names both "
            "shas — the proof described the old commit and does not cover the new "
            "one. Re-run to "
            "reclassify against the current tip; never force past it.\n\n"
            "**A second, less obvious case where `-d` refuses**: it measures a branch "
            "against its OWN upstream when it has one, so a branch fully merged into "
            "`main` is still refused while it is ahead of `origin/<name>` — git says "
            '"not yet merged to `refs/remotes/origin/<name>`, even though it is merged '
            'to HEAD". Pushing the branch, or `delete-branch`, both resolve it; the '
            "latter reports this as the `merged-unpushed` tier and deletes it, because "
            "every one of those commits is already in `main`.\n\n"
            "**A third case, and the most ordinary of the three**: with NO upstream, git "
            "measures the branch against the checked-out `HEAD` instead — so a branch "
            "fully merged into `main` is refused whenever you are standing on some other "
            "branch, which is the normal way you notice a branch needs tidying. Git says "
            '"not fully merged" and suggests the force delete, which is blocked. '
            "`delete-branch` reports this as the `merged-not-in-head` tier and deletes "
            "it; checking out `main` first also resolves it.\n\n"
            "**Unmerged work is never deleted by this command.** When no proof holds, "
            "the branch holds the only copy of real work, and nothing you declare "
            "changes that. Finish the work (merge it), or report the named files to "
            "the user and let the human decide — do not hunt for a way around it.\n\n"
            "**Safe alternatives**: `git stash` (recoverable), `git diff` / `git status` "
            "(inspect first), `git commit` (save changes permanently first)."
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
                    "Blocks git branch -D unless every named branch is on a remote; "
                    "the denial says to merge it or file the no-value vote"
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
                    "Blocks deleting a ref on the remote unless it is a branch already "
                    "merged into the default branch (owner rulings A6, D11); this one has "
                    "no remote-tracking ref, so the denial points the agent at the "
                    "no-value verdict route"
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"REMOTE",
                    r"left in place",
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
