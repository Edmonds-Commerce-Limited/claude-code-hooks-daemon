"""``branch-block``: a branch that waits on a blocker the daemon can check (Plan 00637 D10).

BLOCKED is a state apart from parking: it runs no park clock and names its blocker, a
GitHub issue or pull request, a plan number, or another branch. Free text is refused, a
blocker already resolved is refused, and a branch blocker must itself be open work (not
parked, not blocked), so no chain or cycle of blocks escapes the park clock.

The block is a record in git config (``branch.<name>.hooksDaemonBlockedOn`` and
``...BlockedAt``). It ends when the blocker resolves (issue or PR closed, plan terminal,
branch merged or gone): the branch then reads as open work again. A blocker that cannot be
read counts as resolved, so an unreadable lookup never hides a branch from the open pool.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.core.branch_park import read_park_record
from claude_code_hooks_daemon.utils.git_config_write import (
    GitConfigLockError,
    run_git_config_write,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.github_issue_validity import (
    GhError,
    GhRunner,
    make_gh_runner,
)

_ON_KEY = "hooksDaemonBlockedOn"
_AT_KEY = "hooksDaemonBlockedAt"
_HEADS = "refs/heads/"
_CONFIG_KEY_ABSENT = 1

_ISSUE = re.compile(r"#(?P<n>[0-9]{1,9})")
_URL = re.compile(
    r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/(?P<kind>issues|pull)/(?P<n>[0-9]{1,9})/?"
)
_PLAN = re.compile(r"plan:(?P<n>[0-9]{1,9})", re.IGNORECASE)
_BRANCH_NAME = re.compile(r"[\w][\w./-]*")
_TERMINAL_PLAN_WORDS = ("complete", "cancelled", "canceled", "superseded", "done")


class BranchBlockError(Exception):
    """The block could not be written or read; nothing changed."""


@dataclass(frozen=True)
class Blocker:
    """A parsed blocker: ``issue``/``pr`` (``ident`` is the number, ``repo`` may name it),
    ``plan`` (the number) or ``branch`` (the name)."""

    kind: str
    ident: str
    repo: str | None = None

    @property
    def key(self) -> str:
        """The stored form, ``kind:ident`` (``kind:owner/repo#ident`` for a URL)."""
        if self.repo is not None:
            return f"{self.kind}:{self.repo}#{self.ident}"
        return f"{self.kind}:{self.ident}"


@dataclass(frozen=True)
class BlockRecord:
    """The stored block of a branch."""

    blocker: str
    blocked_at: int


@dataclass(frozen=True)
class Lookups:
    """Everything a block judgement asks of the outside, injectable so tests mock it.

    ``plan_status`` answers a plan's status text, or None when no such plan exists.
    ``default_ref`` is the ref a merged branch blocker is judged against.
    """

    gh: GhRunner
    plan_status: Callable[[int], str | None]
    default_ref: str


def _plan_status_reader(repo: Path) -> Callable[[int], str | None]:
    """Reads a plan's status text from the project's plan directory; None when no such plan."""

    def read(number: int) -> str | None:
        from claude_code_hooks_daemon.config.models import Config
        from claude_code_hooks_daemon.plan_finder import find_plans

        plan_dir = Config.load_or_default(Config.project_config_path(repo)).plan_workflow.directory
        for match in find_plans(repo, plan_dir, ""):
            if match.number == number:
                # A plan archived under Completed/ is terminal whatever its header says.
                archived = "Completed" in Path(match.path).parts
                return "Complete" if archived else (match.status or "?")
        return None

    return read


def default_lookups(repo: Path, default_ref: str) -> Lookups:
    """The real lookups: ``gh`` bounded by its lookup timeout, the project's plan tree."""
    return Lookups(
        gh=make_gh_runner(cwd=repo),
        plan_status=_plan_status_reader(repo),
        default_ref=default_ref,
    )


def parse_blocker(text: str) -> Blocker:
    """Parse ``--on``: ``#N``, an issue or PR URL, ``plan:N`` or a branch name.

    Raises:
        BranchBlockError: Free text or anything else that names no checkable blocker.
    """
    value = text.strip()
    if (match := _URL.fullmatch(value)) is not None:
        kind = "issue" if match["kind"] == "issues" else "pr"
        return Blocker(kind, match["n"], match["repo"])
    if (match := _ISSUE.fullmatch(value)) is not None:
        return Blocker("issue", match["n"])
    if (match := _PLAN.fullmatch(value)) is not None:
        return Blocker("plan", str(int(match["n"])))
    if value and _BRANCH_NAME.fullmatch(value) is not None and " " not in value:
        return Blocker("branch", value)
    raise BranchBlockError(
        f"{text!r} names no checkable blocker: use a GitHub issue or PR (#N or its URL), "
        "plan:N, or another branch's name"
    )


def _record_key(name: str, key: str) -> str:
    return f"branch.{name}.{key}"


def _config_write(repo: Path, *args: str) -> None:
    try:
        result = run_git_config_write(repo, *args)
    except GitConfigLockError as exc:
        raise BranchBlockError(str(exc)) from exc
    if result.returncode != 0:
        raise BranchBlockError(f"git config failed: {result.stderr.strip()}")


def read_block_records(repo: Path) -> dict[str, BlockRecord]:
    """Every complete block record in ``repo``, by branch name, in ONE git process."""
    pattern = rf"^branch\..+\.({_ON_KEY.lower()}|{_AT_KEY.lower()})$"
    result = run_git(repo, "config", "-z", "--get-regexp", pattern)
    if result.returncode == _CONFIG_KEY_ABSENT:
        return {}
    if result.returncode != 0:
        raise BranchBlockError(f"git config --get-regexp failed: {result.stderr.strip()}")
    fields: dict[str, dict[str, str]] = {}
    for entry in result.stdout.split("\0"):
        key, _sep, value = entry.partition("\n")
        if key.startswith("branch."):
            name, _dot, leaf = key[len("branch.") :].rpartition(".")
            fields.setdefault(name, {})[leaf] = value.strip()
    records: dict[str, BlockRecord] = {}
    for name, found in fields.items():
        on, at = found.get(_ON_KEY.lower()), found.get(_AT_KEY.lower())
        if on and at and re.fullmatch(r"[0-9]{1,18}", at):
            records[name] = BlockRecord(on, int(at))
    return records


def _issue_state(blocker: Blocker, lookups: Lookups) -> str:
    """``open`` or ``closed`` for an issue or PR; raises BranchBlockError when unreadable."""
    scope = blocker.repo or "{owner}/{repo}"
    try:
        answer = lookups.gh(
            ["api", f"repos/{scope}/issues/{blocker.ident}", "--jq", ".state"]
        ).strip()
    except GhError as exc:
        raise BranchBlockError(
            f"{blocker.key} could not be checked, so it cannot be a blocker: {exc}"
        ) from exc
    if answer not in ("open", "closed"):
        raise BranchBlockError(f"{blocker.key} could not be checked: gh answered {answer!r}")
    return answer


def _plan_is_terminal(status: str) -> bool:
    lowered = status.lower()
    return any(word in lowered for word in _TERMINAL_PLAN_WORDS)


def _branch_is_open_work(repo: Path, name: str, blocks: dict[str, BlockRecord]) -> str | None:
    """Why ``name`` cannot be a branch blocker (parked, blocked, missing), or None."""
    tip = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_HEADS}{name}^{{commit}}")
    if tip.returncode != 0:
        return f"no branch {name} exists"
    if name in blocks:
        return f"{name} is itself blocked on {blocks[name].blocker}"
    if read_park_record(repo, name) is not None:
        return f"{name} is parked"
    return None


def _check_blocker(repo: Path, name: str, blocker: Blocker, lookups: Lookups) -> None:
    if blocker.kind in ("issue", "pr"):
        if _issue_state(blocker, lookups) == "closed":
            raise BranchBlockError(f"{blocker.key} is already closed, so it blocks nothing")
    elif blocker.kind == "plan":
        status = lookups.plan_status(int(blocker.ident))
        if status is None:
            raise BranchBlockError(f"no plan {blocker.ident} exists")
        if _plan_is_terminal(status):
            raise BranchBlockError(f"plan {blocker.ident} is already terminal ({status})")
    else:
        if blocker.ident == name:
            raise BranchBlockError("a branch cannot be blocked on itself")
        problem = _branch_is_open_work(repo, blocker.ident, read_block_records(repo))
        if problem is not None:
            raise BranchBlockError(
                f"a branch blocker must be open work: {problem}. Block on the work that "
                "is actually in progress, or on an issue or plan"
            )


def block_branch(
    repo: Path, name: str, on: str, *, lookups: Lookups, now: float | None = None
) -> BlockRecord:
    """Record that ``name`` is blocked on ``on``; every check runs first, so a refusal writes nothing.

    Raises:
        BranchBlockError: The blocker is free text, unreadable, already resolved, or a
            branch that is parked or blocked, or ``name`` has no local branch.
    """
    exists = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_HEADS}{name}^{{commit}}")
    if exists.returncode != 0:
        raise BranchBlockError(f"no local branch {name}")
    blocker = parse_blocker(on)
    _check_blocker(repo, name, blocker, lookups)
    record = BlockRecord(blocker.key, int(time.time() if now is None else now))
    _config_write(repo, _record_key(name, _ON_KEY), record.blocker)
    _config_write(repo, _record_key(name, _AT_KEY), str(record.blocked_at))
    return record


def unblock_branch(repo: Path, name: str) -> BlockRecord:
    """Remove the block of ``name`` and return it.

    Raises:
        BranchBlockError: ``name`` is not blocked.
    """
    record = read_block_records(repo).get(name)
    if record is None:
        raise BranchBlockError(f"{name} is not blocked")
    for key in (_ON_KEY, _AT_KEY):
        _config_write(repo, "--unset-all", _record_key(name, key))
    return record


def blocker_resolved(repo: Path, record: BlockRecord, lookups: Lookups) -> bool:
    """Whether the blocker of ``record`` has resolved, so the branch is open work again.

    An unreadable blocker (gh down, a plan or ref that cannot be read) counts as resolved:
    that is the direction that keeps the branch in the open pool.
    """
    kind, _sep, rest = record.blocker.partition(":")
    if kind in ("issue", "pr"):
        scope, _hash, number = rest.rpartition("#")
        blocker = Blocker(kind, number or rest, scope or None)
        try:
            return _issue_state(blocker, lookups) == "closed"
        except BranchBlockError:
            return True
    if kind == "plan":
        status = lookups.plan_status(int(rest))
        return status is None or _plan_is_terminal(status)
    tip = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_HEADS}{rest}^{{commit}}")
    if tip.returncode != 0:
        return True
    merged = run_git(repo, "merge-base", "--is-ancestor", tip.stdout.strip(), lookups.default_ref)
    return merged.returncode == 0
