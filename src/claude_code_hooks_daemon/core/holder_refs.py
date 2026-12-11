"""Remote ref namespaces that can HOLD a branch's work (Plan 00656, R1).

``branches.holder_namespaces`` names them on the remote. ``refs/heads/*`` is read
through the ordinary remote-tracking refs; every other namespace (``refs/archive/*``
by default, where an owner keeps branches whose remote copies were deleted) is
copied by the hygiene run into a private local namespace, so the offline pool count
and the containment proof can read it. A copy is only a hint: every delete re-reads
the holder's live tip from the remote first.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout

logger = logging.getLogger(__name__)

#: Where this daemon keeps its copies of the remote's non-branch holder refs.
HOLDERS_PREFIX: Final[str] = "refs/hooks-daemon/holders/"
#: The branch namespace, read through remote-tracking refs instead of a copy.
BRANCH_NAMESPACE: Final[str] = "refs/heads/*"
_REFS: Final[str] = "refs/"


def extra_namespaces(config: BranchesConfig) -> list[str]:
    """The configured holder namespaces that are not branches."""
    return [ns for ns in config.holder_namespaces if ns != BRANCH_NAMESPACE]


def to_local(remote: str, remote_ref: str) -> str:
    """The private local copy's name for a remote ref (or a ``/*`` namespace)."""
    return f"{HOLDERS_PREFIX}{remote}/{remote_ref.removeprefix(_REFS)}"


def to_remote(remote: str, local_ref: str) -> str:
    """The remote ref a private local copy stands for."""
    return f"{_REFS}{local_ref.removeprefix(f'{HOLDERS_PREFIX}{remote}/')}"


def local_patterns(config: BranchesConfig) -> list[str]:
    """``for-each-ref`` prefixes of the local copies of every non-branch namespace."""
    return [to_local(config.remote, ns).removesuffix("/*") for ns in extra_namespaces(config)]


def fetch_holder_refs(repo: Path, config: BranchesConfig) -> bool:
    """Mirror each non-branch holder namespace from the remote, pruning what it dropped.

    Returns False when the fetch failed; the copies then stay as they were, which
    never deletes anything on its own, because every delete checks the live remote.
    """
    specs = [f"+{ns}:{to_local(config.remote, ns)}" for ns in extra_namespaces(config)]
    if not specs:
        return True
    done = run_git(
        repo,
        "fetch",
        "--prune",
        "--no-tags",
        "--quiet",
        config.remote,
        *specs,
        timeout=scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX),
    )
    if done.returncode != 0:
        logger.warning("holder refs: fetch from %s failed: %s", config.remote, done.stderr.strip())
        return False
    return True
