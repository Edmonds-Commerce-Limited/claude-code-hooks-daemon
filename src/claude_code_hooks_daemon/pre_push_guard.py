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
import logging
import os
import re
import shlex
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command, launcher_spellings
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.version import __version__

if TYPE_CHECKING:
    from argparse import _SubParsersAction

logger = logging.getLogger(__name__)

#: The guard refused the push. Distinct from 0 (allow), 1 (a Python crash) and
#: 2 (an argparse error or a config the guard cannot read), which all fail open.
PRE_PUSH_REFUSED_EXIT: Final[int] = 86
#: The guard could not judge the push (unreadable config); the hook warns and allows.
PRE_PUSH_CANNOT_JUDGE_EXIT: Final[int] = 2

PRE_PUSH_VERB: Final[str] = "pre-push-guard"
_HOOK_MARKER: Final[str] = "# hooks-daemon pre-push"
#: The second line of every hook the daemon has written: with the shebang before it,
#: the only thing that identifies a hook as the daemon's own.
_HOOK_HEADER_LINE: Final[str] = (
    f"{_HOOK_MARKER} (Plan 00655): refuse non-merge commits pushed to the default branch."
)
#: The third line names the daemon version that wrote the hook, so an older daemon
#: never overwrites a newer one's hook (the hooks directory is shared by every worktree).
_HOOK_VERSION_PREFIX: Final[str] = "# hooks-daemon version: "
_HOOK_SHEBANG: Final[str] = "#!/bin/sh"
_HOOK_NAME: Final[str] = "pre-push"
_HOOK_CHAINED_NAME: Final[str] = "pre-push.local"
#: Husky's layout: core.hooksPath is ``.husky/_`` and the user's hooks sit in ``.husky``.
_HUSKY_DIR: Final[str] = ".husky"
_HUSKY_STUB_DIR: Final[str] = "_"
_SKIPPED: Final[str] = "the merge-commit landing check was skipped; the push goes ahead unchecked"
#: The launcher's own "no venv here, nothing to run" exit (``bin/hooks-daemon``): the one
#: status that sends the hook on to the main checkout's launcher.
_LAUNCHER_NO_VENV_EXIT: Final[int] = 5
#: The launchers the hook tries, quoted for sh, relative to a checkout's root.
_HOOK_LAUNCHERS: Final[str] = " ".join(f'"$BASE/{path}"' for path in launcher_spellings())
_HOOK_TEXT: Final[str] = f"""#!/bin/sh
{_HOOK_HEADER_LINE}
{_HOOK_VERSION_PREFIX}{__version__}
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
# A launcher's stderr is held when it finds no venv, and shown only if no later
# launcher judges the push: a push the main checkout judged is not a failed check.
# With no temp file, stderr streams as it always did.
ERR=$(mktemp "${{TMPDIR:-/tmp}}/pre-push-hooks-daemon.XXXXXX" 2>/dev/null) || ERR=
trap 'rm -f "$ERR"' EXIT
HELD_ERR=
FAILED_LAUNCHER=
FAILED_STATUS=
TRIED=
for BASE in "$ROOT" "$MAIN"; do
    if [ -n "$TRIED" ] && [ "$BASE" = "$ROOT" ]; then continue; fi
    TRIED=1
    for LAUNCHER in {_HOOK_LAUNCHERS}; do
        if [ -x "$LAUNCHER" ]; then
            if [ -n "$ERR" ]; then
                feed | "$LAUNCHER" {PRE_PUSH_VERB} --project-root "$ROOT" "$@" 2>"$ERR"
                STATUS=$?
                if [ "$STATUS" -eq {_LAUNCHER_NO_VENV_EXIT} ]; then
                    if [ -s "$ERR" ]; then
                        HELD_ERR="$HELD_ERR$(cat "$ERR")
"
                    fi
                else
                    cat "$ERR" >&2
                fi
            else
                feed | "$LAUNCHER" {PRE_PUSH_VERB} --project-root "$ROOT" "$@"
                STATUS=$?
            fi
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
if [ -n "$HELD_ERR" ]; then
    printf '%s' "$HELD_ERR" >&2
fi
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
            if _is_daemon_hook(current) and _hook_needs_refresh(current):
                _write_hook(hook)
                return "installed"
            return "present"
        chained = hooks / _HOOK_CHAINED_NAME
        if chained.exists():
            return "manual"
        hook.rename(chained)
    _write_hook(hook)
    return "installed"


def pre_push_hook_gap(project_root: Path) -> str | None:
    """Say why the landing hook will not run, or None when nothing is missing.

    Read-only and never raises. A ``core.hooksPath`` that points away from the
    clone's own ``<common git dir>/hooks`` is never written to by
    ``install_pre_push_hook``, so the push-time check is off unless that
    directory's ``pre-push`` already runs the daemon's hook (or chains to it).
    """
    hooks_answer = run_git(
        project_root, "rev-parse", "--path-format=absolute", "--git-path", "hooks"
    )
    common_answer = run_git(project_root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if hooks_answer.returncode != 0 or common_answer.returncode != 0:
        logger.debug("pre-push hook gap: git could not name the hooks directory")
        return None
    hooks = Path(hooks_answer.stdout.strip())
    if hooks.resolve() == (Path(common_answer.stdout.strip()) / "hooks").resolve():
        return None
    # Husky points core.hooksPath at .husky/_, whose generated stub sources the
    # user's .husky/<hook> with sh (no execute bit needed); that file is the one
    # a project edits, and the stub is regenerated, so judge and name the former.
    husky = hooks.name == _HUSKY_STUB_DIR and hooks.parent.name == _HUSKY_DIR
    hook = hooks.parent / _HOOK_NAME if husky else hooks / _HOOK_NAME
    try:
        text = hook.read_text(errors="replace") if hook.is_file() else ""
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"pre-push hook gap: cannot read {hook}, so whether the landing check runs "
                "is unjudged; a read-only advisory check must not abort session start"
            ),
        )
        return None
    # Husky's stub must exist for git to run anything; the user file needs no
    # execute bit because the stub sources it. Anywhere else git runs the hook
    # itself, so it must be executable.
    runs = (hooks / _HOOK_NAME).is_file() if husky else os.access(hook, os.X_OK)
    if runs and (_HOOK_MARKER in text or PRE_PUSH_VERB in text):
        return None
    launcher = shlex.quote(daemon_cli_command())
    run = (
        f"`{launcher} {PRE_PUSH_VERB} "
        f'--project-root "$(git rev-parse --show-toplevel)" "$@"` with the push\'s stdin'
    )
    if husky:
        return (
            f"core.hooksPath points at {hooks} (husky), so the daemon's pre-push landing "
            f"check runs only if {hook} runs it, and it does not (or husky's stub "
            f"{hooks / _HOOK_NAME} is missing: run husky's install). Make {hook} run {run}."
        )
    return (
        f"core.hooksPath points at {hooks}, not this clone's own hooks directory, so the "
        f"daemon's pre-push landing check does not run and pushes go unchecked. Either "
        f"make {hook} (executable) run {run}, or, if nothing else needs that directory, "
        f"run `git config --unset core.hooksPath` and restart the daemon so it installs "
        f"its own hook."
    )


def _publish_stamped_plans(project_root: Path, lines: Sequence[str]) -> None:
    """Hybrid storage: publish the plans commits this push's trailers name (Plan 00649).

    Never refuses the push; whatever happens is one line on stderr.
    """
    from claude_code_hooks_daemon.plans_link import PLAN_COMMIT_KEY, publish_stamped_plans
    from claude_code_hooks_daemon.plans_meta import PlansError, load_plans_meta

    try:
        meta = load_plans_meta(project_root)
        note = publish_stamped_plans(meta, lines)
    except PlansError as exc:
        # Never refuses the push (the landing verdict is already given): the failure is
        # logged and told on stderr below, never swallowed.
        logger.warning("pre-push: publishing the stamped plans commits failed: %s", exc)
        note = f"could not check this push's {PLAN_COMMIT_KEY} trailers: {exc}"
    if note is not None:
        print(f"hooks-daemon pre-push: {note}", file=sys.stderr)


def _is_daemon_hook(text: str) -> bool:
    """True when the hook's first two lines are exactly the ones the daemon writes."""
    return text.splitlines()[:2] == [_HOOK_SHEBANG, _HOOK_HEADER_LINE]


def _hook_needs_refresh(text: str) -> bool:
    """True when a daemon hook is not this daemon's text and was not written by a newer daemon."""
    if text == _HOOK_TEXT:
        return False
    lines = text.splitlines()
    written_by = lines[2][len(_HOOK_VERSION_PREFIX) :] if _has_version_line(lines) else None
    return written_by is None or _version_key(written_by) <= _version_key(__version__)


def _has_version_line(lines: list[str]) -> bool:
    return len(lines) > 2 and lines[2].startswith(_HOOK_VERSION_PREFIX)


def _version_key(version: str) -> tuple[int, ...]:
    """The numeric parts of a dotted version, for ordering (``1.9.0`` < ``1.10.0``)."""
    return tuple(int(part) for part in re.findall(r"\d+", version))


def _write_hook(hook: Path) -> None:
    """Write the hook through a temp file in its directory, so a push never sees a partial one."""
    descriptor, temp_name = tempfile.mkstemp(dir=hook.parent, prefix=".pre-push-")
    try:
        with os.fdopen(descriptor, "w") as handle:
            handle.write(_HOOK_TEXT)
        temp = Path(temp_name)
        temp.chmod(0o755)
        temp.replace(hook)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def run_pre_push_guard(project_root: Path, lines: Sequence[str]) -> int:
    """Judge one push's stdin lines; print any finding to stderr and return the exit code."""
    # Imported here: the CLI module is large and imports this one's registration.
    from claude_code_hooks_daemon.config.models import Config, HandlerConfig, handler_options
    from claude_code_hooks_daemon.core.project_layout import ProjectLayout
    from claude_code_hooks_daemon.core.push_checks import run_push_checks
    from claude_code_hooks_daemon.core.removed_branch_push import returned_branch_notes
    from claude_code_hooks_daemon.handlers.pre_tool_use.ancestry_preserving_merge import (
        AncestryPreservingMergeHandler,
    )
    from claude_code_hooks_daemon.handlers.registry import apply_handler_options

    try:
        config = Config.load_project(project_root)
    except (OSError, ValueError) as exc:
        print(f"hooks-daemon pre-push: cannot read the config: {exc}", file=sys.stderr)
        return PRE_PUSH_CANNOT_JUDGE_EXIT
    handler = AncestryPreservingMergeHandler()
    block = config.handlers.pre_tool_use.get(handler.config_key)
    if not (isinstance(block, HandlerConfig) and not block.enabled):
        apply_handler_options(handler, handler_options(block))
        handler._branches = config.branches
        handler._project_layout = ProjectLayout.from_config(config)
        report, advisory = handler.pre_push_judgement(project_root, lines)
        if advisory is not None:
            print(f"hooks-daemon pre-push: WARNING: {advisory}", file=sys.stderr)
        if report is not None:
            print(f"hooks-daemon pre-push: push refused. {report}", file=sys.stderr)
            return PRE_PUSH_REFUSED_EXIT
    for note in returned_branch_notes(lines, project_root / config.branches.reject.ledger_path):
        print(f"hooks-daemon pre-push: WARNING: {note}", file=sys.stderr)
    checked = run_push_checks(project_root, lines, config.branches.push_checks)
    for note in checked.notes:
        print(f"hooks-daemon pre-push: WARNING: {note}", file=sys.stderr)
    if checked.refusal is not None:
        print(f"hooks-daemon pre-push: push refused. {checked.refusal}", file=sys.stderr)
        return PRE_PUSH_REFUSED_EXIT
    # Last, and only for a push that goes ahead: the landing verdict above is
    # already given whatever happens here, and a refused push publishes nothing.
    _publish_stamped_plans(project_root, lines)
    return 0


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
