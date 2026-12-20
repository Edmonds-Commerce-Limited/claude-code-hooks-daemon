"""Plans on an orphan ``plans`` branch: hybrid storage (Plan 00649, Task 2.1).

With ``plan_workflow.storage: hybrid`` existing plans stay tracked in the code
tree and NEW plans live on an orphan branch (``plans``), checked out once per
clone in a shared worktree. Each new plan folder is exposed in the tree plan
directory as a relative symlink, ignored through the clone-wide
``info/exclude`` so adding a plan never needs a code commit. DESIGN.md has the
reasoning; TRIALS.md has the git behaviour every step here relies on (T17,
T18).

Everything is a no-op in ``tree`` mode (the default): :func:`meta_highest_number`
returns 0 and :func:`find_meta_plans` returns nothing, and the verbs that
change anything refuse to run.
"""

from __future__ import annotations

import fcntl
import logging
import os
import re
import stat
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import PlanWorkflowConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.handlers.utils.plan_numbering import (
    default_remote,
    highest_plan_number,
    highest_plan_number_in_names,
)
from claude_code_hooks_daemon.plan_finder import PlanMatch, find_plans, find_plans_in_ref
from claude_code_hooks_daemon.plans_gates import GateDenied, run_commit_gates, run_push_gates
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command, launcher_spellings
from claude_code_hooks_daemon.utils.git_repo import (
    is_mounted_worktree,
    load_plan_workflow_for_checkout,
    run_git,
)
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

_PLAN_FOLDER: Final[re.Pattern[str]] = re.compile(r"^\d{1,5}-[A-Za-z]")
_LOCK_BASENAME: Final[str] = "hooksdaemon-plans.lock"
_LOCK_WAIT_SECONDS: Final[float] = 120.0
_LOCK_POLL_SECONDS: Final[float] = 0.05
_PUSH_ATTEMPTS: Final[int] = 3
_ARCHIVE_FOLDERS: Final[tuple[str, ...]] = ("Completed", "Cancelled")
_LOCAL_TIMEOUT: Final[float] = Timeout.GIT_WORKTREE
_EXCLUDE_MODE: Final[int] = 0o644

#: The meta worktree's own plan index file.
INDEX_NAME: Final[str] = "README.md"
_INDEX_TEXT: Final[str] = (
    "# Plan Index (plans branch)\n"
    "\n"
    "Plans created since `plan_workflow.storage: hybrid` was switched on. Older plans are\n"
    "indexed in the plan directory's own index on the code branch; `find-plan` searches both.\n"
    "\n"
    "## Active Plans\n"
    "\n"
)
_ATTRIBUTES_NAME: Final[str] = ".gitattributes"
# Every file two clones append to at once merges by union: the indexes and each
# niggles ledger's index and write-ups (T10a). Plan QA's niggle-number-unique
# check catches the duplicate numbers a union keeps.
_ATTRIBUTES_TEXT: Final[str] = (
    "/README.md merge=union\n"
    "/Completed/README.md merge=union\n"
    "/*-niggles-ledger-*/PLAN.md merge=union\n"
    "/*-niggles-ledger-*/STATUS-INDEX.md merge=union\n"
    "/*-niggles-ledger-*/NIGGLES.md merge=union\n"
)
# Git cannot track an empty folder, and plan QA blocks a plan root with no
# completed-plans archive, so the archive is seeded with its own index.
_COMPLETED_INDEX_NAME: Final[str] = "Completed/README.md"
_COMPLETED_INDEX_TEXT: Final[str] = "# Completed Plans (plans branch)\n"
_ACTIVE_HEADING: Final[str] = "## Active Plans"
_ROW_PREFIX: Final[str] = "- ["
_NEW_ROW_STATUS: Final[str] = "Not Started"

# The root seed is frozen at what v3.79.0 wrote, so a branch created by any version
# shares one root commit. The current seed above is reached by one upgrade commit,
# made with the same fixed identity and date, so two clones that upgrade the same
# root apart also make the same commit.
_V1_TABLE: Final[str] = "| Plan | Status | Description |\n| ---- | ------ | ----------- |\n"
_V1_INDEX_TEXT: Final[str] = _INDEX_TEXT + _V1_TABLE
_V1_ATTRIBUTES_TEXT: Final[str] = (
    "/README.md merge=union\n/Completed/README.md merge=union\n/*-niggles-ledger-*/PLAN.md merge=union\n"
)
_UPGRADE_MESSAGE: Final[str] = "plans: upgrade the seed (Plan 00649)"
_SEED_CURRENT: Final[str] = "current"
_SEED_UPGRADED: Final[str] = "upgraded"
_TABLE_ROWS_NOTE: Final[str] = (
    "the index under ## Active Plans is still a table with rows (the v3.79.0 format); "
    "rewrite each row as `- [NNNNN: Title](NNNNN-name/PLAN.md) - Status`, delete the "
    "table header, commit, and mount again"
)

# The root commit is identical in every clone (same tree, author, committer, date and
# message), so two clones that mount before either pushes still share one root and
# their histories merge.
_ROOT_MESSAGE: Final[str] = "plans: index and attributes"
_ROOT_DATE: Final[str] = "2000-01-01T00:00:00+0000"
_ROOT_ENV: Final[Mapping[str, str]] = {
    "GIT_AUTHOR_NAME": "hooks-daemon plans",
    "GIT_AUTHOR_EMAIL": "plans@hooks-daemon.invalid",
    "GIT_AUTHOR_DATE": _ROOT_DATE,
    "GIT_COMMITTER_NAME": "hooks-daemon plans",
    "GIT_COMMITTER_EMAIL": "plans@hooks-daemon.invalid",
    "GIT_COMMITTER_DATE": _ROOT_DATE,
}

_HOOK_MARKER: Final[str] = "# hooks-daemon plans post-checkout"
_HOOK_NAME: Final[str] = "post-checkout"
_HOOK_CHAINED_NAME: Final[str] = "post-checkout.local"
#: The launchers the hook tries, quoted for sh, relative to the checkout's root.
_HOOK_LAUNCHERS: Final[str] = " ".join(f'"$ROOT/{path}"' for path in launcher_spellings())
_HOOK_TEXT: Final[str] = f"""#!/bin/sh
{_HOOK_MARKER} (Plan 00649): re-link new plans; local only, and it always exits 0,
# because a failing post-checkout makes `git worktree add` report failure.
HOOK_DIR=$(dirname "$0")
if [ -x "$HOOK_DIR/{_HOOK_CHAINED_NAME}" ]; then
    "$HOOK_DIR/{_HOOK_CHAINED_NAME}" "$@" || exit $?
fi
ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
for LAUNCHER in {_HOOK_LAUNCHERS}; do
    if [ -x "$LAUNCHER" ]; then
        "$LAUNCHER" plans mount --if-enabled --quiet --project-root "$ROOT"
        exit 0
    fi
done
exit 0
"""


def hook_snippet(call: str) -> str:
    """Shell that finds this checkout's launcher and runs ``plans <call>``; safe to paste.

    It ends by leaving the hook running (no ``exit``), so a project's own hook can carry it
    anywhere. ``call`` may use the hook's own arguments (``"$1"``).
    """
    return f"""ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || ROOT=
for LAUNCHER in {_HOOK_LAUNCHERS}; do
    if [ -n "$ROOT" ] && [ -x "$LAUNCHER" ]; then
        "$LAUNCHER" plans {call} --project-root "$ROOT" || true
        break
    fi
done"""


_STAMP_CALL: Final[str] = 'stamp "$1" --if-enabled'
_MOUNT_CALL: Final[str] = "mount --if-enabled --quiet"
STAMP_HOOK_SNIPPET: Final[str] = hook_snippet(_STAMP_CALL)
MOUNT_HOOK_SNIPPET: Final[str] = hook_snippet(_MOUNT_CALL)

_STAMP_HOOK_MARKER: Final[str] = "# hooks-daemon plans commit-msg"
_STAMP_HOOK_NAME: Final[str] = "commit-msg"
_STAMP_HOOK_TEXT: Final[str] = f"""#!/bin/sh
{_STAMP_HOOK_MARKER} (Plan 00649): stamp Plan-Commit and Plan-Number trailers.
# It never refuses a commit itself; a chained project hook keeps its own verdict.
HOOK_DIR=$(dirname "$0")
if [ -x "$HOOK_DIR/{_STAMP_HOOK_NAME}.local" ]; then
    "$HOOK_DIR/{_STAMP_HOOK_NAME}.local" "$@" || exit $?
fi
{STAMP_HOOK_SNIPPET}
exit 0
"""


class PlansError(Exception):
    """A plans verb could not do what was asked; the message says why."""


@dataclass(frozen=True)
class PlansMeta:
    """Where the meta branch, its worktree and the tree plan directory are."""

    project_root: Path
    main_checkout: Path
    branch: str
    worktree: Path
    plan_dir: Path
    plan_dir_rel: str
    worktree_rel: str
    storage: str

    @classmethod
    def from_config(cls, project_root: Path, config: PlanWorkflowConfig) -> PlansMeta:
        """Resolve the layout for ``project_root`` (a main checkout or a linked worktree).

        The meta worktree always sits under the MAIN checkout, so every
        checkout of a clone shares the one worktree (git refuses a second
        checkout of the same branch, T5g).

        Raises:
            PlansError: When storage is not ``tree`` and the main checkout cannot be found.
        """
        if config.storage != "tree":
            _require_valid_branch_name(project_root, config.meta_branch)
        main = project_root if config.storage == "tree" else _main_checkout(project_root)
        return cls(
            project_root=project_root,
            main_checkout=main,
            branch=config.meta_branch,
            worktree=main / config.meta_worktree,
            plan_dir=project_root / config.directory,
            plan_dir_rel=config.directory,
            worktree_rel=config.meta_worktree,
            storage=config.storage,
        )

    @property
    def enabled(self) -> bool:
        """True unless storage is the default ``tree``."""
        return self.storage != "tree"


@dataclass(frozen=True)
class MountReport:
    """What :func:`mount` did."""

    created_branch: bool
    created_worktree: bool
    linked: list[str]
    unlinked: list[str]
    hook: str
    stamp_hook: str = ""
    seed: str = ""
    stamp_hook_reason: str = ""


@dataclass(frozen=True)
class PushReport:
    """What :func:`push_plans` did."""

    merged: bool
    pushed: bool
    note: str


def load_plans_meta(project_root: Path) -> PlansMeta:
    """:meth:`PlansMeta.from_config` using the clone's ``plan_workflow`` config.

    The config is the MAIN checkout's, whichever worktree ``project_root`` is: the
    storage decision and the shared meta worktree belong to the clone, and a linked
    worktree on an older branch must not decide differently.

    Raises:
        PlansError: When the ``plan_workflow`` config cannot be read, or from
            :meth:`PlansMeta.from_config`.
    """
    try:
        config = load_plan_workflow_for_checkout(project_root)
    except ValueError as exc:
        raise PlansError(f"plan_workflow config cannot be read: {exc}") from exc
    return PlansMeta.from_config(project_root, config)


def launcher_command(meta: PlansMeta, *args: str) -> str:
    """A copy-paste runnable ``hooks-daemon plans <args>`` for this checkout, with its project root.

    The wrapper is not on ``PATH``: the first launcher spelling that exists in this
    checkout is named by absolute path (the daemon's own helper when none does).
    """
    for spelling in launcher_spellings():
        candidate = meta.project_root / spelling
        if candidate.is_file():
            return " ".join(
                [str(candidate), "plans", *args, "--project-root", str(meta.project_root)]
            )
    return " ".join([daemon_cli_command("plans", *args), "--project-root", str(meta.project_root)])


def _require_valid_branch_name(project_root: Path, name: str) -> None:
    """Fail fast on a ``meta_branch`` git would not take, or that reads as an option."""
    if name.startswith("-"):
        raise PlansError(f"plan_workflow.meta_branch {name!r} must not start with '-'")
    result = run_git(project_root, "check-ref-format", "--branch", name, timeout=_LOCAL_TIMEOUT)
    if result.returncode != 0 or result.stdout.strip() != name:
        raise PlansError(f"plan_workflow.meta_branch {name!r} is not a valid branch name")


def _main_checkout(project_root: Path) -> Path:
    result = run_git(
        project_root,
        "rev-parse",
        "--path-format=absolute",
        "--git-common-dir",
        timeout=_LOCAL_TIMEOUT,
    )
    if result.returncode != 0:
        raise PlansError(f"{project_root} is not inside a git repository: {result.stderr.strip()}")
    common = Path(result.stdout.strip())
    if common.name != ".git":
        raise PlansError(f"cannot place the main checkout from git dir {common}")
    return common.parent


def _common_dir(meta: PlansMeta) -> Path:
    return meta.main_checkout / ".git"


def _git(
    cwd: Path,
    *args: str,
    timeout: float = _LOCAL_TIMEOUT,
    env: Mapping[str, str] | None = None,
) -> str:
    """Run git and return stdout, raising :class:`PlansError` on a non-zero exit."""
    result = run_git(cwd, *args, timeout=timeout, env=env)
    if result.returncode != 0:
        raise PlansError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()}")
    return result.stdout


def _require_enabled(meta: PlansMeta) -> None:
    if meta.storage == "tree":
        raise PlansError("plan_workflow.storage is 'tree': plans are not on a meta branch")
    if meta.storage == "meta_branch":
        raise PlansError("plan_workflow.storage 'meta_branch' is not implemented; use 'hybrid'")


def _require_mounted(meta: PlansMeta) -> None:
    """Fail fast, naming the one command to run, when this clone has no plans worktree.

    A checkout whose config says ``hybrid`` but which never ran ``plans mount`` (any
    other seat's, once the switch merges) has no worktree for the verbs to act in.
    """
    _require_enabled(meta)
    if not meta.worktree.is_dir() or not _is_meta_worktree(meta):
        raise PlansError(
            f"the {meta.branch} worktree is not set up at {meta.worktree}; "
            f"run: {launcher_command(meta, 'mount')}"
        )


@contextmanager
def _plans_lock(meta: PlansMeta) -> Iterator[None]:
    """One ``flock`` for every plan commit and push in this clone (T14).

    The kernel drops it when the holder exits, so it can never go stale.
    """
    lock_path = _common_dir(meta) / _LOCK_BASENAME
    deadline = time.monotonic() + _LOCK_WAIT_SECONDS
    with lock_path.open("a") as handle:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise PlansError(f"timed out waiting for the plans lock {lock_path}") from exc
                time.sleep(_LOCK_POLL_SECONDS)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _branch_exists(meta: PlansMeta) -> bool:
    result = run_git(
        meta.main_checkout,
        "rev-parse",
        "--verify",
        "--quiet",
        f"refs/heads/{meta.branch}",
        timeout=_LOCAL_TIMEOUT,
    )
    return result.returncode == 0


def _remote_has_branch(meta: PlansMeta, remote: str) -> bool:
    """True/False from ``ls-remote --exit-code`` (2 means no such branch, T16a)."""
    result = run_git(
        meta.main_checkout,
        "ls-remote",
        "--exit-code",
        "--heads",
        remote,
        meta.branch,
        timeout=_network_timeout(),
        env=remote_git_env(),
    )
    if result.returncode == 0:
        return True
    if result.returncode == _LS_REMOTE_NO_MATCH:
        return False
    raise PlansError(f"cannot reach {remote} to look for {meta.branch}: {result.stderr.strip()}")


_LS_REMOTE_NO_MATCH: Final[int] = 2


def _create_or_fetch_branch(meta: PlansMeta) -> bool:
    """Make ``refs/heads/<branch>`` exist. Returns True when a new orphan was created."""
    if _branch_exists(meta):
        return False
    root = meta.main_checkout
    remote = default_remote(root)
    if remote is not None and _remote_has_branch(meta, remote):
        _git(
            root,
            "fetch",
            "--quiet",
            "--no-tags",
            remote,
            f"refs/heads/{meta.branch}:refs/remotes/{remote}/{meta.branch}",
            timeout=_network_timeout(),
        )
        _git(root, "branch", "--track", meta.branch, f"{remote}/{meta.branch}")
        return False
    # T17a: an orphan branch with no `worktree add --orphan` (git 2.42+). The empty
    # old value makes update-ref refuse to overwrite a branch that appeared meanwhile.
    start = _git(root, "commit-tree", _seed_tree(meta), "-m", _ROOT_MESSAGE, env=_ROOT_ENV).strip()
    _git(root, "update-ref", f"refs/heads/{meta.branch}", start, "")
    return True


def _seed_tree(meta: PlansMeta) -> str:
    """Write the v3.79.0 root seed into a tree, through a scratch index."""
    root = meta.main_checkout
    with tempfile.TemporaryDirectory(dir=_common_dir(meta)) as scratch:
        index_env = {"GIT_INDEX_FILE": str(Path(scratch) / "index")}
        seeds = ((INDEX_NAME, _V1_INDEX_TEXT), (_ATTRIBUTES_NAME, _V1_ATTRIBUTES_TEXT))
        for number, (name, text) in enumerate(seeds):
            source = Path(scratch) / f"blob-{number}"
            source.write_text(text)
            blob = _git(root, "hash-object", "-w", "--no-filters", str(source)).strip()
            _git(
                root,
                "update-index",
                "--add",
                "--cacheinfo",
                f"100644,{blob},{name}",
                env=index_env,
            )
        return _git(root, "write-tree", env=index_env).strip()


def _worktree_timeout() -> float:
    """Budget for a git call that checks out or merges a tree, scaled by host load."""
    return scaled_timeout(_LOCAL_TIMEOUT, Timeout.GIT_WORKTREE_ADD_MAX)


def _network_timeout() -> float:
    """Budget for a git call that talks to the remote, scaled by host load."""
    return scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX)


def _is_meta_worktree(meta: PlansMeta) -> bool:
    """True when the top level git reports at the worktree path IS that path."""
    return is_mounted_worktree(meta.worktree, timeout=_worktree_timeout())


def _is_registered(meta: PlansMeta) -> bool:
    """True when git still lists a worktree at the meta worktree path."""
    listing = _git(meta.main_checkout, "worktree", "list", "--porcelain")
    wanted = meta.worktree.resolve()
    return any(
        Path(line.removeprefix("worktree ")).resolve() == wanted
        for line in listing.splitlines()
        if line.startswith("worktree ")
    )


def _ensure_worktree(meta: PlansMeta) -> bool:
    """Make the meta worktree exist and work. Returns True when it was created.

    Raises:
        PlansError: When the path holds something that is not the plans worktree.
    """
    if meta.worktree.exists():
        if _is_meta_worktree(meta):
            return False
        if (meta.worktree / ".git").exists():
            _git(meta.main_checkout, "worktree", "repair", str(meta.worktree))
            if _is_meta_worktree(meta):
                return False
        if any(meta.worktree.iterdir()):
            raise PlansError(
                f"{meta.worktree} exists but is not the plans worktree; "
                "move it aside and run the command again"
            )
    # Only a registration of THIS path is overridden: git refuses to add a path it
    # still lists after the directory was deleted, and `-f` replaces that stale entry.
    force = ["-f"] if _is_registered(meta) else []
    _git(
        meta.main_checkout,
        "worktree",
        "add",
        "--quiet",
        *force,
        str(meta.worktree),
        meta.branch,
        timeout=_worktree_timeout(),
    )
    return True


def _append_exclude_lines(meta: PlansMeta, lines: Sequence[str]) -> None:
    """Add ``lines`` to ``info/exclude``, replacing the file in one atomic rename."""
    exclude = _common_dir(meta) / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text() if exclude.exists() else ""
    present = set(text.splitlines())
    missing = [line for line in lines if line not in present]
    if not missing:
        return
    prefix = "" if not text or text.endswith("\n") else "\n"
    with tempfile.NamedTemporaryFile(
        "w", dir=exclude.parent, prefix=".exclude-", delete=False
    ) as handle:
        handle.write(text + prefix + "\n".join(missing) + "\n")
    temp = Path(handle.name)
    temp.chmod(stat.S_IMODE(exclude.stat().st_mode) if exclude.exists() else _EXCLUDE_MODE)
    temp.replace(exclude)


def _ensure_worktree_ignored(meta: PlansMeta) -> None:
    ignored = run_git(
        meta.main_checkout, "check-ignore", "--quiet", meta.worktree_rel, timeout=_LOCAL_TIMEOUT
    )
    if ignored.returncode != 0:
        _append_exclude_lines(meta, [f"/{meta.worktree_rel}/"])


def _plan_folders(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    return sorted(
        entry.name for entry in root.iterdir() if entry.is_dir() and _PLAN_FOLDER.match(entry.name)
    )


def _link_target(meta: PlansMeta, name: str) -> str:
    """The link text for ``name``, relative to THIS checkout's plan directory (T11c)."""
    return os.path.relpath((meta.worktree / name).resolve(), start=meta.plan_dir.resolve())


def _sync_links(meta: PlansMeta) -> tuple[list[str], list[str]]:
    """Create a link per new plan folder and drop links whose target is gone."""
    meta.plan_dir.mkdir(parents=True, exist_ok=True)
    real_worktree = meta.worktree.resolve()
    linked: list[str] = []
    for name in _plan_folders(meta.worktree):
        link = meta.plan_dir / name
        wanted = _link_target(meta, name)
        if link.is_symlink():
            if str(link.readlink()) == wanted:
                continue
            link.unlink()
        elif link.exists():
            raise PlansError(
                f"{name} already exists in {meta.plan_dir_rel} as a real folder; "
                "a plan number must exist in one store only"
            )
        try:
            link.symlink_to(wanted)
        except FileExistsError:
            # A concurrent mount made the same link first; that is fine, any other one is not.
            if not (link.is_symlink() and str(link.readlink()) == wanted):
                raise
            continue
        linked.append(name)
    unlinked: list[str] = []
    for entry in sorted(meta.plan_dir.iterdir()):
        if not entry.is_symlink() or entry.exists():
            continue
        if path_is_relative_to(entry.resolve(), real_worktree):
            entry.unlink()
            unlinked.append(entry.name)
    names = [entry.name for entry in meta.plan_dir.iterdir() if entry.is_symlink()]
    prefix = meta.plan_dir_rel.strip("/")
    _append_exclude_lines(meta, [f"/{prefix}/{name}" for name in sorted(names)])
    return linked, unlinked


def _hooks_directory(meta: PlansMeta) -> tuple[Path, bool]:
    """Git's hooks directory for this clone, and whether it is the clone's own ``<git dir>/hooks``.

    The one place that decides it, for :func:`_install_hook` and for the reason it reports.
    """
    hooks = Path(
        _git(
            meta.main_checkout, "rev-parse", "--path-format=absolute", "--git-path", "hooks"
        ).strip()
    )
    return hooks, hooks.resolve() == (_common_dir(meta) / "hooks").resolve()


def _install_hook(
    meta: PlansMeta,
    name: str = _HOOK_NAME,
    text: str = _HOOK_TEXT,
    marker: str = _HOOK_MARKER,
) -> str:
    """Install one of the plans git hooks. Returns installed, present or manual.

    Installs only into this clone's own ``<git dir>/hooks``: a ``core.hooksPath`` that
    points elsewhere (a shared or global directory, or one inside the work tree, T13c)
    is never written to. An existing hook is moved to ``<name>.local`` and run first
    by ours (T13a); an existing ``<name>.local`` is never overwritten.
    """
    hooks, owned = _hooks_directory(meta)
    if not owned:
        return "manual"
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / name
    if hook.exists():
        if marker in hook.read_text(errors="replace"):
            return "present"
        chained = hooks / f"{name}.local"
        if chained.exists():
            return "manual"
        hook.rename(chained)
    hook.write_text(text)
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return "installed"


REASON_LOCAL_HOOK: Final[str] = "local"
REASON_HOOKS_PATH: Final[str] = "hooks-path"


def _manual_reason(meta: PlansMeta) -> str:
    """Why :func:`_install_hook` answered ``manual``: a taken ``.local``, or a foreign hooks path."""
    return REASON_HOOKS_PATH if not _hooks_directory(meta)[1] else REASON_LOCAL_HOOK


def mount(meta: PlansMeta) -> MountReport:
    """Ensure the branch, worktree, links, exclude lines and hook. Idempotent.

    Raises:
        PlansError: When storage is not ``hybrid``, git fails, or a new plan's
            number is already a real folder in the tree.
    """
    _require_enabled(meta)
    # Mounts run concurrently (the post-checkout hook mounts on every checkout), so
    # the links, exclude lines and hook are written under the same lock as the worktree.
    with _plans_lock(meta):
        created_branch = _create_or_fetch_branch(meta)
        created_worktree = _ensure_worktree(meta)
        seed = _upgrade_seed(meta)
        _ensure_worktree_ignored(meta)
        linked, unlinked = _sync_links(meta)
        hook = _install_hook(meta)
        stamp_hook = _install_hook(meta, _STAMP_HOOK_NAME, _STAMP_HOOK_TEXT, _STAMP_HOOK_MARKER)
        reason = _manual_reason(meta) if stamp_hook == "manual" else ""
    return MountReport(
        created_branch, created_worktree, linked, unlinked, hook, stamp_hook, seed, reason
    )


def _upgraded_index(text: str) -> tuple[str, bool]:
    """The index with an empty v3.79.0 table removed; True when a table with rows remains.

    Only the table's own rows count: the scan stops at the next heading, so a later
    table in another section is never read as rows of this one (PR #671 review).
    """
    if _V1_TABLE not in text:
        return text, False
    before, after = text.split(_V1_TABLE, 1)
    for line in after.splitlines():
        if line.startswith("#"):
            break
        if line.startswith("|"):
            return text, True
    return before + after, False


def _upgrade_seed(meta: PlansMeta) -> str:
    """Bring the branch's seed files up to the current seed. Returns current, upgraded or manual.

    Only the seed files change, in one commit with the root's fixed identity, so two
    clones upgrading the same history make the same commit. What to change is read
    from ``HEAD``, not the work tree, so an upgrade whose files were written but never
    committed is finished by the next mount. An uncommitted edit to a seed file is
    never overwritten, a v3.79.0 table that holds rows is left for a person to
    rewrite, and a commit that fails is reported: all three answer ``manual: <why>``.
    """
    wanted: dict[str, str] = {}
    committed: dict[str, str | None] = {
        name: _committed_text(meta, name)
        for name in (INDEX_NAME, _ATTRIBUTES_NAME, _COMPLETED_INDEX_NAME)
    }
    index_text = committed[INDEX_NAME]
    table_rows = False
    if index_text is not None:
        new_index, table_rows = _upgraded_index(index_text)
        if new_index != index_text:
            wanted[INDEX_NAME] = new_index
    attributes = committed[_ATTRIBUTES_NAME] or ""
    missing = [
        line for line in _ATTRIBUTES_TEXT.splitlines() if line not in attributes.splitlines()
    ]
    if missing:
        separator = "" if not attributes or attributes.endswith("\n") else "\n"
        wanted[_ATTRIBUTES_NAME] = attributes + separator + "".join(f"{line}\n" for line in missing)
    if committed[_COMPLETED_INDEX_NAME] is None:
        wanted[_COMPLETED_INDEX_NAME] = _COMPLETED_INDEX_TEXT
    note = f"manual: {_TABLE_ROWS_NOTE}" if table_rows else _SEED_CURRENT
    if not wanted:
        return note
    for name, text in wanted.items():
        on_disk = _worktree_text(meta, name)
        if on_disk not in (committed[name], text):
            return f"manual: {name} has uncommitted edits; commit them, then mount again"
    paths = sorted(wanted)
    staged = run_git(
        meta.worktree, "diff", "--cached", "--quiet", "HEAD", "--", *paths, timeout=_LOCAL_TIMEOUT
    )
    if staged.returncode != 0 and not _matches_staged(meta, wanted):
        return "manual: a seed file has staged edits; commit them, then mount again"
    for name, text in wanted.items():
        target = meta.worktree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    try:
        _git(meta.worktree, "add", "--", *paths)
        _git(
            meta.worktree,
            "commit",
            "--quiet",
            "--no-verify",
            "--no-gpg-sign",
            "-m",
            _UPGRADE_MESSAGE,
            "--",
            *paths,
            env=_ROOT_ENV,
        )
    except PlansError as exc:
        return f"manual: the seed upgrade was written but not committed ({exc}); mount again"
    return note if table_rows else _SEED_UPGRADED


def _committed_text(meta: PlansMeta, name: str) -> str | None:
    """``name`` as ``HEAD`` of the meta worktree holds it; None when HEAD has no such file.

    Raises:
        PlansError: git failed for any other reason, which must not read as "absent".
    """
    if not _git(meta.worktree, "ls-tree", "--name-only", "HEAD", "--", name).strip():
        return None
    return _git(meta.worktree, "show", f"HEAD:{name}")


def _matches_staged(meta: PlansMeta, wanted: Mapping[str, str]) -> bool:
    """True when every staged seed file is HEAD's text or the upgrade's (an interrupted run)."""
    for name, text in wanted.items():
        result = run_git(meta.worktree, "show", f":{name}", timeout=_LOCAL_TIMEOUT)
        staged = result.stdout if result.returncode == 0 else None
        if staged not in (_committed_text(meta, name), text):
            return False
    return True


def _worktree_text(meta: PlansMeta, name: str) -> str | None:
    path = meta.worktree / name
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _active_rows_end(lines: list[str]) -> int | None:
    """Where the next Active Plans row goes (after the last one), else ``None``."""
    if _ACTIVE_HEADING not in lines:
        return None
    heading = lines.index(_ACTIVE_HEADING)
    end = heading + 1
    for position in range(heading + 1, len(lines)):
        line = lines[position]
        if line.startswith("## "):
            break
        if line.startswith(_ROW_PREFIX):
            end = position + 1
    if end == heading + 1 and end < len(lines) and not lines[end]:
        end += 1
    return end


def _check_index_text(text: str) -> None:
    """Raise when a new row cannot go into this index: it is still a v3.79.0 table."""
    if _V1_TABLE not in text:
        return
    if _upgraded_index(text)[1]:
        raise PlansError(_TABLE_ROWS_NOTE)
    raise PlansError(
        "the index still has the empty v3.79.0 table; run `hooks-daemon plans mount` to "
        f"upgrade the plans branch (commit any edits to {INDEX_NAME} on it first)"
    )


def check_index(meta: PlansMeta) -> None:
    """Raise :class:`PlansError`, saying why, when :func:`add_index_row` would refuse the index.

    ``mkplan.bash`` asks before it takes a number, so a refusal leaves nothing behind.
    """
    _require_mounted(meta)
    index = meta.worktree / INDEX_NAME
    _check_index_text(index.read_text(encoding="utf-8") if index.is_file() else "")
    # An upgrade written but not committed would otherwise ride into the plan's commit.
    _check_index_text(_committed_text(meta, INDEX_NAME) or "")


def add_index_row(meta: PlansMeta, folder_name: str) -> bool:
    """Add a new plan's row under the meta index's Active Plans; False if already there.

    The row links the folder, so plan QA's index-at-birth counts it. It is
    written, not committed: the caller commits it with the plan folder.

    Raises:
        PlansError: Storage is not ``hybrid``, ``folder_name`` is not a
            ``NNNNN-name`` plan folder name, or the index is still a v3.79.0 table
            (a row written above it would break the table).
    """
    _require_mounted(meta)
    match = re.fullmatch(r"(\d{5})-([A-Za-z0-9][A-Za-z0-9._-]*)", folder_name)
    if match is None:
        raise PlansError(f"{folder_name!r} is not a plan folder name (NNNNN-name)")
    index = meta.worktree / INDEX_NAME
    text = index.read_text(encoding="utf-8") if index.is_file() else ""
    if f"]({folder_name}/PLAN.md)" in text:
        return False
    try:
        _check_index_text(text)
    except PlansError as exc:
        raise PlansError(f"cannot add {folder_name}: {exc}") from exc
    number, slug = match.groups()
    # The row grammar plan QA reads (`plan_qa.readme_index`); a table row is not one.
    row = f"- [{number}: {slug.replace('-', ' ')}]({folder_name}/PLAN.md) - {_NEW_ROW_STATUS}"
    lines = text.splitlines()
    end = _active_rows_end(lines)
    if end is None:
        lines += ["", _ACTIVE_HEADING, "", row]
    else:
        lines.insert(end, row)
    index.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def _relative_paths(meta: PlansMeta, paths: Sequence[Path]) -> list[str]:
    real_worktree = meta.worktree.resolve()
    relative: list[str] = []
    for path in paths:
        real = path.resolve()
        if not path_is_relative_to(real, real_worktree):
            raise PlansError(f"{path} is outside the meta worktree {meta.worktree}")
        relative.append(str(path_relative_to(real, real_worktree)))
    return relative


def _unstage(meta: PlansMeta, relative: Sequence[str]) -> None:
    """Undo ``git add`` after a refused commit; a failed reset is logged, never hidden."""
    reset = run_git(meta.worktree, "reset", "--quiet", "--", *relative, timeout=_LOCAL_TIMEOUT)
    if reset.returncode != 0:
        logger.warning(
            "could not unstage %s in %s after a refused commit: %s",
            ", ".join(relative),
            meta.worktree,
            reset.stderr.strip(),
        )


def _commit_locked(meta: PlansMeta, paths: Sequence[Path], message: str) -> str | None:
    relative = _relative_paths(meta, paths)
    _git(meta.worktree, "add", "--", *relative)
    staged = run_git(
        meta.worktree, "diff", "--cached", "--quiet", "--", *relative, timeout=_LOCAL_TIMEOUT
    )
    if staged.returncode == 0:
        return None
    try:
        run_commit_gates(meta.project_root, meta.worktree, message)
    except GateDenied as denied:
        _unstage(meta, relative)
        raise PlansError(f"commit refused, nothing committed: {denied}") from denied
    committed = run_git(
        meta.worktree,
        "commit",
        "--quiet",
        "-m",
        message,
        "--",
        *relative,
        timeout=scaled_timeout(_LOCAL_TIMEOUT, Timeout.GIT_FETCH_SESSION_MAX),
    )
    if committed.returncode != 0:
        _unstage(meta, relative)
        raise PlansError(f"git commit failed: {(committed.stderr or committed.stdout).strip()}")
    return _git(meta.worktree, "rev-parse", "HEAD").strip()


def commit_plans(meta: PlansMeta, paths: Sequence[Path], message: str) -> str | None:
    """Commit ``paths`` on the meta branch under the plans lock.

    A path may be given through the tree link; it is resolved to the meta
    worktree first. Returns the new commit sha, or ``None`` when nothing changed.

    Raises:
        PlansError: Storage is not ``hybrid``, a path is outside the meta
            worktree, or git refuses.
    """
    _require_mounted(meta)
    with _plans_lock(meta):
        return _commit_locked(meta, paths, message)


def _merge_remote(meta: PlansMeta, remote: str) -> bool:
    """Merge ``<remote>/<branch>`` into the meta branch out of tree (T17). True if merged."""
    ref = f"refs/remotes/{remote}/{meta.branch}"
    ours = _git(meta.worktree, "rev-parse", "HEAD").strip()
    theirs = _git(meta.worktree, "rev-parse", ref).strip()
    if (
        run_git(
            meta.worktree, "merge-base", "--is-ancestor", theirs, ours, timeout=_LOCAL_TIMEOUT
        ).returncode
        == 0
    ):
        return False
    if (
        run_git(
            meta.worktree, "merge-base", "--is-ancestor", ours, theirs, timeout=_LOCAL_TIMEOUT
        ).returncode
        == 0
    ):
        _git(meta.worktree, "merge", "--quiet", "--ff-only", theirs, timeout=_worktree_timeout())
        return True
    tree_result = run_git(
        meta.worktree,
        "merge-tree",
        "--write-tree",
        "--name-only",
        ours,
        theirs,
        timeout=_LOCAL_TIMEOUT,
    )
    lines = tree_result.stdout.splitlines()
    if tree_result.returncode == _MERGE_TREE_CONFLICT:
        conflicted = []
        for line in lines[1:]:
            if not line:
                break
            conflicted.append(line)
        raise PlansError(
            f"{remote}/{meta.branch} conflicts with local plan commits in: "
            f"{', '.join(conflicted)}; nothing was changed. Edit the files, commit them with "
            "`plans commit`, then run `plans push` again."
        )
    if run_git(meta.worktree, "merge-base", ours, theirs, timeout=_LOCAL_TIMEOUT).returncode != 0:
        raise PlansError(
            f"{remote}/{meta.branch} and the local {meta.branch} have unrelated histories "
            "(they were created independently); nothing was changed. Keep one side's plans: "
            "copy the other side's plan folders out, reset the local branch to the remote, "
            "and commit the copies again."
        )
    if tree_result.returncode != 0 or not lines:
        raise PlansError(
            f"git merge-tree --write-tree failed (git 2.38 or later is needed): "
            f"{(tree_result.stderr or tree_result.stdout).strip()}"
        )
    merge = _git(
        meta.worktree,
        "commit-tree",
        lines[0].strip(),
        "-p",
        ours,
        "-p",
        theirs,
        "-m",
        f"{meta.branch}: merge {remote}/{meta.branch}",
    ).strip()
    _git(meta.worktree, "merge", "--quiet", "--ff-only", merge, timeout=_worktree_timeout())
    return True


_MERGE_TREE_CONFLICT: Final[int] = 1
_REJECTED_MARKERS: Final[tuple[str, ...]] = ("rejected", "fetch first", "non-fast-forward")


def _gate_outgoing(meta: PlansMeta, remote: str) -> None:
    """Refuse the push when the commits it would publish fail the gates, or they cannot run."""
    ref = f"refs/remotes/{remote}/{meta.branch}"
    known = run_git(meta.worktree, "rev-parse", "--verify", "--quiet", ref, timeout=_LOCAL_TIMEOUT)
    base = ref if known.returncode == 0 else _empty_tree(meta)
    try:
        run_push_gates(meta.project_root, meta.worktree, base)
    except GateDenied as denied:
        raise PlansError(f"push refused, nothing pushed: {denied}") from denied


def _empty_tree(meta: PlansMeta) -> str:
    return _git(meta.worktree, "hash-object", "-t", "tree", os.devnull).strip()


def push_plans(meta: PlansMeta) -> PushReport:
    """Merge the remote meta branch in (never rebase, T9), then push, under the plans lock.

    Raises:
        PlansError: Storage is not ``hybrid``, the remote is unreachable, a merge
            conflicts (nothing is changed), or the push is rejected every attempt.
    """
    _require_mounted(meta)
    remote = default_remote(meta.main_checkout)
    if remote is None:
        return PushReport(False, False, "no remote configured; nothing pushed")
    merged = False
    with _plans_lock(meta):
        for _attempt in range(_PUSH_ATTEMPTS):
            if _remote_has_branch(meta, remote):
                _git(
                    meta.worktree,
                    "fetch",
                    "--quiet",
                    "--no-tags",
                    remote,
                    f"refs/heads/{meta.branch}:refs/remotes/{remote}/{meta.branch}",
                    timeout=_network_timeout(),
                )
                merged = _merge_remote(meta, remote) or merged
                if merged:
                    _sync_links(meta)
            _gate_outgoing(meta, remote)
            pushed = run_git(
                meta.worktree,
                "push",
                "--quiet",
                "-u",
                remote,
                meta.branch,
                timeout=scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX),
                env=remote_git_env(),
            )
            if pushed.returncode == 0:
                return PushReport(merged, True, f"pushed {meta.branch} to {remote}")
            if not any(marker in pushed.stderr for marker in _REJECTED_MARKERS):
                raise PlansError(f"git push failed: {pushed.stderr.strip()}")
    raise PlansError(f"push of {meta.branch} was rejected {_PUSH_ATTEMPTS} times")


def _ref_highest(meta: PlansMeta, ref: str) -> int:
    root = meta.main_checkout
    if (
        run_git(root, "rev-parse", "--verify", "--quiet", ref, timeout=_LOCAL_TIMEOUT).returncode
        != 0
    ):
        return 0
    highest = 0
    for spec in (ref, *(f"{ref}:{folder}" for folder in _ARCHIVE_FOLDERS)):
        listing = run_git(root, "ls-tree", "--name-only", spec, timeout=_LOCAL_TIMEOUT)
        if listing.returncode == 0:
            highest = max(highest, highest_plan_number_in_names(listing.stdout))
        elif spec == ref:
            # A missing Completed/ or Cancelled/ folder is normal; an unreadable ref is not.
            logger.warning("cannot list plans in %s: %s", spec, listing.stderr.strip())
    return highest


def _scan_refs(meta: PlansMeta) -> list[str]:
    refs = [f"refs/heads/{meta.branch}"]
    remote = default_remote(meta.main_checkout)
    if remote is not None:
        refs.append(f"refs/remotes/{remote}/{meta.branch}")
    return refs


def meta_highest_number(meta: PlansMeta) -> int:
    """Highest plan number on the meta branch: worktree, local branch and remote ref.

    Zero in tree mode and before the branch exists. Reads only refs already
    fetched; it never touches the network.
    """
    if not meta.enabled:
        return 0
    highest = highest_plan_number(meta.worktree) if meta.worktree.is_dir() else 0
    for ref in _scan_refs(meta):
        highest = max(highest, _ref_highest(meta, ref))
    return highest


def find_meta_plans(meta: PlansMeta, query: str, *, search_body: bool = False) -> list[PlanMatch]:
    """Plans on the meta branch matching ``query``, labelled ``plans``.

    Reads the meta worktree, or the newest meta ref when the worktree is missing.
    """
    if not meta.enabled:
        return []
    if meta.worktree.is_dir():
        found = find_plans(meta.worktree, ".", query, search_body=search_body)
        return [
            replace(match, path=_display_path(meta, match.path), store="plans") for match in found
        ]
    for ref in reversed(_scan_refs(meta)):
        if (
            run_git(
                meta.main_checkout, "rev-parse", "--verify", "--quiet", ref, timeout=_LOCAL_TIMEOUT
            ).returncode
            == 0
        ):
            return find_plans_in_ref(
                meta.main_checkout, ref, query, search_body=search_body, store="plans"
            )
    return []


def _display_path(meta: PlansMeta, relative: str) -> str:
    """Active plans show their tree link path; archived ones show the worktree path."""
    if "/" not in relative:
        return f"{meta.plan_dir_rel}/{relative}"
    return f"{meta.worktree_rel}/{relative}"
