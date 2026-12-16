"""The ``active-wip`` command: list, add or clear the shared active-wip ledger.

``hooks-daemon active-wip list`` | ``add <branch> --reason ...`` | ``clear <branch>``.
A ledgered branch is kept on every cleanup route (see :mod:`core.active_wip`).

The ledger ref is pushed to the hosting service, so the seat and reason are as
public as the repository: ``add`` says so, and limits the reason to one short
neutral line (``MAX_REASON_LENGTH`` characters). Every seat label and reason is
therefore public on the hosting service, not only in this clone.

Ledgered branches count against ``branches.wip.cap`` (``branch-preflight`` shows
``active wip: N (of cap M)``).

Exit codes: 0 done (a failed push is a warning with its retry command), 1 usage
or ledger error, 2 ``clear`` of a branch that is not ledgered.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Final, TextIO

from claude_code_hooks_daemon.core.active_wip import (
    MAX_REASON_LENGTH,
    PUBLIC_NOTICE,
    ActiveWipError,
    ActiveWipNotLedgered,
    WriteResult,
    add_active_wip,
    clear_active_wip,
    read_active_wip,
)

EXIT_OK: Final[int] = 0
EXIT_ERROR: Final[int] = 1
EXIT_NOT_LEDGERED: Final[int] = 2
_PROG: Final[str] = "active-wip"


def _report_push(result: WriteResult, stdout: TextIO) -> None:
    if not result.pushed:
        stdout.write(f"WARNING: not pushed ({result.push_error}); the local ledger stands.\n")
        if result.retry_command is not None:
            stdout.write(f"Retry: {result.retry_command}\n")


def _list(repo: Path, remote: str, stdout: TextIO, stderr: TextIO) -> int:
    reading = read_active_wip(repo, remote=remote)
    if reading.stale:
        stderr.write(
            f"WARNING: the ledger is possibly stale ({reading.error}); showing the last "
            "local copy, and every cleanup route treats the ledger as unavailable.\n"
        )
    if not reading.entries:
        stdout.write("No active wip.\n")
        return EXIT_OK
    for entry in reading.entries:
        stdout.write(f"{entry.branch}  seat {entry.seat}  since {entry.set_at}  {entry.reason}\n")
    return EXIT_OK


def run_active_wip(
    *,
    action: str,
    repo: Path,
    remote: str,
    branch: str | None,
    reason: str | None,
    seat: str,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    """Run one ``active-wip`` action and print its outcome."""
    if action == "list":
        return _list(repo, remote, stdout, stderr)
    if branch is None:
        stderr.write(f"ERROR: {_PROG} {action}: a branch name is required\n")
        return EXIT_ERROR
    try:
        if action == "add":
            if reason is None:
                stderr.write(
                    f"ERROR: {_PROG} add: --reason is required (one short neutral line, "
                    f"at most {MAX_REASON_LENGTH} characters)\n"
                )
                return EXIT_ERROR
            result = add_active_wip(repo, branch, seat, reason, remote=remote)
            stdout.write(f"{branch} is active wip: kept on every cleanup route.\n")
            stdout.write(f"{PUBLIC_NOTICE}\n")
        else:
            result = clear_active_wip(repo, branch, seat, remote=remote)
            stdout.write(f"{branch} is no longer active wip.\n")
    except ActiveWipNotLedgered as exc:
        stderr.write(f"ERROR: {_PROG} clear: {exc}\n")
        return EXIT_NOT_LEDGERED
    except ActiveWipError as exc:
        stderr.write(f"ERROR: {_PROG} {action}: {exc}\n")
        return EXIT_ERROR
    _report_push(result, stdout)
    return EXIT_OK


def cmd_active_wip(args: argparse.Namespace) -> int:
    """The dispatch of ``active-wip``: resolves the project, remote and seat."""
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.constants.timeout import Timeout
    from claude_code_hooks_daemon.daemon.cli import get_project_path
    from claude_code_hooks_daemon.utils.git_repo import run_git

    repo = get_project_path(getattr(args, "project_root", None))
    remote = Config.load_or_default(Config.project_config_path(repo)).branches.remote
    configured = run_git(repo, "config", "user.name", timeout=Timeout.GIT_CONTEXT).stdout.strip()
    return run_active_wip(
        action=args.active_wip_action,
        repo=repo,
        remote=remote,
        branch=getattr(args, "branch", None),
        reason=getattr(args, "reason", None),
        seat=args.seat or configured or "unknown",
        stdout=sys.stdout,
        stderr=sys.stderr,
    )


def register_active_wip_command(subparsers: Any) -> None:
    """Add ``active-wip`` (list, add, clear) to the CLI's subparsers.

    ``subparsers`` is argparse's private ``_SubParsersAction``, which has no public
    type to annotate with.
    """
    parser = subparsers.add_parser(
        _PROG,
        help="Hold a branch open on purpose: the shared active-wip ledger. A ledgered "
        "branch is kept on every cleanup route, whatever proof a delete brings. Counts "
        "against branches.wip.cap. The ledger is pushed, so seat and reason are public: "
        f"keep the reason short and neutral (at most {MAX_REASON_LENGTH} characters)",
    )
    parser.add_argument(
        "--seat", help="Who holds it open (default: the git user.name of this clone)"
    )
    actions = parser.add_subparsers(dest="active_wip_action", required=True)
    actions.add_parser("list", help="List the ledgered branches")
    add = actions.add_parser("add", help="Ledger a branch (idempotent; updates the reason)")
    add.add_argument("branch", help="Branch to hold open")
    add.add_argument("--reason", required=True, help="Why, in one short neutral line")
    clear = actions.add_parser("clear", help="Remove a branch from the ledger (exit 2 if absent)")
    clear.add_argument("branch", help="Branch to release")
    parser.set_defaults(func=cmd_active_wip)
