"""The store a branch-reject review prompt names (#895).

``hooks-daemon branch-reject request`` writes its request into the store of the
repository it runs in and names that store on the prompt's second line. The session
that dispatches the prompt may sit in another repository, so every session-side handler
(the dispatch gate, the binder, the releaser and the recorder) asks this module which
store to use instead of assuming its own.

The store line is text a dispatcher hands over, so it is checked against the repository
it names: the path must be canonical, inside a MAIN checkout whose tracked project
config leaves the dispatch gate on, and exactly the state directory THAT repository's
config names. A prompt with no store line (an older requester) keeps the session's own
store; a store line that is duplicated, misplaced or fails any check is refused, never a
fallback. The fallback touches no store but the session's own.

These checks are not a security boundary. ``git ls-files --error-unmatch`` reads the
index, so the tracked-config test filters accidents (a stray path, a throwaway
repository), not an adversary who can stage a file. The protection is that a store
named by a prompt grants no new power: the named repository's own CLI reads only that
repository's store, and a store someone makes for themselves governs only itself. A
submodule's top level is not its superproject's main checkout, so it fails the
main-checkout test and is refused (fail closed).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.config.models import BranchesConfig, Config, HandlerConfig
from claude_code_hooks_daemon.constants import HandlerID
from claude_code_hooks_daemon.core import branch_reject
from claude_code_hooks_daemon.core.branch_reject import (
    RejectError,
    RejectRefusedError,
    RejectStore,
)
from claude_code_hooks_daemon.core.branch_reject_markers import STORE_MARKER
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

_STORE_LINE_INDEX = 1


def _refuse(named: str, why: str) -> RejectRefusedError:
    return RejectRefusedError(f"the store {named!r} the review prompt names is refused: {why}")


def session_store(session_root: Path, branches: BranchesConfig) -> RejectStore:
    """The session's own store: its repository's main checkout and the configured state dir."""
    return RejectStore(branch_reject.main_checkout(session_root) / branches.reject.state_dir)


def named_store(prompt: str) -> str | None:
    """The path on the prompt's second-line store line, unvetted; None when it has none."""
    lines = prompt.split("\n")
    if len(lines) > _STORE_LINE_INDEX and lines[_STORE_LINE_INDEX].startswith(STORE_MARKER):
        return lines[_STORE_LINE_INDEX][len(STORE_MARKER) :]
    return None


def resolve_store(prompt: str, session_root: Path, session_branches: BranchesConfig) -> RejectStore:
    """The store a review prompt's records belong in; raises RejectRefusedError.

    No store line anywhere: the session's own store (a prompt from a requester that
    predates the line). One store line at the second line: that store, once vetted by
    :func:`resolve_store_path`. Any other number or place of store lines is refused.
    """
    lines = prompt.split("\n")
    marked = [index for index, line in enumerate(lines) if line.startswith(STORE_MARKER)]
    if not marked:
        return session_store(session_root, session_branches)
    if len(marked) > 1:
        raise RejectRefusedError(
            f"the review prompt names more than one store (lines {[i + 1 for i in marked]}); "
            "it is not the prompt the daemon composed"
        )
    if marked[0] != _STORE_LINE_INDEX:
        raise RejectRefusedError(
            f"the review prompt's store line is line {marked[0] + 1}, not its second line; "
            "it is not the prompt the daemon composed"
        )
    return resolve_store_path(lines[marked[0]][len(STORE_MARKER) :], session_root, session_branches)


def resolve_store_path(
    named: str, session_root: Path, session_branches: BranchesConfig
) -> RejectStore:
    """Vet ``named`` as a repository's real branch-reject store; raises RejectRefusedError.

    The session's own store is always acceptable (it is the fallback's store anyway).
    Any other path must be absolute and canonical, lie in a main checkout whose TRACKED
    project config leaves the dispatch gate enabled, and equal that checkout plus the
    state directory ITS config names.
    """
    if not named or named != named.strip() or not Path(named).is_absolute():
        raise _refuse(named, "it is not an absolute path")
    if os.path.realpath(named) != named:
        raise _refuse(named, "it is not canonical (it holds `..`, a symlink or a double slash)")
    own = session_store(session_root, session_branches)
    if Path(named) == own.root:
        return own
    repo = _main_checkout_holding(named)
    config = _tracked_config(named, repo)
    expected = repo / config.branches.reject.state_dir
    if Path(named) != expected:
        raise _refuse(named, f"it is not that repository's configured state directory {expected}")
    return RejectStore(expected)


def store_repository(store: RejectStore) -> Path:
    """The main checkout holding ``store``; raises RejectRefusedError when it is in none."""
    return _main_checkout_holding(str(store.root))


def _main_checkout_holding(named: str) -> Path:
    """The main checkout of the repository containing ``named``, which need not exist yet."""
    probe = Path(named)
    while not probe.is_dir() and probe.parent != probe:
        probe = probe.parent
    try:
        top = run_git(probe, "rev-parse", "--show-toplevel")
    except OSError as exc:
        raise _refuse(named, f"git could not run in {probe}: {exc}") from exc
    if top.returncode != 0:
        raise _refuse(named, f"it is in no git repository ({probe})")
    repo = Path(top.stdout.strip()).resolve()
    try:
        main = branch_reject.main_checkout(repo)
    except RejectError as exc:
        raise _refuse(named, f"its repository has no main checkout: {exc}") from exc
    if main != repo:
        raise _refuse(named, f"{repo} is a linked worktree, not a main checkout ({main})")
    return repo


def _tracked_config(named: str, repo: Path) -> Config:
    """``repo``'s project config, which must be tracked and leave the dispatch gate on."""
    config_path = Config.project_config_path(repo)
    relative = path_relative_to(config_path, repo).as_posix()
    tracked = config_path.is_file() and (
        run_git(repo, "ls-files", "--error-unmatch", "--", relative).returncode == 0
    )
    if not tracked:
        raise _refuse(named, f"{repo} has no tracked project config ({relative})")
    try:
        config = Config.load_or_default(config_path)
    except (ValueError, OSError) as exc:
        raise _refuse(named, f"its project config {relative} cannot be read: {exc}") from exc
    block = config.handlers.pre_tool_use.get(HandlerID.BRANCH_REJECT_DISPATCH_GATE.config_key)
    if not _enabled(block):
        raise _refuse(named, f"the dispatch gate is disabled in {repo}'s project config")
    return config


def _enabled(block: Any) -> bool:
    """Whether a handler config block leaves the handler on (absent means on)."""
    if isinstance(block, HandlerConfig):
        return block.enabled
    if isinstance(block, dict):
        return block.get("enabled", True) is not False
    return True
