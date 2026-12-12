"""``hooks-daemon plans ...``: the meta-branch verbs (Plan 00649, Task 2.1).

``mount`` ensures the branch, worktree, links and hook; ``commit`` and ``push``
take the plans lock; ``index-add`` writes a new plan's index row for the commit
that creates it, and ``index-check`` says, before anything is made, when it could not; ``stamp`` (the ``commit-msg`` hook) and ``state`` write and read
the code commit's plan trailers (Task 2.4); ``query`` prints one value for
``mkplan.bash`` to read.
All of them refuse to act in ``tree`` mode except ``query`` and
``mount --if-enabled`` (which the git hook uses and which is then silent).
"""

from __future__ import annotations

import argparse
import sys
from argparse import _SubParsersAction
from pathlib import Path

from claude_code_hooks_daemon.plans_link import plan_state, stamp_message
from claude_code_hooks_daemon.plans_meta import (
    MOUNT_HOOK_SNIPPET,
    REASON_LOCAL_HOOK,
    STAMP_HOOK_SNIPPET,
    MountReport,
    PlansError,
    PlansMeta,
    add_index_row,
    check_index,
    commit_plans,
    launcher_command,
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


def _manual_cause(report: MountReport) -> str:
    if report.stamp_hook_reason == REASON_LOCAL_HOOK:
        return "a commit-msg.local already sits in this clone's hooks directory"
    return "core.hooksPath points at a hooks directory this clone does not own"


def _manual_remedy(meta: PlansMeta, report: MountReport) -> str:
    if report.stamp_hook_reason == REASON_LOCAL_HOOK:
        return (
            "Merge or remove commit-msg.local, then run "
            f"{launcher_command(meta, 'mount')} again, or add to your own commit-msg hook:"
        )
    return "Add to the commit-msg hook in that directory:"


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
        print(f"  commit-msg hook: {report.stamp_hook}")
        if report.hook == "manual":
            print(
                "  post-checkout hook left to the project; to re-link new plans on checkout, "
                "add to your own post-checkout hook:\n" + MOUNT_HOOK_SNIPPET
            )
    # Said even under --quiet, which mkplan.bash and the post-checkout hook use: a commit-msg
    # hook left to the project means every code commit goes unstamped, and nothing else says so.
    if report.stamp_hook == "manual":
        print(
            f"plans mount: the commit-msg hook was not installed ({_manual_cause(report)}), so "
            "code commits are unstamped: no Plan-Commit trailer, and 'plans state' cannot read "
            f"them. {_manual_remedy(meta, report)}\n" + STAMP_HOOK_SNIPPET,
            file=sys.stderr,
        )
    # A seed that needs a person is said even under --quiet: the hook mounts quietly.
    if report.seed.startswith("manual"):
        print(
            f"plans mount: the {meta.branch} seed was not upgraded: {report.seed}", file=sys.stderr
        )
    elif not args.quiet:
        print(f"  seed: {report.seed}")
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


def _state(meta: PlansMeta, commit: str, number: int | None) -> int:
    state = plan_state(meta, commit, number)
    print(f"code commit {state.code_commit[:12]}: plan {state.plan_number:05d}")
    print(f"{meta.branch} at {state.plan_commit[:12]}: {state.plan_path}")
    if state.plans_commits_since_parent:
        print(
            f"{len(state.plans_commits_since_parent)} {meta.branch} commit(s) since the parent's "
            "stamp: " + " ".join(sha[:9] for sha in state.plans_commits_since_parent)
        )
    print()
    print(state.plan_text, end="")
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
        if verb == "index-add":
            added = add_index_row(meta, args.folder)
            print(f"indexed {args.folder}" if added else f"{args.folder} is already indexed")
            return 0
        if verb == "index-check":
            check_index(meta)
            return 0
        if verb == "stamp":
            if args.if_enabled and not meta.enabled:
                return 0
            stamp_message(meta, Path(args.message_file))
            return 0
        if verb == "state":
            return _state(meta, args.commit, args.number)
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

    index_parser = verbs.add_parser(
        "index-add", help="Add a new plan's row to the meta index (uncommitted)"
    )
    index_parser.add_argument("folder", help="The plan folder name, NNNNN-name")
    verbs.add_parser(
        "index-check", help="Exit 1, saying why, when the meta index cannot take a new row"
    )

    stamp_parser = verbs.add_parser(
        "stamp", help="Write Plan-Commit/Plan-Number trailers into a commit message (git hook)"
    )
    stamp_parser.add_argument("message_file", help="The commit message file git passes the hook")
    stamp_parser.add_argument(
        "--if-enabled", action="store_true", help="Do nothing (exit 0) when storage is tree"
    )

    state_parser = verbs.add_parser(
        "state", help="Show the plan a code commit was made against (its Plan-Commit trailer)"
    )
    state_parser.add_argument("commit", help="The code commit (any revision)")
    state_parser.add_argument(
        "number", nargs="?", type=int, default=None, help="Plan number, when not stamped"
    )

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
