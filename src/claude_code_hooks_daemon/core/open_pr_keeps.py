"""Which merged remote branches an open pull request still needs (GitHub #966).

A branch merged into a release line is done, but its pull request to the default branch
stays open until the release lands there. Deleting the head branch before that makes
GitHub show the request as closed, not merged, and that record cannot be repaired. A
branch the default branch itself holds is not affected: its request shows as merged.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_open_pr_record import open_pr_heads
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from claude_code_hooks_daemon.utils.github_ssh_alias import GITHUB_HOST, resolve_ssh_host_alias

logger = logging.getLogger(__name__)

_URL_HOST: Final[re.Pattern[str]] = re.compile(
    r"(?:https?|ssh|git)://(?:[^@/\s]+@)?(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*)(?::[0-9]+)?/"
)
_SCP_HOST: Final[re.Pattern[str]] = re.compile(
    r"(?:[A-Za-z0-9._-]+@)?(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*):(?!//)"
)


def host_of(url: str) -> str | None:
    """The host a remote address names, a GitHub alias read as GitHub; None for a path."""
    found = _URL_HOST.match(url) or _SCP_HOST.match(url)
    return None if found is None else resolve_ssh_host_alias(found["host"])


def _hosts(repo: Path, remote: str) -> set[str]:
    """The hosts of ``remote``, as configured and as git rewrites it (``insteadOf``)."""
    answers = (
        run_git(repo, "config", "--get", f"remote.{remote}.url", timeout=Timeout.GIT_CONTEXT),
        run_git(repo, "remote", "get-url", remote, timeout=Timeout.GIT_CONTEXT),
    )
    named = (host_of(answer.stdout.strip()) for answer in answers if answer.returncode == 0)
    return {host for host in named if host is not None}


def held_for_open_prs(
    repo: Path, remote: str, default: str, holders: Mapping[str, str]
) -> dict[str, str]:
    """Why each branch of ``holders`` must stay on ``remote`` for now, by name.

    ``holders`` maps a branch proven merged to the line that holds it. One the default
    holds is never named. The forge is asked only when another line holds one. Where
    GitHub gives no readable answer every such branch stays, since a wrong delete cannot
    be repaired; another forge ``gh`` cannot read has no request to protect.
    """
    waiting = {name: line for name, line in holders.items() if line != default}
    hosts = _hosts(repo, remote) if waiting else set()
    if not hosts:
        return {}
    unread: str | None = None
    try:
        heads = open_pr_heads(repo)
    except GhError as exc:
        heads = {}
        unread = str(exc)
        log_and_continue(
            logger,
            exc,
            reason="the open pull requests could not be read; on GitHub the branches stay",
            level=logging.INFO,
        )
    if unread is not None:
        if GITHUB_HOST not in hosts:
            return {}
        return {
            name: f"only {line} holds it, and whether an open pull request needs it could not "
            f"be read ({unread}), so it stays until {default} has its commits"
            for name, line in waiting.items()
        }
    keep = daemon_cli_command_for_docs("branch-keep")
    return {
        name: f"it is the head of the open pull request #{heads[name].number}, and only {line} "
        f"holds its commits. Deleted now, the request would show as closed, not merged. The "
        f"same command deletes it once {default} has them. To free its place in the merged "
        f"pool until then: `{keep} {name} --reason 'open pull request #{heads[name].number}'`"
        for name, line in waiting.items()
        if name in heads
    }
