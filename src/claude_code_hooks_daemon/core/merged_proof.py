"""Proofs that a worktree's work is finished, and that nothing live works inside it (Plan 00665).

:func:`default_merged_commit_proof` and :func:`default_merged_proof` read, at the moment of
use, whether a commit or a worktree's HEAD is merged into the live remote default (or a
declared integration line); :func:`live_refusal` says whether a live process may be inside a
worktree. The branch cleanup, park, idle-worktree and ``worktree-reap`` paths share them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from claude_code_hooks_daemon.utils.git_repo import run_git

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import BranchesConfig

#: ``git symbolic-ref --quiet`` exits 1 when HEAD is not a symbolic ref (a detached HEAD).
_NOT_A_SYMBOLIC_REF: Final[int] = 1


def default_merged_commit_proof(
    config: BranchesConfig,
    default: str,
    *,
    run_fn: Callable[..., Any] = run_git,
    live_fn: Callable[[Path, str], Mapping[str, str] | None] | None = None,
) -> Callable[[Path, str], str | None]:
    """A proof, read at the moment of use, that a commit is finished work.

    The returned callable takes a repository path and a commit and gives the reason the
    commit is NOT proven, or None. The commit must be an ancestor of ``refs/remotes/<remote>/<default>``, or of the remote
    copy of a declared integration line (owner ruling Q33: a merge into a declared line
    is finished work), and the ref that holds it must equal the live tip of that branch
    (one ``ls-remote``; unread means unproven). An undeclared line proves nothing.
    """
    from claude_code_hooks_daemon.core.branch_delete_decision import live_heads
    from claude_code_hooks_daemon.daemon.branch_safety import matches_any_glob

    if live_fn is None:
        live_fn = live_heads
    prefix = f"refs/remotes/{config.remote}/"
    target = f"{prefix}{default}"

    def line_targets(worktree: Path) -> list[str]:
        """The remote copies of the declared integration lines, by branch name."""
        if not config.integration_lines:
            return []
        listed = run_fn(worktree, "for-each-ref", "--format=%(refname)", prefix)
        if listed.returncode != 0:
            return []
        names = (line.strip()[len(prefix) :] for line in listed.stdout.splitlines())
        return [
            name
            for name in names
            if name and name != default and matches_any_glob(name, config.integration_lines)
        ]

    def holding_line(worktree: Path, sha: str) -> str | None:
        """The declared line whose live remote copy holds ``sha``; None when none does."""
        holders = [
            name
            for name in line_targets(worktree)
            if run_fn(worktree, "merge-base", "--is-ancestor", sha, f"{prefix}{name}").returncode
            == 0
        ]
        if not holders:
            return None
        live = live_fn(worktree, config.remote)
        if live is None:
            return None
        for name in holders:
            copy = run_fn(worktree, "rev-parse", "--verify", "--quiet", f"{prefix}{name}")
            if copy.returncode == 0 and live.get(name) == copy.stdout.strip():
                return name
        return None

    def prove_commit(worktree: Path, sha: str) -> str | None:
        ancestor = run_fn(worktree, "merge-base", "--is-ancestor", sha, target)
        if ancestor.returncode == 1:
            if holding_line(worktree, sha) is not None:
                return None
            return (
                f"its HEAD is not merged into {target} nor into the live remote copy "
                "of a declared integration line"
            )
        if ancestor.returncode != 0:
            return f"git could not compare its HEAD with {target}"
        target_tip = run_fn(worktree, "rev-parse", "--verify", "--quiet", target)
        if target_tip.returncode != 0 or not target_tip.stdout.strip():
            return f"{target} could not be read"
        live = live_fn(worktree, config.remote)
        if live is None:
            return "the remote could not be read live, so the live default is unknown"
        if live.get(default) != target_tip.stdout.strip():
            return f"{target} is not the live {default}; fetch before merged work is disposed of"
        return None

    return prove_commit


def default_merged_proof(
    config: BranchesConfig,
    default: str,
    *,
    run_fn: Callable[..., Any] = run_git,
    live_fn: Callable[[Path, str], Mapping[str, str] | None] | None = None,
    ledger_fn: Callable[[Path, str], str | None] | None = None,
) -> Callable[[Path], str | None]:
    """A proof, read at the moment of deletion, that a worktree's HEAD is finished work.

    The returned callable gives the reason a worktree is NOT proven, or None: its HEAD
    must pass :func:`default_merged_commit_proof`, or be covered by a recorded no-value
    removal (#696, :mod:`conceded_removals`: HEAD equal to or an ancestor of the judged
    tip; a branch worktree counts only a removal of its own branch). A worktree on the
    default is never proven.

    A worktree on an integration line (#962) is proven only when its HEAD is merged into
    the live default itself, never by a line's own copy, AND ``ledger_fn`` (the
    active-wip ledger, :func:`~claude_code_hooks_daemon.core.active_wip.ledger_refusal`)
    does not hold the branch. A line cut a moment ago already has the default's tip, so
    the ledger is what keeps an open line; Step 13 of a release clears it.
    """
    from claude_code_hooks_daemon.core.conceded_removals import conceded_removal_fn
    from claude_code_hooks_daemon.daemon.branch_safety import matches_any_glob

    if ledger_fn is None:
        from claude_code_hooks_daemon.core.active_wip import ledger_refusal

        def active_wip_ledger(worktree: Path, branch: str) -> str | None:
            return ledger_refusal(worktree, branch, remote=config.remote)

        ledger_fn = active_wip_ledger

    prove_commit = default_merged_commit_proof(config, default, run_fn=run_fn, live_fn=live_fn)
    prove_on_default = default_merged_commit_proof(
        config.model_copy(update={"integration_lines": []}),
        default,
        run_fn=run_fn,
        live_fn=live_fn,
    )

    def prove(worktree: Path) -> str | None:
        head = run_fn(worktree, "symbolic-ref", "--quiet", "--short", "HEAD")
        # Exit 1 alone says HEAD is not a symbolic ref (detached); an error or a timeout
        # says nothing about the branch, so it cannot skip the default/line refusal.
        if head.returncode not in (0, _NOT_A_SYMBOLIC_REF):
            return "git could not say which branch its HEAD is on"
        branch = head.stdout.strip() if head.returncode == 0 else None
        if branch is not None and branch == default:
            return f"its branch {branch} is the default"
        tip = run_fn(worktree, "rev-parse", "--verify", "--quiet", "HEAD")
        if tip.returncode != 0 or not tip.stdout.strip():
            return "its HEAD could not be read"
        if branch is not None and matches_any_glob(branch, config.integration_lines):
            on_default = prove_on_default(worktree, tip.stdout.strip())
            if on_default is not None:
                return f"its branch {branch} is an integration line and {on_default}"
            held = ledger_fn(worktree, branch)
            if held is not None:
                return f"its branch {branch} is an integration line held open: {held}"
            return None
        unproven = prove_commit(worktree, tip.stdout.strip())
        if unproven is None:
            return None
        conceded = conceded_removal_fn(worktree, config, run_fn=run_fn)(tip.stdout.strip(), branch)
        return None if conceded is not None else unproven

    return prove


def live_refusal(
    worktree: Path, process_cwds: Callable[[], Mapping[int, Path]] | None
) -> str | None:
    """Why a live process may be in ``worktree``, or None; an unreadable table is live."""
    from claude_code_hooks_daemon.core.worktree_reaping import (
        default_process_cwds,
        live_pids_under,
    )

    cwds = (process_cwds or default_process_cwds)()
    if not cwds:
        return "liveness unknown: no process working directory could be read"
    pids = live_pids_under(worktree, cwds)
    if pids:
        return (
            f"a live process has its working directory inside it (pids {', '.join(map(str, pids))})"
        )
    return None
