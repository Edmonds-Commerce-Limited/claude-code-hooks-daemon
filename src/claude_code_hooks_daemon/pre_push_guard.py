"""The git ``pre-push`` hook that keeps the default branch merge-commit-only (Plan 00655).

The PreToolUse guard (``ancestry_preserving_merge``) judges a ``git push`` an agent
types; this hook judges every push git itself makes, whatever started it. Both read
the same commits through ``direct_commits_in_range``.

The hook FAILS OPEN: with no launcher, or a launcher that crashes, it warns on
stderr and lets the push through, because a broken hook must never brick every
push for a project. Only the guard's own refusal exit (``PRE_PUSH_REFUSED_EXIT``)
stops a push; a crash exits 1 and an argparse error 2, so neither is mistaken for it.
"""

from __future__ import annotations

import argparse
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from claude_code_hooks_daemon.utils.cli_command import launcher_spellings
from claude_code_hooks_daemon.utils.git_repo import run_git

if TYPE_CHECKING:
    from argparse import _SubParsersAction

#: The guard refused the push. Distinct from 0 (allow), 1 (a Python crash) and
#: 2 (an argparse error or a config the guard cannot read), which all fail open.
PRE_PUSH_REFUSED_EXIT: Final[int] = 86
#: The guard could not judge the push (unreadable config); the hook warns and allows.
PRE_PUSH_CANNOT_JUDGE_EXIT: Final[int] = 2

PRE_PUSH_VERB: Final[str] = "pre-push-guard"
_HOOK_MARKER: Final[str] = "# hooks-daemon pre-push"
_HOOK_NAME: Final[str] = "pre-push"
_HOOK_CHAINED_NAME: Final[str] = "pre-push.local"
_SKIPPED: Final[str] = "the merge-commit landing check was skipped; the push goes ahead unchecked"
#: The launcher's own "no venv here, nothing to run" exit (``bin/hooks-daemon``): the one
#: status that sends the hook on to the main checkout's launcher.
_LAUNCHER_NO_VENV_EXIT: Final[int] = 5
#: The launchers the hook tries, quoted for sh, relative to a checkout's root.
_HOOK_LAUNCHERS: Final[str] = " ".join(f'"$BASE/{path}"' for path in launcher_spellings())
_HOOK_TEXT: Final[str] = f"""#!/bin/sh
{_HOOK_MARKER} (Plan 00655): refuse non-merge commits pushed to the default branch.
# Fails open: a missing or broken daemon warns on stderr and never blocks a push.
# A project's own pre-push hook lives on as {_HOOK_CHAINED_NAME} and runs first.
HOOK_DIR=$(dirname "$0")
INPUT=$(cat)
feed() {{
    if [ -n "$INPUT" ]; then printf '%s\n' "$INPUT"; fi
}}
if [ -x "$HOOK_DIR/{_HOOK_CHAINED_NAME}" ]; then
    feed | "$HOOK_DIR/{_HOOK_CHAINED_NAME}" "$@" || exit $?
fi
if ! ROOT=$(git rev-parse --show-toplevel); then
    echo "hooks-daemon pre-push: no work tree; {_SKIPPED}" >&2
    exit 0
fi
# A linked worktree often has no venv of its own: when its launcher finds none
# (exit {_LAUNCHER_NO_VENV_EXIT}), the main checkout's launcher judges this
# worktree's push ("--project-root $ROOT" keeps the judgement on these refs).
MAIN=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) && MAIN=$(dirname "$MAIN") || MAIN=$ROOT
FAILED_LAUNCHER=
FAILED_STATUS=
for BASE in "$ROOT" "$MAIN"; do
    if [ -n "$TRIED" ] && [ "$BASE" = "$ROOT" ]; then continue; fi
    TRIED=1
    for LAUNCHER in {_HOOK_LAUNCHERS}; do
        if [ -x "$LAUNCHER" ]; then
            feed | "$LAUNCHER" {PRE_PUSH_VERB} --project-root "$ROOT" "$@"
            STATUS=$?
            if [ "$STATUS" -eq {PRE_PUSH_REFUSED_EXIT} ]; then
                exit 1
            fi
            if [ "$STATUS" -eq 0 ]; then
                exit 0
            fi
            FAILED_LAUNCHER=$LAUNCHER
            FAILED_STATUS=$STATUS
            if [ "$STATUS" -ne {_LAUNCHER_NO_VENV_EXIT} ]; then
                break 2
            fi
            break
        fi
    done
done
if [ -n "$FAILED_LAUNCHER" ]; then
    echo "hooks-daemon pre-push: WARNING: $FAILED_LAUNCHER exited $FAILED_STATUS; {_SKIPPED}" >&2
    exit 0
fi
echo "hooks-daemon pre-push: WARNING: no daemon launcher under $ROOT; {_SKIPPED}" >&2
exit 0
"""


def install_pre_push_hook(project_root: Path) -> str:
    """Install the ``pre-push`` landing hook. Returns installed, present or manual.

    Installs only into the clone's own ``<common git dir>/hooks``: a
    ``core.hooksPath`` that points elsewhere (a shared or global directory) is
    never written to. An existing non-daemon ``pre-push`` is renamed to
    ``pre-push.local`` and chained, never replaced; when that name is taken too
    nothing is changed and the answer is manual. A daemon hook whose text is out
    of date is rewritten (answer installed).
    """
    hooks_answer = run_git(
        project_root, "rev-parse", "--path-format=absolute", "--git-path", "hooks"
    )
    common_answer = run_git(project_root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if hooks_answer.returncode != 0 or common_answer.returncode != 0:
        return "manual"
    hooks = Path(hooks_answer.stdout.strip())
    if hooks.resolve() != (Path(common_answer.stdout.strip()) / "hooks").resolve():
        return "manual"
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / _HOOK_NAME
    if hook.exists():
        current = hook.read_text(errors="replace")
        if _HOOK_MARKER in current:
            if current == _HOOK_TEXT:
                return "present"
            hook.write_text(_HOOK_TEXT)
            return "installed"
        chained = hooks / _HOOK_CHAINED_NAME
        if chained.exists():
            return "manual"
        hook.rename(chained)
    hook.write_text(_HOOK_TEXT)
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return "installed"


def run_pre_push_guard(project_root: Path, lines: Sequence[str]) -> int:
    """Judge one push's stdin lines; print any finding to stderr and return the exit code."""
    # Imported here: the CLI module is large and imports this one's registration.
    from claude_code_hooks_daemon.config.models import HandlerConfig, handler_options
    from claude_code_hooks_daemon.core.project_layout import ProjectLayout
    from claude_code_hooks_daemon.core.scratch_apply import project_config as _project_config
    from claude_code_hooks_daemon.handlers.pre_tool_use.ancestry_preserving_merge import (
        AncestryPreservingMergeHandler,
    )
    from claude_code_hooks_daemon.handlers.registry import apply_handler_options

    try:
        config = _project_config(project_root)
    except (OSError, ValueError) as exc:
        print(f"hooks-daemon pre-push: cannot read the config: {exc}", file=sys.stderr)
        return PRE_PUSH_CANNOT_JUDGE_EXIT
    handler = AncestryPreservingMergeHandler()
    block = config.handlers.pre_tool_use.get(handler.config_key)
    if isinstance(block, HandlerConfig) and not block.enabled:
        return 0
    apply_handler_options(handler, handler_options(block))
    handler._branches = config.branches
    handler._project_layout = ProjectLayout.from_config(config)
    report, advisory = handler.pre_push_judgement(project_root, lines)
    if advisory is not None:
        print(f"hooks-daemon pre-push: WARNING: {advisory}", file=sys.stderr)
    if report is None:
        return 0
    print(f"hooks-daemon pre-push: push refused. {report}", file=sys.stderr)
    return PRE_PUSH_REFUSED_EXIT


def cmd_pre_push_guard(args: argparse.Namespace) -> int:
    """The ``pre-push-guard`` verb: judge the refs git hands the hook on stdin."""
    root = Path(getattr(args, "project_root", None) or Path.cwd())
    return run_pre_push_guard(root, sys.stdin.read().splitlines())


def register_pre_push_parser(subparsers: _SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``pre-push-guard`` verb the installed git hook runs."""
    parser = subparsers.add_parser(
        PRE_PUSH_VERB,
        help="Run by the git pre-push hook: refuse non-merge commits to the default branch",
    )
    parser.add_argument("remote", nargs="?", help="The remote git names (unused)")
    parser.add_argument("url", nargs="?", help="The remote's URL git names (unused)")
    parser.add_argument(
        "--project-root",
        dest="project_root",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="Project root override (default: the current directory)",
    )
    parser.set_defaults(func=cmd_pre_push_guard)
