"""The ``retire-tag`` command: remove local tags proven to hold nothing (GitHub #957).

``hooks-daemon retire-tag [--dry-run] <tag>...``. The proof is in :mod:`core.tag_retire`. Each
removed tag is printed with the ``git tag`` line that restores it, which works until git
cleans up unreachable objects.

Exit codes: 0 every tag was proven (and, without ``--dry-run``, removed), 1 any was not.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, TextIO

from claude_code_hooks_daemon.config.models import BranchesConfig, Config
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.tag_retire import TagDecision, judge_tag, retire_tag
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.git_repo import run_git

EXIT_OK: Final[int] = 0
EXIT_REFUSED: Final[int] = 1
MAX_LISTED_COMMITS: Final[int] = 10
_PROG: Final[str] = "retire-tag"


def _write_refusal(repo: Path, decision: TagDecision, stdout: TextIO) -> None:
    """Why the tag stays, the commits only it holds, and the route for work of no value."""
    stdout.write(f"REFUSED {decision.name}: {decision.refusal}\n")
    if not decision.remaining:
        return
    listed = run_git(
        repo,
        "log",
        "--no-walk=unsorted",
        "--abbrev=12",
        "--format=  %h %s",
        *decision.remaining[:MAX_LISTED_COMMITS],
        timeout=Timeout.GIT_CONTEXT,
    )
    stdout.write(listed.stdout)
    more = len(decision.remaining) - MAX_LISTED_COMMITS
    if more > 0:
        stdout.write(f"  and {more} more\n")
    request = daemon_cli_command_for_docs("branch-reject", "request")
    stdout.write(
        "  Merge the work, or if it has no value put a branch on it with "
        f"`git branch <name> {shlex.quote(decision.name)}` and ask for the vote with "
        f"`{request} <name> --reasons '<why it holds no value>'`.\n"
    )


def run_retire_tag(
    *,
    repo: Path,
    names: Sequence[str],
    config: BranchesConfig,
    dry_run: bool,
    stdout: TextIO,
) -> int:
    """Judge each tag of ``names`` and remove the proven ones; returns the exit code."""
    code = EXIT_OK
    for name in dict.fromkeys(names):
        decision = judge_tag(repo, name, config)
        if not decision.allowed:
            _write_refusal(repo, decision, stdout)
            code = EXIT_REFUSED
            continue
        if dry_run:
            stdout.write(f"WOULD RETIRE {name}: {decision.proof}\n")
            continue
        problem = retire_tag(repo, decision)
        if problem is not None:
            stdout.write(f"REFUSED {name}: git did not remove it: {problem}\n")
            code = EXIT_REFUSED
            continue
        stdout.write(f"RETIRED {name}: {decision.proof}\n")
        stdout.write(f"  Restore: git tag {shlex.quote(name)} {decision.object_id}\n")
    return code


def cmd_retire_tag(args: argparse.Namespace) -> int:
    """The dispatch of ``retire-tag``: resolves the project and its branch settings."""
    from claude_code_hooks_daemon.daemon.cli import get_project_path

    repo = get_project_path(getattr(args, "project_root", None))
    config = Config.load_or_default(Config.project_config_path(repo)).branches
    return run_retire_tag(
        repo=repo, names=args.tags, config=config, dry_run=args.dry_run, stdout=sys.stdout
    )


def register_retire_tag_command(subparsers: Any) -> None:
    """Add ``retire-tag`` to the CLI's subparsers.

    ``subparsers`` is argparse's private ``_SubParsersAction``, which has no public
    type to annotate with.
    """
    parser = subparsers.add_parser(
        _PROG,
        help="Remove local tags that hold nothing the default branch lacks: the commit is on "
        "the default or an integration line, or merging it changes nothing. A published tag "
        "is never removed. Prints the restore line of each",
    )
    parser.add_argument("tags", nargs="+", metavar="TAG", help="Local tag name(s)")
    parser.add_argument(
        "--dry-run", action="store_true", help="Judge and report without removing anything"
    )
    parser.set_defaults(func=cmd_retire_tag)
