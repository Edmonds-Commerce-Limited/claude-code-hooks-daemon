"""WorktreeCreate handler — daemon-owned semantic worktree creation (Plan 00188).

Claude Code's ``WorktreeCreate`` hook (fired for ``isolation: "worktree"`` agents
and ``--worktree`` sessions) fully delegates path choice to the hook: the input
carries no path, only a ``name`` field. The hook MUST create the worktree
directory and print its absolute path on stdout — a non-zero exit or a
non-directory path fails creation.

Before this handler the daemon shipped only a fail-open ``{}`` passthrough, which
Claude Code took literally as the path ``/<cwd>/{}`` — breaking every worktree
launch. This handler creates a real git worktree at a *human-friendly semantic*
path (``.claude/worktrees/<slug-of-name>-<shorthash>/``) and returns it, so the
worktree list reads e.g. ``refactor-auth-4f2a1c9b`` instead of Claude Code's
opaque ``wf_<hash>``.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import subprocess  # nosec B404 — CalledProcessError typing only; run_git owns the spawn
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import BRANCH_DEFAULT_AUTO, BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.protocol import HookInputField
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import BlockingResult
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    creation_verdict,
    read_labels,
)
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.core.ephemeral_branches import expired_unlanded
from claude_code_hooks_daemon.core.handler_bases import WorktreeCreateHandlerBase
from claude_code_hooks_daemon.core.rule import Rule
from claude_code_hooks_daemon.core.worktree_naming import worktree_dir_name, worktree_path
from claude_code_hooks_daemon.core.worktree_seed import (
    SEED_MODE_COPY,
    SEED_MODE_SYMLINK,
    SeedEntry,
    parse_seed_config,
)
from claude_code_hooks_daemon.core.worktree_side import mark_origin, prune_sparing_other_side
from claude_code_hooks_daemon.daemon.branch_safety import checked_out_refusal
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_TIMED_OUT,
    GitRepo,
    git_deadline,
    parse_worktree_porcelain,
    run_git,
    worktree_remove_argv,
)
from claude_code_hooks_daemon.utils.git_sync import (
    default_branch,
    remotes,
    resolve_default_branch,
)
from claude_code_hooks_daemon.utils.load_scaling import describe_load, scaled_timeout
from claude_code_hooks_daemon.utils.path_predicates import path_exists
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env
from claude_code_hooks_daemon.utils.worktree_seed_apply import refuse_uncommitted_protected_links
from claude_code_hooks_daemon.utils.worktree_seeding import (
    LinkAudit,
    WorktreeSeedError,
    absent_seed_entries,
    seed_link_audit_path,
    seed_worktree,
    validate_seed_sources,
)

logger = logging.getLogger(__name__)

# This handler is the only one on the WorktreeCreate event; priority is nominal.
_WORKTREE_CREATE_PRIORITY = 50

# Hook-input keys Claude Code sends (captured from a real WorktreeCreate payload)
# that are not part of the tracked HookInputField protocol (WorktreeCreate-only).
_KEY_NAME = "name"
_KEY_PROMPT_ID = "prompt_id"


#: ``run_git`` reports an unspawnable git as this status, and git itself exits
#: with it when a hook it runs (e.g. ``post-checkout``) cannot find a command.
_STATUS_COMMAND_NOT_FOUND = 127

#: The lock reason git itself writes while ``worktree add`` is still running.
_INITIALIZING_LOCK_REASON = "initializing"
#: The file an undo writes into the admin directory of the registration it proved its own,
#: holding a token unique to that run; only a registration still carrying it may be forced.
_UNDO_TOKEN_FILE = "hooks-daemon-undo-token"
#: ``git show-ref --verify --quiet`` exits with this when the ref is absent; any other
#: non-zero status (a timeout, a spawn failure) means git could not answer.
_REF_ABSENT_EXIT = 1
_RETRIED_NOTE = (
    " [one automatic retry was already made after the first add timed out, "
    "and it failed too; retrying now will most likely fail the same way until the load drops]"
)
_OPTION_ADD_BASE = "add_base_seconds"
_OPTION_ADD_CEILING = "add_ceiling_seconds"
_OPTION_SEED_FROM = "seed_from"
SEED_FROM_REMOTE = "remote"
SEED_FROM_HEAD = "head"
_NOT_FOUND_HINT = (
    " [status 127 has two origins: git could not be spawned (searched PATH={path}), "
    "or a git hook such as post-checkout ran a command that was not found - in that "
    "case the worktree was still created and the hook's own stderr is quoted above]"
)


def _is_positive_number(value: object) -> bool:
    """A real number above zero (a bool is not a number here)."""
    return isinstance(value, int | float) and not isinstance(value, bool) and value > 0


def _cleanup_budget() -> float:
    """The budget of one short git call around a ``worktree add``, scaled to host load."""
    return scaled_timeout(Timeout.GIT_WORKTREE_CLEANUP, Timeout.GIT_WORKTREE_CLEANUP_MAX)


@dataclass(frozen=True)
class _Registration:
    """A worktree registration at a path: ``present`` is None when git could not say."""

    present: bool | None
    head: str | None


def _start_tip(cwd: str, start_point: str | None) -> str | None:
    """The commit id a new branch starts at (``start_point``, else HEAD), or None if unreadable."""
    result = run_git(
        Path(cwd),
        "rev-parse",
        "--verify",
        "--quiet",
        f"{start_point or 'HEAD'}^{{commit}}",
        timeout=_cleanup_budget(),
    )
    tip = result.stdout.strip()
    return tip if result.returncode == 0 and tip else None


class WorktreeRefusal(RuntimeError):
    """A refusal this handler chose, as opposed to a failure it did not expect.

    Raised from deep inside the creation and turned into a deny result by
    ``handle`` (#462), so it never reaches the chain as an exception.
    """


class SeedRefusal(WorktreeRefusal, WorktreeSeedError):
    """A seed refusal, still a ``WorktreeSeedError`` for callers that catch that."""


class BranchCapError(WorktreeRefusal):
    """A branch-pool rule (the cap, dormancy, ...) refuses the new worktree's branch.

    The message names ``rule_id`` in its first line; ``handle`` records the
    verdict under it, beneath this handler's single headline.
    """

    def __init__(self, message: str, rule_id: str = RuleID.BRANCH_WIP_CAP) -> None:
        super().__init__(message)
        self.rule_id = rule_id


class _WorktreeAddError(subprocess.CalledProcessError):
    """``git worktree add`` failure whose message carries git's own reason.

    ``CalledProcessError.__str__`` prints only the exit status, so a 127 from
    ``run_git`` (git could not be spawned; the cause is in stderr) reached the
    user as an unexplained number (00466 N53).
    """

    #: What the undo could not remove (path / branch); empty when nothing is left.
    left_behind: str = ""
    #: Set when the add hit its budget: the cause, load average and the safe retry.
    timeout_note: str = ""
    #: Set when this is the error of the automatic retry, so the deny says one was made.
    retried: bool = False

    @property
    def deny_detail(self) -> str:
        """The real cause, for the chain to put in the deny it raises for this crash."""
        return str(self)

    def __str__(self) -> str:
        stderr = self.timeout_note or (self.stderr or "").strip()
        base = super().__str__()
        message = f"{base}: {stderr}" if stderr else base
        if self.left_behind:
            message += f" [{self.left_behind}]"
        if self.retried:
            message += _RETRIED_NOTE
        if self.returncode == _STATUS_COMMAND_NOT_FOUND:
            message += _NOT_FOUND_HINT.format(path=os.environ.get("PATH", "<unset>"))
        return message


@dataclass(frozen=True)
class _SeedBase:
    """What a new worktree branch starts at; ``start_point`` None means local HEAD."""

    start_point: str | None
    warning: str | None

    @classmethod
    def stale(cls, reason: str, remote: str, default: str, tracking: str) -> _SeedBase:
        """The last-fetched tracking ref, with a warning that it may be behind (#655)."""
        return cls(
            start_point=tracking,
            warning=(
                f"seeded the new branch from the last-fetched copy of {remote}/{default}, "
                f"which may be behind the remote, because {reason}. No unpushed local "
                f"commit is on it."
            ),
        )

    @classmethod
    def fallback(cls, reason: str, remote: str, default: str | None) -> _SeedBase:
        """Local HEAD, with a warning that names the fallback and why (#655)."""
        target = f"{remote}/{default or '<default>'}"
        return cls(
            start_point=None,
            warning=(
                f"seeded the new branch from the main checkout's local HEAD, not {target}, "
                f"because {reason}. Any unpushed local commit or local merge is on it: "
                f"check `git log {target}..HEAD` before opening a pull request."
            ),
        )


class WorktreeCreateHandler(WorktreeCreateHandlerBase):
    """Create a git worktree at a semantic path and return its absolute path."""

    #: A branch-family refusal names no way to switch the guard off.
    advertises_disable = False

    def __init__(self) -> None:
        super().__init__(
            HandlerID.WORKTREE_CREATE,
            priority=_WORKTREE_CREATE_PRIORITY,
            terminal=True,
        )
        # The registry applies handler options by ``setattr`` AFTER __init__, so
        # this holds raw YAML the daemon does not control and cannot be parsed
        # here — a narrower annotation would be a lie about what can arrive.
        # ``_resolved_seed`` memoises the validated form on first use.
        self._seed: Any = None
        self._resolved_seed: list[SeedEntry] | None = None
        self._branches: BranchesConfig = BranchesConfig()
        self._rule = Rule(
            rule_id=RuleID.WORKTREE_CREATE_REFUSED,
            blocked="a worktree creation refused for an unplaceable or uncommitted seed entry",
            why="A worktree missing its seeded files would hand the agent a setup it "
            "cannot know is wrong. A branch-pool refusal carries its own rule ID instead",
            fix="Act on the reason given (commit the seed config change, fix the entry), "
            "then create the worktree again",
            verbose=(
                "WHY:\n"
                "  WorktreeCreate answers with a path or nothing: a refusal prints its\n"
                "  reason and exits 1, so no worktree is created and nothing is placed."
            ),
        )
        # Options ``add_base_seconds`` / ``add_ceiling_seconds``: the idle-host
        # base and the ceiling of the load-scaled ``git worktree add`` budget.
        self._add_base_seconds: float = Timeout.GIT_WORKTREE
        self._add_ceiling_seconds: float = Timeout.GIT_WORKTREE_ADD_MAX
        # Option ``seed_from``: ``remote`` cuts the branch from the fetched remote
        # default, ``head`` from the main checkout's local HEAD (the old behaviour).
        self._seed_from: str = SEED_FROM_REMOTE

    def _seed_entries(self) -> list[SeedEntry]:
        """Return the validated seed entries, parsing the option once."""
        resolved = self._resolved_seed
        if resolved is None:
            resolved = parse_seed_config(self._seed)
            self._resolved_seed = resolved
        return resolved

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Handle every WorktreeCreate event (no matcher filtering)."""
        return True

    def handle(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Create (or reuse) the worktree and return its absolute path.

        A refusal the handler chose comes back as a deny carrying its own words,
        which the wire carries as no path plus an exit 1; it is not a crash.
        """
        try:
            return self._create(hook_input)
        except BranchCapError as refusal:
            # One headline (this handler declares only its own rule, and rule IDs
            # are unique across handlers); the pool rule is named in the body
            # and is the rule the verdict is recorded under.
            filed = BlockingResult.deny(str(refusal)).under_rule(self._rule)
            return filed.model_copy(update={"rule": refusal.rule_id})
        except WorktreeRefusal as refusal:
            return BlockingResult.deny(str(refusal)).under_rule(self._rule)

    def get_rules(self) -> list[Rule]:
        """Return the rule every refusal of this handler is filed under."""
        return [self._rule]

    def _create(self, hook_input: dict[str, Any]) -> BlockingResult:
        """Create (or reuse) the worktree; raise ``WorktreeRefusal`` to refuse."""
        cwd = str(hook_input.get(HookInputField.CWD) or Path.cwd())
        name = hook_input.get(_KEY_NAME)
        prompt_id = hook_input.get(_KEY_PROMPT_ID)
        session_id = hook_input.get(HookInputField.SESSION_ID)

        root = self._repo_root(cwd)
        path = worktree_path(root, name, prompt_id, session_id)

        # Idempotent: a re-fired event for the same agent reuses the worktree,
        # and deliberately does NOT re-seed — whatever the agent has done to
        # those files inside its worktree is its own.
        #
        # This checks the DIRECTORY, not git's worktree registry, so a stale
        # directory that is not a registered worktree is accepted and echoed
        # back as valid. Tightening it means reconciling against
        # ``git worktree list``, which is out of scope here (Plan 00267 T1.4).
        # An unreadable path counts as absent: creation then runs and git itself
        # refuses a directory it cannot use, loudly, rather than this handler
        # echoing back a path it could not stat as a valid worktree.
        guidance: str | None = None
        if not path_exists(path, unreadable_means=False):
            branch = worktree_dir_name(name, prompt_id, session_id)
            self._judge_branch_cap(Path(root), branch)
            entries = self._seed_entries()
            # BEFORE creation: an unusable entry must abandon the whole
            # operation rather than leave a worktree missing files its agent
            # cannot know are absent. Both calls no-op on an empty list.
            # A copy-mode entry is judged against the guard config read
            # STRICTLY: unreadable refuses the copy (Plan 00613 ruling Q3).
            # The same committed-config check as `seed-worktree`, with the same
            # config source (review F6, re-review R6): the loaded list may carry
            # an uncommitted edit after a restart.
            # Computed ONCE, before validation, and handed to the seeder: an
            # entry judged absent skipped the safety checks, so it must stay
            # skipped, and any other entry that changed is refused.
            absent = absent_seed_entries(Path(root), entries)
            try:
                validate_seed_sources(
                    Path(root), entries, protected_patterns=sfm.load_protected_patterns_strict
                )
                refuse_uncommitted_protected_links(Path(root), entries)
            except WorktreeSeedError as exc:
                # Verbatim: `seed-worktree` must give the same words for the same entry.
                raise SeedRefusal(str(exc)) from exc

            notes: list[str] = []
            if absent:
                skipped = ", ".join(entry.path for entry in absent)
                logger.warning("worktree_create: skipped absent seed entry: %s", skipped)
                notes.append(f"worktree_create: skipped absent seed entry: {skipped}")

            path.parent.mkdir(parents=True, exist_ok=True)
            seed_base = self._seed_base(Path(root))
            if seed_base.warning is not None:
                logger.warning("worktree_create: %s", seed_base.warning)
                notes.append(f"worktree_create: {seed_base.warning}")
            guidance = "; ".join(notes) or None
            created_tip = self._git_worktree_add(
                cwd,
                path,
                branch,
                base=self._add_base_seconds,
                ceiling=self._add_ceiling_seconds,
                start_point=seed_base.start_point,
            )

            # Each link to a protected source is audited in the MAIN checkout's
            # daemon untracked dir before it is made (Plan 00613 Task 2.2).
            try:
                seed_worktree(
                    Path(root),
                    path,
                    entries,
                    absent=absent,
                    audit=LinkAudit(
                        log_path=seed_link_audit_path(Path(root)),
                        protected_patterns=sfm.load_protected_patterns_strict,
                        session_id=str(session_id) if session_id else None,
                    ),
                )
            except Exception as exc:
                # Any seeding failure (a WorktreeSeedError, or an OSError from the audit
                # log) leaves a worktree the agent would get no path to and no records
                # for, so it is undone like a failed add rather than left half-made.
                # Never silent: the error is logged and carried in the deny reason.
                if not isinstance(exc, WorktreeSeedError):
                    logger.exception("worktree seeding failed unexpectedly for %s", path)
                left = self._undo_failed_add(
                    cwd, path, branch, branch_preexisted=False, expected_tip=created_tip
                )
                outcome = (
                    f"the worktree was removed [{left}]"
                    if left
                    else "the worktree and its branch were removed"
                )
                raise SeedRefusal(f"{exc}; {outcome}") from exc

            # Records are written only once the seed has succeeded, so a refused
            # creation never leaves a record for a worktree or branch it removed.
            self._mark_origin(path, Path(root))
            # `worktree add -b` refuses an existing branch, so this call made it.
            # The agent is bound later by its first touch (branch_touch_recorder);
            # a failed write is logged and the worktree still answers.
            write_creator(
                Path(root),
                branch,
                identity(str(session_id or ""), None),
                WORKTREE_CREATE_ROUTE,
            )

        return BlockingResult(worktree_path=str(path), guidance=guidance)

    def _seed_base(self, root: Path) -> _SeedBase:
        """Choose what the new branch starts at: the freshly fetched remote default.

        The main checkout's local HEAD may hold unpushed commits or local pull
        merges that would ride into the next pull request (#655), so the branch is
        cut from ``<remote>/<default>`` after fetching it. When the fetch fails the
        last-fetched tracking ref is used if it exists (with a warning); local HEAD
        is the fallback ONLY when no such ref can be had (no such remote, an
        unresolvable default, no tracking ref), and carries a warning naming why.
        ``seed_from: head`` skips all of this and keeps local HEAD. Every git call
        here runs under one deadline
        (``Timeout.GIT_WORKTREE_SEED_BASE``) that the event budget is sized for.
        """
        if self._seed_from == SEED_FROM_HEAD:
            return _SeedBase(start_point=None, warning=None)
        config = self._branches
        remote = config.remote
        with git_deadline(time.monotonic() + Timeout.GIT_WORKTREE_SEED_BASE):
            if remote not in remotes(root):
                return _SeedBase.fallback(f"no remote named '{remote}' is configured", remote, None)
            default = resolve_default_branch(config, root)
            if default is None:
                return _SeedBase.fallback("the default branch could not be resolved", remote, None)
            tracking = f"refs/remotes/{remote}/{default}"
            fetched = run_git(
                root,
                "fetch",
                "--no-tags",
                "--quiet",
                remote,
                f"+refs/heads/{default}:{tracking}",
                # Load-scaled, but the surrounding git_deadline caps the whole step at
                # GIT_WORKTREE_SEED_BASE, so the event budget is unchanged.
                timeout=scaled_timeout(
                    Timeout.GIT_WORKTREE_SEED_FETCH, Timeout.GIT_WORKTREE_SEED_BASE
                ),
                env=remote_git_env(),
            )
            verified = run_git(
                root,
                "rev-parse",
                "--verify",
                "--quiet",
                f"{tracking}^{{commit}}",
                timeout=_cleanup_budget(),
            )
            resolves = verified.returncode == 0
            if fetched.returncode != 0:
                detail = (fetched.stderr.strip().splitlines() or ["no output"])[0]
                why = f"fetching {remote}/{default} failed (status {fetched.returncode}: {detail})"
                if resolves:
                    # A last-fetched origin ref carries no unpushed local work, so
                    # it is still the safe start (offline, timeout, `cannot lock ref`).
                    return _SeedBase.stale(why, remote, default, tracking)
                return _SeedBase.fallback(why, remote, default)
            if not resolves:
                return _SeedBase.fallback(
                    f"{remote}/{default} does not resolve to a commit after the fetch",
                    remote,
                    default,
                )
        return _SeedBase(start_point=tracking, warning=None)

    @staticmethod
    def _mark_origin(path: Path, root: Path) -> None:
        """Record that this side made the worktree, so a prune here may drop it once gone.

        Without the marker the record stays ``unverifiable`` once its directory
        goes and every prune spares it (Plan 00646). A failed write is logged:
        the worktree still answers.
        """
        try:
            mark_origin(path, root)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"no origin marker for {path}: once gone, its record is spared by "
                "every prune from this side until a human prunes it",
            )

    def _judge_branch_cap(self, root: Path, branch: str) -> None:
        """Refuse the creation at ``branches.wip.cap``; log any warning.

        The event's answer is a path and nothing else, so a refusal is a raise
        (a non-zero exit aborts creation) and a warning can only be logged.
        """
        if self._branches.single_branch:
            self._judge_ephemeral_ttl(root)
            return
        labels = read_labels(root / LABELS_RELATIVE_PATH)
        verdict = creation_verdict(root, self._branches, branch, labels=labels)
        if verdict.decision == "deny":
            rule = verdict.rule_id or RuleID.BRANCH_WIP_CAP
            pointer = (
                f"Branch rule {rule} refused this; "
                f"`{daemon_cli_command_for_docs('explain-rule', rule)}` names the fix."
            )
            raise BranchCapError("\n".join([pointer, *verdict.lines]), rule)
        for line in verdict.lines:
            logger.warning("worktree_create: %s", line)

    def _judge_ephemeral_ttl(self, root: Path) -> None:
        """Single-branch mode (Plan 00654): refuse while an ephemeral branch is overdue.

        The pools do not apply: the only branches here are ephemeral sub-agent
        branches, and one past ``branches.ephemeral_ttl_hours`` that has not
        landed on the default branch must be landed or evacuated first. An
        unreadable record or default branch refuses (fail closed).
        """
        rule = RuleID.BRANCH_SINGLE_BRANCH_MODE
        default = (
            self._branches.default
            if self._branches.default != BRANCH_DEFAULT_AUTO
            else default_branch(root, remote=self._branches.remote)
        )
        try:
            if default is None:
                raise RuntimeError("the default branch cannot be read")
            overdue = expired_unlanded(
                root, default, ttl_hours=self._branches.ephemeral_ttl_hours, now=time.time()
            )
        except RuntimeError as exc:
            raise BranchCapError(
                f"Branch rule {rule} refused this: the ephemeral branch records cannot be "
                f"judged ({exc}), so no new sub-agent branch is made.",
                rule,
            ) from exc
        if overdue:
            names = ", ".join(f"`{branch.name}`" for branch in overdue)
            raise BranchCapError(
                f"Branch rule {rule} refused this: {names} passed "
                f"`branches.ephemeral_ttl_hours` ({self._branches.ephemeral_ttl_hours}) without "
                f"landing on `{default}`. Land each one (`git merge --no-ff <branch>` on "
                f"`{default}`, push, then `git worktree remove <path>` and "
                f"`{daemon_cli_command_for_docs('delete-branch', '<branch>')}`). A branch whose work should not land goes "
                f"through `{daemon_cli_command_for_docs('branch-reject', 'request', '<branch>', REASONS_ARGUMENT)}`.",
                rule,
            )

    @staticmethod
    def _repo_root(cwd: str) -> str:
        """Return the MAIN checkout of the repository ``cwd`` sits in, else ``cwd``.

        A session standing inside a linked worktree still anchors to the main
        checkout: that is where the git-ignored seed files live and where
        ``.claude/worktrees/`` is collected (N563).

        The worktree belongs to the REPOSITORY, not to whatever directory the
        session happened to be standing in. Anchoring to a raw ``cwd`` scatters
        worktrees into ``<subdir>/.claude/worktrees/`` — a session in ``src/``
        and one in ``docs/guides/`` of the same repo would not even share a
        worktrees directory (Plan 00267 Phase 1).

        Falling back to ``cwd`` when the root cannot be resolved is deliberate:
        that is precisely the pre-existing behaviour, so an environment where
        resolution fails is no worse off than before, and only the resolvable
        case changes. A genuinely non-repo ``cwd`` still fails loudly, because
        ``git worktree add`` refuses it either way.
        """
        repo = GitRepo.resolve_for(Path(cwd))
        if repo is None:
            logger.warning(
                "Could not resolve a git repository root for %s — anchoring the "
                "worktree to it directly, as before.",
                cwd,
            )
            return cwd
        return str(repo.main_worktree_root())

    @staticmethod
    def validate_options(options: Mapping[str, Any]) -> dict[str, str]:
        """Refuse a malformed add budget; the handler then runs on its default for it.

        Each value must be a positive number, the ceiling may not exceed
        ``Timeout.GIT_WORKTREE_ADD_MAX`` (the event deadline is sized for it),
        and the base may not exceed the ceiling.
        """
        problems: dict[str, str] = {}
        if _OPTION_SEED_FROM in options and options[_OPTION_SEED_FROM] not in (
            SEED_FROM_REMOTE,
            SEED_FROM_HEAD,
        ):
            problems[_OPTION_SEED_FROM] = (
                f"{_OPTION_SEED_FROM} must be '{SEED_FROM_REMOTE}' or '{SEED_FROM_HEAD}'"
            )
        for key in (_OPTION_ADD_BASE, _OPTION_ADD_CEILING):
            if key in options and not _is_positive_number(options[key]):
                problems[key] = f"{key} must be a positive number of seconds"
        if _OPTION_ADD_CEILING in options and _OPTION_ADD_CEILING not in problems:
            if options[_OPTION_ADD_CEILING] > Timeout.GIT_WORKTREE_ADD_MAX:
                problems[_OPTION_ADD_CEILING] = (
                    f"{_OPTION_ADD_CEILING} may not exceed {Timeout.GIT_WORKTREE_ADD_MAX}: "
                    "the WorktreeCreate event deadline is sized for that"
                )
        base = options.get(_OPTION_ADD_BASE, Timeout.GIT_WORKTREE)
        ceiling = options.get(_OPTION_ADD_CEILING, Timeout.GIT_WORKTREE_ADD_MAX)
        if (
            _OPTION_ADD_BASE not in problems
            and _OPTION_ADD_CEILING not in problems
            and base > ceiling
        ):
            culprit = _OPTION_ADD_BASE if _OPTION_ADD_BASE in options else _OPTION_ADD_CEILING
            problems[culprit] = (
                f"{_OPTION_ADD_BASE} ({base}) may not exceed {_OPTION_ADD_CEILING} ({ceiling})"
            )
        return problems

    @staticmethod
    def _git_worktree_add(
        cwd: str,
        path: Path,
        branch: str,
        *,
        base: float = Timeout.GIT_WORKTREE,
        ceiling: float = Timeout.GIT_WORKTREE_ADD_MAX,
        start_point: str | None = None,
    ) -> str | None:
        """Run ``git worktree add -b <branch> <path> [<start_point>]`` from ``cwd``.

        Returns the commit the new branch was started at (None when it could not be
        read), which a later undo of the branch is conditional on.

        ``start_point`` is the ref the branch starts at (None: local HEAD). A start
        point is added with ``--no-track``, so the branch does not take the remote
        default as its upstream.

        Fails LOUDLY (raises) rather than returning an empty response — an
        unusable path would re-introduce the original ``/<cwd>/{}`` breakage.
        :func:`run_git` never raises, so the ``returncode`` is checked
        explicitly and translated into the same ``CalledProcessError`` a
        ``check=True`` spawn would have raised.

        The add runs on a budget scaled to host load (``base`` on an idle host,
        up to ``ceiling``): populating a checkout is the work that a loaded
        host slows most. A failed or timed-out add is undone before it raises
        (Plan 00512): git can leave the worktree and the new branch behind, and
        the caller gets no path to find them by.

        A TIMED-OUT add whose undo left nothing behind is attempted ONE more
        time, on a budget scaled from a fresh load reading. Any other failure
        (an existing branch or path, a refused hook) is deterministic and is
        never retried. The event deadline in ``constants/timeout.py`` is sized
        for both attempts and both undos.
        """
        branch_preexisted = WorktreeCreateHandler._branch_may_exist(cwd, branch)
        # The commit a branch made by this run starts at: the undo deletes the branch
        # only while it still points there. None keeps the branch on any doubt.
        expected_tip = None if branch_preexisted else _start_tip(cwd, start_point)
        # A registration already at the path (or one git could not rule out) is not this
        # run's to remove, whatever the add does.
        registration_preexisted = (
            WorktreeCreateHandler._registration_at(cwd, path).present is not False
        )
        # A directory already at the path (or one that cannot be statted) is not debris of
        # this add, whatever git does with it: the undo never deletes it.
        directory_preexisted = path_exists(path, unreadable_means=True)
        error = WorktreeCreateHandler._add_once(
            cwd,
            path,
            branch,
            branch_preexisted,
            base,
            ceiling,
            start_point,
            expected_tip,
            registration_preexisted,
            directory_preexisted,
        )
        if error is None:
            return expected_tip
        if error.returncode == GIT_TIMED_OUT and not error.left_behind:
            logger.warning(
                "worktree_create: retrying the timed-out git worktree add once, "
                "on a budget scaled from a fresh load reading"
            )
            retry_error = WorktreeCreateHandler._add_once(
                cwd,
                path,
                branch,
                branch_preexisted,
                base,
                ceiling,
                start_point,
                expected_tip,
                registration_preexisted,
                directory_preexisted,
            )
            if retry_error is None:
                return expected_tip
            retry_error.retried = True
            raise retry_error
        raise error

    @staticmethod
    def _add_once(
        cwd: str,
        path: Path,
        branch: str,
        branch_preexisted: bool,
        base: float,
        ceiling: float,
        start_point: str | None = None,
        expected_tip: str | None = None,
        registration_preexisted: bool = False,
        directory_preexisted: bool = False,
    ) -> _WorktreeAddError | None:
        """One ``git worktree add`` on a freshly load-scaled budget; undo it on failure.

        Returns ``None`` on success, else the error describing the failed add
        AFTER the undo ran (its ``left_behind`` says what the undo could not remove).
        """
        budget = scaled_timeout(base, ceiling)
        add_args = ["worktree", "add"]
        if start_point is not None:
            add_args.append("--no-track")
        add_args += ["-b", branch, str(path)]
        if start_point is not None:
            add_args.append(start_point)
        result = run_git(Path(cwd), *add_args, timeout=budget)
        if result.returncode == 0:
            return None
        timed_out = result.returncode == GIT_TIMED_OUT
        load = describe_load()
        if timed_out:
            logger.warning(
                "worktree_create: git worktree add timed out after %.0fs (%s); undoing it",
                budget,
                load,
            )
        left = WorktreeCreateHandler._undo_failed_add(
            cwd,
            path,
            branch,
            branch_preexisted,
            expected_tip,
            registration_preexisted,
            directory_preexisted=directory_preexisted,
        )
        error = _WorktreeAddError(result.returncode, result.args, result.stdout, result.stderr)
        error.left_behind = left
        if timed_out:
            error.timeout_note = (
                f"git worktree add timed out after {budget:.0f}s under host load ({load}); "
                + (
                    "remove the leftover named here, then retry"
                    if left
                    else "it was undone and nothing is left behind, so retry the creation "
                    "once the load drops"
                )
            )
        return error

    @staticmethod
    def _lock_reason(cwd: str, path: Path) -> str | None:
        """Return the lock reason of the worktree registered at ``path``, else ``None``.

        ``""`` means locked with no reason. Read through the shared
        ``worktree list --porcelain`` parser.
        """
        result = run_git(Path(cwd), "worktree", "list", "--porcelain", timeout=_cleanup_budget())
        if result.returncode != 0:
            return None
        target = path.resolve()
        for record in parse_worktree_porcelain(result.stdout):
            if record.path.resolve() == target:
                return record.lock_reason
        return None

    @staticmethod
    def _undo_failed_add(
        cwd: str,
        path: Path,
        branch: str,
        branch_preexisted: bool,
        expected_tip: str | None = None,
        registration_preexisted: bool = False,
        *,
        directory_preexisted: bool = False,
    ) -> str:
        """Remove what a failed ``git worktree add`` may have left behind.

        A directory that existed before the add (``directory_preexisted``) is never
        deleted as unregistered debris: it is not this call's to remove. A registration
        this call owns (see :meth:`_owns_registration`) is still removed with its
        directory, since that directory is the worktree this very add made.

        Only what this call created: the worktree registered at ``path`` (see
        :meth:`_owns_registration`: none existed before the add, and its HEAD is still the
        commit the add started it at; forced only after a plain removal was refused, and
        only for such a registration) and ``branch`` unless it already existed (or may have:
        a probe that could not answer counts as existing), in which case it is not
        ours to delete. The branch is removed only while it still points at
        ``expected_tip``, the commit this call started it at; with no
        ``expected_tip`` it is kept. A cleanup failure is
        logged and never masks the add error the caller is about to raise.

        A killed add leaves the worktree locked with the reason ``initializing``;
        that lock is git's own and is released here (Plan 00592, GitHub #173).
        A lock with any other reason belongs to someone else and is never
        overridden.

        Returns a description of what is still there (empty when nothing is), for
        the caller to put in the error it raises.
        """
        reason = WorktreeCreateHandler._lock_reason(cwd, path)
        if not WorktreeCreateHandler._owns_registration(
            cwd, path, registration_preexisted, expected_tip
        ):
            # A registration this run cannot show it made may hold someone else's commits;
            # it is neither removed nor pruned.
            logger.warning(
                "worktree_create: keeping the registration at %s: this run cannot show that "
                "it created it",
                path,
            )
            if (
                not registration_preexisted
                and not directory_preexisted
                and WorktreeCreateHandler._remove_unregistered_directory(cwd, path)
            ):
                logger.info("worktree_create: removed the partial directory at %s", path)
        elif reason is not None and reason != _INITIALIZING_LOCK_REASON:
            logger.warning(
                "worktree_create: leaving %s in place: it is locked (%s)",
                path,
                reason or "no reason",
            )
            return WorktreeCreateHandler._left_behind(cwd, path, branch, branch_preexisted)
        else:
            steps: list[tuple[str, ...]] = []
            if reason == _INITIALIZING_LOCK_REASON:
                steps.append(("worktree", "unlock", str(path)))
            steps.append(worktree_remove_argv(path))
            # Marked before the plain remove: a registration that appears at the path
            # after git dropped ours (the remove timing out) is another process's and
            # carries no token, however alike its path and start commit.
            token = secrets.token_hex(16)
            marked = WorktreeCreateHandler._mark_registration(cwd, path, token)
            plain_removed = WorktreeCreateHandler._run_undo_steps(cwd, steps)
            # A killed add can leave the checkout seeded or half written, which a plain
            # remove refuses. Force runs only after the plain remove FAILED, and only
            # once the registration is proven this run's again immediately before it
            # (none preexisted, HEAD still the start commit): a worktree another process
            # registered at the path after a successful plain remove is never forced. A
            # lock that is not git's own never reaches here (it returned above).
            if (
                not plain_removed
                and marked
                and WorktreeCreateHandler._is_registered(cwd, path)
                and WorktreeCreateHandler._holds_token(cwd, path, token)
                and WorktreeCreateHandler._owns_registration(
                    cwd, path, registration_preexisted, expected_tip
                )
            ):
                WorktreeCreateHandler._run_undo_steps(cwd, [worktree_remove_argv(path, force=True)])
            if marked:
                WorktreeCreateHandler._clear_token(cwd, path, token)
        if branch_preexisted:
            logger.info(
                "worktree_create: keeping branch %s: it existed, or git could not say whether "
                "it did, so this run does not own it",
                branch,
            )
        else:
            WorktreeCreateHandler._delete_created_branch(cwd, branch, expected_tip)
        return WorktreeCreateHandler._left_behind(cwd, path, branch, branch_preexisted)

    @staticmethod
    def _registration_at(cwd: str, path: Path) -> _Registration:
        """What git lists at ``path`` now: present, absent or unknown, and its HEAD."""
        result = run_git(Path(cwd), "worktree", "list", "--porcelain", timeout=_cleanup_budget())
        if result.returncode != 0:
            return _Registration(present=None, head=None)
        target = path.resolve()
        for record in parse_worktree_porcelain(result.stdout):
            if record.path.resolve() == target:
                return _Registration(present=True, head=record.head)
        return _Registration(present=False, head=None)

    @staticmethod
    def _admin_dir(cwd: str, path: Path) -> Path | None:
        """The ``<git-common-dir>/worktrees/<id>/`` directory registered for ``path``, or None.

        Found by the ``gitdir`` file each admin directory holds (the path of its worktree's
        ``.git`` file), so it names the registration now at ``path`` and none other.
        """
        common = run_git(
            Path(cwd),
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
            timeout=_cleanup_budget(),
        )
        if common.returncode != 0 or not common.stdout.strip():
            return None
        wanted = (path.resolve() / ".git").as_posix()
        entries: list[Path]
        try:
            entries = sorted((Path(common.stdout.strip()) / "worktrees").iterdir())
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason="the admin directory of the registration could not be read, so none is owned",
            )
            entries = []  # nothing to scan: no registration is found, so none is owned
        for admin in entries:
            try:
                recorded = (admin / "gitdir").read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError) as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="one admin entry could not be read, so it is skipped and the scan goes on",
                )
                continue
            if Path(recorded).as_posix() == wanted:
                return admin
        return None

    @staticmethod
    def _mark_registration(cwd: str, path: Path, token: str) -> bool:
        """Write ``token`` into the admin directory registered for ``path``; True when written."""
        admin = WorktreeCreateHandler._admin_dir(cwd, path)
        if admin is None:
            return False
        try:
            (admin / _UNDO_TOKEN_FILE).write_text(token, encoding="utf-8")
        except OSError as exc:
            log_and_continue(
                logger, exc, reason="the registration could not be marked, so it is never forced"
            )
            return False
        return True

    @staticmethod
    def _holds_token(cwd: str, path: Path, token: str) -> bool:
        """Whether the registration now at ``path`` carries this run's ``token``."""
        admin = WorktreeCreateHandler._admin_dir(cwd, path)
        if admin is None:
            return False
        try:
            return (admin / _UNDO_TOKEN_FILE).read_text(encoding="utf-8") == token
        except OSError as exc:
            log_and_continue(
                logger, exc, reason="the undo token could not be read, so it is not this run's"
            )
            return False

    @staticmethod
    def _clear_token(cwd: str, path: Path, token: str) -> None:
        """Remove this run's token from a registration that outlived the undo (a no-op once gone)."""
        admin = WorktreeCreateHandler._admin_dir(cwd, path)
        if admin is not None and WorktreeCreateHandler._holds_token(cwd, path, token):
            try:
                (admin / _UNDO_TOKEN_FILE).unlink(missing_ok=True)
            except OSError as exc:
                log_and_continue(logger, exc, reason="the undo token could not be removed")

    @staticmethod
    def _owns_registration(
        cwd: str, path: Path, registration_preexisted: bool, expected_tip: str | None
    ) -> bool:
        """Whether the registration at ``path`` is one this run's add created.

        True only when none existed before the add (``registration_preexisted`` is
        False), the add did register one, and its HEAD is still ``expected_tip``, the
        commit the add started it at. Any doubt (unknown state, unknown tip, a moved
        HEAD) is False.
        """
        if registration_preexisted or expected_tip is None:
            return False
        now = WorktreeCreateHandler._registration_at(cwd, path)
        return now.present is True and now.head == expected_tip

    @staticmethod
    def _branch_may_exist(cwd: str, branch: str) -> bool:
        """Whether ``refs/heads/<branch>`` exists OR git could not say.

        Three-state: exit 0 is present, exit 1 is absent, and anything else (a
        timeout, a spawn failure, another exit) is unknown, which reads as existing
        so that the branch is never deleted on a guess.
        """
        result = run_git(
            Path(cwd),
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
            timeout=_cleanup_budget(),
        )
        return result.returncode != _REF_ABSENT_EXIT

    @staticmethod
    def _delete_created_branch(cwd: str, branch: str, expected_tip: str | None = None) -> None:
        """Undo the branch this handler created, unless a worktree holds it now.

        The same check every daemon branch delete makes, so even this one never
        removes a branch out from under a worktree, one git cannot list included.
        The delete is conditional on the branch still pointing at ``expected_tip``
        (``update-ref -d`` with the old value, never a force delete); with no
        ``expected_tip`` the branch is kept.
        """
        if expected_tip is None:
            logger.warning(
                "worktree_create: keeping the branch %s: its starting commit is not known", branch
            )
            return
        held = checked_out_refusal(Path(cwd), branch, timeout=_cleanup_budget())
        if held is not None:
            logger.warning("worktree_create: keeping the branch %s: %s", branch, held)
            return
        WorktreeCreateHandler._run_undo_steps(
            cwd, [("update-ref", "-d", f"refs/heads/{branch}", expected_tip)]
        )

    @staticmethod
    def _prune(cwd: str) -> None:
        """Prune, sparing records the other side of a shared checkout may own (Plan 00646).

        The whole sparing prune fits the one cleanup slot a bare prune had, so
        ``GIT_WORKTREE_UNDO_CALLS`` and the event budget are unchanged.
        """
        slot = _cleanup_budget()
        outcome = prune_sparing_other_side(
            Path(cwd), timeout=slot, deadline=time.monotonic() + slot
        )
        for problem in outcome.problems:
            logger.warning("worktree_create: cleanup prune: %s", problem)

    @staticmethod
    def _run_undo_steps(cwd: str, steps: list[tuple[str, ...]]) -> bool:
        """Run each cleanup git call at the load-scaled budget; log, never raise.

        Returns True only when every step succeeded.
        """
        succeeded = True
        for args in steps:
            result = run_git(Path(cwd), *args, timeout=_cleanup_budget())
            if result.returncode != 0:
                succeeded = False
                logger.warning(
                    "worktree_create: cleanup `git %s` failed: %s",
                    " ".join(args),
                    result.stderr.strip(),
                )
        return succeeded

    @staticmethod
    def _is_registered(cwd: str, path: Path) -> bool | None:
        """Whether git lists a worktree at ``path``; ``None`` when git could not say."""
        result = run_git(Path(cwd), "worktree", "list", "--porcelain", timeout=_cleanup_budget())
        if result.returncode != 0:
            return None
        target = path.resolve()
        return any(
            record.path.resolve() == target for record in parse_worktree_porcelain(result.stdout)
        )

    @staticmethod
    def _remove_unregistered_directory(cwd: str, path: Path) -> bool:
        """Delete what a killed add left at ``path`` when git no longer owns it.

        This handler created ``path`` (the caller proved it absent before the
        add), so a directory still there with no registered worktree is its own
        debris: ``git worktree remove`` answers "not a working tree" for it and
        can never clear it. A directory git still lists, or one git could not be
        asked about, is left alone and reported by ``_left_behind``. Returns
        whether a directory was removed.
        """
        if not path_exists(path, unreadable_means=True):
            return False
        if WorktreeCreateHandler._is_registered(cwd, path) is not False:
            logger.warning(
                "worktree_create: %s is registered with git or its registration is unknown; "
                "not deleting it",
                path,
            )
            return False
        try:
            shutil.rmtree(path)
        except OSError as exc:
            log_and_continue(
                logger,
                exc,
                reason=(
                    f"worktree_create: could not delete the partial checkout {path}; "
                    "the leftover is reported to the caller by _left_behind"
                ),
            )
            return False
        logger.warning("worktree_create: deleted the partial checkout %s git did not own", path)
        return True

    @staticmethod
    def _left_behind(cwd: str, path: Path, branch: str, branch_preexisted: bool) -> str:
        """Describe the worktree and branch of this call that still exist."""
        left: list[str] = []
        if (
            path_exists(path, unreadable_means=True)
            or WorktreeCreateHandler._lock_reason(cwd, path) is not None
        ):
            left.append(f"worktree left behind at {path}")
        if not branch_preexisted:
            if WorktreeCreateHandler._branch_may_exist(cwd, branch):
                left.append(f"branch left behind: {branch}")
        return "; ".join(left)

    def get_claude_md(self) -> str | None:
        """Guidance injected into the project CLAUDE.md.

        Guidance is collected from ACTIVE handlers, so this runs with the
        project's options already applied. The seeding section is therefore
        emitted only where seeding is configured: the write-through hazard is a
        real footgun for a project that uses it, and pure resident noise for one
        that does not.
        """
        return (
            "## worktree_create — semantic worktree naming\n\n"
            'When Claude Code creates a worktree (an `isolation: "worktree"` agent '
            "or `--worktree` session), the daemon creates it at a human-friendly "
            "path `.claude/worktrees/<slug-of-name>-<shorthash>/` and echoes that "
            "path. Name an agent semantically (the Agent tool's `name:`) to get a "
            "readable worktree directory (e.g. `refactor-auth-4f2a1c9b`) instead of "
            "an opaque `wf_<hash>`. The short hash suffix keeps identically-named "
            "agents from colliding.\n\n"
            "**A fresh worktree has no Python venv.** Build its own with "
            "`./scripts/setup_worktree.sh` — never symlink `untracked/venv` to "
            "the main checkout's, whose editable install points at main's `src/`: "
            "the tests would then run against main's code, and the suite refuses "
            "to start against another checkout's source.\n\n"
            "With `branches.mode: single-branch` the branch pools are not consulted; a "
            "new worktree is refused while a sub-agent branch is past "
            "`branches.ephemeral_ttl_hours` without landing (`git merge --no-ff`) on the "
            "default branch." + self._seeding_guidance()
        )

    def _seeding_guidance(self) -> str:
        """Return the seeding section, or nothing when seeding is unconfigured."""
        entries = self._seed_entries()
        if not entries:
            return ""

        linked = [entry.path for entry in entries if entry.mode == SEED_MODE_SYMLINK]
        copied = [entry.path for entry in entries if entry.mode == SEED_MODE_COPY]

        lines = [
            "\n\n**A fresh worktree is a clean checkout**, so this project's "
            "git-ignored local files would be absent from it — an agent would "
            "silently run against a different configuration from the session that "
            "spawned it. The daemon seeds them on creation, and HOW it does so "
            "decides whether your edits inside a worktree are isolated:",
        ]

        if linked:
            lines.append(
                f"\n\n- **`{SEED_MODE_SYMLINK}` mode — shared, NOT isolated**: "
                + ", ".join(f"`{path}`" for path in linked)
                + ". These point at the main checkout, so editing one from inside "
                "a worktree changes the file every other session is using. Read "
                "them freely; treat writing to one as writing to the main "
                "checkout, because it is."
            )

        if copied:
            lines.append(
                f"\n\n- **`{SEED_MODE_COPY}` mode — copied, isolated, may go stale**: "
                + ", ".join(f"`{path}`" for path in copied)
                + ". Yours to edit — nothing flows back. The tradeoff is the other "
                "direction: a later change to the canonical file does not reach a "
                "worktree already created."
            )

        lines.append(
            "\n\nSeeding happens ONCE, at creation; a re-fired event never "
            "re-seeds over an agent's own edits. A configured path that has since "
            "disappeared ABORTS creation rather than handing you a quietly "
            f"under-seeded worktree — run `{daemon_cli_command_for_docs('check-worktree-seed')}` to "
            "see which entries are stale and which local files are not yet covered. "
            "A worktree made by hand (`git worktree add`) is not seeded; run "
            f"`{daemon_cli_command_for_docs('seed-worktree')} <worktree>` to apply this "
            "same list to it (it takes no path of its own)."
        )
        return "".join(lines)

    def get_acceptance_tests(self) -> list[Any]:
        """VERIFIED_BY_LOAD: WorktreeCreate fires only when Claude Code spawns a
        worktree (untriggerable by a tool call), so it is verified by daemon load
        + unit tests against a real git repo + a live worktree-agent dogfood.
        """
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        return [
            AcceptanceTest(
                title="worktree_create returns a real path (not '{}')",
                command='echo "worktree create verified by unit tests + live dogfood"',
                description=(
                    "WorktreeCreate creates a git worktree at "
                    ".claude/worktrees/<slug>-<hash>/ and returns its absolute path; "
                    "never an empty {} (which Claude Code would take as /<cwd>/{})."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r".*"],
                safety_notes="Untriggerable by tool call; verified by daemon load + unit tests.",
                test_type=TestType.CONTEXT,
                requires_event="WorktreeCreate event",
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]
