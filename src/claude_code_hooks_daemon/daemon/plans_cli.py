"""``hooks-daemon plans ...``: the meta-branch verbs (Plan 00649, Task 2.1).

``mount`` ensures the branch, worktree, links and hook; ``commit`` and ``push``
take the plans lock; ``query`` prints one value for ``mkplan.bash`` to read.
All of them refuse to act in ``tree`` mode except ``query`` and
``mount --if-enabled`` (which the git hook uses and which is then silent).
"""

from __future__ import annotations

import argparse
import sys
from argparse import _SubParsersAction
from pathlib import Path

from claude_code_hooks_daemon.plans_meta import (
    PlansError,
    PlansMeta,
    commit_plans,
    load_plans_meta,
    meta_highest_number,
    mount,
    push_plans,
)

_QUERY_FIELDS = ("storage", "worktree", "highest", "branch")


def _resolve_root(args: argparse.Namespace) -> Path | None:
    # Imported here: cli.py imports this module to register the parser.
    from claude_code_hooks_daemon.daemon.cli import resolve_tree_root

    return resolve_tree_root(args)


def _mount(meta: PlansMeta, args: argparse.Namespace) -> int:
    if args.if_enabled and not meta.enabled:
        return 0
    report = mount(meta)
    if not args.quiet:
        print(f"plans branch '{meta.branch}' mounted at {meta.worktree}")
        if report.created_branch:
            print("  created the orphan branch")
        for name in report.linked:
            print(f"  linked {meta.plan_dir_rel}/{name}")
        for name in report.unlinked:
            print(f"  removed stale link {meta.plan_dir_rel}/{name}")
        print(f"  post-checkout hook: {report.hook}")
        if report.hook == "manual":
            print(
                "  hooks directory is inside the work tree; add "
                "'hooks-daemon plans mount --if-enabled --quiet' to your own post-checkout hook"
            )
    return 0


def _query(meta: PlansMeta, field: str) -> int:
    if field == "storage":
        print(meta.storage)
    elif field == "worktree":
        print(meta.worktree.resolve())
    elif field == "branch":
        print(meta.branch)
    else:
        print(meta_highest_number(meta))
    return 0


def cmd_plans(args: argparse.Namespace) -> int:
    """Run one ``plans`` verb.

    Returns:
        0 on success, 1 when the verb could not do its job (message on stderr),
        2 when the project root cannot be resolved.
    """
    root = _resolve_root(args)
    if root is None:
        return 2
    try:
        meta = load_plans_meta(root)
        verb = args.plans_verb
        if verb == "query":
            return _query(meta, args.field)
        if verb == "mount":
            return _mount(meta, args)
        if verb == "commit":
            paths = [Path(path) if Path(path).is_absolute() else root / path for path in args.paths]
            sha = commit_plans(meta, paths, args.message)
            print(f"committed {sha[:9]} on {meta.branch}" if sha else "nothing to commit")
            return 0
        report = push_plans(meta)
        print(report.note)
        return 0
    except PlansError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def register_plans_parser(subparsers: _SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``plans`` and its verbs to the CLI's subparsers."""
    parser = subparsers.add_parser(
        "plans", help="Plans on a meta branch (plan_workflow.storage: hybrid): mount, commit, push"
    )
    verbs = parser.add_subparsers(dest="plans_verb", required=True)

    mount_parser = verbs.add_parser("mount", help="Create the branch, worktree, links and hook")
    mount_parser.add_argument(
        "--if-enabled", action="store_true", help="Do nothing (exit 0) when storage is tree"
    )
    mount_parser.add_argument("--quiet", action="store_true", help="Print nothing on success")

    commit_parser = verbs.add_parser("commit", help="Commit plan paths on the meta branch")
    commit_parser.add_argument("-m", "--message", required=True, help="Commit message")
    commit_parser.add_argument("paths", nargs="+", help="Plan files or folders to commit")

    verbs.add_parser("push", help="Merge origin/plans in (never rebase) and push")

    query_parser = verbs.add_parser("query", help="Print one value for scripts")
    query_parser.add_argument("field", choices=_QUERY_FIELDS)

    for sub in (parser, *verbs.choices.values()):
        sub.add_argument(
            "--project-root",
            dest="project_root",
            metavar="PATH",
            default=argparse.SUPPRESS,
            help="Project root override (default: auto-detected)",
        )
    # No project_root default here: the CLI's global --project-root (which the
    # bin/hooks-daemon wrapper always passes) supplies it, and a default set on
    # this subparser would overwrite that value.
    parser.set_defaults(func=cmd_plans)
