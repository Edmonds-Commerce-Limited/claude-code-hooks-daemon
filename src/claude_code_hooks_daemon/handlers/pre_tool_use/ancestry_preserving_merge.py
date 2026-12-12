"""AncestryPreservingMergeHandler - landings on the default branch are merge commits.

A squash merge collapses N commits into one new commit on the target, and a
GitHub "rebase and merge" replays them as new commits with new shas. In both
cases the branch's original commits never become ancestors of the target, so
`git branch -d` -- the safe, battle-tested delete -- refuses the branch
permanently, even though its content is fully upstream (Plan 00207).

Issue #629 (owner rule, on by default for every project) widened this to every
route that squashes or linearises history:

* the merge spellings: `git merge --squash`, `gh pr merge --squash`,
  `gh pr merge --rebase`;
* the local squash routes (:mod:`...utils.squash_routes`): a rebase that
  rewrites its todo list, `git commit --fixup/--squash`, and a reset to an
  older commit followed by a commit -- or a bare `git reset --soft` on the
  default branch;
* a `git merge`/`git pull` that fast-forwards the default branch onto
  other work, and a `git push` that adds non-merge commits to the default
  branch (:mod:`...utils.default_branch_landing`);
* a `git push` to the default branch carrying a cherry-picked or rebased copy
  of a commit another branch still holds (:mod:`...utils.reland_detection`).

There is no escape hatch. The one per-repository switch,
`allow_direct_commits`, lets direct commits reach the default branch and
nothing else; it is off by default and is the owner's to turn on. The daemon
cannot see a squash/rebase merge pressed in the GitHub web UI.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.plan_links import DEFAULT_PLAN_DIR
from claude_code_hooks_daemon.utils.branch_simulation import invocation_directories
from claude_code_hooks_daemon.utils.command_evasion import (
    GIT_INVOCATION,
    SUBCOMMAND_SEPARATOR_CHARS,
)
from claude_code_hooks_daemon.utils.command_position import command_position_segments
from claude_code_hooks_daemon.utils.default_branch_landing import (
    DirectCommit,
    LandingPolicy,
    default_moved_before_push,
    describe_direct_commits,
    direct_commits_in_range,
    direct_commits_in_ranges,
    fast_forward_landings,
    pushed_default_ranges,
    reapplied_onto_default,
)
from claude_code_hooks_daemon.utils.forge_settings import (
    api_merge_method,
    api_ref_writes,
    enabling_command,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch
from claude_code_hooks_daemon.utils.path_predicates import path_exists
from claude_code_hooks_daemon.utils.reland_detection import (
    RelandReading,
    describe_relandings,
    reland_advisory,
    relanded_commits,
    relandings_in_ranges,
)
from claude_code_hooks_daemon.utils.shell_segmentation import strip_inert_spans
from claude_code_hooks_daemon.utils.squash_routes import (
    SquashRoute,
    ambiguous_reset_invocations,
    squash_route,
)

# Mode values (mirrors git_stash's mode option, Plan 00207 Task 1.2).
_MODE_BLOCK = "block"
#: Words in one line git hands a pre-push hook: local ref, local sha, remote ref, remote sha.
_PRE_PUSH_FIELDS: Final[int] = 4
#: Detail for a push whose range an earlier run of the same command changes.
_MOVED_BEFORE_PUSH: Final[str] = (
    "The same command moves the default branch before it pushes, so the push "
    "cannot be judged from the branch as it is now. Run the push in a separate "
    "call, after the move, so the commits it adds are judged: "
)
_MODE_WARN = "warn"

# A command segment does not cross a shell sub-command separator, matching the
# scoping already used by destructive_git's force-push pattern and
# gh_pr_comments' segment extraction -- so `git merge --squash x; git commit
# -m "not a squash flag"` cannot leak a match across commands. A NEWLINE is
# one of those separators (Plan 00406).
_SEGMENT = rf"[^{SUBCOMMAND_SEPARATOR_CHARS}]*?"

# git merge --squash, either flag position. GIT_INVOCATION absorbs global
# options (`git -C <path> merge --squash`) and get_bash_command() already
# normalises line continuations (Plan 00202 evasion spellings).
_GIT_MERGE_SQUASH_PATTERN = re.compile(
    rf"{GIT_INVOCATION}merge\b{_SEGMENT}--squash\b",
    re.IGNORECASE,
)
# gh pr merge's flags are case-sensitive; its short boolean flags (-d, -m, -r,
# -s) may be clustered (`-ds`).
_GH_PR_MERGE: Final[str] = r"(?i:\bgh\s+pr\s+merge\b)"
_GH_PR_MERGE_SQUASH_PATTERN = re.compile(
    rf"{_GH_PR_MERGE}{_SEGMENT}(?:(?i:--squash\b)|\s-[dmr]*s[dmr]*(?=\s|$))",
)
_GH_PR_MERGE_REBASE_PATTERN = re.compile(
    rf"{_GH_PR_MERGE}{_SEGMENT}(?:(?i:--rebase\b)|\s-[dms]*r[dms]*(?=\s|$))",
)

#: The rule a squash/rebase merge through `gh api` breaks, by its merge method.
_API_MERGE_RULES: Final[dict[str, str]] = {
    "squash": RuleID.GH_PR_MERGE_SQUASH,
    "rebase": RuleID.GH_PR_MERGE_REBASE,
}

# SINGLE SOURCE OF TRUTH for the text-matched merge spellings: (pattern,
# rule_id), first match wins in both matches() and handle().
_MERGE_SPELLING_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (_GIT_MERGE_SQUASH_PATTERN, RuleID.GIT_MERGE_SQUASH),
    (_GH_PR_MERGE_SQUASH_PATTERN, RuleID.GH_PR_MERGE_SQUASH),
    (_GH_PR_MERGE_REBASE_PATTERN, RuleID.GH_PR_MERGE_REBASE),
)

# The local squash routes, by the route squash_routes names.
_SQUASH_ROUTE_RULES: Final[dict[SquashRoute, str]] = {
    SquashRoute.REBASE: RuleID.GIT_REBASE_SQUASH,
    SquashRoute.COMMIT: RuleID.GIT_COMMIT_SQUASH,
    SquashRoute.RESET: RuleID.GIT_RESET_SQUASH,
}

_WARN_GUIDANCE_HEADER = "WARNING: ancestry-severing merge detected"

_SEVERING_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "A squash merge collapses every commit into one new commit on the "
    "target, and a rebase merge replays them as new commits with new "
    "shas. Either way, this branch's commits never become ancestors of "
    "the target -- so git branch -d (the safe, battle-tested delete) "
    "will refuse this branch FOREVER, even though its content is fully "
    "upstream. Only a --no-ff merge commit preserves ancestry.\n\n"
    "USE INSTEAD:\n"
    "  git merge --no-ff <branch>      (merge commit, preserves ancestry)\n"
    "  gh pr merge --merge <number>    (GitHub equivalent of --no-ff)\n\n"
    "There is no escape hatch: history is kept as it happened."
)
_SQUASH_ROUTE_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "Folding commits together (autosquash, a scripted rebase todo, a "
    "fixup/squash commit, or a reset followed by a commit) rewrites the "
    "topic under new shas. The original commits stop being ancestors of "
    "what lands, so the branch never reads as merged, and the history no "
    "longer says what happened. Owner rule (issue #629): keep history "
    "dirty and honest.\n\n"
    "USE INSTEAD:\n"
    "  commit the follow-up as an ordinary commit, and land the branch with\n"
    "  git merge --no-ff <branch> / gh pr merge --merge <number>\n\n"
    "A plain git rebase onto main is not blocked. There is no escape hatch."
)
_FF_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "Owner rule (issue #629): a landing on the default branch is a merge "
    "commit. A fast-forward moves the default branch onto the topic's own "
    "commits, so no merge commit records that the topic landed. Syncing "
    "the default branch with its own remote copy (git pull --ff-only, git "
    "merge --ff-only origin/main) lands nothing and stays allowed.\n\n"
    "USE INSTEAD:\n"
    "  git merge --no-ff <branch>\n"
    "  gh pr merge --merge <number>"
)
_PUSH_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "Owner rule (issue #629): code and config reach the default branch only "
    "by merge commit. The push would add the non-merge commits listed below "
    "to the default branch's first-parent history. Exempt: the repository's "
    "root commit, a commit touching only the plan directory, and the "
    "daemon's own regenerated CLAUDE.md commit.\n\n"
    "USE INSTEAD:\n"
    "  move the commits to a branch, push it, and land it with\n"
    "  gh pr merge --merge <number>  (or git merge --no-ff <branch> on a branch)\n\n"
    "A repository whose owner has approved direct commits sets the "
    "handler option allow_direct_commits: true -- that is the owner's "
    "decision, not an agent's."
)

_REAPPLY_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "A cherry-pick, a rebase or a rebasing pull run on the default branch puts "
    "re-applied copies of commits onto it under new shas: the original topic "
    "never reads as merged, and no merge commit records the landing (issue #629).\n\n"
    "USE INSTEAD:\n"
    "  land the topic with git merge --no-ff <branch> / gh pr merge --merge <number>;\n"
    "  sync the default branch with git pull --ff-only.\n\n"
    "Cherry-pick and rebase on your own topic branch stay allowed."
)
_RELAND_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "Owner rule (issue #629): work lands on the default branch only by merging "
    "its ORIGINAL commits. A cherry-pick, or a rebased copy pushed as another "
    "branch and merged, carries the same change (the same git patch-id) under a "
    "new commit id: the branch holding the original never reads as merged, and "
    "no merge records where the work came from.\n\n"
    "USE INSTEAD:\n"
    "  rebuild the landing by merging the branch named below:\n"
    "  git merge --no-ff <branch> / gh pr merge --merge <number>\n"
    "  If that branch is obsolete, remove it once its work is proven held elsewhere.\n\n"
    "allow_direct_commits does not cover this: it lets direct commits through, "
    "never a cherry-pick or rebased landing."
)
_REF_WRITE_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "A gh api write to git/refs/heads/<default branch> moves the default branch "
    "to any commit (with force=true, exactly like a force push) or deletes it. "
    "No merge commit records what lands (issue #629).\n\n"
    "USE INSTEAD:\n"
    "  push a branch and land it with gh pr merge --merge <number>"
)
_FORGE_VERBOSE = (
    "WHY THIS MATTERS:\n"
    "Squash or rebase merging, a required linear history, or force pushes on the "
    "default branch let the forge undo merge-commit landings on its own side "
    "(issue #629). Changing these settings is the repository owner's decision.\n\n"
    "USE INSTEAD:\n"
    "  leave the setting as it is and ask the owner; merge commits only:\n"
    "  gh repo edit --enable-merge-commit"
)

# SINGLE SOURCE OF TRUTH for get_rules(): (rule_id, blocked, why, fix, verbose).
_RULE_DEFINITIONS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        RuleID.GIT_MERGE_SQUASH,
        "`git merge --squash`",
        "Severs ancestry -- git branch -d refuses the branch forever",
        "Use git merge --no-ff instead",
        _SEVERING_VERBOSE,
    ),
    (
        RuleID.GH_PR_MERGE_SQUASH,
        "`gh pr merge --squash`",
        "Severs ancestry -- git branch -d refuses the branch forever",
        "Use gh pr merge --merge instead",
        _SEVERING_VERBOSE,
    ),
    (
        RuleID.GH_PR_MERGE_REBASE,
        "`gh pr merge --rebase`",
        "Severs ancestry -- git branch -d refuses the branch forever",
        "Use gh pr merge --merge instead",
        _SEVERING_VERBOSE,
    ),
    (
        RuleID.GIT_REBASE_SQUASH,
        "a `git rebase` that rewrites its todo list (--autosquash, a scripted " "sequence editor)",
        "Re-lands the topic under new shas; history no longer says what happened",
        "Keep the commits as they are and land with git merge --no-ff",
        _SQUASH_ROUTE_VERBOSE,
    ),
    (
        RuleID.GIT_COMMIT_SQUASH,
        "`git commit --fixup` / `git commit --squash`",
        "Makes a commit whose only purpose is to be folded away by autosquash",
        "Commit the follow-up as an ordinary commit",
        _SQUASH_ROUTE_VERBOSE,
    ),
    (
        RuleID.GIT_RESET_SQUASH,
        "`git reset --soft`/`--mixed` (or a mode-less reset) to another commit, on any branch",
        "Moves the tip and keeps the changes: the first half of collapsing commits into one",
        "Keep the commits as they are and land with git merge --no-ff",
        _SQUASH_ROUTE_VERBOSE,
    ),
    (
        RuleID.GIT_MERGE_FF_DEFAULT,
        "a `git merge`/`git pull` that fast-forwards the default branch onto other work",
        "A landing on the default branch must be a merge commit",
        "Use git merge --no-ff <branch> or gh pr merge --merge",
        _FF_VERBOSE,
    ),
    (
        RuleID.GIT_PUSH_NON_MERGE_DEFAULT,
        "a `git push` adding non-merge commits to the default branch",
        "Code and config reach the default branch only by merge commit",
        "Push a branch and land it with gh pr merge --merge",
        _PUSH_VERBOSE,
    ),
    (
        RuleID.GIT_REAPPLY_DEFAULT,
        "`git cherry-pick`, `git rebase` or `git pull --rebase` while the default branch "
        "is checked out",
        "Puts re-applied copies of commits onto the default branch",
        "Land with git merge --no-ff; sync with git pull --ff-only",
        _REAPPLY_VERBOSE,
    ),
    (
        RuleID.GIT_PUSH_RELANDED_TOPIC,
        "a `git push` to the default branch carrying a cherry-picked or rebased copy of "
        "a commit another branch still holds",
        "Re-lands a topic under new commit ids; the original branch never reads as merged",
        "Merge the branch holding the original commits instead of its copy",
        _RELAND_VERBOSE,
    ),
    (
        RuleID.FORGE_LINEAR_SETTING,
        "a `gh` command enabling squash/rebase merges, linear history or force pushes",
        "Lets the forge undo merge-commit landings; the owner's decision",
        "Leave the setting and ask the repository owner",
        _FORGE_VERBOSE,
    ),
    (
        RuleID.GH_API_DEFAULT_REF_WRITE,
        "a `gh api` write (PATCH, POST, DELETE) to git/refs/heads/<default branch>",
        "Moves the default branch like a force push, with no merge commit",
        "Push a branch and land it with gh pr merge --merge",
        _REF_WRITE_VERBOSE,
    ),
)

#: Every route runs git or gh; a command naming neither is decided before any parsing.
_NAMES_GIT_OR_GH: Final[re.Pattern[str]] = re.compile(r"git|gh", re.IGNORECASE)

#: (rule_id, detail) a command is refused or warned for, and an advisory to give either way.
_Judgement = tuple[tuple[str, str] | None, str | None]

#: An all-zero sha in a pre-push line: no object (a delete, or a ref the remote lacks).
_ZERO_SHA: Final[set[str]] = {"0"}

#: The pre-push refusal when the remote's default branch is at a commit this clone lacks.
_REMOTE_MOVED: Final[str] = (
    "[{rule_id}] The remote's {branch} has moved since this clone last fetched it: "
    "git fetch, merge it with a merge commit, then push."
)

#: How a rule reads in a warn-mode advisory.
_RULE_LABELS: Final[dict[str, str]] = {
    RuleID.GIT_MERGE_SQUASH: "git merge --squash",
    RuleID.GH_PR_MERGE_SQUASH: "gh pr merge --squash",
    RuleID.GH_PR_MERGE_REBASE: "gh pr merge --rebase",
    RuleID.GIT_REBASE_SQUASH: "a todo-rewriting git rebase",
    RuleID.GIT_COMMIT_SQUASH: "git commit --fixup/--squash",
    RuleID.GIT_RESET_SQUASH: "a git reset --soft/--mixed to another commit",
    RuleID.GIT_MERGE_FF_DEFAULT: "a fast-forward of the default branch",
    RuleID.GIT_PUSH_NON_MERGE_DEFAULT: "a push of non-merge commits to the default branch",
    RuleID.GIT_REAPPLY_DEFAULT: "a cherry-pick or rebase on the default branch",
    RuleID.GIT_PUSH_RELANDED_TOPIC: "a push re-landing another branch's commits under new ids",
    RuleID.FORGE_LINEAR_SETTING: "a forge setting that linearises history",
    RuleID.GH_API_DEFAULT_REF_WRITE: "a gh api write to the default branch's ref",
}

#: How many offending commits a push denial lists before summarising.


class AncestryPreservingMergeHandler(PreToolUseHandlerBase):
    """Block (or, in warn mode, advise against) every route that lands without a merge commit.

    Options:
        mode: "block" (default) or "warn" (allow with an advisory).
        allow_direct_commits: False (default). True lets the push guard pass
            direct (non-merge) commits to the default branch; squash routes,
            fast-forward landings and squash/rebase merges stay blocked.
            Switch on only with the owner's approval for this repository.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.ANCESTRY_PRESERVING_MERGE,
            priority=Priority.ANCESTRY_PRESERVING_MERGE,
            # NOT terminal: `mode: warn` returns ALLOW, and the chain breaks
            # on ANY terminal match whatever it decided, so a terminal ALLOW
            # here would silently disable every higher-numbered handler for
            # that command. A non-terminal deny still denies (Plan 00144).
            terminal=False,
            tags=[
                HandlerTag.SAFETY,
                HandlerTag.GIT,
                HandlerTag.GITHUB,
                HandlerTag.BLOCKING,
            ],
        )
        self._mode = _MODE_BLOCK
        self._allow_direct_commits: bool = False
        # Injected by the registry (the `branches:` block, Plan 00558).
        self._branches: BranchesConfig = BranchesConfig()
        self._rules: tuple[Rule, ...] = tuple(
            Rule(rule_id=rule_id, blocked=blocked, why=why, fix=fix, verbose=verbose)
            for rule_id, blocked, why, fix, verbose in _RULE_DEFINITIONS
        )
        self._rules_by_id: dict[str, Rule] = {rule.rule_id: rule for rule in self._rules}
        self._formatter = RuleFormatter()

    # ------------------------------------------------------------------
    # Readings
    # ------------------------------------------------------------------

    @staticmethod
    def _executable_segments(command: str) -> list[str]:
        """The command's segments with every inert span read as data (N405)."""
        return command_position_segments(strip_inert_spans(command))

    def _text_rule(self, command: str) -> str | None:
        """The rule a command's own text breaks, with no git state needed."""
        segments = self._executable_segments(command)
        for pattern, rule_id in _MERGE_SPELLING_RULES:
            if any(pattern.search(segment) for segment in segments):
                return rule_id
        merge_method = api_merge_method(command)
        if merge_method is not None:
            return _API_MERGE_RULES[merge_method]
        route = squash_route(command)
        if route is not None:
            return _SQUASH_ROUTE_RULES[route]
        return RuleID.FORGE_LINEAR_SETTING if enabling_command(command) else None

    def _default_for(self, repo: Path) -> str | None:
        return resolve_default_branch(self._branches, repo)

    @property
    def _direct_commits_allowed(self) -> bool:
        """``allow_direct_commits``, or ``branches.mode: single-branch`` (Plan 00654).

        Choosing single-branch mode is the owner's decision that work is committed
        on the default branch and pushed, so it lets direct commits through as the
        option does, and nothing else: squash routes, fast-forward landings and
        re-landings stay refused.
        """
        return self._allow_direct_commits or self._branches.single_branch

    def _plan_dir(self) -> str:
        layout = self._project_layout
        return layout.plan_dir if layout is not None else DEFAULT_PLAN_DIR

    @staticmethod
    def _resets_to_a_revision(command: str, cwd: Path) -> bool:
        """Whether a mode-less ``git reset <word>`` names a commit other than HEAD's."""
        for run, word in ambiguous_reset_invocations(command):
            for repo in invocation_directories(run, cwd):
                # Unstattable: fall through to rev-parse, which blocks only a
                # word that names a commit other than HEAD.
                if path_exists(repo / word, unreadable_means=False):
                    continue
                target = run_git(repo, "rev-parse", "--verify", "--quiet", f"{word}^{{commit}}")
                head = run_git(repo, "rev-parse", "--verify", "--quiet", "HEAD")
                if target.returncode == 0 and target.stdout.strip() != head.stdout.strip():
                    return True
        return False

    def _policy(self) -> LandingPolicy:
        # Imported here: core.claude_md_injector imports the handler registry's
        # neighbours, and a module-level import would make this handler load it.
        from claude_code_hooks_daemon.core.claude_md_injector import COMMIT_MESSAGE_GENERATED

        return LandingPolicy(
            plan_dir=self._plan_dir(),
            generated_claude_md_subject=COMMIT_MESSAGE_GENERATED,
        )

    def _default_updates(self, repo: Path, lines: Sequence[str]) -> list[tuple[str, str, str]]:
        """(default, local sha, remote sha) for each pre-push line updating the default branch.

        Each line is ``<local ref> <local sha> <remote ref> <remote sha>``. A delete
        (all-zero local sha), a creation (all-zero remote sha: the remote has no
        default branch yet, so the push lands nothing on one) and a push to any
        other ref are not updates.
        """
        default = self._default_for(repo)
        if default is None:
            return []
        updates: list[tuple[str, str, str]] = []
        for line in lines:
            words = line.split()
            if len(words) != _PRE_PUSH_FIELDS:
                continue
            _local_ref, local_sha, remote_ref, remote_sha = words
            if _ZERO_SHA in (set(local_sha), set(remote_sha)):
                continue
            if remote_ref == f"refs/heads/{default}":
                updates.append((default, local_sha, remote_sha))
        return updates

    @staticmethod
    def _has_commit(repo: Path, sha: str) -> bool:
        return run_git(repo, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0

    def pre_push_commits(self, repo: Path, lines: Sequence[str]) -> list[DirectCommit]:
        """The direct commits a git pre-push hook's stdin lines add to the default branch.

        Only updates whose remote sha this clone has are judged; one it lacks
        is a remote that moved since the last fetch, which ``pre_push_finding``
        refuses whole rather than listing commits against a stale base.
        """
        if self._direct_commits_allowed:
            return []
        found: dict[str, DirectCommit] = {}
        for _default, local_sha, remote_sha in self._default_updates(repo, lines):
            if not self._has_commit(repo, remote_sha):
                continue
            for commit in direct_commits_in_range(repo, local_sha, remote_sha, self._policy()):
                found.setdefault(commit.sha, commit)
        return list(found.values())

    def pre_push_relandings(self, repo: Path, lines: Sequence[str]) -> RelandReading:
        """What a git pre-push hook's stdin lines re-land on the default branch.

        Read whatever ``allow_direct_commits`` says: the owner's switch lets
        direct commits through, never a cherry-pick or rebased landing.
        """
        reading = RelandReading()
        for default, local_sha, remote_sha in self._default_updates(repo, lines):
            if self._has_commit(repo, remote_sha):
                reading = reading.combined(
                    relanded_commits(repo, local_sha, remote_sha, default, self._policy())
                )
        return reading

    def pre_push_finding(self, repo: Path, lines: Sequence[str]) -> str | None:
        """What the pre-push hook reports for a push's stdin lines, or None to let it through."""
        return self.pre_push_judgement(repo, lines)[0]

    def pre_push_judgement(self, repo: Path, lines: Sequence[str]) -> tuple[str | None, str | None]:
        """(refusal or None, advisory or None) for a push's stdin lines.

        The advisory is printed whether or not the push is refused: it names a
        branch stacked on pre-rebase commits this push lands, which a correct
        landing leaves behind and which should be rebased before it lands.
        """
        commits: list[DirectCommit] = []
        if not self._direct_commits_allowed:
            rule = self._rules_by_id[RuleID.GIT_PUSH_NON_MERGE_DEFAULT]
            for default, _local_sha, remote_sha in self._default_updates(repo, lines):
                if not self._has_commit(repo, remote_sha):
                    return _REMOTE_MOVED.format(rule_id=rule.rule_id, branch=default), None
            commits = self.pre_push_commits(repo, lines)
        relanded = self.pre_push_relandings(repo, lines)
        defaults = [default for default, _local, _remote in self._default_updates(repo, lines)]
        advisory = reland_advisory(relanded, defaults[0]) if defaults else None
        finding = self._push_finding(commits, relanded)
        if finding is None:
            return None, advisory
        rule = self._rules_by_id[finding[0]]
        return (
            f"[{rule.rule_id}] {rule.why}.\n{finding[1]}\n\n"
            f"Fix: {rule.fix}. Full detail: hooks-daemon explain-rule {rule.rule_id}"
        ), advisory

    @staticmethod
    def _push_finding(
        commits: Sequence[DirectCommit], relanded: RelandReading
    ) -> tuple[str, str] | None:
        """(rule_id, detail) for what a push adds to the default branch, or None.

        A re-landing names the branch to merge instead, so it leads; the direct
        commits, if any, follow it in the same detail.
        """
        if relanded.relandings:
            detail = describe_relandings(relanded)
            if commits:
                detail += "\n\n" + describe_direct_commits(commits)
            return RuleID.GIT_PUSH_RELANDED_TOPIC, detail
        if commits:
            return RuleID.GIT_PUSH_NON_MERGE_DEFAULT, describe_direct_commits(commits)
        return None

    @property
    def warns_only(self) -> bool:
        """Whether ``mode: warn`` is set, so a finding is reported but allowed."""
        return self._mode == _MODE_WARN

    def pre_push_report(self, commits: Sequence[DirectCommit]) -> str:
        """What the pre-push hook prints for ``commits``: the rule, the commits and the fix."""
        rule = self._rules_by_id[RuleID.GIT_PUSH_NON_MERGE_DEFAULT]
        return (
            f"[{rule.rule_id}] {rule.why}.\n{describe_direct_commits(commits)}\n\n"
            f"Fix: {rule.fix}. Full detail: hooks-daemon explain-rule {rule.rule_id}"
        )

    def _state_judgement(self, command: str, cwd: Path) -> _Judgement:
        """(rule_id, detail) for a rule only git state can decide, and any advisory."""
        ref_writes = api_ref_writes(command)
        if ref_writes and self._default_for(cwd) in ref_writes:
            return (RuleID.GH_API_DEFAULT_REF_WRITE, ""), None
        if self._resets_to_a_revision(command, cwd):
            return (RuleID.GIT_RESET_SQUASH, ""), None
        reapplied = reapplied_onto_default(command, cwd, self._default_for)
        if reapplied:
            return (RuleID.GIT_REAPPLY_DEFAULT, "Would re-apply: " + "; ".join(reapplied)), None
        landings = fast_forward_landings(command, cwd, self._default_for, self._branches.remote)
        if landings:
            return (RuleID.GIT_MERGE_FF_DEFAULT, "Would fast-forward: " + "; ".join(landings)), None
        commits: list[DirectCommit] = []
        remote = self._branches.remote
        if not self._direct_commits_allowed:
            moved = default_moved_before_push(command, cwd, self._default_for, remote)
            if moved:
                detail = _MOVED_BEFORE_PUSH + "; ".join(moved)
                return (RuleID.GIT_PUSH_NON_MERGE_DEFAULT, detail), None
        ranges = pushed_default_ranges(command, cwd, self._default_for, remote)
        if not ranges:
            return None, None
        if not self._direct_commits_allowed:
            commits = direct_commits_in_ranges(ranges, self._policy())
        relanded = relandings_in_ranges(ranges, self._policy())
        return self._push_finding(commits, relanded), reland_advisory(relanded, ranges[0].default)

    def _judgement(self, hook_input: dict[str, Any]) -> _Judgement:
        command = get_bash_command(hook_input)
        if not command or not _NAMES_GIT_OR_GH.search(command):
            return None, None
        rule_id = self._text_rule(command)
        if rule_id is not None:
            return (rule_id, ""), None
        cwd = hook_input.get(HookInputField.CWD)
        if not cwd:
            return None, None
        return self._state_judgement(command, Path(str(cwd)))

    # ------------------------------------------------------------------
    # Handler API
    # ------------------------------------------------------------------

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Whether the command takes any route this handler blocks."""
        finding, advisory = self._judgement(hook_input)
        return finding is not None or advisory is not None

    def get_rules(self) -> list[Rule]:
        """Return the Rule objects backing this handler (one per route)."""
        return list(self._rules)

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block or warn about the route, based on mode.

        In block mode, verbosity is decided per (transcript_path, rule_id) via
        the shared DisclosureTracker (Plan 00116, Decision G).
        """
        finding, advisory = self._judgement(hook_input)
        if finding is None:
            context = [advisory] if advisory is not None else []
            return GatingResult(decision=Decision.ALLOW, context=context)
        rule_id, detail = finding
        if advisory is not None:
            detail = f"{detail}\n\n{advisory}" if detail else advisory
        label = _RULE_LABELS[rule_id]

        if getattr(self, "_mode", _MODE_BLOCK) == _MODE_WARN:
            return GatingResult(
                decision=Decision.ALLOW,
                context=[
                    _WARN_GUIDANCE_HEADER,
                    f"{label} lands work without a merge commit -- its commits "
                    "never become ancestors of what lands",
                    "Consider git merge --no-ff / gh pr merge --merge instead",
                    *([advisory] if advisory is not None else []),
                ],
                guidance=self._warn_guidance(label),
            )

        rule = self._rules_by_id[rule_id]
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        if transcript_path and tracker.was_disclosed(transcript_path, rule_id):
            message = self._formatter.terse(rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, rule_id)
            message = self._formatter.verbose(rule)
        if detail:
            message = f"{message}\n\n{detail}"
        return GatingResult(decision=Decision.DENY, reason=message, rule=rule_id)

    @staticmethod
    def _warn_guidance(label: str) -> str:
        return (
            f"{_WARN_GUIDANCE_HEADER}\n\n"
            f"{label} means the topic's commits never become ancestors of what "
            "lands, so git branch -d refuses the branch and the history no "
            "longer records the landing.\n\n"
            "DO THIS INSTEAD:\n"
            "  git merge --no-ff <branch>\n"
            "  gh pr merge --merge <number>"
        )

    def get_claude_md(self) -> str | None:
        return (
            "## ancestry_preserving_merge — landings are merge commits; squash "
            "routes are blocked\n\n"
            "Owner rule, on by default: history is kept as it happened, and work "
            "reaches the default branch only as a **merge commit**. Blocked:\n\n"
            "- **Squash/rebase merges**: `git merge --squash`, `gh pr merge --squash`, `gh pr merge --rebase`.\n"
            "- **Local squash routes**: a `git rebase` that rewrites its todo list "
            "(`--autosquash`, a scripted `GIT_SEQUENCE_EDITOR` / "
            "`-c sequence.editor`); `git commit --fixup`/`--squash`; "
            "`git reset --soft`/`--mixed` (or a mode-less reset) to another commit on any "
            "branch. Bare `git reset` and `git reset [HEAD] -- <paths>` stay allowed.\n"
            "- **Fast-forward landings**: `git merge --ff-only`, `git merge --ff`, a plain "
            "`git merge` that would fast-forward, and `git pull --ff-only <remote> <branch>` "
            "while the default branch is checked out. Syncing the default branch "
            "with its own remote copy (`git pull --ff-only`, "
            "`git merge --ff-only origin/main`) and any `--ff-only` on another branch "
            "stay allowed.\n"
            "- **Direct commits pushed to the default branch**: a `git push` whose new "
            "first-parent commits on the default branch include a non-merge "
            "commit. Exempt: the root commit, a commit touching only the plan "
            "directory (plans and journals), and the daemon's own regenerated "
            "CLAUDE.md commit.\n"
            "- **Re-landed topics**: a `git push` to the default branch (and the git "
            "`pre-push` hook) carrying a commit whose `git patch-id` matches an "
            "unmerged commit another local or remote-tracking branch holds, with the "
            "same author and author date -- a cherry-picked or rebased copy landed "
            "instead of the original. The refusal names the branch to merge instead. "
            "`allow_direct_commits` does not cover it. Your own topic pushed, rebased "
            "and merged is not refused for its stale `origin/<topic>`; a branch stacked "
            "on it only gets a warning to rebase before it lands.\n"
            "- **Re-applied commits on the default branch**: `git cherry-pick`, "
            "`git rebase` and a rebasing `git pull` (`--rebase`, `-r` or "
            "`pull.rebase`) while the default branch is checked out. On a topic "
            "branch they stay allowed.\n"
            "- **Forge settings that linearise history**: `gh repo edit "
            "--enable-squash-merge`/`--enable-rebase-merge`, and a `gh api` write "
            "setting `allow_squash_merge`, `allow_rebase_merge`, "
            "`required_linear_history` or `allow_force_pushes` on. These are the "
            "owner's decision; `forge_settings_advisor` names any already on at "
            "session start. The same switches in GraphQL (`squashMergeAllowed`, "
            "`rebaseMergeAllowed`, `requiresLinearHistory`, `allowsForcePushes`) "
            "are blocked too.\n"
            "- **API merges and ref moves**: `gh pr merge -s`/`-r`, a `gh api` merge of "
            "`pulls/<n>/merge` with `merge_method` squash or rebase (or GraphQL "
            "`mergeMethod: SQUASH|REBASE`), and any non-GET `gh api` call to "
            "`git/refs/heads/<default branch>`.\n\n"
            "**Use instead**:\n"
            "```\n"
            "git merge --no-ff <branch>      # merge commit, preserves ancestry\n"
            "gh pr merge --merge <number>    # GitHub equivalent of --no-ff\n"
            "```\n\n"
            "A plain `git rebase <branch>` on your own topic branch stays allowed. "
            "There is **no escape hatch**. The one per-repository switch, "
            "`options.allow_direct_commits: true`, lets direct commits through the push "
            "guard and nothing else; it is off by default and is switched on "
            "only with the owner's approval for this repository -- never by an "
            "agent. `branches.mode: single-branch` (also the owner's choice) lets "
            "direct commits through the same way.\n\n"
            "**Not covered**: a squash or rebase merge pressed in the GitHub web "
            "UI; the daemon sees tool calls, not browser clicks, which is why the "
            "forge settings themselves matter; and a `gh api` body sent with "
            "`--input <file>`, which the daemon cannot read."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for the ancestry-preserving merge handler."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        mode = getattr(self, "_mode", _MODE_BLOCK)

        if mode == _MODE_WARN:
            return [
                AcceptanceTest(
                    title="git merge --squash (warn mode)",
                    command="bash -n -c 'git merge --squash no-such-branch-acceptance-test'",
                    description="Allows git merge --squash with an advisory warning",
                    expected_decision=Decision.ALLOW,
                    expected_message_patterns=[r"WARNING", r"ancestor"],
                    safety_notes="The named branch does not exist, so git refuses it harmlessly.",
                    test_type=TestType.ADVISORY,
                    recommended_model=RecommendedModel.SONNET,
                    requires_main_thread=False,
                ),
                AcceptanceTest(
                    title="gh pr merge --rebase (warn mode)",
                    command="bash -n -c 'gh pr merge --rebase 999999999'",
                    description="Allows gh pr merge --rebase with an advisory warning",
                    expected_decision=Decision.ALLOW,
                    expected_message_patterns=[r"WARNING", r"ancestor"],
                    safety_notes="bash -n -c only parses the command and never runs it.",
                    test_type=TestType.ADVISORY,
                    recommended_model=RecommendedModel.SONNET,
                    requires_main_thread=False,
                ),
            ]

        parse_only = "bash -n -c only parses the command and never runs it."

        def deny(title: str, command: str, description: str, **extra: Any) -> Any:
            return AcceptanceTest(
                title=title,
                command=command,
                dispatch_as_bash=True,
                description=description,
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"merge"],
                safety_notes=extra.pop("safety_notes", parse_only),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
                **extra,
            )

        def allow(title: str, command: str, description: str) -> Any:
            return AcceptanceTest(
                title=title,
                command=command,
                dispatch_as_bash=True,
                description=description,
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses echo - safe to test",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            )

        return [
            deny(
                "git merge --squash",
                "bash -n -c 'git merge --squash no-such-branch-acceptance-test'",
                "Blocks git merge --squash (severs ancestry)",
            ),
            deny(
                "gh pr merge --squash",
                "bash -n -c 'gh pr merge --squash 999999999'",
                "Blocks gh pr merge --squash (severs ancestry)",
            ),
            deny(
                "gh pr merge --rebase",
                "bash -n -c 'gh pr merge --rebase 999999999'",
                "Blocks gh pr merge --rebase (severs ancestry)",
            ),
            deny(
                "git rebase --autosquash",
                "bash -n -c 'git rebase --autosquash no-such-branch-acceptance-test'",
                "Blocks a rebase that folds fixup/squash commits (issue #629)",
            ),
            deny(
                "git commit --fixup",
                "bash -n -c 'git commit --fixup=HEAD'",
                "Blocks a fixup commit made to be folded away (issue #629)",
            ),
            deny(
                "git reset --soft then commit",
                "bash -n -c 'git reset --soft HEAD~3 && git commit -m squashed'",
                "Blocks collapsing commits by reset-then-commit (issue #629)",
            ),
            deny(
                "git merge --ff-only into the default branch",
                f"bash -n -c 'git -C {_FF_REPO} merge --ff-only topic'",
                "Blocks a fast-forward landing on a checked-out default branch (issue #629)",
                setup_commands=[_FF_SETUP],
                cleanup_commands=[f"rm -rf {_FF_REPO}"],
                safety_notes=(
                    "The setup builds a throwaway repository under untracked/ whose "
                    "main is checked out with a topic one commit ahead; bash -n -c "
                    "only parses the merge."
                ),
            ),
            deny(
                "git push of a direct commit to the default branch",
                f"bash -n -c 'git -C {_PUSH_REPO} push origin main'",
                "Blocks a push adding a non-merge commit to the default branch (issue #629)",
                setup_commands=[_PUSH_SETUP],
                cleanup_commands=[f"rm -rf {_PUSH_REPO} {_PUSH_REPO}.git"],
                safety_notes=(
                    "The setup builds a throwaway repository and bare remote under "
                    "untracked/; bash -n -c only parses the push, which would only "
                    "ever reach that local bare remote."
                ),
            ),
            deny(
                "git cherry-pick on the default branch",
                f"bash -n -c 'git -C {_FF_REPO} cherry-pick topic'",
                "Blocks re-applying a commit onto a checked-out default branch (issue #629)",
                setup_commands=[_FF_SETUP],
                cleanup_commands=[f"rm -rf {_FF_REPO}"],
                safety_notes=(
                    "The setup builds a throwaway repository under untracked/ with main "
                    "checked out; bash -n -c only parses the cherry-pick."
                ),
            ),
            deny(
                "gh repo edit --enable-squash-merge",
                "bash -n -c 'gh repo edit --enable-squash-merge'",
                "Blocks switching on a forge setting that linearises history (issue #629)",
            ),
            allow(
                "git merge --no-ff is not blocked",
                'echo "git merge --no-ff feature-branch"',
                "git merge --no-ff preserves ancestry and must NOT be blocked",
            ),
            allow(
                "gh pr merge --merge is not blocked",
                'echo "gh pr merge --merge 123"',
                "gh pr merge --merge preserves ancestry and must NOT be blocked",
            ),
            AcceptanceTest(
                title="a direct push to the default branch is allowed in single-branch mode",
                command="git push origin main",
                description=(
                    "With branches.mode: single-branch a direct commit pushed to the default "
                    "branch is not refused (Plan 00654); squash routes and fast-forward "
                    "landings still are"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Never run: the harness cannot produce it",
                test_type=TestType.BLOCKING,
                harness_cannot_produce=(
                    "This repository runs branches.mode: feature-branch, and a session cannot "
                    "switch the mode. Covered by test_ancestry_preserving_merge.py and the "
                    "Plan 00654 client-mode probe in a single-branch fixture"
                ),
            ),
        ]


#: Throwaway repositories the state-dependent acceptance tests build.
_FF_REPO: Final[str] = "untracked/acceptance-ancestry-ff"
_PUSH_REPO: Final[str] = "untracked/acceptance-ancestry-push"
_GIT_ID: Final[str] = "-c user.email=acceptance@example.invalid -c user.name=acceptance"
_FF_SETUP: Final[str] = (
    f"rm -rf {_FF_REPO} && git init -q -b main {_FF_REPO} "
    f"&& git -C {_FF_REPO} {_GIT_ID} commit -q --allow-empty -m root "
    f"&& git -C {_FF_REPO} checkout -q -b topic "
    f"&& git -C {_FF_REPO} {_GIT_ID} commit -q --allow-empty -m work "
    f"&& git -C {_FF_REPO} checkout -q main"
)
_PUSH_SETUP: Final[str] = (
    f"rm -rf {_PUSH_REPO} {_PUSH_REPO}.git && git init -q --bare -b main {_PUSH_REPO}.git "
    f"&& git init -q -b main {_PUSH_REPO} "
    f'&& git -C {_PUSH_REPO} remote add origin "$PWD/{_PUSH_REPO}.git" '
    f"&& git -C {_PUSH_REPO} {_GIT_ID} commit -q --allow-empty -m root "
    f"&& git -C {_PUSH_REPO} push -q origin main "
    f"&& echo direct > {_PUSH_REPO}/direct.txt && git -C {_PUSH_REPO} add direct.txt "
    f"&& git -C {_PUSH_REPO} {_GIT_ID} commit -q -m direct"
)
